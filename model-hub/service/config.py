"""Pure-stdlib configuration and .env loader for Model Hub and host CLI scripts."""

from __future__ import annotations

import math
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ENV_FILE = ROOT / ".env"

DEFAULT_HUB_HOST = "0.0.0.0"
DEFAULT_SERVER_HOST = "192.168.1.183"
DEFAULT_HUB_PORT = 8081
DEFAULT_CONTAINER_NAME = "cvat_model_hub"
DEFAULT_MAX_MODELS = 2
DEFAULT_IDLE_UNLOAD_SECONDS = 600
DEFAULT_VRAM_FRACTION = 0.4
DEFAULT_LOG_LEVEL = "INFO"
DEFAULT_MAX_UPLOAD_MB = 1024.0
DEFAULT_STAGING_TTL_SECONDS = 86400.0
DEFAULT_INSPECT_TIMEOUT_SECONDS = 120.0
DEFAULT_INSPECT_MEMORY_MB = 2048
DEFAULT_MAX_MODEL_VERSIONS = 3

DEFAULT_CVAT_URL = "http://192.168.1.183:8080"
DEFAULT_CVAT_NETWORK = "cvat_cvat"
DEFAULT_NUCLIO_PROJECT = "cvat"
DEFAULT_NUCLIO_RUNTIME = "python:3.11"
DEFAULT_NUCLIO_BASE_IMAGE = "python:3.11-slim"
DEFAULT_NUCLIO_TIMEOUT = 120
DEFAULT_NUCLIO_MAX_WORKERS = 2
DEFAULT_NUCLIO_MAX_BODY_BYTES = 33554432
DEFAULT_NUCLIO_BIN = "nuctl"


def parse_env_lines(text: str) -> dict[str, str]:
    """Parse .env file lines without third-party dependencies."""
    parsed: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue

        key, raw_val = line.split("=", 1)
        key = key.strip()
        if not key:
            continue

        val = raw_val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        else:
            for marker in (" #", "\t#"):
                if marker in val:
                    val = val.split(marker, 1)[0].rstrip()
        parsed[key] = val
    return parsed


def load_env_file(
    env_file: Path | str | None = None,
    *,
    override: bool = False,
) -> dict[str, str]:
    """Load key=value pairs from .env into os.environ (shell env takes precedence unless override=True)."""
    target = Path(env_file) if env_file is not None else DEFAULT_ENV_FILE
    if not target.is_file():
        return {}
    parsed = parse_env_lines(target.read_text(encoding="utf-8"))
    for key, value in parsed.items():
        if override or key not in os.environ:
            os.environ[key] = value
    return parsed


def get_env_str(key: str, default: str = "") -> str:
    """Return stripped non-empty env value, or default if missing/blank."""
    raw = os.getenv(key)
    if raw is None:
        return default
    stripped = raw.strip()
    return stripped if stripped else default


def get_env_optional_str(key: str, default: str | None = None) -> str | None:
    """Return stripped non-empty env value, or default (can be None) if missing/blank."""
    raw = os.getenv(key)
    if raw is None:
        return default
    stripped = raw.strip()
    return stripped if stripped else default


def get_env_int(key: str, default: int) -> int:
    """Parse non-empty env var as int; raise clear ValueError on invalid value."""
    raw = os.getenv(key)
    if raw is None or not raw.strip():
        return int(default)
    try:
        return int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"Environment variable '{key}' must be an integer, got {raw!r}") from exc


def get_env_float(key: str, default: float) -> float:
    """Parse non-empty env var as finite float; raise clear ValueError on invalid value."""
    raw = os.getenv(key)
    if raw is None or not raw.strip():
        return float(default)
    try:
        value = float(raw.strip())
    except ValueError as exc:
        raise ValueError(f"Environment variable '{key}' must be a number, got {raw!r}") from exc
    if not math.isfinite(value):
        raise ValueError(f"Environment variable '{key}' must be a finite number, got {raw!r}")
    return value


def get_env_bool(key: str, default: bool = False) -> bool:
    """Parse non-empty env var as bool; raise clear ValueError on invalid value."""
    raw = os.getenv(key)
    if raw is None or not raw.strip():
        return bool(default)
    normalized = raw.strip().lower()
    if normalized in ("1", "true", "yes", "on"):
        return True
    if normalized in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"Environment variable '{key}' must be a boolean, got {raw!r}")
