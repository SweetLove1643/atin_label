"""Model Hub metadata registry management."""

from __future__ import annotations

import json
import math
import os
import re
import secrets
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None  # type: ignore[assignment]

try:
    import msvcrt
except ImportError:  # pragma: no cover - POSIX
    msvcrt = None  # type: ignore[assignment]

ImgSize = int | list[int]

ROOT = Path(__file__).resolve().parents[1]
MODELS_DIR = ROOT / "models"
REGISTRY_FILE = ROOT / "registry" / "models.json"

SUPPORTED_FRAMEWORKS = ("ultralytics", "onnx", "pytorch", "sam2", "yolo_world")
# Detectors that take their classes from text prompts at every call.
TEXT_PROMPT_FRAMEWORKS = ("yolo_world",)
SUPPORTED_TASKS = ("detection", "segmentation", "pose", "classification")
SUPPORTED_KINDS = ("detector", "interactor")
DEFAULT_INFERENCE_PARAMS: dict[str, Any] = {
    "conf": 0.25,
    "iou": 0.45,
    "imgsz": 640,
    "device": None,
}
KNOWN_WEIGHT_EXTENSIONS = (".pt", ".pth", ".onnx", ".engine", ".ts", ".torchscript")

_UNSET = object()
_LOCKS_GUARD = threading.Lock()


class _PathLockState:
    def __init__(self) -> None:
        self.rlock = threading.RLock()
        self.depth = 0
        self.file_obj: Any = None


_PATH_LOCKS: dict[Path, _PathLockState] = {}


def _get_path_lock_state(target: Path) -> _PathLockState:
    resolved = target.resolve()
    with _LOCKS_GUARD:
        state = _PATH_LOCKS.get(resolved)
        if state is None:
            state = _PathLockState()
            _PATH_LOCKS[resolved] = state
        return state


def _acquire_os_lock(file_obj: Any) -> None:
    if fcntl is not None:
        fcntl.flock(file_obj.fileno(), fcntl.LOCK_EX)
        return
    if msvcrt is not None:  # pragma: no cover - Windows fallback
        while True:
            try:
                file_obj.seek(0)
                msvcrt.locking(file_obj.fileno(), msvcrt.LK_NBLCK, 1)
                return
            except OSError:
                time.sleep(0.01)


