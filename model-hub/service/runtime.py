"""Framework-agnostic runtime cache and prediction service for Model Hub API."""

from __future__ import annotations

import base64
import binascii
import gc
import io
import json
import logging
import math
import re
import threading
import time
import weakref
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator

from PIL import Image, ImageOps

from adapters.cvat.converter import (
    binary_mask_to_cvat_interactor_response,
    prediction_to_cvat_detections,
)
from inference.engine import InferenceEngine
from loaders.base import ImageEmbedding, normalize_interactor_prompts
from registry.manager import (
    MODELS_DIR,
    REGISTRY_FILE,
    TEXT_PROMPT_FRAMEWORKS,
    get_default_registry_file,
    get_model,
    get_model_defaults,
    list_models,
    resolve_model_kind,
)
from service.config import (
    DEFAULT_IDLE_UNLOAD_SECONDS,
    DEFAULT_MAX_EMBEDDING_MB,
    DEFAULT_MAX_EMBEDDINGS,
    DEFAULT_VRAM_FRACTION,
)
from service.functions import build_cvat_function_metadata

_STRUCTURAL_KEYS = ("weights", "framework", "task", "loader_config")
_OOM_ERROR_MARKERS = (
    "out of memory",
    "cudaerrormemoryallocation",
    "cublas_status_alloc_failed",
    "failed to allocate memory",
    "cannot allocate memory",
)

logger = logging.getLogger(__name__)


class EngineOutOfMemoryError(RuntimeError):
    """Raised when model loading or inference exhausts GPU or host memory."""


class ModelInUseError(RuntimeError):
    """Raised when attempting to delete a model that currently has active requests."""


class EmbeddingNotFoundError(RuntimeError):
    """Raised when interactive prompt decoding is requested without a cached embedding."""

    def __init__(self, model_name: str, frame_key: str) -> None:
        self.model_name = model_name
        self.frame_key = frame_key
        self.detail_payload = {
            "code": "embedding_not_found",
            "message": f"Image embedding for model '{model_name}' and frame_key '{frame_key}' is not cached; upload frame to encode",
            "model": model_name,
            "frame_key": frame_key,
        }
        super().__init__(self.detail_payload["message"])


def is_oom_error(exc: BaseException) -> bool:
    """Return True if *exc* or its cause/context chain represents an OOM error."""
    seen: set[int] = set()
    stack: list[BaseException] = [exc]
    while stack:
        curr = stack.pop()
        obj_id = id(curr)
        if obj_id in seen:
            continue
        seen.add(obj_id)

        if isinstance(curr, (MemoryError, EngineOutOfMemoryError)):
            return True
        if any(cls.__name__ == "OutOfMemoryError" for cls in type(curr).__mro__):
            return True

        msg = str(curr).lower()
        if any(marker in msg for marker in _OOM_ERROR_MARKERS):
            return True

        if curr.__cause__ is not None:
            stack.append(curr.__cause__)
        if curr.__context__ is not None:
            stack.append(curr.__context__)
    return False


def free_cached_memory() -> bool:
    """Trigger Python GC and release PyTorch CUDA cached allocations when available."""
    gc.collect()
    try:
        import torch
    except ImportError:
        return False

    cuda = getattr(torch, "cuda", None)
    if cuda is None:
        return False

    try:
        if not bool(cuda.is_available()):
            return False
    except Exception:
        return False

    cleared = False
    try:
        cuda.empty_cache()
        cleared = True
    except Exception:
        logger.warning("Failed to run torch.cuda.empty_cache()", exc_info=True)

    ipc_collect = getattr(cuda, "ipc_collect", None)
    if callable(ipc_collect):
        try:
            ipc_collect()
        except Exception:
            logger.debug("torch.cuda.ipc_collect() raised an exception", exc_info=True)

    return cleared


def configure_vram_fraction(
    fraction: float = DEFAULT_VRAM_FRACTION,
    device: str | None = None,
) -> dict[str, Any]:
    """Configure PyTorch per-process CUDA VRAM cap when torch + CUDA are available."""
    if isinstance(fraction, bool):
        raise ValueError("MODEL_HUB_VRAM_FRACTION must be a number in (0.0, 1.0], got bool")
    try:
        frac = float(fraction)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"MODEL_HUB_VRAM_FRACTION must be a number in (0.0, 1.0], got {fraction!r}"
        ) from exc
    if not math.isfinite(frac) or not (0.0 < frac <= 1.0):
        raise ValueError(
            f"MODEL_HUB_VRAM_FRACTION must be in (0.0, 1.0], got {fraction!r}"
        )

    if device is not None and str(device).strip().lower() == "cpu":
        return {"applied": False, "reason": "cpu_device", "fraction": frac}

    try:
        import torch
    except ImportError:
        return {"applied": False, "reason": "torch_not_installed", "fraction": frac}

    cuda = getattr(torch, "cuda", None)
    if cuda is None:
        return {"applied": False, "reason": "cuda_not_available", "fraction": frac}

    try:
        if not bool(cuda.is_available()):
            return {"applied": False, "reason": "cuda_not_available", "fraction": frac}
        device_count = int(cuda.device_count())
    except Exception as exc:
        return {
            "applied": False,
            "reason": "cuda_query_error",
            "fraction": frac,
            "error": str(exc),
        }

    if device_count <= 0:
        return {"applied": False, "reason": "no_cuda_devices", "fraction": frac}

    target_indices: list[int] | None = None
    if device is not None:
        dev_str = str(device).strip().lower()
        idx: int | None = None
        if dev_str.isdigit():
            idx = int(dev_str)
        elif dev_str.startswith("cuda:") and dev_str[5:].isdigit():
            idx = int(dev_str[5:])
        if idx is not None and 0 <= idx < device_count:
            target_indices = [idx]
    if target_indices is None:
        target_indices = list(range(device_count))

    set_fraction = getattr(cuda, "set_per_process_memory_fraction", None)
    if not callable(set_fraction):
        return {"applied": False, "reason": "unsupported_by_torch", "fraction": frac}

    applied_devices: list[int] = []
    errors: dict[int, str] = {}
    for dev_idx in target_indices:
        try:
            set_fraction(frac, dev_idx)
            applied_devices.append(dev_idx)
        except Exception as exc:
            logger.warning(
                "Could not set CUDA per-process memory fraction %.2f on device %d: %s",
                frac,
                dev_idx,
                exc,
            )
            errors[dev_idx] = str(exc)

    result: dict[str, Any] = {
        "applied": bool(applied_devices),
        "fraction": frac,
        "devices": applied_devices,
    }
    if errors:
        result["errors"] = errors
        if not applied_devices:
            result["reason"] = "error"
    return result


def _file_signature(path: Path | None) -> tuple[int, int] | None:
    if path is None:
        return None
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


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


@dataclass
class _CacheEntry:
    name: str
    engine: Any
    registry_sig: tuple[int, int] | None
    weight_path: Path | None
    weight_sig: tuple[int, int] | None
    last_used: float
    token: int = 0
    refcount: int = 0
    pending_close: bool = False
    closed: bool = False


@dataclass
class _EmbeddingEntry:
    model_name: str
    frame_key: str
    embedding: ImageEmbedding
    nbytes: int
    is_gpu: bool
    model_token: int
    last_used: float


MAX_TEXT_PROMPTS = 10
MAX_TEXT_PROMPT_LENGTH = 64


