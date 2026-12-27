"""Regression tests for service.app request schemas and FastAPI body binding."""

from __future__ import annotations

import asyncio
import importlib.util
import io
import logging
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

import service.app as app_module
from registry.manager import register_model
from service.runtime import EngineOutOfMemoryError, ModelCache, PredictionService

_HAS_FASTAPI = importlib.util.find_spec("fastapi") is not None


def test_app_avoids_future_annotations_and_exports_schemas():
    src = Path(app_module.__file__).read_text(encoding="utf-8")
    assert "from __future__ import annotations" not in src
    assert app_module.PredictRequest is not None
    assert app_module.ReloadRequest is not None


def test_predict_request_accepts_cvat_payload_and_ignores_extra():
    req = app_module.PredictRequest(
        image="YWJj",
        threshold=0.35,
        format="cvat",
        output_type="rectangle",
        conv_mask_to_poly=True,
    )
    assert req.image == "YWJj"
    assert req.threshold == 0.35
    assert req.format == "cvat"
    assert req.output_type == "rectangle"


def test_predict_request_accepts_flexible_imgsz_and_rejects_invalid():
    from pydantic import ValidationError

    assert app_module.PredictRequest(image="YWJj", imgsz=1280).imgsz == 1280
    assert app_module.PredictRequest(image="YWJj", imgsz=[736, 1280]).imgsz == [736, 1280]
    assert app_module.PredictRequest(image="YWJj", imgsz="736x1280").imgsz == [736, 1280]

    with pytest.raises(ValidationError):
        app_module.PredictRequest(image="YWJj", imgsz=16)


@pytest.mark.skipif(not _HAS_FASTAPI, reason="fastapi not installed in this environment")
def test_fastapi_predict_reads_json_body_not_query():
    from fastapi.testclient import TestClient

    app = app_module.create_app(preload_models=[], allow_no_key=True, idle_unload_seconds=0)
    client = TestClient(app)
    resp = client.post(
        "/v1/models/nonexistent_model/predict",
        json={
            "image": "YWJj",
            "threshold": 0.35,
            "format": "cvat",
            "output_type": "rectangle",
        },
    )
    # Invalid base64/missing model must NOT fail with 422 missing query payload
    assert resp.status_code != 422


