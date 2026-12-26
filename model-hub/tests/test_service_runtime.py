"""Unit tests for service.runtime (ModelCache & PredictionService)."""

from __future__ import annotations

import base64
import io
import logging
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from inference.schema import build_prediction_result
from registry.manager import register_model
from service.runtime import (
    ModelCache,
    PredictionService,
    collect_cuda_diagnostics,
    decode_base64_image,
)


class _DummyEngine:
    def __init__(self, model_name: str, *, registry_file=None, models_dir=None):
        self.model_name = model_name
        self.closed = False
        self.calls = 0

    def predict_image(self, pil_img, *, filename=None, conf=None, **kwargs):
        self.calls += 1
        w, h = pil_img.size
        return build_prediction_result(
            model_name=self.model_name,
            task="detection",
            filename=filename or "frame.jpg",
            width=w,
            height=h,
            detections=[
                {
                    "class_id": 0,
                    "class_name": "person",
                    "confidence": conf if conf is not None else 0.85,
                    "bbox": {"x1": 10.0, "y1": 20.0, "x2": 50.0, "y2": 80.0},
                }
            ],
        )

    def close(self):
        self.closed = True


def _make_png_b64() -> str:
    buf = io.BytesIO()
    Image.new("RGB", (100, 100), color=(255, 0, 0)).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def test_decode_base64_image_variants():
    b64 = _make_png_b64()
    wrapped = "\n".join(b64[i : i + 32] for i in range(0, len(b64), 32)) + "\r\n"
    raw1 = decode_base64_image(b64)
    raw2 = decode_base64_image(f"data:image/png;base64,{b64}")
    raw3 = decode_base64_image(wrapped)
    assert raw1 == raw2 == raw3

    with pytest.raises(ValueError):
        decode_base64_image("not-valid-b64!!!")
    with pytest.raises(ValueError):
        decode_base64_image("")
    with pytest.raises(ValueError):
        decode_base64_image("   \n\t  ")


def test_model_cache_lru_eviction_and_reload():
    created: dict[str, _DummyEngine] = {}

    def factory(name, **kwargs):
        eng = _DummyEngine(name, **kwargs)
        created[name] = eng
        return eng

    cache = ModelCache(max_models=2, engine_factory=factory)
    cache.acquire("m1")
    cache.acquire("m2")
    assert cache.loaded_models() == ["m1", "m2"]

    # Touch m1 so m2 becomes LRU
    cache.acquire("m1")
    assert cache.loaded_models() == ["m2", "m1"]

    # Adding m3 evicts m2 and calls close()
    cache.acquire("m3")
    assert cache.loaded_models() == ["m1", "m3"]
    assert created["m2"].closed is True
    assert created["m1"].closed is False

    removed = cache.reload("m1")
    assert removed == ["m1"]
    assert created["m1"].closed is True
    assert cache.loaded_models() == ["m3"]

    removed_all = cache.reload()
    assert removed_all == ["m3"]
    assert cache.loaded_models() == []


def test_prediction_service_standard_and_cvat(tmp_path: Path):
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    w = models_dir / "m1.pt"
    w.write_bytes(b"pt")
    reg_file = tmp_path / "models.json"
    register_model(
        name="m1",
        weights=w,
        framework="ultralytics",
        task="detection",
        labels={"0": "person"},
        registry_file=reg_file,
        models_dir=models_dir,
    )

    cache = ModelCache(
        max_models=2,
        registry_file=reg_file,
        models_dir=models_dir,
        engine_factory=_DummyEngine,
    )
    svc = PredictionService(cache, registry_file=reg_file)
    assert svc.health()["registered_models"] == 1

    b64 = _make_png_b64()
    std_out = svc.predict_base64("m1", b64, conf=0.6, output_format="standard")
    assert std_out["schema_version"] == "1.0"
    assert std_out["detections"][0]["confidence"] == 0.6

    cvat_out = svc.predict_base64("m1", b64, output_format="cvat")
    assert isinstance(cvat_out, list)
    assert cvat_out[0] == {
        "confidence": "0.850000",
        "label": "person",
        "points": [10.0, 20.0, 50.0, 80.0],
        "type": "rectangle",
    }


