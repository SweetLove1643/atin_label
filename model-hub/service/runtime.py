"""Framework-agnostic runtime cache and prediction service for Model Hub API."""

from __future__ import annotations

import base64
import binascii
import io
import json
import logging
import re
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageOps

from adapters.cvat.converter import prediction_to_cvat_nuclio
from inference.engine import InferenceEngine
from registry.manager import REGISTRY_FILE, get_model, get_model_defaults, list_models

_STRUCTURAL_KEYS = ("weights", "framework", "task", "loader_config")


def _file_signature(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None

logger = logging.getLogger(__name__)


def decode_base64_image(image_b64: str) -> bytes:
    """Decode plain, line-wrapped, or data-URI base64 image string into raw bytes."""
    if not isinstance(image_b64, str) or not image_b64.strip():
        raise ValueError("Image payload must be a non-empty base64 string")
    payload = image_b64.strip()
    if payload.startswith("data:") and "," in payload:
        payload = payload.split(",", 1)[1]
    payload = re.sub(r"\s+", "", payload)
    if not payload:
        raise ValueError("Image payload must be a non-empty base64 string")
    try:
        raw = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Invalid base64 image payload") from exc
    if not raw:
        raise ValueError("Decoded image payload is empty")
    return raw


class ModelCache:
    """Thread-safe LRU cache of loaded InferenceEngine instances."""

    def __init__(
        self,
        max_models: int = 2,
        *,
        registry_file: Path | str | None = None,
        models_dir: Path | str | None = None,
        engine_factory: Callable[..., Any] | None = None,
        serialize_inference: bool = True,
    ) -> None:
        if max_models < 1:
            raise ValueError("max_models must be >= 1")
        self.max_models = int(max_models)
        self.registry_file = registry_file
        self.models_dir = models_dir
        self._engine_factory = engine_factory or InferenceEngine
        self.serialize_inference = bool(serialize_inference)

        self._lock = threading.RLock()
        self._infer_lock = threading.Lock()
        self._cache: OrderedDict[str, Any] = OrderedDict()
        self._entry_sigs: dict[str, tuple[int, int] | None] = {}

    def _resolved_registry_file(self) -> Path:
        return Path(self.registry_file) if self.registry_file is not None else REGISTRY_FILE

    def loaded_models(self) -> list[str]:
        """Return currently cached model names in LRU -> MRU order."""
        with self._lock:
            return list(self._cache.keys())

    def acquire(self, model_name: str) -> Any:
        """Fetch an engine from cache or load it, hot-reloading registry changes."""
        with self._lock:
            reg_path = self._resolved_registry_file()
            current_sig = _file_signature(reg_path)

            if model_name in self._cache:
                engine = self._cache[model_name]
                prev_sig = self._entry_sigs.get(model_name)
                if current_sig != prev_sig and current_sig is not None:
                    try:
                        latest_info = get_model(model_name, registry_file=self.registry_file)
                    except (json.JSONDecodeError, OSError) as exc:
                        logger.warning(
                            "Could not hot-reload registry for '%s' (%s); keeping cached model",
                            model_name,
                            exc,
                        )
                    except KeyError:
                        if hasattr(engine, "model_info"):
                            self._cache.pop(model_name, None)
                            self._entry_sigs.pop(model_name, None)
                            try:
                                engine.close()
                            except Exception:
                                pass
                            raise
                        self._entry_sigs[model_name] = current_sig
                    else:
                        old_info = getattr(engine, "model_info", None)
                        if isinstance(old_info, dict) and any(
                            old_info.get(k) != latest_info.get(k) for k in _STRUCTURAL_KEYS
                        ):
                            logger.info(
                                "Structural config changed for '%s'; reloading model weights",
                                model_name,
                            )
                            self._cache.pop(model_name, None)
                            self._entry_sigs.pop(model_name, None)
                            try:
                                engine.close()
                            except Exception:
                                logger.warning("Error closing '%s' during structural reload", model_name, exc_info=True)
                            engine = None
                        else:
                            if hasattr(engine, "model_info"):
                                engine.model_info = latest_info
                            if hasattr(engine, "loader") and hasattr(engine.loader, "model_info"):
                                engine.loader.model_info = latest_info
                            self._entry_sigs[model_name] = current_sig
                            logger.info(
                                "Hot-reloaded metadata for '%s' from registry (defaults=%s)",
                                model_name,
                                get_model_defaults(latest_info),
                            )

                if engine is not None and model_name in self._cache:
                    self._cache.move_to_end(model_name)
                    return engine

            t0 = time.perf_counter()
            logger.info("Cache miss for model '%s'; loading into memory...", model_name)
            engine = self._engine_factory(
                model_name,
                registry_file=self.registry_file,
                models_dir=self.models_dir,
            )
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            while len(self._cache) >= self.max_models:
                evicted_name, evicted = self._cache.popitem(last=False)
                self._entry_sigs.pop(evicted_name, None)
                logger.info("Evicting LRU model '%s' from cache", evicted_name)
                try:
                    evicted.close()
                except Exception:
                    logger.warning("Error closing evicted model '%s'", evicted_name, exc_info=True)
            self._cache[model_name] = engine
            self._entry_sigs[model_name] = _file_signature(reg_path)
            logger.info("Model '%s' cached in %.1f ms (loaded=%s)", model_name, elapsed_ms, list(self._cache.keys()))
            return engine

    def run_locked(self, model_name: str, fn: Callable[[Any], Any]) -> Any:
        """Acquire engine and run `fn(engine)` with optional GPU serialization lock."""
        engine = self.acquire(model_name)
        if self.serialize_inference:
            with self._infer_lock:
                return fn(engine)
        return fn(engine)

    def reload(self, model_name: str | None = None) -> list[str]:
        """Evict one or all cached models so next call reloads fresh weights/metadata."""
        removed: list[str] = []
        with self._lock:
            targets = [model_name] if model_name is not None else list(self._cache.keys())
            for name in targets:
                self._entry_sigs.pop(name, None)
                engine = self._cache.pop(name, None)
                if engine is not None:
                    removed.append(name)
                    logger.info("Reloading/unloading cached model '%s'", name)
                    try:
                        engine.close()
                    except Exception:
                        logger.warning("Error closing reloaded model '%s'", name, exc_info=True)
        return removed


def collect_cuda_diagnostics() -> dict[str, Any]:
    """Inspect PyTorch CUDA availability and capture any driver initialization error."""
    try:
        import torch
    except ImportError:
        return {"torch_installed": False}

    torch_cuda_version = getattr(getattr(torch, "version", None), "cuda", None)
    cuda_available = bool(torch.cuda.is_available())
    try:
        device_count = int(torch.cuda.device_count())
    except Exception:
        device_count = 0

    info: dict[str, Any] = {
        "torch_installed": True,
        "torch_version": str(getattr(torch, "__version__", "unknown")),
        "torch_cuda_version": torch_cuda_version,
        "cuda_available": cuda_available,
        "device_count": device_count,
    }

    if cuda_available:
        devices = []
        for idx in range(device_count):
            try:
                devices.append(str(torch.cuda.get_device_name(idx)))
            except Exception:
                devices.append(f"cuda:{idx}")
        info["devices"] = devices
    elif torch_cuda_version is not None:
        try:
            torch.cuda.init()
        except Exception as exc:
            info["init_error"] = str(exc)

    return info


class PredictionService:
    """High-level stateless API operations backed by ModelCache."""

    def __init__(
        self,
        cache: ModelCache,
        *,
        default_device: str | None = None,
        registry_file: Path | str | None = None,
        log_dir: Path | str | None = None,
        cuda_info: dict[str, Any] | None = None,
    ) -> None:
        self.cache = cache
        self.default_device = default_device
        self.registry_file = registry_file if registry_file is not None else cache.registry_file
        self.log_dir = str(log_dir) if log_dir is not None else None
        self.cuda_info = cuda_info

    def health(self) -> dict[str, Any]:
        models = list_models(registry_file=self.registry_file)
        info: dict[str, Any] = {
            "status": "ok",
            "registered_models": len(models),
            "loaded_models": self.cache.loaded_models(),
            "max_cached_models": self.cache.max_models,
        }
        if self.log_dir:
            info["log_dir"] = self.log_dir
        if self.cuda_info is not None:
            info["cuda"] = self.cuda_info
        return info

    def list_models(self) -> list[dict[str, Any]]:
        return list_models(registry_file=self.registry_file)

    def get_model(self, model_name: str) -> dict[str, Any]:
        return get_model(model_name, registry_file=self.registry_file)

    def preload_models(self, model_names: list[str]) -> dict[str, str]:
        """Pre-load models into cache at startup without crashing on single-model errors."""
        status: dict[str, str] = {}
        check_registry = (
            self.registry_file is not None
            or self.cache._engine_factory is InferenceEngine
        )
        registered_names: set[str] | None = None
        if check_registry:
            try:
                registered_names = {
                    str(m["name"])
                    for m in list_models(registry_file=self.registry_file)
                    if m.get("name")
                }
            except Exception as exc:
                logger.exception("Failed to read model registry during preload")
                for raw_name in model_names:
                    name = raw_name.strip()
                    if name and name not in status:
                        status[name] = f"error: {exc}"
                return status

        for raw_name in model_names:
            name = raw_name.strip()
            if not name or name in status:
                continue
            if registered_names is not None and name not in registered_names:
                logger.warning("Preload skipped: model '%s' is not registered", name)
                status[name] = "skipped: not registered"
                continue
            try:
                self.cache.acquire(name)
                status[name] = "ok"
            except KeyError as exc:
                if registered_names is None or exc.args == (f"Model not found: {name}",):
                    logger.warning("Preload skipped: model '%s' is not registered", name)
                    status[name] = "skipped: not registered"
                else:
                    logger.exception("Failed to preload model '%s'", name)
                    status[name] = f"error: {exc}"
            except Exception as exc:
                logger.exception("Failed to preload model '%s'", name)
                status[name] = f"error: {exc}"
        return status

    def predict_bytes(
        self,
        model_name: str,
        raw_bytes: bytes,
        *,
        conf: float | None = None,
        iou: float | None = None,
        imgsz: int | list[int] | tuple[int, int] | str | None = None,
        device: str | None = None,
        filename: str = "frame.jpg",
        output_format: str = "standard",
        cvat_output_type: str = "auto",
        polygon_epsilon: float = 1.0,
    ) -> dict[str, Any] | list[dict[str, Any]]:
        if not raw_bytes:
            raise ValueError("Empty image bytes")
        try:
            with Image.open(io.BytesIO(raw_bytes)) as img:
                pil_img = ImageOps.exif_transpose(img).convert("RGB")
        except Exception as exc:
            raise ValueError(f"Could not decode image bytes: {exc}") from exc

        t0 = time.perf_counter()
        used_params: dict[str, Any] = {"conf": conf, "imgsz": imgsz}

        def _infer(engine: Any) -> dict[str, Any]:
            model_info = getattr(engine, "model_info", None)
            model_default_device = (
                get_model_defaults(model_info).get("device")
                if isinstance(model_info, dict)
                else None
            )
            if device is not None:
                effective_device = device
            elif model_default_device is not None:
                effective_device = model_default_device
            else:
                effective_device = self.default_device

            loader = getattr(engine, "loader", None)
            if loader is not None and hasattr(loader, "resolve_params"):
                used_params.update(
                    loader.resolve_params(
                        conf=conf,
                        iou=iou,
                        imgsz=imgsz,
                        device=effective_device,
                    )
                )
            return engine.predict_image(
                pil_img,
                filename=filename,
                conf=conf,
                iou=iou,
                imgsz=imgsz,
                device=effective_device,
                polygon_epsilon=polygon_epsilon,
            )

        prediction = self.cache.run_locked(model_name, _infer)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        logger.info(
            "Predicted model='%s' file='%s' size=%dx%d imgsz=%s conf=%s format=%s detections=%d elapsed=%.1fms",
            model_name,
            filename,
            pil_img.size[0],
            pil_img.size[1],
            used_params.get("imgsz"),
            used_params.get("conf"),
            output_format,
            prediction.get("detection_count", 0),
            elapsed_ms,
        )

        fmt = str(output_format).strip().lower()
        if fmt == "standard":
            return prediction
        if fmt == "cvat":
            return prediction_to_cvat_nuclio(
                prediction,
                output_type=cvat_output_type,
                fallback_to_bbox=True,
            )
        raise ValueError(f"Unsupported output format '{output_format}' (expected 'standard' or 'cvat')")

    def predict_base64(
        self,
        model_name: str,
        image_b64: str,
        **kwargs: Any,
    ) -> dict[str, Any] | list[dict[str, Any]]:
        raw = decode_base64_image(image_b64)
        return self.predict_bytes(model_name, raw, **kwargs)

    def reload_models(self, model_name: str | None = None) -> dict[str, Any]:
        reloaded = self.cache.reload(model_name=model_name)
        return {"reloaded": reloaded, "loaded_models": self.cache.loaded_models()}
