"""Regression tests for service.app request schemas and FastAPI body binding."""

from __future__ import annotations

import asyncio
import importlib.util
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

import service.app as app_module

_HAS_FASTAPI = importlib.util.find_spec("fastapi") is not None


def test_app_avoids_future_annotations_and_exports_schemas():
    src = Path(app_module.__file__).read_text(encoding="utf-8")
    assert "from __future__ import annotations" not in src
    assert app_module.PredictRequest is not None
    assert app_module.ReloadRequest is not None


def test_predict_request_accepts_nuclio_payload_and_ignores_extra():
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

    app = app_module.create_app(preload_models=[])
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
