"""Unit tests for service.logging_config."""

from __future__ import annotations

import logging
from pathlib import Path

from service.logging_config import setup_logging, should_log_http_request, truncate_sensitive_value


def _cleanup_managed_handlers():
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, "_model_hub_managed", False):
            root.removeHandler(handler)
            try:
                handler.close()
            except Exception:
                pass
    access_logger = logging.getLogger("uvicorn.access")
    for log_filter in list(access_logger.filters):
        if getattr(log_filter, "_model_hub_managed", False):
            access_logger.removeFilter(log_filter)


def test_setup_logging_creates_main_and_error_logs_idempotently(tmp_path: Path):
    try:
        paths = setup_logging(log_dir=tmp_path, level="INFO")
        assert paths["log_file"] == tmp_path / "model-hub.log"
        assert paths["error_log_file"] == tmp_path / "model-hub-error.log"

        # Calling setup_logging again must not duplicate handlers/lines
        setup_logging(log_dir=tmp_path, level="INFO")

        test_logger = logging.getLogger("tests.sample_logger")
        test_logger.info("normal info message")
        try:
            raise RuntimeError("boom-error")
        except RuntimeError:
            test_logger.exception("caught failure")

        # Flush handlers
        for h in logging.getLogger().handlers:
            h.flush()

        main_text = paths["log_file"].read_text(encoding="utf-8")
        err_text = paths["error_log_file"].read_text(encoding="utf-8")

        assert main_text.count("normal info message") == 1
        assert main_text.count("caught failure") == 1
        assert "RuntimeError: boom-error" in main_text

        assert "normal info message" not in err_text
        assert err_text.count("caught failure") == 1
        assert "RuntimeError: boom-error" in err_text
    finally:
        _cleanup_managed_handlers()


def test_truncate_sensitive_value():
    payload = {
        "image": "A" * 500,
        "nested": [{"msg": "short"}, {"b64": "B" * 300}],
    }
    truncated = truncate_sensitive_value(payload, max_len=50)
    assert "<truncated len=500>" in truncated["image"]
    assert truncated["nested"][0]["msg"] == "short"
    assert "<truncated len=300>" in truncated["nested"][1]["b64"]


def test_should_log_http_request_filters_only_successful_get_health():
    assert should_log_http_request("GET", "/health", 200) is False
    assert should_log_http_request("get", "/health", 204) is False
    assert should_log_http_request("GET", "/health?probe=1", 200) is False

    assert should_log_http_request("GET", "/health", 400) is True
    assert should_log_http_request("GET", "/health", 500) is True
    assert should_log_http_request("GET", "/health", 503) is True
    assert should_log_http_request("POST", "/health", 200) is True
    assert should_log_http_request("POST", "/health", 405) is True
    assert should_log_http_request("HEAD", "/health", 200) is True
    assert should_log_http_request("GET", "/healthz", 200) is True
    assert should_log_http_request("GET", "/v1/models", 200) is True


def test_setup_logging_suppresses_successful_uvicorn_health_access_logs(tmp_path: Path):
    try:
        paths = setup_logging(log_dir=tmp_path, level="INFO")
        setup_logging(log_dir=tmp_path, level="INFO")

        access_logger = logging.getLogger("uvicorn.access")
        managed_filters = [
            f for f in access_logger.filters if getattr(f, "_model_hub_managed", False)
        ]
        assert len(managed_filters) == 1

        access_logger.info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:1111", "GET", "/health", "1.1", 200)
        access_logger.info('127.0.0.1:2222 - "GET /health HTTP/1.1" 200')
        access_logger.info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:3333", "GET", "/health", "1.1", 503)
        access_logger.info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:4444", "POST", "/health", "1.1", 405)
        access_logger.info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:5555", "GET", "/v1/models", "1.1", 200)

        for handler in logging.getLogger().handlers:
            handler.flush()

        main_text = paths["log_file"].read_text(encoding="utf-8")
        assert "127.0.0.1:1111" not in main_text
        assert "127.0.0.1:2222" not in main_text
        assert "127.0.0.1:3333" in main_text and "503" in main_text
        assert "127.0.0.1:4444" in main_text and "POST /health" in main_text
        assert "127.0.0.1:5555" in main_text and "GET /v1/models" in main_text
    finally:
        _cleanup_managed_handlers()