def normalize_text_prompts(prompts: Any) -> list[str]:
    """Validate text prompts; return them stripped and without duplicates, in order."""
    if not isinstance(prompts, list) or not prompts:
        raise ValueError("text_prompts must be a non-empty list of strings")
    if len(prompts) > MAX_TEXT_PROMPTS:
        raise ValueError(f"text_prompts must contain at most {MAX_TEXT_PROMPTS} items")
    result: list[str] = []
    for prompt in prompts:
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("text_prompts must contain non-empty strings")
        cleaned = prompt.strip()
        if len(cleaned) > MAX_TEXT_PROMPT_LENGTH:
            raise ValueError(
                f"Each text prompt must be at most {MAX_TEXT_PROMPT_LENGTH} characters long"
            )
        if cleaned not in result:
            result.append(cleaned)
    return result


def _validate_frame_key(frame_key: str) -> str:
    if not isinstance(frame_key, str):
        raise ValueError("frame_key must be a non-empty string")
    cleaned = frame_key.strip()
    if not cleaned:
        raise ValueError("frame_key must be a non-empty string")
    if len(cleaned) > 256:
        raise ValueError("frame_key length must be <= 256 characters")
    if any(ch in cleaned for ch in ("\x00", "\r", "\n")):
        raise ValueError("frame_key contains forbidden control characters")
    return cleaned


