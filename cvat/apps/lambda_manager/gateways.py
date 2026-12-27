# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import base64
import threading
import urllib.parse
from typing import Any

import requests
from django.conf import settings
from django.core.exceptions import ValidationError
from requests.adapters import HTTPAdapter
from rest_framework import status

from cvat.apps.engine.log import ServerLogManager
from cvat.apps.lambda_manager.models import FunctionKind
from cvat.utils.http import make_requests_session

slogger = ServerLogManager(__name__)

_SESSION_LOCAL = threading.local()
_VALID_OUTPUT_TYPES = frozenset({"auto", "rectangle", "polygon"})
_MIME_EXTENSION_MAP = {
    "image/jpeg": ("frame.jpg", "image/jpeg"),
    "image/jpg": ("frame.jpg", "image/jpeg"),
    "image/png": ("frame.png", "image/png"),
    "image/webp": ("frame.webp", "image/webp"),
    "image/bmp": ("frame.bmp", "image/bmp"),
    "image/tiff": ("frame.tiff", "image/tiff"),
}


class InvalidFunctionMetadataError(Exception):
    pass


class AIEngineAuthError(requests.RequestException):
    """Raised when the AI engine rejects authentication (HTTP 401/403)."""


def sanitize_error_message(message: str, api_key: str) -> str:
    """Redact AI engine API key (raw or URL-encoded) from strings."""
    if not message or not api_key:
        return message
    sanitized = message.replace(api_key, "[REDACTED]")
    quoted_key = urllib.parse.quote(api_key, safe="")
    if quoted_key:
        sanitized = sanitized.replace(quoted_key, "[REDACTED]")
    return sanitized


def _extract_error_detail(response: requests.Response) -> str:
    detail = ""
    try:
        body = response.json()
    except ValueError:
        body = None

    if isinstance(body, dict):
        raw_detail = body.get("detail") or body.get("error") or body.get("message")
        if raw_detail is not None:
            detail = str(raw_detail)
    elif body is not None:
        detail = str(body)

    if not detail:
        detail = getattr(response, "text", "") or ""

    detail = detail.strip()
    if len(detail) > 500:
        detail = detail[:500] + "..."
    return detail


def _guess_image_file_meta(raw_bytes: bytes, mime: str | None = None) -> tuple[str, str]:
    if raw_bytes.startswith(b"\xff\xd8\xff"):
        return "frame.jpg", "image/jpeg"
    if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "frame.png", "image/png"
    if len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
        return "frame.webp", "image/webp"
    if raw_bytes.startswith(b"BM"):
        return "frame.bmp", "image/bmp"
    if raw_bytes[:4] in (b"II*\x00", b"MM\x00*"):
        return "frame.tiff", "image/tiff"

    if mime:
        normalized = mime.split(";", 1)[0].strip().lower()
        if normalized in _MIME_EXTENSION_MAP:
            return _MIME_EXTENSION_MAP[normalized]
        return "frame.bin", normalized

    return "frame.bin", "application/octet-stream"


def _get_thread_session() -> requests.Session:
    session = getattr(_SESSION_LOCAL, "session", None)
    if session is None:
        session = make_requests_session()
        adapter = HTTPAdapter(pool_connections=16, pool_maxsize=16)
        session.mount("http://", adapter)
        session.mount("https://", adapter)
        _SESSION_LOCAL.session = session
    return session


def reset_sessions() -> None:
    """Close and clear the current thread's cached AI engine HTTP session."""
    session = getattr(_SESSION_LOCAL, "session", None)
    if session is not None:
        try:
            session.close()
        finally:
            delattr(_SESSION_LOCAL, "session")


