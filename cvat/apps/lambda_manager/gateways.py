# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import base64
import json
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
_VALID_INTERACTOR_OUTPUT_TYPES = frozenset({"auto", "mask", "polygon"})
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


def sanitize_error_message(message: str, api_key: str, base_url: str = "") -> str:
    """Redact AI engine API key and base URL (raw or URL-encoded) from strings."""
    if not message:
        return message
    sanitized = message
    if api_key:
        sanitized = sanitized.replace(api_key, "[REDACTED]")
        quoted_key = urllib.parse.quote(api_key, safe="")
        if quoted_key:
            sanitized = sanitized.replace(quoted_key, "[REDACTED]")
    if base_url:
        cleaned_url = str(base_url).strip().rstrip("/")
        if cleaned_url:
            sanitized = sanitized.replace(cleaned_url, "[REDACTED]")
            quoted_url = urllib.parse.quote(cleaned_url, safe="")
            if quoted_url:
                sanitized = sanitized.replace(quoted_url, "[REDACTED]")
            parsed = urllib.parse.urlsplit(cleaned_url)
            if parsed.netloc:
                sanitized = sanitized.replace(parsed.netloc, "[REDACTED]")
                quoted_netloc = urllib.parse.quote(parsed.netloc, safe="")
                if quoted_netloc:
                    sanitized = sanitized.replace(quoted_netloc, "[REDACTED]")
    return sanitized


def sanitize_payload(value: Any, api_key: str, base_url: str = "") -> Any:
    """Recursively redact AI engine API key and base URL inside JSON payloads."""
    if isinstance(value, str):
        return sanitize_error_message(value, api_key, base_url)
    if isinstance(value, list):
        return [sanitize_payload(item, api_key, base_url) for item in value]
    if isinstance(value, dict):
        return {
            (sanitize_error_message(k, api_key, base_url) if isinstance(k, str) else k): sanitize_payload(
                v, api_key, base_url
            )
            for k, v in value.items()
        }
    return value


DEFAULT_UPLOAD_STREAM_CHUNK_SIZE = 1024 * 1024  # 1 MiB


class _RequestChunkStream:
    """Iterates a Django request body in bounded chunks without buffering it in RAM."""

    def __init__(
        self,
        django_request: Any,
        *,
        chunk_size: int = DEFAULT_UPLOAD_STREAM_CHUNK_SIZE,
        first_chunk: bytes = b"",
    ) -> None:
        self._request = django_request
        self._chunk_size = chunk_size
        self._first_chunk = first_chunk

    def __iter__(self):
        if self._first_chunk:
            first = self._first_chunk
            self._first_chunk = b""
            yield first
        while True:
            chunk = self._request.read(self._chunk_size)
            if not chunk:
                break
            yield chunk


class _SizedRequestChunkStream:
    """Chunked stream with known Content-Length so requests avoids Transfer-Encoding: chunked."""

    def __init__(
        self,
        django_request: Any,
        content_length: int,
        *,
        chunk_size: int = DEFAULT_UPLOAD_STREAM_CHUNK_SIZE,
    ) -> None:
        self._request = django_request
        self._length = content_length
        self.len = content_length
        self._chunk_size = chunk_size

    def __len__(self) -> int:
        return self._length

    def __iter__(self):
        remaining = self._length
        while remaining > 0:
            chunk = self._request.read(min(self._chunk_size, remaining))
            if not chunk:
                raise ValidationError(
                    "Upload stream ended before Content-Length bytes were received",
                    code=status.HTTP_400_BAD_REQUEST,
                )
            remaining -= len(chunk)
            yield chunk