class EmbeddingCache:
    """Thread-safe LRU cache for interactor image embeddings bounded by count, RAM, idle TTL, and VRAM cap."""

    def __init__(
        self,
        *,
        max_entries: int = DEFAULT_MAX_EMBEDDINGS,
        max_bytes: int = int(DEFAULT_MAX_EMBEDDING_MB * 1024 * 1024),
        idle_unload_seconds: float = DEFAULT_IDLE_UNLOAD_SECONDS,
        vram_fraction: float = DEFAULT_VRAM_FRACTION,
        vram_probe: Callable[[], tuple[int, int] | None] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if isinstance(max_entries, bool) or int(max_entries) < 0:
            raise ValueError("max_entries must be an integer >= 0")
        if isinstance(max_bytes, bool) or int(max_bytes) < 0:
            raise ValueError("max_bytes must be an integer >= 0")
        if isinstance(idle_unload_seconds, bool):
            raise ValueError("idle_unload_seconds must be a number >= 0")
        idle_timeout = float(idle_unload_seconds)
        if not math.isfinite(idle_timeout) or idle_timeout < 0.0:
            raise ValueError("idle_unload_seconds must be a finite number >= 0")
        if isinstance(vram_fraction, bool):
            raise ValueError("vram_fraction must be a number in (0.0, 1.0]")
        frac = float(vram_fraction)
        if not math.isfinite(frac) or not (0.0 < frac <= 1.0):
            raise ValueError("vram_fraction must be in (0.0, 1.0]")

        self.max_entries = int(max_entries)
        self.max_bytes = int(max_bytes)
        self.idle_unload_seconds = idle_timeout
        self.vram_fraction = frac
        self._vram_probe = vram_probe
        self._clock = clock or time.monotonic

        self._lock = threading.RLock()
        self._entries: OrderedDict[tuple[str, str], _EmbeddingEntry] = OrderedDict()
        self._total_bytes: int = 0
        self._vram_bytes: int = 0

    def _query_vram_budget_locked(self, new_gpu_bytes: int = 0) -> tuple[int, int] | None:
        """Return (other_used_vram_bytes, total_vram_bytes) or None when GPU budget is unavailable."""
        if self._vram_probe is not None:
            res = self._vram_probe()
            if res is None:
                return None
            return max(0, int(res[0])), max(0, int(res[1]))

        try:
            import torch
        except ImportError:
            return None

        cuda = getattr(torch, "cuda", None)
        if cuda is None:
            return None
        try:
            if not bool(cuda.is_available()) or int(cuda.device_count()) <= 0:
                return None
            dev = cuda.current_device() if hasattr(cuda, "current_device") else 0
            props = cuda.get_device_properties(dev)
            total_vram = int(getattr(props, "total_memory", 0))
            allocated = int(cuda.memory_allocated(dev))
            if total_vram <= 0:
                return None
            other_used = max(0, allocated - self._vram_bytes - max(0, int(new_gpu_bytes)))
            return other_used, total_vram
        except Exception:
            return None

    def _remove_entry_locked(self, key: tuple[str, str]) -> _EmbeddingEntry | None:
        entry = self._entries.pop(key, None)
        if entry is not None:
            self._total_bytes = max(0, self._total_bytes - entry.nbytes)
            if entry.is_gpu:
                self._vram_bytes = max(0, self._vram_bytes - entry.nbytes)
        return entry

    def _evict_oldest_gpu_locked(self) -> _EmbeddingEntry | None:
        for key, entry in list(self._entries.items()):
            if entry.is_gpu:
                return self._remove_entry_locked(key)
        return None

    def get(
        self,
        model_name: str,
        frame_key: str,
        *,
        model_token: int | None = None,
    ) -> ImageEmbedding | None:
        """Retrieve a cached embedding and promote it to MRU, or return None on miss."""
        cleaned_key = _validate_frame_key(frame_key)
        cache_key = (model_name, cleaned_key)
        evicted_gpu = False
        result: ImageEmbedding | None = None

        with self._lock:
            entry = self._entries.get(cache_key)
            if entry is not None:
                if model_token is not None and entry.model_token != model_token:
                    removed = self._remove_entry_locked(cache_key)
                    evicted_gpu = bool(removed and removed.is_gpu)
                else:
                    self._entries.move_to_end(cache_key)
                    entry.last_used = self._clock()
                    result = entry.embedding

        if evicted_gpu:
            free_cached_memory()
        return result

    def put(
        self,
        model_name: str,
        frame_key: str,
        embedding: ImageEmbedding,
        *,
        model_token: int = 0,
    ) -> bool:
        """Insert an embedding into the LRU cache, enforcing count, byte, and VRAM bounds."""
        cleaned_key = _validate_frame_key(frame_key)
        nbytes = max(0, int(embedding.nbytes))
        is_gpu = bool(embedding.is_gpu)
        cache_key = (model_name, cleaned_key)
        evicted_gpu = False
        stored = False

        if self.max_entries == 0 or self.max_bytes == 0 or nbytes > self.max_bytes:
            return False

        with self._lock:
            removed_existing = self._remove_entry_locked(cache_key)
            if removed_existing is not None and removed_existing.is_gpu:
                evicted_gpu = True

            if is_gpu:
                budget = self._query_vram_budget_locked(new_gpu_bytes=nbytes)
                if budget is not None:
                    other_used, total_vram = budget
                    cap_bytes = int(total_vram * self.vram_fraction)
                    headroom = max(0, cap_bytes - other_used)
                    effective_vram_limit = min(self.max_bytes, headroom)
                    if nbytes > effective_vram_limit:
                        while self._vram_bytes > headroom:
                            victim = self._evict_oldest_gpu_locked()
                            if victim is None:
                                break
                            evicted_gpu = True
                    else:
                        while self._vram_bytes + nbytes > effective_vram_limit:
                            victim = self._evict_oldest_gpu_locked()
                            if victim is None:
                                break
                            evicted_gpu = True
                        stored = True
                else:
                    stored = True
            else:
                stored = True

            if stored:
                while (
                    len(self._entries) >= self.max_entries
                    or self._total_bytes + nbytes > self.max_bytes
                ) and self._entries:
                    _k, victim = self._entries.popitem(last=False)
                    self._total_bytes = max(0, self._total_bytes - victim.nbytes)
                    if victim.is_gpu:
                        self._vram_bytes = max(0, self._vram_bytes - victim.nbytes)
                        evicted_gpu = True

                self._entries[cache_key] = _EmbeddingEntry(
                    model_name=model_name,
                    frame_key=cleaned_key,
                    embedding=embedding,
                    nbytes=nbytes,
                    is_gpu=is_gpu,
                    model_token=int(model_token),
                    last_used=self._clock(),
                )
                self._total_bytes += nbytes
                if is_gpu:
                    self._vram_bytes += nbytes

        if evicted_gpu:
            free_cached_memory()
        return stored

    def enforce_vram_cap(self) -> int:
        """Evict oldest GPU embeddings until cached GPU embeddings fit within shared VRAM cap."""
        evicted_count = 0
        evicted_gpu = False
        with self._lock:
            budget = self._query_vram_budget_locked(new_gpu_bytes=0)
            if budget is not None:
                other_used, total_vram = budget
                cap_bytes = int(total_vram * self.vram_fraction)
                headroom = max(0, cap_bytes - other_used)
                effective_limit = min(self.max_bytes, headroom)
                while self._vram_bytes > effective_limit:
                    victim = self._evict_oldest_gpu_locked()
                    if victim is None:
                        break
                    evicted_count += 1
                    evicted_gpu = True

        if evicted_gpu:
            free_cached_memory()
        return evicted_count

    def invalidate_model(self, model_name: str) -> int:
        """Remove all cached embeddings belonging to *model_name*."""
        removed_count = 0
        evicted_gpu = False
        with self._lock:
            for key in [k for k in self._entries if k[0] == model_name]:
                removed = self._remove_entry_locked(key)
                if removed is not None:
                    removed_count += 1
                    if removed.is_gpu:
                        evicted_gpu = True

        if evicted_gpu:
            free_cached_memory()
        return removed_count

    def evict_idle(self, now: float | None = None) -> int:
        """Evict embeddings that have been unused past idle_unload_seconds."""
        if self.idle_unload_seconds <= 0.0:
            return 0
        current_time = self._clock() if now is None else float(now)
        evicted_count = 0
        evicted_gpu = False
        with self._lock:
            for key, entry in list(self._entries.items()):
                if (current_time - entry.last_used) >= self.idle_unload_seconds:
                    removed = self._remove_entry_locked(key)
                    if removed is not None:
                        evicted_count += 1
                        if removed.is_gpu:
                            evicted_gpu = True

        if evicted_count:
            logger.info(
                "Evicted %d idle interactor embedding(s) after %.1fs inactivity",
                evicted_count,
                self.idle_unload_seconds,
            )
        if evicted_gpu:
            free_cached_memory()
        return evicted_count

    def clear(self) -> int:
        """Remove all cached embeddings and release GPU cache when applicable."""
        with self._lock:
            count = len(self._entries)
            had_gpu = self._vram_bytes > 0
            self._entries.clear()
            self._total_bytes = 0
            self._vram_bytes = 0

        if had_gpu:
            free_cached_memory()
        return count

    def stats(self) -> dict[str, Any]:
        """Return bounded embedding cache occupancy and VRAM budget info."""
        with self._lock:
            budget = self._query_vram_budget_locked(new_gpu_bytes=0)
            vram_cap_bytes: int | None = None
            if budget is not None:
                other_used, total_vram = budget
                cap_bytes = int(total_vram * self.vram_fraction)
                vram_cap_bytes = max(0, min(self.max_bytes, cap_bytes - other_used))

            return {
                "count": len(self._entries),
                "max_entries": self.max_entries,
                "bytes": self._total_bytes,
                "max_bytes": self.max_bytes,
                "vram_bytes": self._vram_bytes,
                "vram_cap_bytes": vram_cap_bytes,
            }


def _idle_reaper_loop(
    cache_ref: weakref.ref[ModelCache],
    stop_event: threading.Event,
    interval: float,
) -> None:
    while not stop_event.wait(interval):
        cache = cache_ref()
        if cache is None:
            break
        try:
            cache.evict_idle()
        except Exception:
            logger.exception("Error in ModelCache idle unload reaper")
        finally:
            del cache


class ModelCache:
    """Thread-safe, reference-counted LRU cache of loaded InferenceEngine instances."""

    def __init__(
        self,
        max_models: int = 2,
        *,
        registry_file: Path | str | None = None,
        models_dir: Path | str | None = None,
        engine_factory: Callable[..., Any] | None = None,
        serialize_inference: bool = True,
        idle_unload_seconds: float = DEFAULT_IDLE_UNLOAD_SECONDS,
        idle_check_interval: float | None = None,
        clock: Callable[[], float] | None = None,
        embedding_cache: EmbeddingCache | None = None,
        max_embeddings: int = DEFAULT_MAX_EMBEDDINGS,
        max_embedding_mb: float = DEFAULT_MAX_EMBEDDING_MB,
        vram_fraction: float = DEFAULT_VRAM_FRACTION,
        vram_probe: Callable[[], tuple[int, int] | None] | None = None,
    ) -> None:
        if max_models < 1:
            raise ValueError("max_models must be >= 1")
        if isinstance(idle_unload_seconds, bool):
            raise ValueError("idle_unload_seconds must be a number >= 0")
        idle_timeout = float(idle_unload_seconds)
        if not math.isfinite(idle_timeout) or idle_timeout < 0.0:
            raise ValueError("idle_unload_seconds must be a finite number >= 0")

        self.max_models = int(max_models)
        self.registry_file = registry_file
        self.models_dir = models_dir
        self._engine_factory = engine_factory or InferenceEngine
        self.serialize_inference = bool(serialize_inference)
        self.idle_unload_seconds = idle_timeout
        self._clock = clock or time.monotonic

        if embedding_cache is not None:
            self.embedding_cache = embedding_cache
        else:
            if isinstance(max_embedding_mb, bool):
                raise ValueError("max_embedding_mb must be a number >= 0")
            emb_mb = float(max_embedding_mb)
            if not math.isfinite(emb_mb) or emb_mb < 0.0:
                raise ValueError("max_embedding_mb must be a finite number >= 0")
            self.embedding_cache = EmbeddingCache(
                max_entries=max_embeddings,
                max_bytes=int(emb_mb * 1024 * 1024),
                idle_unload_seconds=idle_timeout,
                vram_fraction=vram_fraction,
                vram_probe=vram_probe,
                clock=self._clock,
            )

        if self.idle_unload_seconds > 0.0:
            if idle_check_interval is not None:
                interval = float(idle_check_interval)
                if not math.isfinite(interval) or interval <= 0.0:
                    raise ValueError("idle_check_interval must be > 0")
                self._idle_check_interval = interval
            else:
                self._idle_check_interval = min(30.0, max(0.05, self.idle_unload_seconds / 4.0))
        else:
            self._idle_check_interval = 0.0

        self._lock = threading.RLock()
        self._load_locks: dict[str, threading.Lock] = {}
        self._infer_lock = threading.Lock()
        self._cache: OrderedDict[str, _CacheEntry] = OrderedDict()
        self._loading_count: int = 0
        self._active_counts: dict[str, int] = {}
        self._loading_models: dict[str, int] = {}
        self._token_seq: int = 0

        self._reaper_stop = threading.Event()
        self._reaper_finalizer = weakref.finalize(self, self._reaper_stop.set)
        self._reaper_thread: threading.Thread | None = None
        if self.idle_unload_seconds > 0.0:
            self.start_idle_reaper()

    def model_token(self, model_name: str) -> int | None:
        """Return the current cache instance token for *model_name*, or None if unloaded."""
        with self._lock:
            entry = self._cache.get(model_name)
            return entry.token if entry is not None and not entry.pending_close else None

    def has_model(self, model_name: str) -> bool:
        """Return True if *model_name* is currently cached and not pending close."""
        with self._lock:
            entry = self._cache.get(model_name)
            return entry is not None and not entry.pending_close

    def _resolved_registry_file(self) -> Path:
        return (
            Path(self.registry_file)
            if self.registry_file is not None
            else get_default_registry_file()
        )

    def _resolved_models_dir(self) -> Path:
        return Path(self.models_dir) if self.models_dir is not None else MODELS_DIR

    def _get_load_lock(self, model_name: str) -> threading.Lock:
        with self._lock:
            lock = self._load_locks.get(model_name)
            if lock is None:
                lock = threading.Lock()
                self._load_locks[model_name] = lock
            return lock

    def _resolve_weight_path(
        self,
        model_name: str,
        engine: Any,
        *,
        model_info: dict[str, Any] | None = None,
    ) -> Path | None:
        loader = getattr(engine, "loader", None)
        if loader is not None:
            weights_path = getattr(loader, "weights_path", None)
            if weights_path is not None:
                return Path(weights_path)

        info = model_info if isinstance(model_info, dict) else getattr(engine, "model_info", None)
        if isinstance(info, dict) and info.get("weights"):
            return (self._resolved_models_dir() / str(info["weights"])).resolve()

        if self.registry_file is not None or self._engine_factory is InferenceEngine:
            try:
                reg_info = get_model(model_name, registry_file=self.registry_file)
            except Exception:
                reg_info = None
            if isinstance(reg_info, dict) and reg_info.get("weights"):
                return (self._resolved_models_dir() / str(reg_info["weights"])).resolve()
        return None

    @staticmethod
    def _close_entry_if_ready_locked(entry: _CacheEntry) -> bool:
        if entry.pending_close and entry.refcount == 0 and not entry.closed:
            entry.closed = True
            return True
        return False

    @staticmethod
    def _safe_close_entries(entries: list[_CacheEntry]) -> None:
        for entry in entries:
            try:
                entry.engine.close()
            except Exception:
                logger.warning("Error closing cached model '%s'", entry.name, exc_info=True)

    def _pop_idle_eviction_victim_locked(self) -> _CacheEntry | None:
        for name, candidate in self._cache.items():
            if candidate.refcount == 0:
                self._cache.pop(name)
                return candidate
        return None

    def _pop_eviction_victim_locked(self) -> _CacheEntry:
        idle_victim = self._pop_idle_eviction_victim_locked()
        if idle_victim is not None:
            return idle_victim
        _victim_name, victim = self._cache.popitem(last=False)
        return victim

    def loaded_models(self) -> list[str]:
        """Return currently cached model names in LRU -> MRU order."""
        with self._lock:
            return list(self._cache.keys())

    def loaded_models_info(self) -> list[dict[str, Any]]:
        """Return detailed runtime status for currently cached models."""
        now = self._clock()
        with self._lock:
            items: list[dict[str, Any]] = []
            for name, entry in self._cache.items():
                in_use = self._active_counts.get(name, 0) + self._loading_models.get(name, 0)
                items.append(
                    {
                        "name": name,
                        "in_use": in_use,
                        "last_used_seconds_ago": round(max(0.0, now - entry.last_used), 2),
                    }
                )
            return items

    def _increment_active_locked(self, model_name: str) -> None:
        self._active_counts[model_name] = self._active_counts.get(model_name, 0) + 1

    def _decrement_active_locked(self, model_name: str) -> None:
        cnt = self._active_counts.get(model_name, 0)
        if cnt <= 1:
            self._active_counts.pop(model_name, None)
        else:
            self._active_counts[model_name] = cnt - 1

    def _decrement_loading_model_locked(self, model_name: str) -> None:
        cnt = self._loading_models.get(model_name, 0)
        if cnt <= 1:
            self._loading_models.pop(model_name, None)
        else:
            self._loading_models[model_name] = cnt - 1

    def refcount(self, model_name: str) -> int:
        """Return the active checkout reference count for a model."""
        with self._lock:
            return self._active_counts.get(model_name, 0)

    def in_use_count(self, model_name: str) -> int:
        """Return active inference plus in-progress load count for a model."""
        with self._lock:
            return self._active_counts.get(model_name, 0) + self._loading_models.get(model_name, 0)

    @contextmanager
    def exclusive_if_idle(self, model_name: str) -> Iterator[bool]:
        """Hold per-model lock if idle (no active/loading requests) and evict cache entry."""
        load_lock = self._get_load_lock(model_name)
        with load_lock:
            popped: _CacheEntry | None = None
            should_close = False
            with self._lock:
                in_use = self._active_counts.get(model_name, 0) + self._loading_models.get(
                    model_name, 0
                )
                if in_use > 0:
                    raise ModelInUseError(
                        f"Model '{model_name}' is currently in use ({in_use} active request(s)); cannot delete while running"
                    )
                popped = self._cache.pop(model_name, None)
                if popped is not None:
                    popped.pending_close = True
                    should_close = self._close_entry_if_ready_locked(popped)
            self.embedding_cache.invalidate_model(model_name)
            try:
                yield popped is not None
            finally:
                if popped is not None and should_close:
                    self._safe_close_entries([popped])

    def start_idle_reaper(self) -> None:
        """Start the background idle-unload thread if idle_unload_seconds > 0."""
        if self.idle_unload_seconds <= 0.0:
            return
        with self._lock:
            if self._reaper_thread is not None and self._reaper_thread.is_alive():
                return
            self._reaper_stop.clear()
            thread = threading.Thread(
                target=_idle_reaper_loop,
                args=(weakref.ref(self), self._reaper_stop, self._idle_check_interval),
                name="model-hub-idle-reaper",
                daemon=True,
            )
            self._reaper_thread = thread
            thread.start()

    def stop_idle_reaper(self, timeout: float = 2.0) -> None:
        """Stop the background idle-unload thread."""
        self._reaper_stop.set()
        with self._lock:
            thread = self._reaper_thread
            self._reaper_thread = None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)

    def _acquire_entry(self, model_name: str, *, hold_ref: bool) -> _CacheEntry:
        reg_path = self._resolved_registry_file()

        # Fast path: cache hit without acquiring per-model load lock
        with self._lock:
            entry = self._cache.get(model_name)
            if entry is not None and not entry.pending_close:
                current_reg_sig = _file_signature(reg_path)
                current_weight_sig = (
                    _file_signature(entry.weight_path) if entry.weight_path is not None else None
                )
                if current_reg_sig == entry.registry_sig and current_weight_sig == entry.weight_sig:
                    self._cache.move_to_end(model_name)
                    entry.last_used = self._clock()
                    if hold_ref:
                        entry.refcount += 1
                        self._increment_active_locked(model_name)
                    return entry

        # Slow path: serialize load/reload ONLY for this model_name
        load_lock = self._get_load_lock(model_name)
        try:
            with load_lock:
                to_close_before_load: list[_CacheEntry] = []

                with self._lock:
                    entry = self._cache.get(model_name)
                    current_reg_sig = _file_signature(reg_path)
                    if entry is not None and not entry.pending_close:
                        current_weight_sig = (
                            _file_signature(entry.weight_path)
                            if entry.weight_path is not None
                            else None
                        )
                        if (
                            current_reg_sig == entry.registry_sig
                            and current_weight_sig == entry.weight_sig
                        ):
                            self._cache.move_to_end(model_name)
                            entry.last_used = self._clock()
                            if hold_ref:
                                entry.refcount += 1
                                self._increment_active_locked(model_name)
                            return entry
                    else:
                        entry = None
                        current_weight_sig = None

                if entry is not None:
                    # Inspect registry / weight signature updates OUTSIDE self._lock
                    must_reload = current_weight_sig != entry.weight_sig
                    latest_info: dict[str, Any] | None = None
                    registry_read_failed = False

                    if current_reg_sig != entry.registry_sig and current_reg_sig is not None:
                        try:
                            latest_info = get_model(model_name, registry_file=self.registry_file)
                        except (json.JSONDecodeError, OSError) as exc:
                            registry_read_failed = True
                            logger.warning(
                                "Could not hot-reload registry for '%s' (%s); keeping cached model",
                                model_name,
                                exc,
                            )
                        except KeyError:
                            if hasattr(entry.engine, "model_info"):
                                evicted_for_missing: list[_CacheEntry] = []
                                with self._lock:
                                    if self._cache.get(model_name) is entry:
                                        self._cache.pop(model_name, None)
                                        entry.pending_close = True
                                        if self._close_entry_if_ready_locked(entry):
                                            evicted_for_missing.append(entry)
                                self.embedding_cache.invalidate_model(model_name)
                                self._safe_close_entries(evicted_for_missing)
                                raise
                            latest_info = None

                    if not must_reload and latest_info is not None:
                        old_info = getattr(entry.engine, "model_info", None)
                        structural_changed = isinstance(old_info, dict) and any(
                            old_info.get(k) != latest_info.get(k) for k in _STRUCTURAL_KEYS
                        )
                        new_weight_path = self._resolve_weight_path(
                            model_name,
                            entry.engine,
                            model_info=latest_info,
                        )
                        new_weight_sig = (
                            _file_signature(new_weight_path)
                            if new_weight_path is not None
                            else None
                        )
                        if (
                            structural_changed
                            or new_weight_path != entry.weight_path
                            or new_weight_sig != entry.weight_sig
                        ):
                            must_reload = True

                    if not must_reload:
                        with self._lock:
                            if self._cache.get(model_name) is entry and not entry.pending_close:
                                if latest_info is not None:
                                    if hasattr(entry.engine, "model_info"):
                                        entry.engine.model_info = latest_info
                                    if hasattr(entry.engine, "loader") and hasattr(
                                        entry.engine.loader, "model_info"
                                    ):
                                        entry.engine.loader.model_info = latest_info
                                    logger.info(
                                        "Hot-reloaded metadata for '%s' from registry (defaults=%s)",
                                        model_name,
                                        get_model_defaults(latest_info),
                                    )
                                if not registry_read_failed:
                                    entry.registry_sig = current_reg_sig
                                self._cache.move_to_end(model_name)
                                entry.last_used = self._clock()
                                if hold_ref:
                                    entry.refcount += 1
                                    self._increment_active_locked(model_name)
                                return entry
                    else:
                        logger.info(
                            "Reloading '%s' due to structural config or weight file change",
                            model_name,
                        )
                        with self._lock:
                            if self._cache.get(model_name) is entry:
                                self._cache.pop(model_name, None)
                                entry.pending_close = True
                                if self._close_entry_if_ready_locked(entry):
                                    to_close_before_load.append(entry)
                        self.embedding_cache.invalidate_model(model_name)
                        if to_close_before_load:
                            self._safe_close_entries(to_close_before_load)
                            to_close_before_load.clear()
                            free_cached_memory()

                # Reserve slot and evict unused LRU models BEFORE loading new weights
                slot_reserved = False
                evicted_before_load_names: list[str] = []
                try:
                    with self._lock:
                        self._loading_count += 1
                        self._loading_models[model_name] = (
                            self._loading_models.get(model_name, 0) + 1
                        )
                        slot_reserved = True
                        while len(self._cache) + self._loading_count > self.max_models:
                            victim = self._pop_idle_eviction_victim_locked()
                            if victim is None:
                                break
                            victim.pending_close = True
                            evicted_before_load_names.append(victim.name)
                            logger.info(
                                "Pre-evicting LRU model '%s' before loading '%s'",
                                victim.name,
                                model_name,
                            )
                            if self._close_entry_if_ready_locked(victim):
                                to_close_before_load.append(victim)
                    for evicted_name in evicted_before_load_names:
                        self.embedding_cache.invalidate_model(evicted_name)
                    self.embedding_cache.enforce_vram_cap()
                    if to_close_before_load:
                        self._safe_close_entries(to_close_before_load)
                        to_close_before_load.clear()
                        free_cached_memory()

                    # Load new engine OUTSIDE self._lock so other models remain unblocked
                    t0 = time.perf_counter()
                    logger.info("Cache miss for model '%s'; loading into memory...", model_name)
                    engine = self._engine_factory(
                        model_name,
                        registry_file=self.registry_file,
                        models_dir=self.models_dir,
                    )
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    reg_sig_after = _file_signature(reg_path)
                    weight_path = self._resolve_weight_path(model_name, engine)
                    weight_sig = _file_signature(weight_path)
                    new_entry = _CacheEntry(
                        name=model_name,
                        engine=engine,
                        registry_sig=reg_sig_after,
                        weight_path=weight_path,
                        weight_sig=weight_sig,
                        last_used=self._clock(),
                        refcount=1 if hold_ref else 0,
                    )

                    to_close_evicted: list[_CacheEntry] = []
                    evicted_after_load_names: list[str] = []
                    with self._lock:
                        self._loading_count -= 1
                        self._decrement_loading_model_locked(model_name)
                        slot_reserved = False
                        self._token_seq += 1
                        new_entry.token = self._token_seq

                        existing = self._cache.pop(model_name, None)
                        if existing is not None:
                            existing.pending_close = True
                            evicted_after_load_names.append(existing.name)
                            if self._close_entry_if_ready_locked(existing):
                                to_close_evicted.append(existing)

                        while len(self._cache) >= self.max_models:
                            victim = self._pop_eviction_victim_locked()
                            victim.pending_close = True
                            evicted_after_load_names.append(victim.name)
                            logger.info(
                                "Evicting LRU model '%s' from cache (refcount=%d)",
                                victim.name,
                                victim.refcount,
                            )
                            if self._close_entry_if_ready_locked(victim):
                                to_close_evicted.append(victim)

                        self._cache[model_name] = new_entry
                        if hold_ref:
                            self._increment_active_locked(model_name)
                        loaded_names = list(self._cache.keys())
                finally:
                    if slot_reserved:
                        with self._lock:
                            self._loading_count = max(0, self._loading_count - 1)
                            self._decrement_loading_model_locked(model_name)

                for evicted_name in evicted_after_load_names:
                    self.embedding_cache.invalidate_model(evicted_name)
                if to_close_evicted:
                    self._safe_close_entries(to_close_evicted)
                self.embedding_cache.enforce_vram_cap()
                logger.info(
                    "Model '%s' cached in %.1f ms (loaded=%s)",
                    model_name,
                    elapsed_ms,
                    loaded_names,
                )
                return new_entry
        except EngineOutOfMemoryError:
            raise
        except BaseException as exc:
            if is_oom_error(exc):
                self.handle_oom()
                raise EngineOutOfMemoryError(
                    f"Out of memory while loading model '{model_name}': {exc}"
                ) from exc
            raise

    def _release_entry(self, entry: _CacheEntry) -> None:
        should_close = False
        with self._lock:
            if entry.refcount > 0:
                entry.refcount -= 1
            self._decrement_active_locked(entry.name)
            entry.last_used = self._clock()
            should_close = self._close_entry_if_ready_locked(entry)
        if should_close:
            self._safe_close_entries([entry])

    def acquire(self, model_name: str) -> Any:
        """Fetch an engine from cache or load it, hot-reloading registry/weight changes."""
        return self._acquire_entry(model_name, hold_ref=False).engine

    @contextmanager
    def checkout(self, model_name: str) -> Iterator[Any]:
        """Acquire a reference-counted engine lease and defer close() until released."""
        entry = self._acquire_entry(model_name, hold_ref=True)
        try:
            yield entry.engine
        finally:
            self._release_entry(entry)

    def run_locked(self, model_name: str, fn: Callable[[Any], Any]) -> Any:
        """Checkout engine under refcount and run `fn(engine)` with optional GPU lock."""
        try:
            with self.checkout(model_name) as engine:
                if self.serialize_inference:
                    with self._infer_lock:
                        return fn(engine)
                return fn(engine)
        except EngineOutOfMemoryError:
            raise
        except BaseException as exc:
            if is_oom_error(exc):
                self.handle_oom()
                raise EngineOutOfMemoryError(
                    f"Out of memory during inference for model '{model_name}': {exc}"
                ) from exc
            raise

    def handle_oom(self) -> list[str]:
        """Evict cached models and release cached memory after an OOM failure."""
        logger.error("Handling OOM event: unloading idle cached models and freeing memory")
        evicted: list[str] = []
        to_close: list[_CacheEntry] = []
        with self._lock:
            for name in list(self._cache.keys()):
                entry = self._cache.pop(name)
                entry.pending_close = True
                evicted.append(name)
                if self._close_entry_if_ready_locked(entry):
                    to_close.append(entry)
        self.embedding_cache.clear()
        if to_close:
            self._safe_close_entries(to_close)
        free_cached_memory()
        return evicted

    def evict_idle(self, now: float | None = None) -> list[str]:
        """Unload models and embeddings that have been idle past idle_unload_seconds."""
        if self.idle_unload_seconds <= 0.0:
            return []
        current_time = self._clock() if now is None else float(now)
        unloaded: list[str] = []
        to_close: list[_CacheEntry] = []
        with self._lock:
            for name in list(self._cache.keys()):
                entry = self._cache[name]
                if (
                    entry.refcount == 0
                    and (current_time - entry.last_used) >= self.idle_unload_seconds
                ):
                    self._cache.pop(name, None)
                    entry.pending_close = True
                    unloaded.append(name)
                    if self._close_entry_if_ready_locked(entry):
                        to_close.append(entry)
        for name in unloaded:
            self.embedding_cache.invalidate_model(name)
        self.embedding_cache.evict_idle(now=current_time)
        if unloaded:
            logger.info(
                "Unloading idle model(s) after %.1fs inactivity: %s",
                self.idle_unload_seconds,
                unloaded,
            )
        if to_close:
            self._safe_close_entries(to_close)
            free_cached_memory()
        return unloaded

    def reload(self, model_name: str | None = None) -> list[str]:
        """Evict one or all cached models so next call reloads fresh weights/metadata."""
        if model_name is not None:
            load_lock = self._get_load_lock(model_name)
            with load_lock:
                return self._reload_targets([model_name])
        with self._lock:
            targets = list(self._cache.keys())
        return self._reload_targets(targets)

    def _reload_targets(self, targets: list[str]) -> list[str]:
        removed: list[str] = []
        to_close: list[_CacheEntry] = []
        with self._lock:
            for name in targets:
                entry = self._cache.pop(name, None)
                if entry is not None:
                    removed.append(name)
                    entry.pending_close = True
                    logger.info(
                        "Reloading/unloading cached model '%s' (refcount=%d)",
                        name,
                        entry.refcount,
                    )
                    if self._close_entry_if_ready_locked(entry):
                        to_close.append(entry)
        for name in targets:
            self.embedding_cache.invalidate_model(name)
        if to_close:
            self._safe_close_entries(to_close)
        return removed

    def close(self) -> None:
        """Stop background idle reaper and unload all cached models and embeddings."""
        self.stop_idle_reaper()
        self.reload()
        self.embedding_cache.clear()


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