def test_api_key_startup_guard_and_health_redaction(monkeypatch, tmp_path: Path):
    monkeypatch.delenv("MODEL_HUB_API_KEY", raising=False)
    monkeypatch.delenv("MODEL_HUB_ALLOW_NO_KEY", raising=False)

    with pytest.raises(RuntimeError, match="MODEL_HUB_API_KEY"):
        app_module.resolve_api_key_config()
    with pytest.raises(RuntimeError, match="MODEL_HUB_API_KEY"):
        app_module.create_app(preload_models=[])

    for non_one in ("0", "false", "true", "yes"):
        monkeypatch.setenv("MODEL_HUB_ALLOW_NO_KEY", non_one)
        with pytest.raises(RuntimeError, match="MODEL_HUB_API_KEY"):
            app_module.resolve_api_key_config()

    monkeypatch.setenv("MODEL_HUB_ALLOW_NO_KEY", "1")
    assert app_module.resolve_api_key_config() == ("", True)

    monkeypatch.delenv("MODEL_HUB_ALLOW_NO_KEY", raising=False)
    monkeypatch.setenv("MODEL_HUB_API_KEY", "super-secret")
    assert app_module.resolve_api_key_config() == ("super-secret", False)

    # Verify CLI scripts/serve.py also refuses to start without MODEL_HUB_API_KEY
    serve_script = Path(app_module.__file__).resolve().parents[1] / "scripts" / "serve.py"
    env_no_key = {
        k: v
        for k, v in dict(importlib_os_environ()).items()
        if k not in ("MODEL_HUB_API_KEY", "MODEL_HUB_ALLOW_NO_KEY")
    }
    env_no_key["MODEL_HUB_API_KEY"] = ""
    env_no_key["MODEL_HUB_ALLOW_NO_KEY"] = "0"
    proc = subprocess.run(
        [sys.executable, str(serve_script), "--log-dir", str(tmp_path / "logs")],
        cwd=str(tmp_path),
        env=env_no_key,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0
    assert "MODEL_HUB_API_KEY" in (proc.stdout + proc.stderr)

    # Health redaction: reveals NO paths, NO model names, and NO CUDA details without valid key
    reg_file = tmp_path / "models.json"
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    w = models_dir / "secret_model.pt"
    w.write_bytes(b"pt")
    register_model(
        name="secret_model",
        weights=w,
        framework="ultralytics",
        task="detection",
        labels={"0": "person"},
        registry_file=reg_file,
        models_dir=models_dir,
    )
    cache = ModelCache(max_models=2, registry_file=reg_file, models_dir=models_dir, idle_unload_seconds=0)
    cache._cache["secret_model"] = SimpleNamespace(
        name="secret_model",
        engine=SimpleNamespace(close=lambda: None),
        registry_sig=None,
        weight_path=None,
        weight_sig=None,
        last_used=0.0,
        refcount=0,
        pending_close=False,
        closed=False,
    )
    svc = PredictionService(
        cache,
        registry_file=reg_file,
        log_dir="/secret/server/logs",
        cuda_info={"torch_installed": True, "devices": ["NVIDIA RTX A4000"]},
    )

    unauth_health = app_module._execute_health(svc, resolved_key="secret-key", x_api_key=None)
    assert unauth_health == {
        "status": "ok",
        "registered_models": 1,
        "loaded_model_count": 1,
        "max_cached_models": 2,
    }
    assert "log_dir" not in unauth_health
    assert "loaded_models" not in unauth_health
    assert "cuda" not in unauth_health

    # Even in allow_no_key mode (resolved_key=""), /health reveals no paths or model names
    allow_no_key_health = app_module._execute_health(svc, resolved_key="", x_api_key=None)
    assert allow_no_key_health == unauth_health

    wrong_key_health = app_module._execute_health(svc, resolved_key="secret-key", x_api_key="wrong")
    assert wrong_key_health == unauth_health

    auth_health = app_module._execute_health(svc, resolved_key="secret-key", x_api_key="secret-key")
    assert auth_health["loaded_models"] == ["secret_model"]
    assert auth_health["log_dir"] == "/secret/server/logs"
    assert auth_health["cuda"]["devices"] == ["NVIDIA RTX A4000"]

    # Non-ASCII keys must never raise TypeError inside hmac.compare_digest
    assert app_module.is_valid_api_key("café", "secret-key") is False
    assert app_module.is_valid_api_key("secret-key", "mật-khẩu") is False
    assert app_module.is_valid_api_key("mật-khẩu", "mật-khẩu") is True
    non_ascii_health = app_module._execute_health(svc, resolved_key="secret-key", x_api_key="café")
    assert non_ascii_health == unauth_health


def importlib_os_environ():
    import os

    return os.environ


def test_map_exception_to_http_handles_oom_503():
    oom_calls: list[str] = []
    status_1, detail_1 = app_module.map_exception_to_http(
        EngineOutOfMemoryError("GPU OOM"),
        on_oom=lambda: oom_calls.append("called"),
    )
    assert status_1 == 503
    assert "GPU OOM" in detail_1
    assert oom_calls == []

    status_2, detail_2 = app_module.map_exception_to_http(
        RuntimeError("CUDA out of memory while allocating"),
        on_oom=lambda: oom_calls.append("called"),
    )
    assert status_2 == 503
    assert "out of memory" in detail_2.lower()
    assert oom_calls == ["called"]


def test_predict_file_runs_in_thread_pool_without_blocking_health(tmp_path: Path):
    infer_started = threading.Event()
    infer_release = threading.Event()
    thread_ids: dict[str, int] = {}

    class _BlockingEngine:
        def __init__(self, model_name: str, **kwargs):
            self.model_name = model_name

        def predict_image(self, pil_img, *, filename=None, **kwargs):
            thread_ids["infer"] = threading.get_ident()
            infer_started.set()
            assert infer_release.wait(timeout=5.0)
            from inference.schema import build_prediction_result

            w, h = pil_img.size
            return build_prediction_result(
                model_name=self.model_name,
                task="detection",
                filename=filename or "frame.jpg",
                width=w,
                height=h,
                detections=[],
            )

        def close(self):
            pass

    cache = ModelCache(max_models=2, engine_factory=_BlockingEngine, idle_unload_seconds=0)
    svc = PredictionService(cache, registry_file=tmp_path / "missing_registry.json")

    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color=(10, 20, 30)).save(buf, format="PNG")
    raw_bytes = buf.getvalue()

    async def scenario():
        thread_ids["loop"] = threading.get_ident()
        predict_task = asyncio.create_task(
            app_module._execute_predict_file(svc, "blocking_model", raw_bytes, filename="test.png")
        )
        while not infer_started.is_set():
            await asyncio.sleep(0.01)

        # /health must answer while prediction is blocked inside the thread pool
        health_resp = app_module._execute_health(svc, resolved_key="k", x_api_key=None)
        assert health_resp["status"] == "ok"
        assert predict_task.done() is False

        infer_release.set()
        pred_resp = await predict_task
        assert pred_resp["model"] == "blocking_model"
        assert pred_resp["image"]["filename"] == "test.png"

    try:
        asyncio.run(scenario())
        assert thread_ids["infer"] != thread_ids["loop"]
    finally:
        infer_release.set()
        cache.close()