def test_prediction_service_preload_models_partial_failure():
    def factory(name, **kwargs):
        if name == "broken":
            raise FileNotFoundError("missing weights")
        return _DummyEngine(name, **kwargs)

    cache = ModelCache(max_models=2, engine_factory=factory)
    svc = PredictionService(cache)
    status = svc.preload_models(["good_model", "broken", ""])
    assert status == {"good_model": "ok", "broken": "error: missing weights"}
    assert cache.loaded_models() == ["good_model"]


def test_prediction_service_preload_unregistered_model_warns_once_without_traceback(
    tmp_path: Path, caplog
):
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    weights = models_dir / "registered_model.pt"
    weights.write_bytes(b"pt-data")
    reg_file = tmp_path / "registry" / "models.json"
    register_model(
        name="registered_model",
        weights=weights,
        framework="ultralytics",
        task="detection",
        labels={"0": "person"},
        registry_file=reg_file,
        models_dir=models_dir,
    )

    # 1a. Default InferenceEngine on temp registry with an unregistered model name
    default_cache = ModelCache(max_models=2, registry_file=reg_file, models_dir=models_dir)
    default_svc = PredictionService(default_cache, registry_file=reg_file)
    with caplog.at_level(logging.INFO, logger="service.runtime"):
        status = default_svc.preload_models(["missing_model"])

    assert status == {"missing_model": "skipped: not registered"}
    assert default_cache.loaded_models() == []
    assert len(caplog.records) == 1
    assert caplog.records[0].levelno == logging.WARNING
    assert "missing_model" in caplog.records[0].getMessage()
    assert caplog.records[0].exc_info is None
    assert caplog.records[0].exc_text is None
    assert "Traceback" not in caplog.text

    # 1b. Mixed unregistered, registered, and duplicate unregistered names
    caplog.clear()
    cache = ModelCache(
        max_models=2,
        registry_file=reg_file,
        models_dir=models_dir,
        engine_factory=_DummyEngine,
    )
    svc = PredictionService(cache, registry_file=reg_file)
    with caplog.at_level(logging.INFO, logger="service.runtime"):
        mixed_status = svc.preload_models(
            ["missing_model", "registered_model", "missing_model"]
        )

    assert mixed_status == {
        "missing_model": "skipped: not registered",
        "registered_model": "ok",
    }
    assert cache.loaded_models() == ["registered_model"]
    warning_records = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warning_records) == 1
    assert warning_records[0].levelno == logging.WARNING
    assert "missing_model" in warning_records[0].getMessage()
    assert warning_records[0].exc_info is None
    assert warning_records[0].exc_text is None
    assert "Cache miss for model 'missing_model'" not in caplog.text
    assert "Traceback" not in caplog.text

    # 1c. Custom engine_factory without registry_file raising KeyError("Model not found: ...")
    caplog.clear()

    def missing_factory(name: str, **kwargs):
        raise KeyError(f"Model not found: {name}")

    custom_cache = ModelCache(max_models=2, engine_factory=missing_factory)
    custom_svc = PredictionService(custom_cache)
    with caplog.at_level(logging.INFO, logger="service.runtime"):
        custom_status = custom_svc.preload_models(["ghost"])

    assert custom_status == {"ghost": "skipped: not registered"}
    custom_warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(custom_warnings) == 1
    assert custom_warnings[0].levelno == logging.WARNING
    assert "ghost" in custom_warnings[0].getMessage()
    assert custom_warnings[0].exc_info is None
    assert custom_warnings[0].exc_text is None
    assert "Traceback" not in caplog.text


