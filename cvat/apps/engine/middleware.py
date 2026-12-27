# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

from typing import Protocol
from uuid import uuid4

from django.conf import settings
from django.middleware.gzip import GZipMiddleware
from django.utils.timezone import now


class SelectiveGZipMiddleware(GZipMiddleware):
    """Skip gzip for already-compressed media and HTTP 206 range responses."""

    _COMPRESSIBLE_MEDIA_TYPES = frozenset(
        {
            "image/svg+xml",
            "image/bmp",
            "image/x-ms-bmp",
            "image/x.point-cloud-data",
            "audio/wav",
            "audio/x-wav",
            "audio/wave",
        }
    )
    _SKIP_CONTENT_TYPE_PREFIXES = ("image/", "video/", "audio/")
    _SKIP_CONTENT_TYPES = frozenset(
        {
            "application/zip",
            "application/x-zip-compressed",
            "application/gzip",
            "application/x-gzip",
            "application/x-bzip",
            "application/x-bzip2",
            "application/x-xz",
            "application/zstd",
            "application/x-7z-compressed",
            "application/x-rar-compressed",
            "application/vnd.rar",
            "application/pdf",
            "application/x-tar",
        }
    )

    @classmethod
    def _should_skip_compression(cls, response) -> bool:
        if response.status_code == 206 or response.has_header("Content-Range"):
            return True

        raw_content_type = response.headers.get("Content-Type", "")
        media_type = raw_content_type.split(";", 1)[0].strip().lower()
        if not media_type:
            return False

        if media_type in cls._COMPRESSIBLE_MEDIA_TYPES:
            return False

        return media_type in cls._SKIP_CONTENT_TYPES or media_type.startswith(
            cls._SKIP_CONTENT_TYPE_PREFIXES
        )

    def process_response(self, request, response):
        if self._should_skip_compression(response):
            return response

        return super().process_response(request, response)


class WithUUID(Protocol):
    uuid: str


class RequestTrackingMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    @staticmethod
    def _generate_id():
        return str(uuid4())

    def __call__(self, request):
        request.uuid = self._generate_id()
        response = self.get_response(request)
        response.headers["X-Request-Id"] = request.uuid

        return response


class LastActivityMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)

        if request.user.is_authenticated:
            profile = getattr(request.user, "profile", None)
            if not profile:
                return response

            last_activity_date = profile.last_activity_date
            if (
                not last_activity_date
                or (now() - last_activity_date) > settings.USER_LAST_ACTIVITY_UPDATE_MIN_INTERVAL
            ):
                # such way we avoid failing and any db updates if the Profile was removed during the request
                from cvat.apps.engine.models import Profile

                Profile.objects.filter(user_id=request.user.id).update(last_activity_date=now())

        return response
