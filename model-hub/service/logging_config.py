"""Centralized console + rotating file logging setup for Model Hub."""

from __future__ import annotations

import logging
import os
import re
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LOG_DIR = ROOT / "logs"

_LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
_ACCESS_LOG_RE = re.compile(
    r'"(?P<method>[A-Z]+)\s+(?P<path>\S+)\s+HTTP/[^"]+"\s+(?P<status>\d{3})\b'
)


def should_log_http_request(method: str, path: str, status_code: int) -> bool:
    """Return False for successful GET /health requests; True for failed ones and all other requests."""
    clean_path = path.split("?", 1)[0]
    if method.upper() == "GET" and clean_path == "/health" and 200 <= int(status_code) < 300:
        return False
    return True


class HealthCheckAccessFilter(logging.Filter):
    """Suppress uvicorn.access log records for successful GET /health requests."""

    _model_hub_managed = True

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 5:
            method, path, status = args[1], args[2], args[4]
            if isinstance(method, str) and isinstance(path, str):
                try:
                    return should_log_http_request(method, path, int(status))
                except (TypeError, ValueError):
                    pass

        try:
            message = record.getMessage()
        except Exception:
            return True
        match = _ACCESS_LOG_RE.search(message)
        if match:
            return should_log_http_request(
                match.group("method"),
                match.group("path"),
                int(match.group("status")),
            )
        return True


def setup_logging(
    *,
    log_dir: Path | str | None = None,
    log_file: str = "model-hub.log",
    error_log_file: str | None = "model-hub-error.log",
    level: str | None = None,
    max_bytes: int = 10 * 1024 * 1024,
    backup_count: int = 5,
) -> dict[str, Path]:
    """Configure stdout and rotating file handlers idempotently."""
    raw_dir = log_dir if log_dir is not None else os.getenv("MODEL_HUB_LOG_DIR")
    resolved_dir = Path(raw_dir).expanduser().resolve() if raw_dir else DEFAULT_LOG_DIR
    resolved_dir.mkdir(parents=True, exist_ok=True)

    raw_level = (level or os.getenv("MODEL_HUB_LOG_LEVEL") or "INFO").strip().upper()
    numeric_level = getattr(logging, raw_level, logging.INFO)

    formatter = logging.Formatter(_LOG_FORMAT, datefmt=_DATE_FORMAT)
    root_logger = logging.getLogger()
    root_logger.setLevel(numeric_level)

    # Remove previously attached Model Hub handlers so repeated calls don't duplicate lines
    for existing in list(root_logger.handlers):
        if getattr(existing, "_model_hub_managed", False):
            root_logger.removeHandler(existing)
            try:
                existing.close()
            except Exception:
                pass

    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setLevel(numeric_level)
    stream_handler.setFormatter(formatter)
    stream_handler._model_hub_managed = True  # type: ignore[attr-defined]
    root_logger.addHandler(stream_handler)

    main_log_path = resolved_dir / log_file
    file_handler = RotatingFileHandler(
        main_log_path,
        maxBytes=int(max_bytes),
        backupCount=int(backup_count),
        encoding="utf-8",
    )
    file_handler.setLevel(numeric_level)
    file_handler.setFormatter(formatter)
    file_handler._model_hub_managed = True  # type: ignore[attr-defined]
    root_logger.addHandler(file_handler)

    result: dict[str, Path] = {
        "log_dir": resolved_dir,
        "log_file": main_log_path,
    }

    if error_log_file:
        err_log_path = resolved_dir / error_log_file
        err_handler = RotatingFileHandler(
            err_log_path,
            maxBytes=int(max_bytes),
            backupCount=int(backup_count),
            encoding="utf-8",
        )
        err_handler.setLevel(logging.ERROR)
        err_handler.setFormatter(formatter)
        err_handler._model_hub_managed = True  # type: ignore[attr-defined]
        root_logger.addHandler(err_handler)
        result["error_log_file"] = err_log_path

    # Route uvicorn loggers cleanly through root handlers without duplicate lines
    for uv_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uv_logger = logging.getLogger(uv_name)
        uv_logger.handlers.clear()
        uv_logger.propagate = True
        uv_logger.setLevel(numeric_level)

    access_logger = logging.getLogger("uvicorn.access")
    for existing_filter in list(access_logger.filters):
        if getattr(existing_filter, "_model_hub_managed", False):
            access_logger.removeFilter(existing_filter)
    access_logger.addFilter(HealthCheckAccessFilter())

    return result


def truncate_sensitive_value(obj: Any, max_len: int = 120) -> Any:
    """Recursively truncate long strings (e.g. base64 image payloads) for safe logging."""
    if isinstance(obj, str):
        if len(obj) <= max_len:
            return obj
        return f"{obj[:max_len]}... <truncated len={len(obj)}>"
    if isinstance(obj, bytes):
        return f"<bytes len={len(obj)}>"
    if isinstance(obj, dict):
        return {k: truncate_sensitive_value(v, max_len=max_len) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [truncate_sensitive_value(item, max_len=max_len) for item in obj]
    return obj