def test_collect_cuda_diagnostics_without_torch_and_with_init_error(monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", None)
    assert collect_cuda_diagnostics() == {"torch_installed": False}

    def _fail_init():
        raise RuntimeError("CUDA driver version is insufficient for CUDA runtime version")

    fake_torch = SimpleNamespace(
        __version__="2.15.0+cu132",
        version=SimpleNamespace(cuda="13.2"),
        cuda=SimpleNamespace(
            is_available=lambda: False,
            device_count=lambda: 1,
            init=_fail_init,
        ),
    )
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    diag = collect_cuda_diagnostics()
    assert diag["torch_installed"] is True
    assert diag["cuda_available"] is False
    assert diag["device_count"] == 1
    assert "insufficient" in diag["init_error"]

    cache = ModelCache(max_models=1, engine_factory=_DummyEngine)
    svc = PredictionService(cache, cuda_info=diag)
    assert svc.health()["cuda"] == diag


def test_model_cache_hot_reloads_defaults_in_place_and_weights_on_change(tmp_path: Path):
    import json
    from registry.manager import get_model, update_model

    models_dir = tmp_path / "models"
    models_dir.mkdir()
    w1 = models_dir / "m1.pt"
    w2 = models_dir / "m2.pt"
    w1.write_bytes(b"pt1")
    w2.write_bytes(b"pt2")
    reg_file = tmp_path / "models.json"
    register_model(
        name="m1",
        weights=w1,
        framework="ultralytics",
        task="detection",
        labels={"0": "person"},
        defaults={"imgsz": 640, "conf": 0.3},
        registry_file=reg_file,
        models_dir=models_dir,
    )

    created: list[Any] = []

    class _RegistryAwareEngine:
        def __init__(self, model_name: str, *, registry_file=None, models_dir=None):
            self.model_info = get_model(model_name, registry_file=registry_file)
            self.loader = SimpleNamespace(model_info=self.model_info)
            self.closed = False
            created.append(self)

        def close(self):
            self.closed = True

    cache = ModelCache(
        max_models=2,
        registry_file=reg_file,
        models_dir=models_dir,
        engine_factory=_RegistryAwareEngine,
    )

    eng1 = cache.acquire("m1")
    assert len(created) == 1
    assert eng1.model_info["defaults"]["imgsz"] == 640

    # Metadata-only edit in models.json (imgsz 640 -> [736, 1280]): must hot-reload IN-PLACE
    update_model("m1", defaults={"imgsz": [736, 1280]}, registry_file=reg_file)
    eng2 = cache.acquire("m1")
    assert eng2 is eng1
    assert len(created) == 1
    assert eng1.closed is False
    assert eng1.model_info["defaults"]["imgsz"] == [736, 1280]
    assert eng1.loader.model_info["defaults"]["imgsz"] == [736, 1280]

    # Structural change (weights changed): must close old engine and instantiate a new one
    data = json.loads(reg_file.read_text(encoding="utf-8"))
    data["models"][0]["weights"] = "m2.pt"
    reg_file.write_text(json.dumps(data, indent=4), encoding="utf-8")
    eng3 = cache.acquire("m1")
    assert eng3 is not eng1
    assert eng1.closed is True
    assert len(created) == 2
    assert eng3.model_info["weights"] == "m2.pt"


def test_prediction_service_device_precedence_request_over_model_over_server(tmp_path: Path):
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    w = models_dir / "m_cpu.pt"
    w.write_bytes(b"pt")
    reg_file = tmp_path / "models.json"
    register_model(
        name="m_cpu",
        weights=w,
        framework="ultralytics",
        task="detection",
        labels={"0": "person"},
        defaults={"device": "cpu"},
        registry_file=reg_file,
        models_dir=models_dir,
    )

    seen_devices: list[str | None] = []

    class _DeviceRecordingEngine:
        def __init__(self, model_name: str, *, registry_file=None, models_dir=None):
            from registry.manager import get_model

            self.model_info = get_model(model_name, registry_file=registry_file)

        def predict_image(self, pil_img, *, device=None, filename=None, **kwargs):
            seen_devices.append(device)
            return build_prediction_result(
                model_name="m_cpu",
                task="detection",
                filename=filename or "frame.jpg",
                width=pil_img.size[0],
                height=pil_img.size[1],
                detections=[],
            )

        def close(self):
            pass

    cache = ModelCache(
        max_models=2,
        registry_file=reg_file,
        models_dir=models_dir,
        engine_factory=_DeviceRecordingEngine,
    )
    svc = PredictionService(cache, default_device="0", registry_file=reg_file)
    b64 = _make_png_b64()

    # Model has defaults.device='cpu' -> overrides server default_device='0'
    svc.predict_base64("m_cpu", b64)
    # Explicit request device='1' -> overrides both model and server defaults
    svc.predict_base64("m_cpu", b64, device="1")
    assert seen_devices == ["cpu", "1"]
