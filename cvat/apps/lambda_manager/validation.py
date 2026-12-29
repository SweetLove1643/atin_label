# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import re
from pathlib import Path

from django.core.exceptions import ValidationError
from rest_framework import status

SAFE_MODEL_NAME_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$")
SAFE_UPLOAD_ID_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")
SAFE_SHA256_PATTERN = re.compile(r"^[0-9a-fA-F]{64}$")
MAX_TEXT_PROMPTS = 10
MAX_TEXT_PROMPT_LENGTH = 64


def validate_safe_model_name(name: str) -> str:
    """Validate a model/function name against Model Hub path-safety rules."""
    if not isinstance(name, str) or not name:
        raise ValidationError("Model name must be a non-empty string", code=status.HTTP_400_BAD_REQUEST)
    if "\x00" in name or "/" in name or "\\" in name or ".." in name:
        raise ValidationError(
            f"Invalid model name '{name}': path traversal or separator characters are not allowed",
            code=status.HTTP_400_BAD_REQUEST,
        )
    if name.startswith(".") or any(ch.isspace() for ch in name):
        raise ValidationError(
            f"Invalid model name '{name}': cannot start with '.' or contain whitespace",
            code=status.HTTP_400_BAD_REQUEST,
        )
    if not SAFE_MODEL_NAME_PATTERN.fullmatch(name):
        raise ValidationError(
            f"Invalid model name '{name}': allowed characters are A-Z, a-z, 0-9, '_', '-', '.' (max 128 chars)",
            code=status.HTTP_400_BAD_REQUEST,
        )
    return name


def validate_upload_id(upload_id: str) -> str:
    """Validate a Model Hub staging upload_id against traversal and unsafe characters."""
    if not isinstance(upload_id, str) or not upload_id:
        raise ValidationError("upload_id must be a non-empty string", code=status.HTTP_400_BAD_REQUEST)
    if "\x00" in upload_id or "/" in upload_id or "\\" in upload_id or ".." in upload_id:
        raise ValidationError(
            f"Invalid upload_id '{upload_id}': path traversal is not allowed",
            code=status.HTTP_400_BAD_REQUEST,
        )
    if not SAFE_UPLOAD_ID_PATTERN.fullmatch(upload_id):
        raise ValidationError(
            f"Invalid upload_id '{upload_id}'",
            code=status.HTTP_400_BAD_REQUEST,
        )
    return upload_id


def validate_upload_filename(filename: str) -> str:
    """Validate an upload filename for path safety and HTTP header safety."""
    if not isinstance(filename, str) or not filename.strip():
        raise ValidationError(
            "Upload filename must be a non-empty string",
            code=status.HTTP_400_BAD_REQUEST,
        )
    if (
        "\x00" in filename
        or "\r" in filename
        or "\n" in filename
        or "/" in filename
        or "\\" in filename
        or ".." in filename
    ):
        raise ValidationError(
            f"Invalid upload filename '{filename}': path separators and '..' are not allowed",
            code=status.HTTP_400_BAD_REQUEST,
        )
    cleaned = filename.strip()
    if Path(cleaned).name != cleaned or cleaned.startswith("."):
        raise ValidationError(
            f"Invalid upload filename '{filename}'",
            code=status.HTTP_400_BAD_REQUEST,
        )
    return cleaned


def validate_sha256_hex(value: str) -> str:
    """Validate a SHA-256 hex digest string."""
    if not isinstance(value, str):
        raise ValidationError("expected_sha256 must be a string", code=status.HTTP_400_BAD_REQUEST)
    cleaned = value.strip()
    if not SAFE_SHA256_PATTERN.fullmatch(cleaned):
        raise ValidationError(
            "expected_sha256 must be a 64-character hexadecimal SHA-256 digest",
            code=status.HTTP_400_BAD_REQUEST,
        )
    return cleaned.lower()


def validate_text_prompts(prompts: object) -> list[str]:
    """Validate text prompts; return them stripped and without duplicates, in order."""

    def fail(message: str) -> ValidationError:
        return ValidationError(message, code=status.HTTP_400_BAD_REQUEST)

    if not isinstance(prompts, list) or not prompts:
        raise fail("text_prompts must be a non-empty list of strings")
    if len(prompts) > MAX_TEXT_PROMPTS:
        raise fail(f"text_prompts must contain at most {MAX_TEXT_PROMPTS} items")

    result: list[str] = []
    for prompt in prompts:
        if not isinstance(prompt, str) or not prompt.strip():
            raise fail("text_prompts must contain non-empty strings")
        cleaned = prompt.strip()
        if len(cleaned) > MAX_TEXT_PROMPT_LENGTH:
            raise fail(f"Each text prompt must be at most {MAX_TEXT_PROMPT_LENGTH} characters long")
        if cleaned not in result:
            result.append(cleaned)
    return result