@pytest.mark.skipif(not _HAS_FASTAPI, reason="fastapi not installed in this environment")
def test_fastapi_auth_functions_oom_and_nonblocking_predict_file(tmp_path: Path):
    from fastapi.testclient import TestClient

    models_dir = tmp_path / "models"
    models_dir.mkdir()
    w = models_dir / "det.pt"
    w.write_bytes(b"pt")
    reg_file = tmp_path / "models.json"
    register_model(
        name="det",
        weights=w,
        framework="ultralytics",
        task="detection",
        labels={"0": "person"},
        registry_file=reg_file,
        models_dir=models_dir,
    )

    app = app_module.create_app(
        api_key="test-secret-key",
        registry_file=reg_file,
        models_dir=models_dir,
        preload_models=[],
        idle_unload_seconds=0,
        log_dir=tmp_path / "logs",
    )

    import httpx

    with TestClient(app) as client:
        # /health needs no key and hides paths/models
        r_health = client.get("/health")
        assert r_health.status_code == 200
        assert "log_dir" not in r_health.json()
        assert "loaded_models" not in r_health.json()

        r_health_auth = client.get("/health", headers={"X-API-Key": "test-secret-key"})
        assert r_health_auth.status_code == 200
        assert r_health_auth.json()["loaded_models"] == []

        # Non-ASCII X-API-Key returns 401 on /v1/* and redacted 200 on /health (never 500)
        non_ascii_headers = httpx.Headers([(b"x-api-key", b"caf\xe9")])
        assert client.get("/v1/functions", headers=non_ascii_headers).status_code == 401
        r_health_non_ascii = client.get("/health", headers=non_ascii_headers)
        assert r_health_non_ascii.status_code == 200
        assert "loaded_models" not in r_health_non_ascii.json()

        # /v1/functions rejects missing key and returns metadata with valid key
        assert client.get("/v1/functions").status_code == 401
        r_funcs = client.get("/v1/functions", headers={"X-API-Key": "test-secret-key"})
        assert r_funcs.status_code == 200
        assert r_funcs.json()["count"] == 1
        assert r_funcs.json()["functions"][0]["id"] == "det"
        assert r_funcs.json()["functions"][0]["labels"][0]["type"] == "rectangle"

        # OOM returns 503 and subsequent prediction succeeds
        state = {"oom": True, "block": False}
        infer_started = threading.Event()
        infer_release = threading.Event()

        class _ToggleOomEngine:
            def __init__(self, name: str, **kwargs):
                self.name = name

            def predict_image(self, pil_img, *, filename=None, **kwargs):
                if state["oom"]:
                    raise RuntimeError("CUDA out of memory")
                if state["block"]:
                    infer_started.set()
                    assert infer_release.wait(timeout=5.0)
                from inference.schema import build_prediction_result

                return build_prediction_result(
                    model_name=self.name,
                    task="detection",
                    filename=filename or "f.png",
                    width=pil_img.size[0],
                    height=pil_img.size[1],
                    detections=[],
                )

            def close(self):
                pass

        app.state.model_cache._engine_factory = _ToggleOomEngine
        buf = io.BytesIO()
        Image.new("RGB", (32, 32)).save(buf, format="PNG")
        img_bytes = buf.getvalue()

        r_oom = client.post(
            "/v1/models/det/predict-file",
            headers={"X-API-Key": "test-secret-key"},
            files={"file": ("f.png", img_bytes, "image/png")},
        )
        assert r_oom.status_code == 503

        state["oom"] = False
        r_ok = client.post(
            "/v1/models/det/predict-file",
            headers={"X-API-Key": "test-secret-key"},
            files={"file": ("f.png", img_bytes, "image/png")},
        )
        assert r_ok.status_code == 200

        # End-to-end HTTP: /health responds immediately while predict-file is blocked in threadpool
        state["block"] = True

        async def _check_nonblocking_http():
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as aclient:
                pred_task = asyncio.create_task(
                    aclient.post(
                        "/v1/models/det/predict-file",
                        headers={"X-API-Key": "test-secret-key"},
                        files={"file": ("f.png", img_bytes, "image/png")},
                    )
                )
                while not infer_started.is_set():
                    await asyncio.sleep(0.01)

                r_live_health = await aclient.get("/health")
                assert r_live_health.status_code == 200
                assert pred_task.done() is False

                infer_release.set()
                r_pred = await pred_task
                assert r_pred.status_code == 200

        try:
            asyncio.run(_check_nonblocking_http())
        finally:
            infer_release.set()


