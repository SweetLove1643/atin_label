"""Shared model naming, upload filename validation, and path-safety helpers."""

from __future__ import annotations

import re
import shutil
import unicodedata
import uuid
from pathlib import Path

from registry.manager import (
    KNOWN_WEIGHT_EXTENSIONS,
    SUPPORTED_FRAMEWORKS,
    ImgSize,
)

MODEL_NAME_PATTERN = re.compile(
    r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*_model_[a-z][a-z0-9]*_[a-z][a-z0-9]*(?:_[a-z0-9]+)*$"
)
SAFE_MODEL_NAME_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$")
SAFE_UPLOAD_ID_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")
RECOMMENDED_MAX_NAME_LEN = 55


def slugify_token(raw: str, *, allow_underscore: bool = True) -> str:
    """Normalize a Vietnamese/Unicode string into a lowercase ASCII identifier token."""
    text = str(raw).replace("đ", "d").replace("Đ", "d")
    normalized = unicodedata.normalize("NFKD", text)
    ascii_only = normalized.encode("ascii", "ignore").decode("ascii").lower()
    if allow_underscore:
        return re.sub(r"[^a-z0-9]+", "_", ascii_only).strip("_")
    return re.sub(r"[^a-z0-9]+", "", ascii_only)


def validate_safe_model_name(name: str) -> tuple[bool, str]:
    """Validate that a model name is safe against path traversal and invalid characters."""
    if not isinstance(name, str) or not name:
        return False, "Model name must be a non-empty string"
    if "\x00" in name or "/" in name or "\\" in name or ".." in name:
        return False, f"Invalid model name '{name}': path traversal or separator characters are not allowed"
    if name.startswith(".") or any(ch.isspace() for ch in name):
        return False, f"Invalid model name '{name}': cannot start with '.' or contain whitespace"
    if not SAFE_MODEL_NAME_PATTERN.fullmatch(name):
        return (
            False,
            f"Invalid model name '{name}': allowed characters are A-Z, a-z, 0-9, '_', '-', '.' (max 128 chars)",
        )
    return True, ""


def validate_standard_model_name(name: str) -> tuple[bool, str]:
    """Validate a model name against `<project>_model_<arch>_<purpose>`."""
    if not isinstance(name, str) or not MODEL_NAME_PATTERN.fullmatch(name):
        return (
            False,
            f"Ten model '{name}' chua dung quy chuan "
            "'<ten_du_an>_model_<loai_model>_<chuc_nang>' "
            "(chi dung chu thuong a-z, so 0-9, dau gach duoi '_', khong dau cach/dau '-'). "
            "Vi du: atin_model_yolo26_person_detection hoac kho_model_yolov8seg_box_seg. "
            "Hoac dung --project / --arch / --purpose de tu dong tao ten chuan "
            "(hoac --allow-custom-name neu muon giu ten cu).",
        )
    return True, ""


def validate_model_name(name: str, *, allow_custom_name: bool = False) -> tuple[bool, str]:
    """Validate both path safety and (unless allow_custom_name=True) standard naming."""
    ok, reason = validate_safe_model_name(name)
    if not ok:
        return False, reason
    if not allow_custom_name:
        return validate_standard_model_name(name)
    return True, ""


def build_standard_model_name(
    project: str,
    arch: str,
    purpose: str,
) -> str:
    """Build `<project>_model_<arch>_<purpose>` and validate it."""
    proj_tok = slugify_token(project, allow_underscore=True)
    arch_tok = slugify_token(arch, allow_underscore=False)
    purp_tok = slugify_token(purpose, allow_underscore=True)

    if not proj_tok or not proj_tok[0].isalpha():
        raise ValueError(f"Project token '{project}' -> '{proj_tok}' must start with a letter a-z")
    if not arch_tok or not arch_tok[0].isalpha():
        raise ValueError(f"Arch token '{arch}' -> '{arch_tok}' must start with a letter a-z")
    if not purp_tok or not purp_tok[0].isalpha():
        raise ValueError(f"Purpose token '{purpose}' -> '{purp_tok}' must start with a letter a-z")

    name = f"{proj_tok}_model_{arch_tok}_{purp_tok}"
    ok, reason = validate_standard_model_name(name)
    if not ok:
        raise ValueError(reason)
    return name