def collect_gpu_vram_info() -> dict[str, Any]:
    """Collect CUDA GPU device and VRAM usage summary."""
    empty = {
        "available": False,
        "device_count": 0,
        "devices": [],
        "vram_total_mb": 0.0,
        "vram_used_mb": 0.0,
        "vram_free_mb": 0.0,
    }
    try:
        import torch
    except ImportError:
        return empty

    cuda = getattr(torch, "cuda", None)
    if cuda is None:
        return empty
    try:
        if not bool(cuda.is_available()):
            return empty
        device_count = int(cuda.device_count())
    except Exception:
        return empty

    if device_count <= 0:
        return empty

    devices: list[dict[str, Any]] = []
    total_mb = 0.0
    used_mb = 0.0
    free_mb = 0.0
    mib = 1024.0 * 1024.0

    for idx in range(device_count):
        try:
            name = str(cuda.get_device_name(idx))
        except Exception:
            name = f"cuda:{idx}"

        dev_total = 0.0
        dev_free = 0.0
        dev_used = 0.0
        mem_get_info = getattr(cuda, "mem_get_info", None)
        if callable(mem_get_info):
            try:
                free_b, total_b = mem_get_info(idx)
                dev_total = round(float(total_b) / mib, 2)
                dev_free = round(float(free_b) / mib, 2)
                dev_used = round(max(0.0, float(total_b - free_b)) / mib, 2)
            except Exception:
                pass
        if dev_total == 0.0:
            try:
                props = cuda.get_device_properties(idx)
                dev_total = round(float(getattr(props, "total_memory", 0)) / mib, 2)
            except Exception:
                pass

        dev_alloc = 0.0
        dev_reserved = 0.0
        try:
            dev_alloc = round(float(cuda.memory_allocated(idx)) / mib, 2)
            dev_reserved = round(float(cuda.memory_reserved(idx)) / mib, 2)
        except Exception:
            pass

        devices.append(
            {
                "index": idx,
                "name": name,
                "vram_total_mb": dev_total,
                "vram_used_mb": dev_used,
                "vram_free_mb": dev_free,
                "vram_allocated_mb": dev_alloc,
                "vram_reserved_mb": dev_reserved,
            }
        )
        total_mb += dev_total
        used_mb += dev_used
        free_mb += dev_free

    return {
        "available": True,
        "device_count": device_count,
        "devices": devices,
        "vram_total_mb": round(total_mb, 2),
        "vram_used_mb": round(used_mb, 2),
        "vram_free_mb": round(free_mb, 2),
    }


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

    def health(self, *, detailed: bool = True) -> dict[str, Any]:
        models = list_models(registry_file=self.registry_file)
        loaded = self.cache.loaded_models()
        if not detailed:
            return {
                "status": "ok",
                "registered_models": len(models),
                "loaded_model_count": len(loaded),
                "max_cached_models": self.cache.max_models,
            }

        info: dict[str, Any] = {
            "status": "ok",
            "registered_models": len(models),
            "loaded_models": loaded,
            "loaded_model_count": len(loaded),
            "max_cached_models": self.cache.max_models,
            "embedding_cache": self.cache.embedding_cache.stats(),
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

    def list_functions(self) -> list[dict[str, Any]]:
        functions: list[dict[str, Any]] = []
        for model in self.list_models():
            if model.get("enabled", True) is False:
                continue
            functions.append(build_cvat_function_metadata(model))
        return functions

    def get_function(self, model_name: str) -> dict[str, Any]:
        model = self.get_model(model_name)
        if model.get("enabled", True) is False:
            raise KeyError(f"Model is disabled: {model_name}")
        return build_cvat_function_metadata(model)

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
        text_prompts: list[str] | None = None,
    ) -> dict[str, Any] | list[dict[str, Any]]:
        if not raw_bytes:
            raise ValueError("Empty image bytes")
        extra_params: dict[str, Any] = {}
        if text_prompts is not None:
            extra_params["text_prompts"] = normalize_text_prompts(text_prompts)
        try:
            with Image.open(io.BytesIO(raw_bytes)) as img:
                pil_img = ImageOps.exif_transpose(img).convert("RGB")
        except Exception as exc:
            raise ValueError(f"Could not decode image bytes: {exc}") from exc

        t0 = time.perf_counter()
        used_params: dict[str, Any] = {"conf": conf, "imgsz": imgsz}

        def _infer(engine: Any) -> dict[str, Any]:
            if self._resolve_engine_kind(engine) == "interactor":
                raise ValueError(
                    f"Model '{model_name}' is an interactor; use /encode and /interact endpoints"
                )
            model_info = getattr(engine, "model_info", None)
            if extra_params and (
                not isinstance(model_info, dict)
                or model_info.get("framework") not in TEXT_PROMPT_FRAMEWORKS
            ):
                raise ValueError(f"Model '{model_name}' does not support text prompts")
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
                **extra_params,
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
            return prediction_to_cvat_detections(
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

    def load_model(self, model_name: str) -> dict[str, Any]:
        get_model(model_name, registry_file=self.registry_file)
        self.cache.acquire(model_name)
        return {
            "model": model_name,
            "loaded": True,
            "loaded_models": self.cache.loaded_models(),
        }

    def unload_model(self, model_name: str) -> dict[str, Any]:
        get_model(model_name, registry_file=self.registry_file)
        unloaded = self.cache.reload(model_name=model_name)
        free_cached_memory()
        return {
            "model": model_name,
            "unloaded": bool(unloaded),
            "in_use": self.cache.in_use_count(model_name),
            "loaded_models": self.cache.loaded_models(),
        }

    @staticmethod
    def _decode_pil_image(raw_bytes: bytes) -> Image.Image:
        if not raw_bytes:
            raise ValueError("Empty image bytes")
        try:
            with Image.open(io.BytesIO(raw_bytes)) as img:
                return ImageOps.exif_transpose(img).convert("RGB")
        except Exception as exc:
            raise ValueError(f"Could not decode image bytes: {exc}") from exc

    @staticmethod
    def _resolve_engine_kind(engine: Any) -> str:
        explicit_kind = getattr(engine, "kind", None)
        if isinstance(explicit_kind, str) and explicit_kind:
            return resolve_model_kind(explicit_kind)
        model_info = getattr(engine, "model_info", None)
        if isinstance(model_info, dict):
            return resolve_model_kind(
                model_info.get("kind"),
                framework=model_info.get("framework"),
            )
        return "detector"

    def _resolve_effective_device(
        self,
        engine: Any,
        device: str | None,
    ) -> str | None:
        if device is not None:
            return device
        model_info = getattr(engine, "model_info", None)
        if isinstance(model_info, dict):
            model_default = get_model_defaults(model_info).get("device")
            if model_default is not None:
                return model_default
        return self.default_device

    def _validate_interactor_model(self, model_name: str) -> dict[str, Any] | None:
        reg_path = self.cache._resolved_registry_file()
        if reg_path.is_file() or self.cache._engine_factory is InferenceEngine:
            try:
                record = get_model(model_name, registry_file=self.registry_file)
            except KeyError:
                if self.cache._engine_factory is not InferenceEngine and self.cache.has_model(model_name):
                    return None
                raise
            if record.get("enabled", True) is False:
                raise KeyError(f"Model is disabled: {model_name}")
            kind = resolve_model_kind(
                record.get("kind"),
                framework=record.get("framework"),
            )
            if kind != "interactor":
                raise ValueError(
                    f"Model '{model_name}' has kind '{kind}', expected 'interactor'"
                )
            return record
        return None

    @staticmethod
    def _ensure_interactor_engine(model_name: str, engine: Any) -> None:
        model_info = getattr(engine, "model_info", None)
        if isinstance(model_info, dict) and model_info.get("enabled", True) is False:
            raise KeyError(f"Model is disabled: {model_name}")
        kind = PredictionService._resolve_engine_kind(engine)
        if kind != "interactor":
            raise ValueError(
                f"Model '{model_name}' has kind '{kind}', expected 'interactor'"
            )
        if not hasattr(engine, "encode_image") or not hasattr(engine, "decode_prompts"):
            loader = getattr(engine, "loader", None)
            if loader is None or not hasattr(loader, "encode_image") or not hasattr(loader, "decode_prompts"):
                raise ValueError(
                    f"Model '{model_name}' does not support interactor encode/decode"
                )

    @staticmethod
    def _resolve_interactor_output_type(
        output_type: str,
        model_info: dict[str, Any] | None,
    ) -> str:
        normalized = str(output_type or "auto").strip().lower()
        if normalized == "auto" and isinstance(model_info, dict):
            loader_cfg = dict(model_info.get("loader_config") or {})
            configured = str(loader_cfg.get("output_type") or "mask").strip().lower()
            normalized = configured if configured in ("mask", "polygon") else "mask"
        elif normalized == "auto":
            normalized = "mask"
        if normalized not in ("mask", "polygon"):
            raise ValueError(
                f"Unsupported interactor output_type '{output_type}' (expected auto, mask, polygon)"
            )
        return normalized

    @staticmethod
    def _engine_encode(engine: Any, pil_img: Image.Image, *, device: str | None) -> ImageEmbedding:
        if hasattr(engine, "encode_image"):
            return engine.encode_image(pil_img, device=device)
        return engine.loader.encode_image(pil_img, device=device)

    @staticmethod
    def _engine_decode(
        engine: Any,
        embedding: ImageEmbedding,
        *,
        pos_points: list[list[float]],
        neg_points: list[list[float]],
        obj_bbox: list[float] | None,
        multimask_output: bool | None,
    ) -> dict[str, Any]:
        if hasattr(engine, "decode_prompts"):
            return engine.decode_prompts(
                embedding,
                pos_points=pos_points,
                neg_points=neg_points,
                obj_bbox=obj_bbox,
                multimask_output=multimask_output,
            )
        return engine.loader.decode_prompts(
            embedding,
            pos_points=pos_points,
            neg_points=neg_points,
            obj_bbox=obj_bbox,
            multimask_output=multimask_output,
        )

    def encode_image_bytes(
        self,
        model_name: str,
        raw_bytes: bytes,
        *,
        frame_key: str,
        device: str | None = None,
        filename: str = "frame.jpg",
        force: bool = False,
    ) -> dict[str, Any]:
        """Encode an image once and store its embedding under (model_name, frame_key)."""
        cleaned_key = _validate_frame_key(frame_key)
        pil_img = self._decode_pil_image(raw_bytes)
        self._validate_interactor_model(model_name)

        t0 = time.perf_counter()

        def _encode(engine: Any) -> dict[str, Any]:
            self._ensure_interactor_engine(model_name, engine)
            token = self.cache.model_token(model_name)
            token_val = token if token is not None else 0

            if not force:
                existing = self.cache.embedding_cache.get(
                    model_name, cleaned_key, model_token=token
                )
                if existing is not None:
                    return {
                        "model": model_name,
                        "frame_key": cleaned_key,
                        "cached": True,
                        "reused": True,
                        "width": int(existing.orig_hw[1]),
                        "height": int(existing.orig_hw[0]),
                        "nbytes": int(existing.nbytes),
                        "is_gpu": bool(existing.is_gpu),
                    }

            effective_device = self._resolve_effective_device(engine, device)
            embedding = self._engine_encode(engine, pil_img, device=effective_device)
            stored = self.cache.embedding_cache.put(
                model_name,
                cleaned_key,
                embedding,
                model_token=token_val,
            )
            return {
                "model": model_name,
                "frame_key": cleaned_key,
                "cached": stored,
                "reused": False,
                "width": int(embedding.orig_hw[1]),
                "height": int(embedding.orig_hw[0]),
                "nbytes": int(embedding.nbytes),
                "is_gpu": bool(embedding.is_gpu),
            }

        res = self.cache.run_locked(model_name, _encode)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        logger.info(
            "Encoded interactor model='%s' file='%s' frame_key='%s' reused=%s cached=%s nbytes=%d elapsed=%.1fms",
            model_name,
            filename,
            cleaned_key,
            res["reused"],
            res["cached"],
            res["nbytes"],
            elapsed_ms,
        )
        return res

    def interact(
        self,
        model_name: str,
        *,
        frame_key: str,
        pos_points: Any = None,
        neg_points: Any = None,
        obj_bbox: Any = None,
        output_type: str = "mask",
        polygon_epsilon: float = 1.0,
        multimask_output: bool | None = None,
        device: str | None = None,
    ) -> dict[str, Any]:
        """Decode interactive prompts from a cached embedding; raise EmbeddingNotFoundError on miss."""
        del device
        cleaned_key = _validate_frame_key(frame_key)
        norm_pos, norm_neg, norm_bbox = normalize_interactor_prompts(
            pos_points=pos_points,
            neg_points=neg_points,
            obj_bbox=obj_bbox,
        )
        record = self._validate_interactor_model(model_name)
        resolved_out = self._resolve_interactor_output_type(output_type, record)

        token = self.cache.model_token(model_name)
        cached = self.cache.embedding_cache.get(model_name, cleaned_key, model_token=token)
        if cached is None:
            raise EmbeddingNotFoundError(model_name, cleaned_key)

        if not norm_pos and not norm_neg and norm_bbox is None:
            return {"shapes": []}

        t0 = time.perf_counter()

        def _decode(engine: Any) -> dict[str, Any]:
            self._ensure_interactor_engine(model_name, engine)
            cur_token = self.cache.model_token(model_name)
            emb = self.cache.embedding_cache.get(model_name, cleaned_key, model_token=cur_token)
            if emb is None:
                raise EmbeddingNotFoundError(model_name, cleaned_key)

            model_info = getattr(engine, "model_info", None)
            out_fmt = self._resolve_interactor_output_type(
                output_type, model_info if isinstance(model_info, dict) else record
            )
            decoded = self._engine_decode(
                engine,
                emb,
                pos_points=norm_pos,
                neg_points=norm_neg,
                obj_bbox=norm_bbox,
                multimask_output=multimask_output,
            )
            return binary_mask_to_cvat_interactor_response(
                decoded["mask"],
                output_type=out_fmt,
                polygon_epsilon=polygon_epsilon,
            )

        res = self.cache.run_locked(model_name, _decode)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        logger.info(
            "Decoded interactor model='%s' frame_key='%s' output=%s shapes=%d elapsed=%.1fms",
            model_name,
            cleaned_key,
            resolved_out,
            len(res.get("shapes", [])),
            elapsed_ms,
        )
        return res

    def interact_bytes(
        self,
        model_name: str,
        raw_bytes: bytes,
        *,
        frame_key: str,
        pos_points: Any = None,
        neg_points: Any = None,
        obj_bbox: Any = None,
        output_type: str = "mask",
        polygon_epsilon: float = 1.0,
        multimask_output: bool | None = None,
        device: str | None = None,
        filename: str = "frame.jpg",
    ) -> dict[str, Any]:
        """Encode and cache frame_key if absent, then decode interactive prompts."""
        cleaned_key = _validate_frame_key(frame_key)
        norm_pos, norm_neg, norm_bbox = normalize_interactor_prompts(
            pos_points=pos_points,
            neg_points=neg_points,
            obj_bbox=obj_bbox,
        )
        pil_img = self._decode_pil_image(raw_bytes)
        record = self._validate_interactor_model(model_name)
        resolved_out = self._resolve_interactor_output_type(output_type, record)

        t0 = time.perf_counter()
        cache_hit = False

        def _encode_and_decode(engine: Any) -> dict[str, Any]:
            nonlocal cache_hit
            self._ensure_interactor_engine(model_name, engine)
            token = self.cache.model_token(model_name)
            token_val = token if token is not None else 0
            emb = self.cache.embedding_cache.get(model_name, cleaned_key, model_token=token)
            if emb is None:
                effective_device = self._resolve_effective_device(engine, device)
                emb = self._engine_encode(engine, pil_img, device=effective_device)
                self.cache.embedding_cache.put(
                    model_name,
                    cleaned_key,
                    emb,
                    model_token=token_val,
                )
            else:
                cache_hit = True

            if not norm_pos and not norm_neg and norm_bbox is None:
                return {"shapes": []}

            model_info = getattr(engine, "model_info", None)
            out_fmt = self._resolve_interactor_output_type(
                output_type, model_info if isinstance(model_info, dict) else record
            )
            decoded = self._engine_decode(
                engine,
                emb,
                pos_points=norm_pos,
                neg_points=norm_neg,
                obj_bbox=norm_bbox,
                multimask_output=multimask_output,
            )
            return binary_mask_to_cvat_interactor_response(
                decoded["mask"],
                output_type=out_fmt,
                polygon_epsilon=polygon_epsilon,
            )

        res = self.cache.run_locked(model_name, _encode_and_decode)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        logger.info(
            "Interacted model='%s' file='%s' frame_key='%s' cache_hit=%s output=%s shapes=%d elapsed=%.1fms",
            model_name,
            filename,
            cleaned_key,
            cache_hit,
            resolved_out,
            len(res.get("shapes", [])),
            elapsed_ms,
        )
        return res