def test_request_logging_middleware_skips_successful_get_health_only(caplog):
    def _fake_json_response(*, status_code: int, content: dict, headers: dict[str, str]):
        return SimpleNamespace(status_code=status_code, content=content, headers=headers)

    def _run_case(method: str, path: str, *, status_code: int = 200, exc: Exception | None = None):
        req = SimpleNamespace(
            method=method,
            url=SimpleNamespace(path=path),
            client=SimpleNamespace(host="127.0.0.1"),
        )

        async def _call_next(_request):
            if exc is not None:
                raise exc
            return SimpleNamespace(status_code=status_code, headers={})

        return asyncio.run(
            app_module._handle_request_logging(
                req,
                _call_next,
                error_response_factory=_fake_json_response,
            )
        )

    # Successful GET /health -> no log
    with caplog.at_level(logging.INFO, logger="service.app"):
        resp = _run_case("GET", "/health", status_code=200)
    assert "X-Request-ID" in resp.headers
    assert caplog.records == []

    # Failed GET /health (HTTP 503) -> logged as warning
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="service.app"):
        resp = _run_case("GET", "/health", status_code=503)
    assert "X-Request-ID" in resp.headers
    assert len(caplog.records) == 1
    assert caplog.records[0].levelno == logging.WARNING
    assert "GET /health -> 503" in caplog.records[0].getMessage()

    # Unhandled exception on GET /health -> logged as error with traceback, returns 500
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="service.app"):
        resp = _run_case("GET", "/health", exc=RuntimeError("health failure"))
    assert resp.status_code == 500
    assert "X-Request-ID" in resp.headers
    assert len(caplog.records) == 1
    assert caplog.records[0].levelno == logging.ERROR
    assert caplog.records[0].exc_info is not None
    assert "Unhandled error GET /health" in caplog.records[0].getMessage()

    # Non-GET /health (405) -> logged
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="service.app"):
        _run_case("POST", "/health", status_code=405)
    assert len(caplog.records) == 1
    assert caplog.records[0].levelno == logging.WARNING
    assert "POST /health -> 405" in caplog.records[0].getMessage()

    # Non-GET /health (200) -> logged
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="service.app"):
        _run_case("POST", "/health", status_code=200)
    assert len(caplog.records) == 1
    assert caplog.records[0].levelno == logging.INFO
    assert "POST /health -> 200" in caplog.records[0].getMessage()

    # Other endpoints -> logged
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="service.app"):
        _run_case("GET", "/v1/models", status_code=200)
    assert len(caplog.records) == 1
    assert caplog.records[0].levelno == logging.INFO
    assert "GET /v1/models -> 200" in caplog.records[0].getMessage()

    caplog.clear()
    with caplog.at_level(logging.INFO, logger="service.app"):
        _run_case("GET", "/healthz", status_code=200)
    assert len(caplog.records) == 1
    assert caplog.records[0].levelno == logging.INFO
    assert "GET /healthz -> 200" in caplog.records[0].getMessage()


@pytest.mark.skipif(not _HAS_FASTAPI, reason="fastapi not installed in this environment")
def test_create_app_uses_env_registry_file_creates_missing_and_persists_across_restarts(
    tmp_path: Path, monkeypatch
):
    from fastapi.testclient import TestClient

    models_dir = tmp_path / "models"
    models_dir.mkdir()
    reg_file = tmp_path / "data" / "registry" / "models.json"
    assert not reg_file.exists()

    monkeypatch.setenv("MODEL_HUB_REGISTRY_FILE", str(reg_file))

    app1 = app_module.create_app(
        api_key="persist-key",
        models_dir=models_dir,
        preload_models=[],
        idle_unload_seconds=0,
    )
    assert app1.state.registry_file == reg_file
    assert reg_file.is_file()

    w = models_dir / "persisted.pt"
    w.write_bytes(b"pt-data")
    register_model(
        name="persisted",
        weights=w,
        framework="ultralytics",
        task="detection",
        labels={"0": "person"},
        models_dir=models_dir,
    )

    with TestClient(app1) as client1:
        r1 = client1.get("/v1/functions", headers={"X-API-Key": "persist-key"})
        assert r1.status_code == 200
        assert [f["id"] for f in r1.json()["functions"]] == ["persisted"]

    # Recreating the app (simulating container replacement) must preserve existing registry file
    app2 = app_module.create_app(
        api_key="persist-key",
        models_dir=models_dir,
        preload_models=[],
        idle_unload_seconds=0,
    )
    with TestClient(app2) as client2:
        r_models = client2.get("/v1/models", headers={"X-API-Key": "persist-key"})
        assert r_models.status_code == 200
        assert [m["name"] for m in r_models.json()["models"]] == ["persisted"]

        r_funcs = client2.get("/v1/functions", headers={"X-API-Key": "persist-key"})
        assert r_funcs.status_code == 200
        assert [f["id"] for f in r_funcs.json()["functions"]] == ["persisted"]
