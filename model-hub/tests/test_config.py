"""Unit tests for service.config (.env parsing and typed env helpers)."""

from __future__ import annotations

from pathlib import Path

import pytest

from service.config import (
    get_env_int,
    get_env_optional_str,
    get_env_str,
    load_env_file,
    parse_env_lines,
)


def test_parse_env_lines_formats():
    text = """
# Comment line
   # Indented comment
MODEL_HUB_PORT=8081
export MODEL_HUB_API_KEY="abc=123==xyz"
MODEL_HUB_LABEL='person # not a comment'
MODEL_HUB_DEVICE=0 # inline comment
EMPTY_VAR=
INVALID_LINE_WITHOUT_EQUALS
"""
    parsed = parse_env_lines(text)
    assert parsed == {
        "MODEL_HUB_PORT": "8081",
        "MODEL_HUB_API_KEY": "abc=123==xyz",
        "MODEL_HUB_LABEL": "person # not a comment",
        "MODEL_HUB_DEVICE": "0",
        "EMPTY_VAR": "",
    }


def test_load_env_file_precedence_and_missing(tmp_path: Path, monkeypatch):
    missing = tmp_path / "does_not_exist.env"
    assert load_env_file(missing) == {}

    env_path = tmp_path / ".env"
    env_path.write_text("TEST_CFG_PORT=8085\nTEST_CFG_HOST=10.0.0.5\n", encoding="utf-8")

    monkeypatch.setenv("TEST_CFG_PORT", "9090")
    monkeypatch.delenv("TEST_CFG_HOST", raising=False)

    load_env_file(env_path, override=False)
    assert get_env_int("TEST_CFG_PORT", 8081) == 9090
    assert get_env_str("TEST_CFG_HOST", "localhost") == "10.0.0.5"

    load_env_file(env_path, override=True)
    assert get_env_int("TEST_CFG_PORT", 8081) == 8085


def test_env_getters_empty_and_invalid(monkeypatch):
    monkeypatch.setenv("TEST_EMPTY_STR", "   ")
    monkeypatch.setenv("TEST_BAD_INT", "not-a-number")

    assert get_env_str("TEST_EMPTY_STR", "fallback") == "fallback"
    assert get_env_optional_str("TEST_EMPTY_STR") is None
    assert get_env_int("TEST_EMPTY_STR", 8081) == 8081

    with pytest.raises(ValueError, match="TEST_BAD_INT"):
        get_env_int("TEST_BAD_INT", 8081)
