# Copyright (C) 2022 Intel Corporation
# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

from enum import StrEnum
from typing import Any

from django.conf import settings

from cvat.apps.engine.types import ExtendedRequest
from cvat.apps.iam.permissions import OpenPolicyAgentPermission


class EventsPermission(OpenPolicyAgentPermission):
    class Scopes(StrEnum):
        SEND_EVENTS = "send:events"

    @classmethod
    def create(
        cls, request: ExtendedRequest, view, obj: None, iam_context: dict[str, Any]
    ) -> list[OpenPolicyAgentPermission]:
        return [
            cls.create_base_perm(request, view, scope, iam_context, obj)
            for scope in cls.get_scopes(request, view, obj)
        ]

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.url = settings.IAM_OPA_DATA_URL + "/events/allow"

    @classmethod
    def _get_scopes(cls, request: ExtendedRequest, view, obj: None):
        Scopes = cls.Scopes
        return [
            {
                ("create", "POST"): Scopes.SEND_EVENTS,
            }[(view.action, request.method)]
        ]

    def get_resource(self):
        return None
