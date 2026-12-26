"""Unit tests for service.logging_config."""

from __future__ import annotations

import logging
from pathlib import Path

from service.logging_config import setup_logging, truncate_sensitive_value


def _cleanup_managed_handlers():
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, "_model_hub_managed", False):
            root.removeHandler(handler)
            try:
                handler.close()
            except Exception:
                pass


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