def _release_os_lock(file_obj: Any) -> None:
    if fcntl is not None:
        fcntl.flock(file_obj.fileno(), fcntl.LOCK_UN)
        return
    if msvcrt is not None:  # pragma: no cover - Windows fallback
        try:
            file_obj.seek(0)
            msvcrt.locking(file_obj.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass


@contextmanager
def registry_lock(registry_file: Path | str | None = None) -> Iterator[None]:
    """Acquire a re-entrant thread + OS exclusive lock for registry read-modify-write."""
    target = _resolve_registry_file(registry_file).resolve()
    lock_path = target.with_name(f"{target.name}.lock")
    state = _get_path_lock_state(target)
    with state.rlock:
        if state.depth == 0:
            lock_path.parent.mkdir(parents=True, exist_ok=True)
            file_obj = open(lock_path, "a+b")
            try:
                _acquire_os_lock(file_obj)
            except Exception:
                file_obj.close()
                raise
            state.file_obj = file_obj
        state.depth += 1
        try:
            yield
        finally:
            state.depth -= 1
            if state.depth == 0 and state.file_obj is not None:
                fobj = state.file_obj
                state.file_obj = None
                try:
                    _release_os_lock(fobj)
                finally:
                    fobj.close()


def get_default_registry_file() -> Path:
    """Return the configured registry JSON path, falling back to REGISTRY_FILE."""
    raw = os.getenv("MODEL_HUB_REGISTRY_FILE")
    if raw is not None and raw.strip():
        return Path(raw.strip())
    return REGISTRY_FILE


def _resolve_registry_file(registry_file: Path | str | None = None) -> Path:
    return Path(registry_file) if registry_file is not None else get_default_registry_file()


def ensure_registry_file(registry_file: Path | str | None = None) -> Path:
    """Create an empty registry JSON file and parent directory if missing."""
    target = _resolve_registry_file(registry_file)
    if target.is_dir():
        raise IsADirectoryError(f"Registry path is a directory: {target}")
    if target.exists():
        return target
    with registry_lock(target):
        if target.is_dir():
            raise IsADirectoryError(f"Registry path is a directory: {target}")
        if not target.exists():
            write_registry({"models": []}, registry_file=target)
    return target


def is_model_code(value: Any) -> bool:
    """Return True for a string of exactly 5 digits from 10000 to 99999."""
    return isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{4}", value) is not None


def _new_model_code(taken: set[str]) -> str:
    free = 90000 - len(taken)
    if free <= 0:
        raise ValueError("No free model code is left")
    while True:
        code = str(10000 + secrets.randbelow(90000))
        if code not in taken:
            return code


def _assign_model_codes(models: list[dict[str, Any]]) -> int:
    """Give a code to every record without a valid unique one, return how many."""
    taken: set[str] = set()
    missing = []
    for record in models:
        code = record.get("code")
        if is_model_code(code) and code not in taken:
            taken.add(code)
        else:
            missing.append(record)

    for record in missing:
        record["code"] = _new_model_code(taken)
        taken.add(record["code"])
    return len(missing)


def ensure_model_codes(registry_file: Path | str | None = None) -> int:
    """Store a code for the models that have none, return how many were changed."""
    with registry_lock(registry_file):
        data = read_registry(registry_file=registry_file)
        changed = _assign_model_codes(data["models"])
        if changed:
            write_registry(data, registry_file=registry_file)
    return changed


def _resolve_models_dir(models_dir: Path | str | None = None) -> Path:
    return Path(models_dir) if models_dir is not None else MODELS_DIR


def _normalize_labels(labels: dict[Any, Any] | list[Any] | None) -> dict[str, str]:
    if not labels:
        return {}
    if isinstance(labels, list):
        return {str(idx): str(val) for idx, val in enumerate(labels)}
    if isinstance(labels, dict):
        return {str(k): str(v) for k, v in labels.items()}
    raise TypeError(f"Unsupported labels type: {type(labels).__name__}")


def _parse_single_dim(val: Any) -> int:
    if isinstance(val, bool):
        raise ValueError("imgsz cannot be a boolean")
    if isinstance(val, int):
        dim = val
    elif isinstance(val, float):
        if not val.is_integer():
            raise ValueError(f"imgsz dimension must be an integer, got {val!r}")
        dim = int(val)
    elif isinstance(val, str):
        stripped = val.strip()
        if not re.fullmatch(r"[+-]?\d+", stripped):
            raise ValueError(f"imgsz dimension must be an integer, got {val!r}")
        dim = int(stripped)
    else:
        raise ValueError(f"imgsz dimension must be an integer, got {val!r}")

    if dim < 32:
        raise ValueError(f"imgsz dimension must be >= 32, got {dim}")
    return dim


def normalize_imgsz(value: Any) -> ImgSize:
    """Normalize imgsz to int >= 32 (square) or [height, width] (rectangular)."""
    err_msg = (
        "imgsz must be an integer >= 32 (e.g. 640, 1280) or [height, width] (e.g. [736, 1280])"
    )
    if value is None or isinstance(value, bool):
        raise ValueError(f"{err_msg}; got {value!r}")

    if isinstance(value, (int, float)):
        return _parse_single_dim(value)

    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError(f"{err_msg}; got empty string")
        if text.startswith("[") and text.endswith("]"):
            text = text[1:-1].strip()
        elif text.startswith("(") and text.endswith(")"):
            text = text[1:-1].strip()
        parts = [p.strip() for p in re.split(r"[,xX]", text) if p.strip()]
        if len(parts) == 1:
            return _parse_single_dim(parts[0])
        if len(parts) == 2:
            h = _parse_single_dim(parts[0])
            w = _parse_single_dim(parts[1])
            return h if h == w else [h, w]
        raise ValueError(f"{err_msg}; got {value!r}")

    if isinstance(value, (list, tuple)):
        if len(value) == 1:
            return _parse_single_dim(value[0])
        if len(value) == 2:
            h = _parse_single_dim(value[0])
            w = _parse_single_dim(value[1])
            return h if h == w else [h, w]
        raise ValueError(f"{err_msg}; got {value!r}")

    raise ValueError(f"{err_msg}; got {value!r}")


def imgsz_to_hw(value: Any) -> tuple[int, int]:
    """Normalize imgsz into an explicit (height, width) integer tuple."""
    norm = normalize_imgsz(value)
    if isinstance(norm, list):
        return int(norm[0]), int(norm[1])
    return int(norm), int(norm)


def _clean_defaults(defaults: dict[str, Any] | None) -> dict[str, Any]:
    if not defaults:
        return {}
    cleaned: dict[str, Any] = {}
    for prob_key in ("conf", "iou"):
        if prob_key in defaults and defaults[prob_key] is not None:
            raw_val = defaults[prob_key]
            if isinstance(raw_val, bool):
                raise ValueError(f"defaults.{prob_key} must be a number in [0.0, 1.0], got bool")
            try:
                val = float(raw_val)
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"defaults.{prob_key} must be a number in [0.0, 1.0], got {raw_val!r}"
                ) from exc
            if not math.isfinite(val) or not (0.0 <= val <= 1.0):
                raise ValueError(f"defaults.{prob_key} must be in [0.0, 1.0], got {raw_val!r}")
            cleaned[prob_key] = val
    if "imgsz" in defaults and defaults["imgsz"] is not None:
        cleaned["imgsz"] = normalize_imgsz(defaults["imgsz"])
    if "device" in defaults:
        cleaned["device"] = defaults["device"]
    return cleaned