def make_request_stream(
    django_request: Any,
    *,
    chunk_size: int = DEFAULT_UPLOAD_STREAM_CHUNK_SIZE,
) -> _RequestChunkStream | _SizedRequestChunkStream | bytes:
    """Build a streaming body object from a Django HttpRequest without reading request.body."""
    raw_length = django_request.META.get("CONTENT_LENGTH")
    if raw_length in (None, ""):
        first_chunk = django_request.read(chunk_size)
        if not first_chunk:
            return b""
        return _RequestChunkStream(
            django_request, chunk_size=chunk_size, first_chunk=first_chunk
        )

    try:
        content_length = int(raw_length)
    except (TypeError, ValueError) as exc:
        raise ValidationError(
            f"Invalid Content-Length header: {raw_length!r}",
            code=status.HTTP_400_BAD_REQUEST,
        ) from exc

    if content_length < 0:
        raise ValidationError(
            "Content-Length must be non-negative",
            code=status.HTTP_400_BAD_REQUEST,
        )

    if content_length == 0:
        return b""

    return _SizedRequestChunkStream(django_request, content_length, chunk_size=chunk_size)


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
        upload_timeout: float | None = None,
        management_timeout: float | None = None,
        session: requests.Session | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/") if base_url is not None else None
        self._api_key = api_key
        self._connect_timeout = connect_timeout
        self._read_timeout = read_timeout
        self._list_timeout = list_timeout
        self._upload_timeout = upload_timeout
        self._management_timeout = management_timeout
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
    def upload_timeout(self) -> float:
        raw = (
            self._upload_timeout
            if self._upload_timeout is not None
            else getattr(settings, "AI_ENGINE_UPLOAD_TIMEOUT", 600.0)
        )
        return float(raw)

    @property
    def management_timeout(self) -> float:
        raw = (
            self._management_timeout
            if self._management_timeout is not None
            else getattr(settings, "AI_ENGINE_MANAGEMENT_TIMEOUT", 180.0)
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
            "_upload_timeout": self._upload_timeout,
            "_management_timeout": self._management_timeout,
        }

    def __setstate__(self, state: dict[str, Any]) -> None:
        self._base_url = state.get("_base_url")
        self._api_key = None
        self._connect_timeout = state.get("_connect_timeout")
        self._read_timeout = state.get("_read_timeout")
        self._list_timeout = state.get("_list_timeout")
        self._upload_timeout = state.get("_upload_timeout")
        self._management_timeout = state.get("_management_timeout")
        self._session = None

    def _get_session(self) -> requests.Session:
        return self._session if self._session is not None else _get_thread_session()

    def _headers(self, api_key: str) -> dict[str, str]:
        return {"X-API-Key": api_key} if api_key else {}

    def _send_request(
        self,
        method: str,
        path: str,
        *,
        timeout: tuple[float, float],
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        files: dict[str, Any] | None = None,
        data: Any = None,
        json_body: Any = None,
    ) -> tuple[requests.Response, str, str]:
        base_url = self.base_url
        if not base_url:
            raise requests.ConnectionError("AI_ENGINE_URL is not configured")

        api_key = self._get_api_key()
        url = f"{base_url}{path}"
        req_headers = dict(headers or {})
        req_headers.update(self._headers(api_key))

        request_kwargs: dict[str, Any] = {
            "headers": req_headers,
            "params": params,
            "files": files,
            "json": json_body,
            "timeout": timeout,
        }
        if data is not None:
            request_kwargs["data"] = data

        try:
            response = self._get_session().request(
                method,
                url,
                **request_kwargs,
            )
        except requests.Timeout:
            raise requests.Timeout(
                sanitize_error_message(
                    f"AI engine request timed out after {timeout[1]:g}s", api_key, base_url
                )
            ) from None
        except requests.ConnectionError:
            raise requests.ConnectionError("AI engine is unavailable") from None
        except requests.exceptions.ChunkedEncodingError as exc:
            raise requests.exceptions.ChunkedEncodingError(
                sanitize_error_message(f"AI engine response interrupted: {exc}", api_key, base_url)
            ) from None
        except requests.RequestException as exc:
            raise requests.RequestException(
                sanitize_error_message(f"AI engine request failed: {exc}", api_key, base_url)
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

        return response, api_key, base_url

    def _request(
        self,
        method: str,
        path: str,
        *,
        timeout: tuple[float, float],
        params: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
        data: Any = None,
        json_body: Any = None,
    ) -> Any:
        response, api_key, base_url = self._send_request(
            method,
            path,
            timeout=timeout,
            params=params,
            files=files,
            data=data,
            json_body=json_body,
        )

        if response.status_code >= 400:
            detail = sanitize_error_message(_extract_error_detail(response), api_key, base_url)
            msg = f"AI engine returned HTTP {response.status_code}"
            if detail:
                msg = f"{msg}: {detail}"
            raise requests.HTTPError(msg, response=response)

        try:
            return response.json()
        except ValueError:
            raise requests.RequestException("AI engine returned invalid JSON response") from None

    def hub_request(
        self,
        method: str,
        path: str,
        *,
        timeout: tuple[float, float],
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        data: Any = None,
        json_body: Any = None,
    ) -> tuple[int, Any]:
        """Proxy a management or inference request to Model Hub and preserve structured status/body."""
        response, api_key, base_url = self._send_request(
            method,
            path,
            timeout=timeout,
            params=params,
            headers=headers,
            data=data,
            json_body=json_body,
        )

        if response.status_code == 204:
            return response.status_code, None

        try:
            payload = response.json()
        except ValueError:
            if response.status_code < 400:
                raise requests.RequestException("AI engine returned invalid JSON response") from None
            detail = sanitize_error_message(_extract_error_detail(response), api_key, base_url)
            return response.status_code, {
                "detail": detail or f"AI engine returned HTTP {response.status_code}"
            }

        return response.status_code, sanitize_payload(payload, api_key, base_url)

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

    @staticmethod
    def _is_embedding_not_found_response(response: requests.Response) -> bool:
        if response.status_code != status.HTTP_428_PRECONDITION_REQUIRED:
            return False
        try:
            body = response.json()
        except ValueError:
            return False
        if not isinstance(body, dict):
            return False
        detail = body.get("detail")
        if isinstance(detail, dict) and detail.get("code") == "embedding_not_found":
            return True
        return body.get("code") == "embedding_not_found"

    @staticmethod
    def _extract_image_bytes(payload: dict[str, Any]) -> tuple[bytes, str | None]:
        image_loader = payload.get("image_loader")
        if callable(image_loader):
            loaded = image_loader()
            return bytes(loaded[0]), loaded[1]

        raw_image = payload.get("image")
        if isinstance(raw_image, (bytes, bytearray, memoryview)):
            return bytes(raw_image), payload.get("image_mime")
        if isinstance(raw_image, str):
            try:
                return base64.b64decode(raw_image), payload.get("image_mime")
            except (ValueError, TypeError) as exc:
                raise ValidationError(
                    "Invalid base64 image payload",
                    code=status.HTTP_400_BAD_REQUEST,
                ) from exc
        raise ValidationError("Missing image payload", code=status.HTTP_400_BAD_REQUEST)

    def _invoke_interactor(self, func, payload: dict[str, Any]) -> Any:
        frame_key = payload.get("frame_key")
        if not isinstance(frame_key, str) or not frame_key.strip():
            raise ValidationError(
                "Missing frame_key payload",
                code=status.HTTP_400_BAD_REQUEST,
            )

        prompt_body: dict[str, Any] = {
            "frame_key": frame_key,
            "pos_points": payload.get("pos_points", []),
            "neg_points": payload.get("neg_points", []),
        }
        if payload.get("obj_bbox") is not None:
            prompt_body["obj_bbox"] = payload["obj_bbox"]

        output_type = payload.get("output_type") or getattr(func, "output_type", None)
        if output_type in _VALID_INTERACTOR_OUTPUT_TYPES:
            prompt_body["output_type"] = output_type

        quoted_id = urllib.parse.quote(str(func.id), safe="")
        timeout = (self.connect_timeout, self.read_timeout)
        response, api_key, base_url = self._send_request(
            "POST",
            f"/v1/models/{quoted_id}/interact",
            timeout=timeout,
            json_body=prompt_body,
        )

        if response.status_code < 400:
            try:
                return response.json()
            except ValueError:
                raise requests.RequestException(
                    "AI engine returned invalid JSON response"
                ) from None

        if self._is_embedding_not_found_response(response):
            image_bytes, image_mime = self._extract_image_bytes(payload)
            filename, content_type = _guess_image_file_meta(image_bytes, image_mime)
            prompts_payload = {k: v for k, v in prompt_body.items() if k != "frame_key"}
            return self._request(
                "POST",
                f"/v1/models/{quoted_id}/interact-file",
                timeout=timeout,
                params={"frame_key": frame_key},
                data={"prompts": json.dumps(prompts_payload)},
                files={"file": (filename, image_bytes, content_type)},
            )

        detail = sanitize_error_message(_extract_error_detail(response), api_key, base_url)
        msg = f"AI engine returned HTTP {response.status_code}"
        if detail:
            msg = f"{msg}: {detail}"
        raise requests.HTTPError(msg, response=response)

    def invoke(self, func, payload: dict[str, Any]) -> Any:
        if func.kind == FunctionKind.INTERACTOR:
            return self._invoke_interactor(func, payload)
        if func.kind != FunctionKind.DETECTOR:
            raise ValidationError(
                f"AI engine does not support {func.kind} functions",
                code=status.HTTP_400_BAD_REQUEST,
            )

        image_bytes, image_mime = self._extract_image_bytes(payload)
        filename, content_type = _guess_image_file_meta(image_bytes, image_mime)

        params: dict[str, Any] = {"format": "cvat"}
        threshold = payload.get("threshold")
        if threshold is not None:
            params["conf"] = threshold
        output_type = getattr(func, "output_type", None)
        if output_type in _VALID_OUTPUT_TYPES:
            params["output_type"] = output_type

        text_prompts = payload.get("text_prompts")
        extra: dict[str, Any] = {}
        if text_prompts:
            extra["data"] = {"text_prompts": json.dumps(text_prompts)}

        quoted_id = urllib.parse.quote(str(func.id), safe="")
        return self._request(
            "POST",
            f"/v1/models/{quoted_id}/predict-file",
            timeout=(self.connect_timeout, self.read_timeout),
            params=params,
            **extra,
            files={"file": (filename, image_bytes, content_type)},
        )
