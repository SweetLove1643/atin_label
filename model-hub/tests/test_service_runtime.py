"""Unit tests for service.runtime (ModelCache & PredictionService)."""

from __future__ import annotations

import base64
import io
import logging
import os
import random
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from inference.schema import build_prediction_result
from registry.manager import register_model
from service.runtime import (
    EngineOutOfMemoryError,
    ModelCache,
    PredictionService,
    collect_cuda_diagnostics,
    configure_vram_fraction,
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


def test_model_cache_refcount_defers_close_and_prefers_idle_eviction():
    created: list[Any] = []

    class _TrackedEngine:
        def __init__(self, name: str, **kwargs):
            self.name = name
            self.in_flight = 0
            self.close_count = 0
            self.used_after_close = False
            created.append(self)

        def close(self):
            if self.in_flight > 0:
                self.used_after_close = True
            self.close_count += 1

    cache = ModelCache(max_models=2, engine_factory=_TrackedEngine, idle_unload_seconds=0)
    entered_m1 = threading.Event()
    release_m1 = threading.Event()
    errors: list[BaseException] = []

    def worker_m1():
        try:
            with cache.checkout("m1") as eng:
                eng.in_flight += 1
                entered_m1.set()
                assert release_m1.wait(timeout=5.0)
                assert eng.close_count == 0
                eng.in_flight -= 1
        except BaseException as exc:
            errors.append(exc)

    t1 = threading.Thread(target=worker_m1)
    t1.start()
    assert entered_m1.wait(timeout=5.0)
    assert cache.refcount("m1") == 1

    # Load m2 (idle, refcount=0), then load m3 -> must prefer evicting idle m2 over busy m1
    cache.acquire("m2")
    assert cache.loaded_models() == ["m1", "m2"]
    cache.acquire("m3")
    assert cache.loaded_models() == ["m1", "m3"]

    m1_eng, m2_eng, m3_eng = created[0], created[1], created[2]
    assert m2_eng.close_count == 1
    assert m1_eng.close_count == 0

    # Explicitly reloading busy m1 pops it from cache but defers close() until checkout exits
    assert cache.reload("m1") == ["m1"]
    assert cache.loaded_models() == ["m3"]
    assert m1_eng.close_count == 0

    release_m1.set()
    t1.join(timeout=5.0)
    assert not t1.is_alive()
    assert errors == []
    assert m1_eng.close_count == 1
    assert m1_eng.used_after_close is False
    cache.close()
    assert m3_eng.close_count == 1


def test_model_cache_per_model_load_lock_allows_parallel_other_models():
    m2_started = threading.Event()
    m2_release = threading.Event()
    load_counts = {"m1": 0, "m2": 0, "m3": 0}
    count_lock = threading.Lock()

    def factory(name: str, **kwargs):
        with count_lock:
            load_counts[name] = load_counts.get(name, 0) + 1
        if name == "m2":
            m2_started.set()
            assert m2_release.wait(timeout=5.0)
        return _DummyEngine(name, **kwargs)

    cache = ModelCache(max_models=3, engine_factory=factory, idle_unload_seconds=0)
    try:
        cache.acquire("m1")

        results: list[Any] = []
        errors: list[BaseException] = []

        def load_m2():
            try:
                results.append(cache.acquire("m2"))
            except BaseException as exc:
                errors.append(exc)

        t_m2_a = threading.Thread(target=load_m2)
        t_m2_b = threading.Thread(target=load_m2)
        t_m2_a.start()
        assert m2_started.wait(timeout=5.0)
        t_m2_b.start()

        # While m2 is blocked loading, hitting m1 and loading m3 must complete immediately
        t0 = time.perf_counter()
        assert cache.acquire("m1").model_name == "m1"
        assert cache.acquire("m3").model_name == "m3"
        assert (time.perf_counter() - t0) < 1.0

        m2_release.set()
        t_m2_a.join(timeout=5.0)
        t_m2_b.join(timeout=5.0)
        assert errors == []
        # Concurrent requests for the same uncached model m2 only load once
        assert load_counts["m2"] == 1
        assert len(results) == 2 and results[0] is results[1]
    finally:
        m2_release.set()
        cache.close()


def test_model_cache_reloads_on_weight_file_signature_change_without_registry_edit(tmp_path: Path):
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    w_path = models_dir / "det.pt"
    w_path.write_bytes(b"version-1")
    reg_file = tmp_path / "models.json"
    register_model(
        name="det",
        weights=w_path,
        framework="ultralytics",
        task="detection",
        labels={"0": "person"},
        registry_file=reg_file,
        models_dir=models_dir,
    )

    created: list[Any] = []

    class _WeightAwareEngine:
        def __init__(self, model_name: str, *, registry_file=None, models_dir=None):
            self.model_name = model_name
            self.loader = SimpleNamespace(weights_path=w_path)
            self.closed = False
            created.append(self)

        def close(self):
            self.closed = True

    cache = ModelCache(
        max_models=2,
        registry_file=reg_file,
        models_dir=models_dir,
        engine_factory=_WeightAwareEngine,
        idle_unload_seconds=0,
    )

    eng1 = cache.acquire("det")
    assert cache.acquire("det") is eng1

    # 1. Size changes with identical mtime_ns -> must detect size signature change & reload
    orig_st = w_path.stat()
    w_path.write_bytes(b"version-2-longer")
    os.utime(w_path, ns=(orig_st.st_atime_ns, orig_st.st_mtime_ns))

    eng2 = cache.acquire("det")
    assert eng2 is not eng1
    assert eng1.closed is True

    # 2. Same size with newer mtime_ns -> must detect mtime signature change & reload,
    #    and defer closing eng2 while checked out
    with cache.checkout("det") as active_eng2:
        assert active_eng2 is eng2
        st2 = w_path.stat()
        assert len(b"version-3-longer") == len(b"version-2-longer")
        w_path.write_bytes(b"version-3-longer")
        os.utime(w_path, ns=(st2.st_atime_ns, st2.st_mtime_ns + 5_000_000_000))

        eng3 = cache.acquire("det")
        assert eng3 is not eng2
        assert eng2.closed is False

    assert eng2.closed is True
    cache.close()


def test_model_cache_idle_unload_and_disabled_mode(monkeypatch):
    cleared_calls = []
    fake_torch = SimpleNamespace(
        cuda=SimpleNamespace(
            is_available=lambda: True,
            empty_cache=lambda: cleared_calls.append("empty"),
            ipc_collect=lambda: cleared_calls.append("ipc"),
        )
    )
    monkeypatch.setitem(sys.modules, "torch", fake_torch)

    created: dict[str, _DummyEngine] = {}

    def factory(name: str, **kwargs):
        eng = _DummyEngine(name, **kwargs)
        created[name] = eng
        return eng

    # 1. idle_unload_seconds=0 disables reaper thread & unloading
    disabled_cache = ModelCache(max_models=2, engine_factory=factory, idle_unload_seconds=0)
    assert disabled_cache._reaper_thread is None
    disabled_cache.acquire("m_stay")
    assert disabled_cache.evict_idle(now=time.monotonic() + 99999) == []
    assert disabled_cache.loaded_models() == ["m_stay"]
    disabled_cache.close()

    # 2. Positive idle_unload_seconds unloads idle models automatically, but never busy ones
    created.clear()
    cleared_calls.clear()
    cache = ModelCache(
        max_models=2,
        engine_factory=factory,
        idle_unload_seconds=0.12,
        idle_check_interval=0.03,
    )
    try:
        cache.acquire("m_idle")
        deadline = time.monotonic() + 3.0
        while (
            cache.loaded_models()
            or not created["m_idle"].closed
            or "empty" not in cleared_calls
        ) and time.monotonic() < deadline:
            time.sleep(0.02)
        assert cache.loaded_models() == []
        assert created["m_idle"].closed is True
        assert "empty" in cleared_calls

        # Checked-out model must stay open past idle timeout until released,
        # and releasing resets last_used before unloading after another idle window
        with cache.checkout("m_busy") as busy_eng:
            time.sleep(0.25)
            assert cache.loaded_models() == ["m_busy"]
            assert busy_eng.closed is False

        deadline2 = time.monotonic() + 3.0
        while (cache.loaded_models() or not busy_eng.closed) and time.monotonic() < deadline2:
            time.sleep(0.02)
        assert cache.loaded_models() == []
        assert busy_eng.closed is True
    finally:
        cache.close()


def test_configure_vram_fraction_with_torch_and_validation(monkeypatch):
    with pytest.raises(ValueError):
        configure_vram_fraction(0.0)
    with pytest.raises(ValueError):
        configure_vram_fraction(1.2)
    with pytest.raises(ValueError):
        configure_vram_fraction(True)

    assert configure_vram_fraction(0.4, device="cpu")["reason"] == "cpu_device"

    monkeypatch.setitem(sys.modules, "torch", None)
    assert configure_vram_fraction(0.4)["reason"] == "torch_not_installed"

    calls: list[tuple[float, int]] = []
    fake_torch = SimpleNamespace(
        cuda=SimpleNamespace(
            is_available=lambda: True,
            device_count=lambda: 2,
            set_per_process_memory_fraction=lambda frac, idx: calls.append((frac, idx)),
        )
    )
    monkeypatch.setitem(sys.modules, "torch", fake_torch)

    res_single = configure_vram_fraction(0.4, device="1")
    assert res_single == {"applied": True, "fraction": 0.4, "devices": [1]}
    assert calls == [(0.4, 1)]

    calls.clear()
    res_all = configure_vram_fraction(0.35, device=None)
    assert res_all == {"applied": True, "fraction": 0.35, "devices": [0, 1]}
    assert calls == [(0.35, 0), (0.35, 1)]


def test_oom_during_inference_and_load_frees_cache_and_recovers(monkeypatch):
    cleared: list[str] = []
    fake_torch = SimpleNamespace(
        cuda=SimpleNamespace(
            is_available=lambda: True,
            empty_cache=lambda: cleared.append("empty_cache"),
            ipc_collect=lambda: cleared.append("ipc_collect"),
        )
    )
    monkeypatch.setitem(sys.modules, "torch", fake_torch)

    class OutOfMemoryError(RuntimeError):
        pass

    state = {"fail_infer": True, "fail_load": False}
    created: list[Any] = []

    class _OomEngine(_DummyEngine):
        def __init__(self, model_name: str, **kwargs):
            if state["fail_load"] and model_name == "m_bad_load":
                raise RuntimeError("CUDA out of memory. Tried to allocate 2.00 GiB")
            super().__init__(model_name, **kwargs)
            created.append(self)

        def predict_image(self, pil_img, **kwargs):
            if state["fail_infer"] and self.model_name == "m_oom":
                raise OutOfMemoryError("CUDA out of memory during forward pass")
            return super().predict_image(pil_img, **kwargs)

    cache = ModelCache(max_models=2, engine_factory=_OomEngine, idle_unload_seconds=0)
    svc = PredictionService(cache)
    b64 = _make_png_b64()

    # Pre-cache another model m_other, then hit OOM during m_oom inference
    cache.acquire("m_other")
    with pytest.raises(EngineOutOfMemoryError):
        svc.predict_base64("m_oom", b64)

    assert cache.loaded_models() == []
    assert all(eng.closed for eng in created)
    assert "empty_cache" in cleared

    # Engine remains completely usable after inference OOM
    state["fail_infer"] = False
    out = svc.predict_base64("m_oom", b64)
    assert out["detection_count"] == 1

    # Hit OOM during loading of another model -> clears m_oom too and recovers afterward
    cleared.clear()
    state["fail_load"] = True
    with pytest.raises(EngineOutOfMemoryError):
        svc.predict_base64("m_bad_load", b64)
    assert cache.loaded_models() == []
    assert "empty_cache" in cleared

    state["fail_load"] = False
    out2 = svc.predict_base64("m_bad_load", b64)
    assert out2["model"] == "m_bad_load"
    cache.close()


def test_prediction_service_cvat_function_metadata(tmp_path: Path):
    import json

    models_dir = tmp_path / "models"
    models_dir.mkdir()
    w_det = models_dir / "det.pt"
    w_seg = models_dir / "seg.pt"
    w_dis = models_dir / "dis.pt"
    w_det.write_bytes(b"pt")
    w_seg.write_bytes(b"pt")
    w_dis.write_bytes(b"pt")
    reg_file = tmp_path / "models.json"

    register_model(
        name="det_model",
        weights=w_det,
        framework="ultralytics",
        task="detection",
        labels={"10": "truck", "2": "car", "0": "person"},
        display_name="Vehicle Detector",
        description="Detects people and vehicles",
        defaults={"conf": 0.35, "iou": 0.5, "imgsz": 1280, "device": "0"},
        registry_file=reg_file,
        models_dir=models_dir,
    )
    register_model(
        name="seg_model",
        weights=w_seg,
        framework="ultralytics",
        task="segmentation",
        labels={"0": "box"},
        registry_file=reg_file,
        models_dir=models_dir,
    )
    register_model(
        name="disabled_model",
        weights=w_dis,
        framework="ultralytics",
        task="detection",
        labels={"0": "ignored"},
        registry_file=reg_file,
        models_dir=models_dir,
    )
    reg_data = json.loads(reg_file.read_text(encoding="utf-8"))
    reg_data["models"][2]["enabled"] = False
    reg_file.write_text(json.dumps(reg_data, indent=4), encoding="utf-8")

    cache = ModelCache(max_models=2, registry_file=reg_file, models_dir=models_dir, idle_unload_seconds=0)
    svc = PredictionService(cache, registry_file=reg_file)

    funcs = svc.list_functions()
    assert [f["id"] for f in funcs] == ["det_model", "seg_model"]

    det_fn = funcs[0]
    assert det_fn["name"] == "Vehicle Detector"
    assert det_fn["kind"] == "detector"
    assert det_fn["help_message"] == "Detects people and vehicles"
    assert det_fn["defaults"] == {"conf": 0.35, "iou": 0.5, "imgsz": 1280, "device": "0"}
    assert det_fn["labels"] == [
        {"id": 0, "name": "person", "type": "rectangle", "attributes": []},
        {"id": 2, "name": "car", "type": "rectangle", "attributes": []},
        {"id": 10, "name": "truck", "type": "rectangle", "attributes": []},
    ]

    seg_fn = svc.get_function("seg_model")
    assert seg_fn["name"] == "seg_model"
    assert seg_fn["labels"] == [{"id": 0, "name": "box", "type": "polygon", "attributes": []}]
    assert "Model Hub model seg_model" in seg_fn["help_message"]

    with pytest.raises(KeyError):
        svc.get_function("disabled_model")
    with pytest.raises(KeyError):
        svc.get_function("nonexistent")
    cache.close()


@pytest.mark.parametrize("serialize_inference", [True, False])
def test_concurrent_stress_3_models_max_2_20_threads(serialize_inference: bool):
    created: list[Any] = []
    created_lock = threading.Lock()

    class _StressEngine:
        def __init__(self, model_name: str, **kwargs):
            time.sleep(0.002)
            self.model_name = model_name
            self._state_lock = threading.Lock()
            self.active = 0
            self.closed = False
            self.close_count = 0
            self.used_after_close = False
            with created_lock:
                created.append(self)

        def predict_image(self, pil_img, *, filename=None, **kwargs):
            with self._state_lock:
                if self.closed:
                    self.used_after_close = True
                    raise AssertionError(f"Engine {self.model_name} used after close()")
                self.active += 1
            try:
                time.sleep(0.001)
                w, h = pil_img.size
                return build_prediction_result(
                    model_name=self.model_name,
                    task="detection",
                    filename=filename or "frame.jpg",
                    width=w,
                    height=h,
                    detections=[],
                )
            finally:
                with self._state_lock:
                    self.active -= 1

        def close(self):
            with self._state_lock:
                if self.active > 0:
                    self.used_after_close = True
                self.closed = True
                self.close_count += 1

    cache = ModelCache(
        max_models=2,
        engine_factory=_StressEngine,
        serialize_inference=serialize_inference,
        idle_unload_seconds=0,
    )
    svc = PredictionService(cache)

    buf = io.BytesIO()
    Image.new("RGB", (32, 32), color=(0, 128, 255)).save(buf, format="PNG")
    raw_img = buf.getvalue()

    model_names = ["m1", "m2", "m3"]
    errors: list[BaseException] = []
    errors_lock = threading.Lock()
    barrier = threading.Barrier(20)

    def worker(worker_idx: int):
        rng = random.Random(1000 + worker_idx)
        try:
            barrier.wait(timeout=5.0)
            for _ in range(40):
                target = rng.choice(model_names)
                res = svc.predict_bytes(target, raw_img, filename=f"w{worker_idx}.png")
                assert res["model"] == target
        except BaseException as exc:
            with errors_lock:
                errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20.0)
        assert not t.is_alive(), "Deadlock or timeout in stress test thread"

    assert errors == []
    assert len(cache.loaded_models()) <= 2

    cache.close()
    assert cache.loaded_models() == []
    assert len(created) >= 3
    for eng in created:
        assert eng.used_after_close is False
        assert eng.close_count == 1