def read_registry(registry_file: Path | str | None = None) -> dict[str, Any]:
    """Read registry JSON file, returning an empty registry if missing."""
    target = _resolve_registry_file(registry_file)
    if not target.exists():
        return {"models": []}

    with open(target, "r", encoding="utf-8") as f:
        data = json.load(f)

    if not isinstance(data, dict) or not isinstance(data.get("models"), list):
        raise ValueError(f"Invalid registry format in {target}")
    return data


def write_registry(
    data: dict[str, Any],
    registry_file: Path | str | None = None,
) -> None:
    """Atomically write registry JSON using UTF-8 encoding."""
    target = _resolve_registry_file(registry_file)
    target.parent.mkdir(parents=True, exist_ok=True)

    temp_file = target.with_name(f"{target.name}.{uuid.uuid4().hex}.tmp")
    try:
        with open(temp_file, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, indent=4, ensure_ascii=False)
            f.write("\n")
        temp_file.replace(target)
    except Exception:
        if temp_file.exists():
            temp_file.unlink(missing_ok=True)
        raise


def _resolve_relative_weights(weights: Path | str, models_dir: Path) -> str:
    weights_path = Path(weights)
    if not weights_path.is_absolute():
        weights_path = models_dir / weights_path
    resolved_weights = weights_path.resolve()
    resolved_models_dir = models_dir.resolve()

    if not resolved_weights.is_file():
        raise FileNotFoundError(f"Weights file not found: {resolved_weights}")

    try:
        return resolved_weights.relative_to(resolved_models_dir).as_posix()
    except ValueError as exc:
        raise ValueError(
            f"Weights must be inside the centralized models folder ({resolved_models_dir})"
        ) from exc


def resolve_model_kind(
    kind: str | None = None,
    *,
    framework: str | None = None,
) -> str:
    """Resolve and validate model kind ('detector' or 'interactor')."""
    if kind is not None:
        normalized = str(kind).strip().lower()
        if normalized not in SUPPORTED_KINDS:
            raise ValueError(
                f"Unsupported model kind '{kind}'. Supported: {', '.join(SUPPORTED_KINDS)}"
            )
        return normalized
    if framework is not None and str(framework).strip().lower() == "sam2":
        return "interactor"
    return "detector"


