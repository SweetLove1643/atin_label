"""Model Hub lifecycle management: streaming uploads, inspection, registry, versioning, and system status."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator, Callable

from registry.manager import (
    DEFAULT_INFERENCE_PARAMS,
    MODELS_DIR,
    REGISTRY_FILE,
    SUPPORTED_FRAMEWORKS,
    SUPPORTED_TASKS,
    _UNSET,
    _clean_defaults,
    _normalize_labels,
    get_default_registry_file,
    get_model,
    list_models,
    TEXT_PROMPT_FRAMEWORKS,
    normalize_imgsz,
    register_model,
    registry_lock,
    resolve_model_kind,
    unregister_model,
    update_model,
)
from service.config import (
    DEFAULT_INSPECT_MEMORY_MB,
    DEFAULT_INSPECT_TIMEOUT_SECONDS,
    DEFAULT_MAX_MODEL_VERSIONS,
    DEFAULT_MAX_UPLOAD_MB,
    DEFAULT_STAGING_TTL_SECONDS,
)
from service.inspector import (
    InspectionError,
    inspect_weights_in_subprocess,
    validate_weight_file_structure,
)
from service.naming import (
    build_standard_model_name,
    ensure_within_dir,
    infer_framework_from_path,
    validate_model_name,
    validate_safe_model_name,
    validate_upload_filename,
    validate_upload_id,
)
from service.runtime import (
    ModelCache,
    ModelInUseError,
    collect_gpu_vram_info,
    free_cached_memory,
)

__all__ = [
    "LabelChangeConfirmationRequiredError",
    "ModelAlreadyExistsError",
    "ModelHubConflictError",
    "ModelInUseError",
    "ModelManager",
    "PayloadTooLargeError",
    "UploadInterruptedError",
    "compute_label_diff",
]


class ModelHubConflictError(Exception):
    """Raised when an operation conflicts with existing state."""


class ModelAlreadyExistsError(ModelHubConflictError):
    """Raised when registering a model name that already exists."""


class LabelChangeConfirmationRequiredError(ModelHubConflictError):
    """Raised when replacing/rolling back weights changes labels without confirmation."""

    def __init__(self, diff_payload: dict[str, Any]) -> None:
        self.detail_payload = {
            "code": "label_change_confirmation_required",
            "message": (
                "Labels changed compared to the current model version; "
                "re-submit with confirm_label_change=true to apply."
            ),
            **diff_payload,
        }
        super().__init__(self.detail_payload["message"])


class PayloadTooLargeError(Exception):
    """Raised when an upload exceeds MODEL_HUB_MAX_UPLOAD_MB."""


class UploadInterruptedError(Exception):
    """Raised when an upload stream is truncated or interrupted before completion."""


def compute_label_diff(
    old_labels: dict[Any, Any] | None,
    new_labels: dict[Any, Any] | None,
) -> dict[str, Any]:
    """Compare two label mappings and describe added, removed, and changed entries."""
    old_norm = {str(k): str(v) for k, v in (old_labels or {}).items()}
    new_norm = {str(k): str(v) for k, v in (new_labels or {}).items()}
    added = {k: v for k, v in new_norm.items() if k not in old_norm}
    removed = {k: v for k, v in old_norm.items() if k not in new_norm}
    changed = {
        k: {"old": old_norm[k], "new": new_norm[k]}
        for k in old_norm
        if k in new_norm and old_norm[k] != new_norm[k]
    }
    return {
        "labels_changed": bool(added or removed or changed),
        "old_labels": old_norm,
        "new_labels": new_norm,
        "added": added,
        "removed": removed,
        "changed": changed,
    }


def _atomic_write_json(target: Path, payload: dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
    try:
        with open(tmp_path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
            f.write("\n")
        tmp_path.replace(target)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _dir_size_bytes(path: Path, *, exclude_dirs: set[str] | None = None) -> int:
    if not path.is_dir():
        return 0
    total = 0
    excluded = exclude_dirs or set()
    for root, dirs, files in os.walk(path):
        dirs[:] = [d for d in dirs if d not in excluded]
        for fname in files:
            try:
                total += (Path(root) / fname).stat().st_size
            except OSError:
                continue
    return total


class ModelManager:
    """High-level manager for staged uploads, safe inspection, CRUD, and versioning."""

    def __init__(
        self,
        cache: ModelCache,
        *,
        registry_file: Path | str | None = None,
        models_dir: Path | str | None = None,
        max_upload_mb: float = DEFAULT_MAX_UPLOAD_MB,
        staging_ttl_seconds: float = DEFAULT_STAGING_TTL_SECONDS,
        inspect_timeout_seconds: float = DEFAULT_INSPECT_TIMEOUT_SECONDS,
        inspect_memory_mb: int = DEFAULT_INSPECT_MEMORY_MB,
        max_versions: int = DEFAULT_MAX_MODEL_VERSIONS,
        inspector: Callable[..., dict[str, Any]] | None = None,
        gpu_info_provider: Callable[[], dict[str, Any]] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if float(max_upload_mb) <= 0.0:
            raise ValueError("max_upload_mb must be > 0")
        if float(staging_ttl_seconds) < 0.0:
            raise ValueError("staging_ttl_seconds must be >= 0")
        if float(inspect_timeout_seconds) <= 0.0:
            raise ValueError("inspect_timeout_seconds must be > 0")
        if int(inspect_memory_mb) < 0:
            raise ValueError("inspect_memory_mb must be >= 0")
        if int(max_versions) < 1:
            raise ValueError("max_versions must be >= 1")

        self.cache = cache
        resolved_reg = (
            registry_file
            if registry_file is not None
            else (
                cache.registry_file
                if cache.registry_file is not None
                else get_default_registry_file()
            )
        )
        resolved_models = (
            models_dir
            if models_dir is not None
            else (cache.models_dir if cache.models_dir is not None else MODELS_DIR)
        )
        self.registry_file = Path(resolved_reg)
        self.models_dir = Path(resolved_models).resolve()
        self.staging_dir = self.models_dir / ".staging"
        self.trash_dir = self.models_dir / ".trash"
        self.versions_dir = self.models_dir / ".versions"

        self.max_upload_mb = float(max_upload_mb)
        self.max_upload_bytes = int(self.max_upload_mb * 1024 * 1024)
        self.staging_ttl_seconds = float(staging_ttl_seconds)
        self.inspect_timeout_seconds = float(inspect_timeout_seconds)
        self.inspect_memory_mb = int(inspect_memory_mb)
        self.max_versions = int(max_versions)
        self._custom_inspector = inspector
        self._gpu_info_provider = gpu_info_provider or collect_gpu_vram_info
        self._clock = clock or time.time

    def _run_inspector(
        self,
        weights_path: Path,
        *,
        framework: str = "auto",
        task: str = "auto",
    ) -> dict[str, Any]:
        if self._custom_inspector is not None:
            return self._custom_inspector(weights_path, framework=framework, task=task)
        return inspect_weights_in_subprocess(
            weights_path,
            framework=framework,
            task=task,
            timeout_seconds=self.inspect_timeout_seconds,
            memory_limit_mb=self.inspect_memory_mb,
        )

    def _meta_path(self, upload_id: str) -> Path:
        valid_id = validate_upload_id(upload_id)
        return ensure_within_dir(self.staging_dir, self.staging_dir / f"{valid_id}.json")

    def _read_upload_meta(self, upload_id: str) -> tuple[dict[str, Any], Path]:
        meta_path = self._meta_path(upload_id)
        if not meta_path.is_file():
            raise KeyError(f"Upload not found: {upload_id}")
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            raise KeyError(f"Upload metadata unreadable for '{upload_id}': {exc}") from exc

        staged_filename = meta.get("staged_filename")
        if not isinstance(staged_filename, str) or not staged_filename:
            raise KeyError(f"Upload not found: {upload_id}")
        weight_path = ensure_within_dir(self.staging_dir, self.staging_dir / staged_filename)
        if not weight_path.is_file():
            raise KeyError(f"Staged weight file missing for upload '{upload_id}'")
        return meta, weight_path

    def _remove_staged_upload(self, upload_id: str) -> None:
        try:
            valid_id = validate_upload_id(upload_id)
        except ValueError:
            return
        meta_path = ensure_within_dir(self.staging_dir, self.staging_dir / f"{valid_id}.json")
        if meta_path.is_file():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                staged_name = meta.get("staged_filename")
                if isinstance(staged_name, str) and staged_name:
                    ensure_within_dir(self.staging_dir, self.staging_dir / staged_name).unlink(
                        missing_ok=True
                    )
            except Exception:
                pass
            meta_path.unlink(missing_ok=True)
        if self.staging_dir.is_dir():
            for candidate in self.staging_dir.glob(f"*{valid_id}*"):
                if candidate.is_file():
                    candidate.unlink(missing_ok=True)

    def cleanup_stale_staging(self, now: float | None = None) -> list[str]:
        """Delete staged uploads and orphaned temp/part files older than staging_ttl_seconds."""
        if self.staging_ttl_seconds <= 0.0 or not self.staging_dir.is_dir():
            return []

        current_time = float(self._clock()) if now is None else float(now)
        cutoff = current_time - self.staging_ttl_seconds
        removed: list[str] = []
        active_staged_files: set[str] = set()

        for meta_path in sorted(self.staging_dir.glob("*.json")):
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                stat_mtime = meta_path.stat().st_mtime
            except Exception:
                try:
                    if meta_path.stat().st_mtime < cutoff:
                        meta_path.unlink(missing_ok=True)
                        removed.append(meta_path.name)
                except OSError:
                    pass
                continue

            staged_name = str(meta.get("staged_filename") or "")
            raw_created_ts = meta.get("created_ts")
            effective_ts = (
                min(float(raw_created_ts), stat_mtime)
                if raw_created_ts is not None
                else stat_mtime
            )
            if effective_ts < cutoff:
                uid = str(meta.get("upload_id") or meta_path.stem)
                if staged_name:
                    try:
                        ensure_within_dir(self.staging_dir, self.staging_dir / staged_name).unlink(
                            missing_ok=True
                        )
                    except Exception:
                        pass
                meta_path.unlink(missing_ok=True)
                removed.append(uid)
            elif staged_name:
                active_staged_files.add(staged_name)

        for item in sorted(self.staging_dir.iterdir()):
            if not item.is_file():
                continue
            if item.suffix == ".json" or item.name in active_staged_files:
                continue
            try:
                if item.stat().st_mtime < cutoff:
                    item.unlink(missing_ok=True)
                    removed.append(item.name)
            except OSError:
                continue

        return removed

    async def save_upload_stream(
        self,
        filename: str,
        chunk_iter: AsyncIterator[bytes],
        *,
        expected_size: int | None = None,
        expected_sha256: str | None = None,
    ) -> dict[str, Any]:
        """Stream an uploaded weight file into models/.staging/ with SHA-256 and cleanup on error."""
        cleaned_name, ext = validate_upload_filename(filename)

        if expected_size is not None:
            if int(expected_size) == 0:
                raise ValueError("Uploaded weight file is empty (0 bytes)")
            if int(expected_size) < 0:
                raise ValueError("expected_size must be non-negative")
            if int(expected_size) > self.max_upload_bytes:
                raise PayloadTooLargeError(
                    f"Upload size {int(expected_size)} bytes exceeds limit of {self.max_upload_mb:g} MB"
                )

        await asyncio.to_thread(self.cleanup_stale_staging)
        self.staging_dir.mkdir(parents=True, exist_ok=True)

        upload_id = uuid.uuid4().hex
        part_path = ensure_within_dir(self.staging_dir, self.staging_dir / f".{upload_id}.part")
        staged_filename = f"{upload_id}{ext}"
        staged_path = ensure_within_dir(self.staging_dir, self.staging_dir / staged_filename)
        meta_path = ensure_within_dir(self.staging_dir, self.staging_dir / f"{upload_id}.json")

        hasher = hashlib.sha256()
        total_bytes = 0
        handle = None

        try:
            handle = open(part_path, "wb")
            async for chunk in chunk_iter:
                if not chunk:
                    continue
                total_bytes += len(chunk)
                if total_bytes > self.max_upload_bytes:
                    raise PayloadTooLargeError(
                        f"Upload exceeds maximum allowed size of {self.max_upload_mb:g} MB"
                    )
                hasher.update(chunk)
                await asyncio.to_thread(handle.write, chunk)
            await asyncio.to_thread(handle.flush)
            closing_handle = handle
            handle = None
            await asyncio.to_thread(closing_handle.close)

            if total_bytes == 0:
                raise ValueError("Uploaded weight file is empty (0 bytes)")
            if expected_size is not None and total_bytes != int(expected_size):
                raise UploadInterruptedError(
                    f"Upload interrupted: received {total_bytes} bytes, expected {int(expected_size)} bytes"
                )

            digest = hasher.hexdigest()
            if expected_sha256 is not None and digest != expected_sha256.strip().lower():
                raise ValueError(
                    f"Uploaded weight file SHA-256 mismatch (expected {expected_sha256.strip().lower()}, got {digest})"
                )

            part_path.replace(staged_path)
            created_ts = float(self._clock())
            created_at = datetime.fromtimestamp(created_ts, tz=timezone.utc).isoformat()
            meta = {
                "upload_id": upload_id,
                "filename": cleaned_name,
                "extension": ext,
                "staged_filename": staged_filename,
                "sha256": digest,
                "size_bytes": total_bytes,
                "created_at": created_at,
                "created_ts": created_ts,
                "inspection": None,
            }
            _atomic_write_json(meta_path, meta)
            return {
                "upload_id": upload_id,
                "filename": cleaned_name,
                "sha256": digest,
                "size_bytes": total_bytes,
                "created_at": created_at,
            }
        except BaseException:
            if handle is not None:
                try:
                    handle.close()
                except Exception:
                    pass
            part_path.unlink(missing_ok=True)
            staged_path.unlink(missing_ok=True)
            meta_path.unlink(missing_ok=True)
            raise

    def delete_upload(self, upload_id: str) -> dict[str, Any]:
        """Delete a staged upload and its metadata."""
        meta, weight_path = self._read_upload_meta(upload_id)
        meta_path = self._meta_path(upload_id)
        weight_path.unlink(missing_ok=True)
        meta_path.unlink(missing_ok=True)
        return {"deleted": True, "upload_id": meta["upload_id"]}

    def inspect_upload(
        self,
        upload_id: str,
        *,
        framework: str = "auto",
        task: str = "auto",
    ) -> dict[str, Any]:
        """Inspect a staged weight file in a bounded subprocess and cache metadata."""
        meta, weight_path = self._read_upload_meta(upload_id)
        try:
            result = self._run_inspector(weight_path, framework=framework, task=task)
        except InspectionError:
            self._remove_staged_upload(upload_id)
            raise

        meta["inspection"] = result
        _atomic_write_json(self._meta_path(upload_id), meta)
        return {
            "upload_id": meta["upload_id"],
            "filename": meta["filename"],
            "sha256": meta["sha256"],
            "size_bytes": meta["size_bytes"],
            "framework": result["framework"],
            "task": result.get("task"),
            "labels": dict(result.get("labels") or {}),
            "imgsz": result.get("imgsz"),
            "warnings": list(result.get("warnings") or []),
        }

    def _resolve_registration_name(
        self,
        *,
        name: str | None,
        project: str | None,
        arch: str | None,
        purpose: str | None,
        allow_custom_name: bool,
    ) -> str:
        if project or arch or purpose:
            if not (project and arch and purpose):
                raise ValueError(
                    "All three of 'project', 'arch', and 'purpose' are required when auto-naming"
                )
            if name:
                raise ValueError(
                    "Provide either 'name' OR ('project', 'arch', 'purpose'), not both"
                )
            return build_standard_model_name(project, arch, purpose)

        if not name:
            raise ValueError("Either 'name' or ('project', 'arch', 'purpose') is required")
        ok, reason = validate_model_name(name, allow_custom_name=allow_custom_name)
        if not ok:
            raise ValueError(reason)
        return name

    def register_from_upload(
        self,
        *,
        upload_id: str,
        name: str | None = None,
        project: str | None = None,
        arch: str | None = None,
        purpose: str | None = None,
        allow_custom_name: bool = False,
        kind: str | None = None,
        display_name: str | None = None,
        description: str | None = None,
        framework: str = "auto",
        task: str = "auto",
        labels: dict[Any, Any] | list[Any] | None = None,
        conf: float | None = None,
        iou: float | None = None,
        imgsz: Any = None,
        device: str | None = None,
        enabled: bool = True,
        loader_config: dict[str, Any] | None = None,
        skip_inspect: bool = False,
    ) -> dict[str, Any]:
        """Validate, promote staged weights atomically, and register a new model."""
        if not isinstance(enabled, bool):
            raise ValueError("enabled must be a boolean")
        valid_id = validate_upload_id(upload_id)
        model_name = self._resolve_registration_name(
            name=name,
            project=project,
            arch=arch,
            purpose=purpose,
            allow_custom_name=allow_custom_name,
        )
        meta, staged_weight_path = self._read_upload_meta(valid_id)
        ext = staged_weight_path.suffix.lower()

        resolved_framework = (
            infer_framework_from_path(staged_weight_path)
            if framework == "auto"
            else str(framework)
        )
        if resolved_framework not in SUPPORTED_FRAMEWORKS:
            raise ValueError(
                f"Unsupported framework '{resolved_framework}'. Supported: {', '.join(SUPPORTED_FRAMEWORKS)}"
            )
        if resolved_framework == "ultralytics" and ext not in (".pt", ".onnx"):
            raise ValueError("Ultralytics loader expects .pt or .onnx weights")
        if resolved_framework in TEXT_PROMPT_FRAMEWORKS:
            raise ValueError("Text detectors are installed with scripts.download_weights")
        if resolved_framework == "sam2" and ext not in (".pt", ".pth"):
            raise ValueError("SAM 2 loader expects local .pt or .pth checkpoint files")
        resolved_kind = resolve_model_kind(kind, framework=resolved_framework)
        if task != "auto" and task not in SUPPORTED_TASKS:
            raise ValueError(
                f"Unsupported task '{task}'. Supported: {', '.join(SUPPORTED_TASKS)}"
            )

        user_labels = _normalize_labels(labels) if labels is not None else {}
        preset = (loader_config or {}).get("preset")

        inspected: dict[str, Any] | None = None
        if not skip_inspect:
            cached = meta.get("inspection")
            if isinstance(cached, dict) and cached.get("framework") == resolved_framework:
                inspected = cached
            elif resolved_framework in ("ultralytics", "onnx") or self._custom_inspector is not None:
                try:
                    inspected = self._run_inspector(
                        staged_weight_path,
                        framework=resolved_framework,
                        task=task,
                    )
                except InspectionError:
                    self._remove_staged_upload(valid_id)
                    raise
            else:
                try:
                    validate_weight_file_structure(staged_weight_path, resolved_framework)
                except InspectionError:
                    self._remove_staged_upload(valid_id)
                    raise

        if inspected is not None:
            inspected_task = inspected.get("task")
            if task == "auto":
                if inspected_task:
                    final_task = str(inspected_task)
                elif preset in ("yolo_seg", "yolo_e2e_seg", "torchvision_seg"):
                    final_task = "segmentation"
                else:
                    final_task = "detection"
            else:
                if inspected_task and task != inspected_task:
                    raise ValueError(
                        f"Task mismatch: requested '{task}', checkpoint reports '{inspected_task}'"
                    )
                final_task = task
            final_labels = (
                dict(user_labels)
                if user_labels
                else dict(inspected.get("labels") or {})
            )
        else:
            if task == "auto":
                final_task = (
                    "segmentation"
                    if resolved_framework == "sam2"
                    or preset in ("yolo_seg", "yolo_e2e_seg", "torchvision_seg")
                    else "detection"
                )
            else:
                final_task = task
            final_labels = dict(user_labels)

        if not final_labels and resolved_kind != "interactor" and resolved_framework in ("onnx", "pytorch"):
            raise ValueError(
                "Labels could not be auto-detected from weights; provide labels explicitly"
            )

        defaults: dict[str, Any] = {
            "conf": DEFAULT_INFERENCE_PARAMS["conf"],
            "iou": DEFAULT_INFERENCE_PARAMS["iou"],
            "imgsz": 1024 if resolved_framework == "sam2" else DEFAULT_INFERENCE_PARAMS["imgsz"],
        }
        if inspected is not None and inspected.get("imgsz") is not None:
            defaults["imgsz"] = normalize_imgsz(inspected["imgsz"])
        if conf is not None:
            defaults["conf"] = conf
        if iou is not None:
            defaults["iou"] = iou
        if imgsz is not None:
            defaults["imgsz"] = normalize_imgsz(imgsz)
        if device is not None:
            defaults["device"] = device
        cleaned_defaults = _clean_defaults(defaults)

        meta_path = self._meta_path(valid_id)
        with registry_lock(self.registry_file):
            if any(m.get("name") == model_name for m in list_models(registry_file=self.registry_file)):
                raise ModelAlreadyExistsError(f"Model already registered: {model_name}")

            if not staged_weight_path.is_file():
                raise KeyError(f"Upload not found: {valid_id}")

            default_dst = ensure_within_dir(self.models_dir, self.models_dir / f"{model_name}{ext}")
            if default_dst.exists():
                ver_dir = ensure_within_dir(self.models_dir, self.versions_dir / model_name)
                ver_dir.mkdir(parents=True, exist_ok=True)
                dst_path = ensure_within_dir(
                    self.models_dir,
                    ver_dir / f"v1_{uuid.uuid4().hex[:8]}{ext}",
                )
            else:
                self.models_dir.mkdir(parents=True, exist_ok=True)
                dst_path = default_dst

            rel_weight = dst_path.resolve().relative_to(self.models_dir.resolve()).as_posix()
            created_at = datetime.now(timezone.utc).isoformat()
            v1_entry = {
                "version": 1,
                "kind": resolved_kind,
                "weights": rel_weight,
                "framework": resolved_framework,
                "task": final_task,
                "labels": dict(final_labels),
                "defaults": dict(cleaned_defaults),
                "sha256": meta["sha256"],
                "created_at": created_at,
            }

            staged_weight_path.replace(dst_path)
            try:
                record = register_model(
                    name=model_name,
                    weights=dst_path,
                    framework=resolved_framework,
                    task=final_task,
                    labels=final_labels,
                    kind=resolved_kind,
                    display_name=display_name,
                    description=description,
                    defaults=cleaned_defaults,
                    loader_config=loader_config,
                    enabled=enabled,
                    version=1,
                    versions=[v1_entry],
                    sha256=meta["sha256"],
                    overwrite=False,
                    registry_file=self.registry_file,
                    models_dir=self.models_dir,
                )
            except Exception:
                if dst_path.exists() and not staged_weight_path.exists():
                    try:
                        dst_path.replace(staged_weight_path)
                    except OSError:
                        dst_path.unlink(missing_ok=True)
                else:
                    dst_path.unlink(missing_ok=True)
                raise

        meta_path.unlink(missing_ok=True)
        return record

    def update_model_metadata(
        self,
        model_name: str,
        *,
        display_name: Any = _UNSET,
        description: Any = _UNSET,
        labels: Any = _UNSET,
        defaults: Any = _UNSET,
        enabled: Any = _UNSET,
    ) -> dict[str, Any]:
        """Update display metadata, inference defaults, labels, or enabled state."""
        ok, reason = validate_safe_model_name(model_name)
        if not ok:
            raise ValueError(reason)

        updated = update_model(
            model_name,
            display_name=display_name,
            description=description,
            labels=labels,
            defaults=defaults,
            enabled=enabled,
            registry_file=self.registry_file,
            models_dir=self.models_dir,
        )
        if enabled is False:
            self.cache.reload(model_name=model_name)
            free_cached_memory()
        return updated

    def delete_model(
        self,
        model_name: str,
        *,
        delete_weights: bool = False,
    ) -> dict[str, Any]:
        """Unregister a model if idle; optionally move unshared weights into models/.trash/."""
        ok, reason = validate_safe_model_name(model_name)
        if not ok:
            raise ValueError(reason)

        trashed_weights: list[str] = []
        was_loaded = False

        with registry_lock(self.registry_file):
            record = get_model(model_name, registry_file=self.registry_file)
            with self.cache.exclusive_if_idle(model_name) as loaded_before:
                was_loaded = loaded_before
                unregister_model(
                    model_name,
                    delete_weights=False,
                    registry_file=self.registry_file,
                    models_dir=self.models_dir,
                )

                if delete_weights:
                    other_weights: set[str] = set()
                    for other in list_models(registry_file=self.registry_file):
                        if other.get("weights"):
                            other_weights.add(str(other["weights"]))
                        for ver in other.get("versions") or []:
                            if isinstance(ver, dict) and ver.get("weights"):
                                other_weights.add(str(ver["weights"]))

                    candidate_rel_paths: list[str] = []
                    if record.get("weights"):
                        candidate_rel_paths.append(str(record["weights"]))
                    for ver in record.get("versions") or []:
                        if isinstance(ver, dict) and ver.get("weights"):
                            rel = str(ver["weights"])
                            if rel not in candidate_rel_paths:
                                candidate_rel_paths.append(rel)

                    for rel in candidate_rel_paths:
                        if rel in other_weights:
                            continue
                        try:
                            src_path = ensure_within_dir(self.models_dir, self.models_dir / rel)
                        except ValueError:
                            continue
                        if not src_path.is_file():
                            continue
                        self.trash_dir.mkdir(parents=True, exist_ok=True)
                        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                        trash_name = f"{ts}_{model_name}_{uuid.uuid4().hex[:8]}_{src_path.name}"
                        trash_target = ensure_within_dir(
                            self.trash_dir, self.trash_dir / trash_name
                        )
                        src_path.replace(trash_target)
                        trashed_weights.append(
                            trash_target.resolve().relative_to(self.models_dir).as_posix()
                        )

                    ver_dir = self.versions_dir / model_name
                    if ver_dir.is_dir():
                        try:
                            if not any(ver_dir.iterdir()):
                                ver_dir.rmdir()
                        except OSError:
                            pass

        if was_loaded:
            free_cached_memory()

        return {
            "deleted": True,
            "name": model_name,
            "delete_weights": bool(delete_weights),
            "trashed_weights": trashed_weights,
        }

    def replace_weights(
        self,
        model_name: str,
        upload_id: str,
        *,
        framework: str | None = None,
        task: str | None = None,
        labels: dict[Any, Any] | list[Any] | None = None,
        imgsz: Any = None,
        confirm_label_change: bool = False,
        skip_inspect: bool = False,
    ) -> dict[str, Any]:
        """Replace a model's weights with a staged upload, keeping max_versions history."""
        ok, reason = validate_safe_model_name(model_name)
        if not ok:
            raise ValueError(reason)
        valid_id = validate_upload_id(upload_id)

        existing = get_model(model_name, registry_file=self.registry_file)
        meta, staged_weight_path = self._read_upload_meta(valid_id)
        ext = staged_weight_path.suffix.lower()

        if existing["framework"] in TEXT_PROMPT_FRAMEWORKS:
            raise ValueError("Text detectors are installed with scripts.download_weights")
        if framework is not None and framework != "auto":
            resolved_framework = str(framework)
        elif existing["framework"] == "sam2":
            resolved_framework = "sam2"  # the file extension alone would suggest ultralytics
        else:
            try:
                resolved_framework = infer_framework_from_path(staged_weight_path)
            except ValueError:
                resolved_framework = str(existing["framework"])

        if resolved_framework not in SUPPORTED_FRAMEWORKS:
            raise ValueError(
                f"Unsupported framework '{resolved_framework}'. Supported: {', '.join(SUPPORTED_FRAMEWORKS)}"
            )
        if resolved_framework == "ultralytics" and ext not in (".pt", ".onnx"):
            raise ValueError("Ultralytics loader expects .pt or .onnx weights")

        requested_task = task if task is not None else "auto"
        if requested_task != "auto" and requested_task not in SUPPORTED_TASKS:
            raise ValueError(
                f"Unsupported task '{requested_task}'. Supported: {', '.join(SUPPORTED_TASKS)}"
            )

        inspected: dict[str, Any] | None = None
        if not skip_inspect:
            cached = meta.get("inspection")
            if isinstance(cached, dict) and cached.get("framework") == resolved_framework:
                inspected = cached
            elif resolved_framework in ("ultralytics", "onnx") or self._custom_inspector is not None:
                try:
                    inspected = self._run_inspector(
                        staged_weight_path,
                        framework=resolved_framework,
                        task=requested_task,
                    )
                except InspectionError:
                    self._remove_staged_upload(valid_id)
                    raise
            else:
                try:
                    validate_weight_file_structure(staged_weight_path, resolved_framework)
                except InspectionError:
                    self._remove_staged_upload(valid_id)
                    raise

        user_labels = _normalize_labels(labels) if labels is not None else None
        explicit_imgsz = normalize_imgsz(imgsz) if imgsz is not None else None
        meta_path = self._meta_path(valid_id)

        pruned_entries: list[dict[str, Any]] = []
        kept_rel_paths: set[str] = set()
        diff: dict[str, Any]

        with registry_lock(self.registry_file):
            record = get_model(model_name, registry_file=self.registry_file)
            if not staged_weight_path.is_file():
                raise KeyError(f"Upload not found: {valid_id}")

            if requested_task == "auto":
                new_task = str(inspected["task"]) if inspected and inspected.get("task") else str(record["task"])
            else:
                if inspected and inspected.get("task") and requested_task != inspected["task"]:
                    raise ValueError(
                        f"Task mismatch: requested '{requested_task}', checkpoint reports '{inspected['task']}'"
                    )
                new_task = requested_task

            if user_labels is not None:
                new_labels = user_labels
            elif inspected and inspected.get("labels"):
                new_labels = dict(inspected["labels"])
            else:
                new_labels = dict(record.get("labels") or {})

            diff = compute_label_diff(record.get("labels") or {}, new_labels)
            if diff["labels_changed"] and not confirm_label_change:
                raise LabelChangeConfirmationRequiredError(diff)

            if isinstance(record.get("versions"), list) and record["versions"]:
                versions = [dict(v) for v in record["versions"]]
            else:
                curr_ver = int(record.get("version") or 1)
                versions = [
                    {
                        "version": curr_ver,
                        "weights": record["weights"],
                        "framework": record["framework"],
                        "task": record["task"],
                        "labels": dict(record.get("labels") or {}),
                        "defaults": dict(record.get("defaults") or {}),
                        "sha256": record.get("sha256"),
                        "created_at": record.get("created_at"),
                    }
                ]

            next_version = max(int(v.get("version", 0)) for v in versions) + 1
            ver_dir = ensure_within_dir(self.models_dir, self.versions_dir / model_name)
            ver_dir.mkdir(parents=True, exist_ok=True)
            dst_path = ensure_within_dir(self.models_dir, ver_dir / f"v{next_version}{ext}")
            if dst_path.exists():
                dst_path = ensure_within_dir(
                    self.models_dir,
                    ver_dir / f"v{next_version}_{uuid.uuid4().hex[:8]}{ext}",
                )
            new_rel_path = dst_path.resolve().relative_to(self.models_dir).as_posix()

            new_defaults = dict(record.get("defaults") or {})
            if explicit_imgsz is not None:
                new_defaults["imgsz"] = explicit_imgsz
            elif inspected and inspected.get("imgsz") is not None:
                new_defaults["imgsz"] = normalize_imgsz(inspected["imgsz"])

            created_at = datetime.now(timezone.utc).isoformat()
            new_version_entry = {
                "version": next_version,
                "weights": new_rel_path,
                "framework": resolved_framework,
                "task": new_task,
                "labels": dict(new_labels),
                "defaults": dict(new_defaults),
                "sha256": meta["sha256"],
                "created_at": created_at,
            }
            versions.append(new_version_entry)
            if len(versions) > self.max_versions:
                pruned_entries = versions[: -self.max_versions]
                kept_versions = versions[-self.max_versions :]
            else:
                kept_versions = versions

            kept_rel_paths = {
                str(v["weights"]) for v in kept_versions if isinstance(v, dict) and v.get("weights")
            }

            staged_weight_path.replace(dst_path)
            try:
                updated = update_model(
                    model_name,
                    framework=resolved_framework,
                    task=new_task,
                    weights=dst_path,
                    labels=new_labels,
                    defaults=new_defaults if new_defaults else _UNSET,
                    version=next_version,
                    versions=kept_versions,
                    sha256=meta["sha256"],
                    registry_file=self.registry_file,
                    models_dir=self.models_dir,
                )
            except Exception:
                if dst_path.exists() and not staged_weight_path.exists():
                    try:
                        dst_path.replace(staged_weight_path)
                    except OSError:
                        dst_path.unlink(missing_ok=True)
                else:
                    dst_path.unlink(missing_ok=True)
                raise

        meta_path.unlink(missing_ok=True)
        self.cache.reload(model_name=model_name)

        if pruned_entries:
            referenced_elsewhere: set[str] = set(kept_rel_paths)
            for other in list_models(registry_file=self.registry_file):
                if other.get("name") == model_name:
                    continue
                if other.get("weights"):
                    referenced_elsewhere.add(str(other["weights"]))
                for ver in other.get("versions") or []:
                    if isinstance(ver, dict) and ver.get("weights"):
                        referenced_elsewhere.add(str(ver["weights"]))
            for old_entry in pruned_entries:
                old_rel = old_entry.get("weights")
                if not old_rel or str(old_rel) in referenced_elsewhere:
                    continue
                try:
                    old_path = ensure_within_dir(self.models_dir, self.models_dir / str(old_rel))
                    if old_path.is_file():
                        old_path.unlink(missing_ok=True)
                except (ValueError, OSError):
                    continue

        return {
            **updated,
            "labels_changed": diff["labels_changed"],
            "label_diff": diff,
        }

    def list_versions(self, model_name: str) -> dict[str, Any]:
        """List stored version entries for a model."""
        ok, reason = validate_safe_model_name(model_name)
        if not ok:
            raise ValueError(reason)
        record = get_model(model_name, registry_file=self.registry_file)
        current_version = int(record.get("version") or 1)
        versions = record.get("versions")
        if not isinstance(versions, list) or not versions:
            versions = [
                {
                    "version": current_version,
                    "weights": record.get("weights"),
                    "framework": record.get("framework"),
                    "task": record.get("task"),
                    "labels": dict(record.get("labels") or {}),
                    "defaults": dict(record.get("defaults") or {}),
                    "sha256": record.get("sha256"),
                    "created_at": record.get("created_at"),
                }
            ]
        return {
            "model": model_name,
            "current_version": current_version,
            "versions": [dict(v) for v in versions],
        }

    def rollback_model(
        self,
        model_name: str,
        *,
        version: int | None = None,
        confirm_label_change: bool = False,
    ) -> dict[str, Any]:
        """Roll back an active model to a previous retained version."""
        ok, reason = validate_safe_model_name(model_name)
        if not ok:
            raise ValueError(reason)

        with registry_lock(self.registry_file):
            record = get_model(model_name, registry_file=self.registry_file)
            versions = list(record.get("versions") or [])
            current_version = int(record.get("version") or 1)

            if not versions:
                raise ValueError("No previous version available for rollback")

            if version is None:
                candidates = [
                    v for v in versions if int(v.get("version", 0)) != current_version
                ]
                if not candidates:
                    raise ValueError("No previous version available for rollback")
                older = [v for v in candidates if int(v.get("version", 0)) < current_version]
                pool = older if older else candidates
                target = max(pool, key=lambda v: int(v.get("version", 0)))
            else:
                if isinstance(version, bool):
                    raise ValueError("version must be an integer")
                target_ver = int(version)
                if target_ver == current_version:
                    raise ValueError(
                        f"Model '{model_name}' is already on version {current_version}"
                    )
                matches = [
                    v for v in versions if int(v.get("version", -1)) == target_ver
                ]
                if not matches:
                    raise KeyError(
                        f"Version {target_ver} not found for model '{model_name}'"
                    )
                target = matches[-1]

            target_rel = str(target.get("weights") or "")
            if not target_rel:
                raise FileNotFoundError(
                    f"Version {target.get('version')} has no recorded weights path"
                )
            target_path = ensure_within_dir(self.models_dir, self.models_dir / target_rel)
            if not target_path.is_file():
                raise FileNotFoundError(
                    f"Weights file missing for version {target.get('version')}: {target_rel}"
                )

            diff = compute_label_diff(record.get("labels") or {}, target.get("labels") or {})
            if diff["labels_changed"] and not confirm_label_change:
                raise LabelChangeConfirmationRequiredError(diff)

            target_defaults = target.get("defaults")
            updated = update_model(
                model_name,
                framework=target.get("framework"),
                task=target.get("task"),
                weights=target_path,
                labels=target.get("labels") or {},
                defaults=target_defaults if isinstance(target_defaults, dict) and target_defaults else _UNSET,
                version=int(target["version"]),
                sha256=target.get("sha256"),
                registry_file=self.registry_file,
                models_dir=self.models_dir,
            )

        self.cache.reload(model_name=model_name)
        return {
            **updated,
            "rolled_back_from": current_version,
            "rolled_back_to": int(target["version"]),
            "labels_changed": diff["labels_changed"],
            "label_diff": diff,
        }

    def system_info(self) -> dict[str, Any]:
        """Return GPU/VRAM stats, loaded model cache state, disk usage, and limits."""
        self.models_dir.mkdir(parents=True, exist_ok=True)
        gpu_info = self._gpu_info_provider()
        models = list_models(registry_file=self.registry_file)
        loaded_info = self.cache.loaded_models_info()
        usage = shutil.disk_usage(self.models_dir)

        return {
            "status": "ok",
            "gpu": gpu_info,
            "models": {
                "registered_count": len(models),
                "loaded": loaded_info,
                "loaded_names": [item["name"] for item in loaded_info],
                "loaded_count": len(loaded_info),
                "max_cached_models": self.cache.max_models,
                "idle_unload_seconds": self.cache.idle_unload_seconds,
            },
            "embeddings": self.cache.embedding_cache.stats(),
            "disk": {
                "models_dir": str(self.models_dir),
                "total_bytes": int(usage.total),
                "used_bytes": int(usage.used),
                "free_bytes": int(usage.free),
                "models_bytes": _dir_size_bytes(
                    self.models_dir, exclude_dirs={".staging", ".trash"}
                ),
                "staging_bytes": _dir_size_bytes(self.staging_dir),
                "trash_bytes": _dir_size_bytes(self.trash_dir),
            },
            "limits": {
                "max_upload_mb": self.max_upload_mb,
                "staging_ttl_seconds": self.staging_ttl_seconds,
                "inspect_timeout_seconds": self.inspect_timeout_seconds,
                "inspect_memory_mb": self.inspect_memory_mb,
            },
        }