class AIEngineGateway:
    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        connect_timeout: float | None = None,
        read_timeout: float | None = None,
        list_timeout: float | None = None,
        session: requests.Session | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/") if base_url is not None else None
        self._api_key = api_key
        self._connect_timeout = connect_timeout
        self._read_timeout = read_timeout
        self._list_timeout = list_timeout
        self._session = session

    @property
    def base_url(self) -> str:
        raw = self._base_url if self._base_url is not None else getattr(settings, "AI_ENGINE_URL", "")
        return str(raw).strip().rstrip("/")

    @property
    def connect_timeout(self) -> float:
        raw = (
            self._connect_timeout
            if self._connect_timeout is not None
            else getattr(settings, "AI_ENGINE_CONNECT_TIMEOUT", 5.0)
        )
        return float(raw)

    @property
    def read_timeout(self) -> float:
        raw = (
            self._read_timeout
            if self._read_timeout is not None
            else getattr(settings, "AI_ENGINE_READ_TIMEOUT", 120.0)
        )
        return float(raw)

    @property
    def list_timeout(self) -> float:
        raw = (
            self._list_timeout
            if self._list_timeout is not None
            else getattr(settings, "AI_ENGINE_LIST_TIMEOUT", 10.0)
        )
        return float(raw)

    @property
    def _metadata_timeout(self) -> tuple[float, float]:
        # Every page asks for the model list, so an unreachable engine must be noticed quickly.
        return min(self.connect_timeout, 2.0), self.list_timeout

    def _get_api_key(self) -> str:
        raw = self._api_key if self._api_key is not None else getattr(settings, "AI_ENGINE_API_KEY", "")
        return str(raw).strip()

    def __repr__(self) -> str:
        return f"AIEngineGateway(base_url={self.base_url!r})"

    def __getstate__(self) -> dict[str, Any]:
        # Never persist API keys or open sockets inside RQ job payloads in Redis.
        return {
            "_base_url": self._base_url,
            "_connect_timeout": self._connect_timeout,
            "_read_timeout": self._read_timeout,
            "_list_timeout": self._list_timeout,
        }

    def __setstate__(self, state: dict[str, Any]) -> None:
        self._base_url = state.get("_base_url")
        self._api_key = None
        self._connect_timeout = state.get("_connect_timeout")
        self._read_timeout = state.get("_read_timeout")
        self._list_timeout = state.get("_list_timeout")
        self._session = None

    def _get_session(self) -> requests.Session:
        return self._session if self._session is not None else _get_thread_session()

    def _headers(self, api_key: str) -> dict[str, str]:
        return {"X-API-Key": api_key} if api_key else {}

    def _request(
        self,
        method: str,
        path: str,
        *,
        timeout: tuple[float, float],
        params: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
        json_body: Any = None,
    ) -> Any:
        base_url = self.base_url
        if not base_url:
            raise requests.ConnectionError("AI_ENGINE_URL is not configured")

        api_key = self._get_api_key()
        url = f"{base_url}{path}"

        try:
            response = self._get_session().request(
                method,
                url,
                headers=self._headers(api_key),
                params=params,
                files=files,
                json=json_body,
                timeout=timeout,
            )
        except requests.Timeout:
            raise requests.Timeout(
                sanitize_error_message(
                    f"AI engine request timed out after {timeout[1]:g}s", api_key
                )
            ) from None
        except requests.ConnectionError:
            raise requests.ConnectionError(
                sanitize_error_message(f"AI engine is unavailable at {base_url}", api_key)
            ) from None
        except requests.exceptions.ChunkedEncodingError as exc:
            raise requests.exceptions.ChunkedEncodingError(
                sanitize_error_message(f"AI engine response interrupted: {exc}", api_key)
            ) from None
        except requests.RequestException as exc:
            raise requests.RequestException(
                sanitize_error_message(f"AI engine request failed: {exc}", api_key)
            ) from None

        if response.status_code in (401, 403):
            slogger.glob.warning(
                "AI engine rejected authentication on %s %s (HTTP %s); check AI_ENGINE_API_KEY",
                method,
                path,
                response.status_code,
            )
            raise AIEngineAuthError(
                "AI engine authentication failed; check AI_ENGINE_API_KEY configuration",
                response=response,
            )

        if response.status_code >= 400:
            detail = sanitize_error_message(_extract_error_detail(response), api_key)
            msg = f"AI engine returned HTTP {response.status_code}"
            if detail:
                msg = f"{msg}: {detail}"
            raise requests.HTTPError(msg, response=response)

        try:
            return response.json()
        except ValueError:
            raise requests.RequestException("AI engine returned invalid JSON response") from None

    def list(self):
        data = self._request(
            "GET",
            "/v1/functions",
            timeout=self._metadata_timeout,
        )
        if isinstance(data, dict):
            items = data.get("functions")
            if not isinstance(items, list):
                raise requests.RequestException("AI engine returned invalid functions list")
        elif isinstance(data, list):
            items = data
        else:
            raise requests.RequestException("AI engine returned invalid functions response")

        from cvat.apps.lambda_manager.views import LambdaFunction

        for item in items:
            try:
                yield LambdaFunction(self, item)
            except InvalidFunctionMetadataError:
                slogger.glob.error("Failed to parse AI engine function metadata", exc_info=True)

    def get(self, func_id: str):
        quoted_id = urllib.parse.quote(str(func_id), safe="")
        data = self._request(
            "GET",
            f"/v1/functions/{quoted_id}",
            timeout=self._metadata_timeout,
        )
        from cvat.apps.lambda_manager.views import LambdaFunction

        return LambdaFunction(self, data)

    def invoke(self, func, payload: dict[str, Any]) -> Any:
        if func.kind != FunctionKind.DETECTOR:
            raise ValidationError(
                f"AI engine does not support {func.kind} functions",
                code=status.HTTP_400_BAD_REQUEST,
            )

        raw_image = payload.get("image")
        if isinstance(raw_image, (bytes, bytearray, memoryview)):
            image_bytes = bytes(raw_image)
        elif isinstance(raw_image, str):
            try:
                image_bytes = base64.b64decode(raw_image)
            except (ValueError, TypeError) as exc:
                raise ValidationError(
                    "Invalid base64 image payload",
                    code=status.HTTP_400_BAD_REQUEST,
                ) from exc
        else:
            raise ValidationError("Missing image payload", code=status.HTTP_400_BAD_REQUEST)

        filename, content_type = _guess_image_file_meta(image_bytes, payload.get("image_mime"))

        params: dict[str, Any] = {"format": "cvat"}
        threshold = payload.get("threshold")
        if threshold is not None:
            params["conf"] = threshold
        output_type = getattr(func, "output_type", None)
        if output_type in _VALID_OUTPUT_TYPES:
            params["output_type"] = output_type

        quoted_id = urllib.parse.quote(str(func.id), safe="")
        return self._request(
            "POST",
            f"/v1/models/{quoted_id}/predict-file",
            timeout=(self.connect_timeout, self.read_timeout),
            params=params,
            files={"file": (filename, image_bytes, content_type)},
        )