def validate_upload_id(upload_id: str) -> str:
    """Validate a staging upload_id against traversal and unsafe characters."""
    if not isinstance(upload_id, str) or not upload_id:
        raise ValueError("upload_id must be a non-empty string")
    if "\x00" in upload_id or "/" in upload_id or "\\" in upload_id or ".." in upload_id:
        raise ValueError(f"Invalid upload_id '{upload_id}': path traversal is not allowed")
    if not SAFE_UPLOAD_ID_PATTERN.fullmatch(upload_id):
        raise ValueError(f"Invalid upload_id '{upload_id}'")
    return upload_id


def validate_upload_filename(filename: str) -> tuple[str, str]:
    """Validate an uploaded weight filename and return (basename, lowercase_extension)."""
    if not isinstance(filename, str) or not filename.strip():
        raise ValueError("Upload filename must be a non-empty string")
    if "\x00" in filename or "/" in filename or "\\" in filename or ".." in filename:
        raise ValueError(
            f"Invalid upload filename '{filename}': path separators and '..' are not allowed"
        )
    cleaned = filename.strip()
    if Path(cleaned).name != cleaned or cleaned.startswith("."):
        raise ValueError(f"Invalid upload filename '{filename}'")
    ext = Path(cleaned).suffix.lower()
    if ext not in KNOWN_WEIGHT_EXTENSIONS:
        raise ValueError(
            f"Unsupported weight extension '{Path(cleaned).suffix or ''}'. "
            f"Supported: {', '.join(KNOWN_WEIGHT_EXTENSIONS)}"
        )
    return cleaned, ext


def ensure_within_dir(base_dir: Path, target_path: Path) -> Path:
    """Resolve target_path and verify it stays strictly inside base_dir."""
    base_resolved = base_dir.resolve()
    target_resolved = target_path.resolve()
    try:
        target_resolved.relative_to(base_resolved)
    except ValueError as exc:
        raise ValueError(
            f"Path '{target_path}' escapes base directory '{base_resolved}'"
        ) from exc
    return target_resolved


def infer_framework_from_path(weights_path: Path) -> str:
    """Infer Model Hub framework from weight file extension."""
    ext = Path(weights_path).suffix.lower()
    if ext == ".pt":
        return "ultralytics"
    if ext == ".onnx":
        return "onnx"
    if ext in (".pth", ".ts", ".torchscript"):
        return "pytorch"
    raise ValueError(
        f"Cannot infer framework from extension '{Path(weights_path).suffix}'. "
        f"Pass framework ({', '.join(SUPPORTED_FRAMEWORKS)}) explicitly."
    )


def format_imgsz_arg(imgsz: ImgSize) -> str:
    """Format normalized imgsz into CLI string ('1280' or '736x1280')."""
    if isinstance(imgsz, list):
        return f"{imgsz[0]}x{imgsz[1]}"
    return str(imgsz)


def copy_or_move_weight(
    src: Path,
    dst: Path,
    *,
    move: bool = False,
    overwrite: bool = False,
) -> tuple[str, bool]:
    """Atomically copy (or move) a weight file into centralized `models/`."""
    src_resolved = src.expanduser().resolve()
    dst_resolved = dst.expanduser().resolve()

    if not src_resolved.is_file():
        raise FileNotFoundError(f"Weight file not found: {src_resolved}")
    if src_resolved.suffix.lower() not in KNOWN_WEIGHT_EXTENSIONS:
        raise ValueError(
            f"Unsupported weight extension '{src_resolved.suffix}'. "
            f"Supported: {', '.join(KNOWN_WEIGHT_EXTENSIONS)}"
        )

    if src_resolved == dst_resolved:
        return "in_place", True

    existed_before = dst_resolved.exists()
    if existed_before and not overwrite:
        raise FileExistsError(
            f"Destination weight already exists: {dst_resolved}. "
            "Pass --overwrite to replace it or choose another --purpose."
        )

    dst_resolved.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dst_resolved.with_name(f".{dst_resolved.name}.{uuid.uuid4().hex}.tmp")
    try:
        shutil.copy2(src_resolved, tmp_path)
        tmp_path.replace(dst_resolved)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise

    if move:
        src_resolved.unlink()
        return "moved", existed_before
    return "copied", existed_before