def register_model(
    name: str,
    weights: Path | str,
    framework: str,
    task: str,
    labels: dict[Any, Any] | list[Any] | None = None,
    *,
    kind: str | None = None,
    display_name: str | None = None,
    description: str | None = None,
    defaults: dict[str, Any] | None = None,
    loader_config: dict[str, Any] | None = None,
    enabled: bool = True,
    version: int | None = None,
    versions: list[dict[str, Any]] | None = None,
    sha256: str | None = None,
    overwrite: bool = False,
    registry_file: Path | str | None = None,
    models_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Register a model in registry/models.json."""
    if not name or not name.strip():
        raise ValueError("Model name must be non-empty")
    if framework not in SUPPORTED_FRAMEWORKS:
        raise ValueError(
            f"Unsupported framework '{framework}'. Supported: {', '.join(SUPPORTED_FRAMEWORKS)}"
        )
    if kind is not None:
        explicit_kind = resolve_model_kind(kind, framework=framework)
    else:
        explicit_kind = None
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be a boolean")
    if version is not None and isinstance(version, bool):
        raise ValueError("version must be an integer")

    resolved_models_dir = _resolve_models_dir(models_dir)
    relative_path = _resolve_relative_weights(weights, resolved_models_dir)
    normalized_labels = _normalize_labels(labels)
    cleaned_defaults = _clean_defaults(defaults)

    with registry_lock(registry_file):
        data = read_registry(registry_file=registry_file)
        existing_idx = next(
            (idx for idx, m in enumerate(data["models"]) if m.get("name") == name),
            None,
        )

        if existing_idx is not None and not overwrite:
            raise ValueError(f"Model already registered: {name}")

        now_iso = datetime.now(timezone.utc).isoformat()
        if existing_idx is not None:
            existing = data["models"][existing_idx]
            model_id = existing.get("id") or str(uuid.uuid4())
            created_at = existing.get("created_at") or now_iso
            updated_at: str | None = now_iso
            resolved_version = int(version) if version is not None else existing.get("version")
            resolved_versions = (
                [dict(v) for v in versions]
                if versions is not None
                else existing.get("versions")
            )
            resolved_sha256 = sha256 if sha256 is not None else existing.get("sha256")
            if explicit_kind is not None:
                resolved_kind = explicit_kind
            elif framework == "sam2":
                resolved_kind = "interactor"
            elif existing.get("kind") is not None:
                resolved_kind = resolve_model_kind(str(existing["kind"]), framework=framework)
            else:
                resolved_kind = "detector"
        else:
            model_id = str(uuid.uuid4())
            created_at = now_iso
            updated_at = None
            resolved_version = int(version) if version is not None else None
            resolved_versions = [dict(v) for v in versions] if versions is not None else None
            resolved_sha256 = sha256
            resolved_kind = (
                explicit_kind
                if explicit_kind is not None
                else resolve_model_kind(None, framework=framework)
            )

        model_info: dict[str, Any] = {
            "id": model_id,
            "name": name,
            "kind": resolved_kind,
            "framework": framework,
            "task": task,
            "weights": relative_path,
            "labels": normalized_labels,
            "enabled": enabled,
            "created_at": created_at,
        }
        if display_name is not None:
            model_info["display_name"] = display_name
        if description is not None:
            model_info["description"] = description
        if cleaned_defaults:
            model_info["defaults"] = cleaned_defaults
        if loader_config:
            model_info["loader_config"] = dict(loader_config)
        if resolved_version is not None:
            model_info["version"] = resolved_version
        if resolved_versions is not None:
            model_info["versions"] = resolved_versions
        if resolved_sha256 is not None:
            model_info["sha256"] = resolved_sha256
        if updated_at is not None:
            model_info["updated_at"] = updated_at

        if existing_idx is not None:
            if "code" in data["models"][existing_idx]:
                model_info["code"] = data["models"][existing_idx]["code"]
            data["models"][existing_idx] = model_info
        else:
            data["models"].append(model_info)
        _assign_model_codes(data["models"])

        write_registry(data, registry_file=registry_file)
        return model_info


def get_model(
    name: str,
    *,
    registry_file: Path | str | None = None,
) -> dict[str, Any]:
    """Retrieve a registered model by exact name."""
    data = read_registry(registry_file=registry_file)
    for model in data["models"]:
        if model.get("name") == name:
            return model
    raise KeyError(f"Model not found: {name}")


def list_models(
    *,
    registry_file: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Return all registered model records."""
    return read_registry(registry_file=registry_file)["models"]


def update_model(
    name: str,
    *,
    kind: Any = _UNSET,
    display_name: Any = _UNSET,
    description: Any = _UNSET,
    task: Any = _UNSET,
    framework: Any = _UNSET,
    weights: Any = _UNSET,
    labels: Any = _UNSET,
    defaults: Any = _UNSET,
    loader_config: Any = _UNSET,
    enabled: Any = _UNSET,
    version: Any = _UNSET,
    versions: Any = _UNSET,
    sha256: Any = _UNSET,
    registry_file: Path | str | None = None,
    models_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Update metadata fields on an existing registered model."""
    with registry_lock(registry_file):
        data = read_registry(registry_file=registry_file)
        target_idx = next(
            (idx for idx, m in enumerate(data["models"]) if m.get("name") == name),
            None,
        )
        if target_idx is None:
            raise KeyError(f"Model not found: {name}")

        record = dict(data["models"][target_idx])

        if kind is not _UNSET and kind is not None:
            record["kind"] = resolve_model_kind(kind, framework=record.get("framework"))

        if display_name is not _UNSET:
            if display_name is None:
                record.pop("display_name", None)
            else:
                record["display_name"] = str(display_name)

        if description is not _UNSET:
            if description is None:
                record.pop("description", None)
            else:
                record["description"] = str(description)

        if task is not _UNSET and task is not None:
            record["task"] = str(task)

        if framework is not _UNSET and framework is not None:
            if framework not in SUPPORTED_FRAMEWORKS:
                raise ValueError(
                    f"Unsupported framework '{framework}'. Supported: {', '.join(SUPPORTED_FRAMEWORKS)}"
                )
            record["framework"] = str(framework)

        if weights is not _UNSET and weights is not None:
            resolved_models_dir = _resolve_models_dir(models_dir)
            record["weights"] = _resolve_relative_weights(weights, resolved_models_dir)

        if labels is not _UNSET:
            record["labels"] = _normalize_labels(labels)

        if defaults is not _UNSET:
            if defaults is None:
                record.pop("defaults", None)
            else:
                merged_defaults = dict(record.get("defaults") or {})
                merged_defaults.update(_clean_defaults(defaults))
                if merged_defaults:
                    record["defaults"] = merged_defaults
                else:
                    record.pop("defaults", None)

        if loader_config is not _UNSET:
            if loader_config is None:
                record.pop("loader_config", None)
            else:
                merged_cfg = dict(record.get("loader_config") or {})
                merged_cfg.update(loader_config)
                if merged_cfg:
                    record["loader_config"] = merged_cfg
                else:
                    record.pop("loader_config", None)

        if enabled is not _UNSET:
            if not isinstance(enabled, bool):
                raise ValueError("enabled must be a boolean")
            record["enabled"] = enabled

        if version is not _UNSET:
            if version is None:
                record.pop("version", None)
            else:
                if isinstance(version, bool):
                    raise ValueError("version must be an integer")
                record["version"] = int(version)

        if versions is not _UNSET:
            if versions is None:
                record.pop("versions", None)
            else:
                if not isinstance(versions, list):
                    raise ValueError("versions must be a list")
                record["versions"] = [dict(v) for v in versions]

        if sha256 is not _UNSET:
            if sha256 is None:
                record.pop("sha256", None)
            else:
                record["sha256"] = str(sha256)

        record["updated_at"] = datetime.now(timezone.utc).isoformat()
        data["models"][target_idx] = record
        write_registry(data, registry_file=registry_file)
        return record


def unregister_model(
    name: str,
    *,
    delete_weights: bool = False,
    move_to_trash: bool = False,
    registry_file: Path | str | None = None,
    models_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Remove a model from the registry without deleting weights unless requested."""
    with registry_lock(registry_file):
        data = read_registry(registry_file=registry_file)
        target_idx = next(
            (idx for idx, m in enumerate(data["models"]) if m.get("name") == name),
            None,
        )
        if target_idx is None:
            raise KeyError(f"Model not found: {name}")

        removed = data["models"].pop(target_idx)
        write_registry(data, registry_file=registry_file)

    if delete_weights and removed.get("weights"):
        resolved_models_dir = _resolve_models_dir(models_dir).resolve()
        candidate = (resolved_models_dir / removed["weights"]).resolve()
        try:
            candidate.relative_to(resolved_models_dir)
        except ValueError:
            pass
        else:
            if candidate.is_file():
                if move_to_trash:
                    trash_dir = resolved_models_dir / ".trash"
                    trash_dir.mkdir(parents=True, exist_ok=True)
                    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                    trash_target = trash_dir / f"{ts}_{uuid.uuid4().hex[:8]}_{candidate.name}"
                    candidate.replace(trash_target)
                else:
                    candidate.unlink()

    return removed


def get_model_defaults(model_info: dict[str, Any]) -> dict[str, Any]:
    """Return effective inference defaults without mutating model_info."""
    merged = dict(DEFAULT_INFERENCE_PARAMS)
    has_defaults_imgsz = False
    raw_defaults = model_info.get("defaults")
    if isinstance(raw_defaults, dict):
        for key in ("conf", "iou", "imgsz", "device"):
            if key in raw_defaults and raw_defaults[key] is not None:
                if key == "imgsz":
                    merged["imgsz"] = normalize_imgsz(raw_defaults["imgsz"])
                    has_defaults_imgsz = True
                else:
                    merged[key] = raw_defaults[key]

    # Fallback if user placed top-level "imgsz" directly on the model record
    if not has_defaults_imgsz and model_info.get("imgsz") is not None:
        merged["imgsz"] = normalize_imgsz(model_info["imgsz"])
    return merged


def validate_model_record(
    model_info: dict[str, Any],
    *,
    models_dir: Path | str | None = None,
) -> list[str]:
    """Validate a registry record and its weights path, returning error messages."""
    errors: list[str] = []
    required = ("id", "name", "framework", "task", "weights", "labels")
    for field in required:
        if field not in model_info or model_info[field] in (None, ""):
            if field == "labels" and model_info.get("labels") == {}:
                continue
            errors.append(f"Missing required field: '{field}'")

    framework = model_info.get("framework")
    if framework and framework not in SUPPORTED_FRAMEWORKS:
        errors.append(
            f"Unsupported framework '{framework}' (expected one of {SUPPORTED_FRAMEWORKS})"
        )

    kind = model_info.get("kind")
    if kind is not None and kind not in SUPPORTED_KINDS:
        errors.append(
            f"Unsupported kind '{kind}' (expected one of {SUPPORTED_KINDS})"
        )

    labels = model_info.get("labels")
    if labels is not None and not isinstance(labels, dict):
        errors.append("'labels' must be a JSON object mapping class_id -> class_name")

    raw_defaults = model_info.get("defaults")
    if raw_defaults is not None:
        if not isinstance(raw_defaults, dict):
            errors.append("'defaults' must be a JSON object")
        else:
            if raw_defaults.get("imgsz") is not None:
                try:
                    normalize_imgsz(raw_defaults["imgsz"])
                except ValueError as exc:
                    errors.append(f"Invalid defaults.imgsz: {exc}")
            for prob_key in ("conf", "iou"):
                if raw_defaults.get(prob_key) is not None:
                    try:
                        val = float(raw_defaults[prob_key])
                    except (TypeError, ValueError):
                        errors.append(f"defaults.{prob_key} must be a number in [0.0, 1.0]")
                    else:
                        if not (0.0 <= val <= 1.0):
                            errors.append(f"defaults.{prob_key} must be in [0.0, 1.0], got {val}")

    if model_info.get("imgsz") is not None:
        try:
            normalize_imgsz(model_info["imgsz"])
        except ValueError as exc:
            errors.append(f"Invalid imgsz: {exc}")

    weights = model_info.get("weights")
    if weights:
        resolved_models_dir = _resolve_models_dir(models_dir).resolve()
        weights_path = (resolved_models_dir / str(weights)).resolve()
        try:
            weights_path.relative_to(resolved_models_dir)
        except ValueError:
            errors.append(
                f"Weights path '{weights}' escapes centralized models dir '{resolved_models_dir}'"
            )
        else:
            if not weights_path.is_file():
                errors.append(f"Weights file missing: {weights_path}")

    return errors


def parse_labels_spec(raw: str) -> dict[str, str]:
    """Parse labels from a comma-separated string, JSON file, or TXT file."""
    text = raw.strip()
    if not text:
        return {}

    path = Path(text)
    if path.is_file():
        suffix = path.suffix.lower()
        content = path.read_text(encoding="utf-8")
        if suffix == ".json":
            parsed = json.loads(content)
            if isinstance(parsed, (list, dict)):
                return _normalize_labels(parsed)
            raise ValueError(f"JSON labels file must contain list or dict: {path}")
        lines = [line.strip() for line in content.splitlines() if line.strip()]
        return {str(idx): name for idx, name in enumerate(lines)}

    if text.startswith("{") or text.startswith("["):
        parsed = json.loads(text)
        return _normalize_labels(parsed)

    parts = [part.strip() for part in text.split(",") if part.strip()]
    return {str(idx): name for idx, name in enumerate(parts)}