def test_model_cache_pre_load_eviction_caps_open_engines():
    open_lock = threading.Lock()
    state = {"open": 0, "peak": 0}
    engines: dict[str, list[Any]] = {}

    class _CountingEngine:
        def __init__(self, model_name: str, **kwargs):
            with open_lock:
                state["open"] += 1
                state["peak"] = max(state["peak"], state["open"])
            self.model_name = model_name
            self.closed = False
            engines.setdefault(model_name, []).append(self)

        def close(self):
            if not self.closed:
                self.closed = True
                with open_lock:
                    state["open"] -= 1

    # 1. max_models=2 without checked-out engines: peak open never exceeds 2
    cache = ModelCache(max_models=2, engine_factory=_CountingEngine, idle_unload_seconds=0)
    try:
        for name in ("m1", "m2", "m3", "m4", "m1", "m3"):
            cache.acquire(name)
            assert state["open"] <= 2
        assert state["peak"] == 2
        assert state["open"] == 2
    finally:
        cache.close()
    assert state["open"] == 0

    # 2. max_models=1 without checked-out engines: peak open never exceeds 1
    state["open"] = 0
    state["peak"] = 0
    engines.clear()
    cache_one = ModelCache(max_models=1, engine_factory=_CountingEngine, idle_unload_seconds=0)
    try:
        for name in ("m1", "m2", "m3"):
            cache_one.acquire(name)
            assert state["open"] == 1
        assert state["peak"] == 1
    finally:
        cache_one.close()
    assert state["open"] == 0

    # 3. With m1 checked out and m2 idle (max_models=2), loading m3 evicts m2 BEFORE opening m3
    state["open"] = 0
    state["peak"] = 0
    engines.clear()
    cache_busy = ModelCache(max_models=2, engine_factory=_CountingEngine, idle_unload_seconds=0)
    try:
        cache_busy.acquire("m2")
        with cache_busy.checkout("m1") as eng_m1:
            cache_busy.acquire("m3")
            assert state["peak"] == 2
            assert state["open"] == 2
            assert engines["m2"][0].closed is True
            assert eng_m1.closed is False

        # 4. If BOTH cached models are checked out, neither is closed while in use
        with cache_busy.checkout("m1") as eng_m1_b:
            with cache_busy.checkout("m3") as eng_m3:
                cache_busy.acquire("m4")
                assert eng_m1_b.closed is False
                assert eng_m3.closed is False
                assert state["open"] == 3
            assert eng_m1_b.closed is False
            assert eng_m3.closed is False
        assert eng_m1_b.closed is True
        assert eng_m3.closed is False
        assert state["open"] == 2
    finally:
        cache_busy.close()
    assert state["open"] == 0
