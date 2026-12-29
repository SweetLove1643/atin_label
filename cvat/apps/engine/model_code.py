# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

"""The 5 digit code of the AI engine model that a project or task uses."""

from __future__ import annotations

import re
from typing import Any

import requests
from rest_framework import serializers, status
from rest_framework.exceptions import APIException

MODEL_CODE_LENGTH = 5


class ModelCodeCheckUnavailable(APIException):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_detail = (
        "The model code cannot be checked now: the AI engine is not reachable. Try again later."
    )
    default_code = "ai_engine_unavailable"


def is_model_code(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{4}", value) is not None


def validate_new_model_code(value: str | None, *, current: str | None = None) -> str | None:
    """
    Accept None or the code of an existing detector.
    The AI engine is only asked when the code really changes.
    """
    if value is None or value == current:
        return value

    if not is_model_code(value):
        raise serializers.ValidationError("A model code is a number of 5 digits.")

    # lambda_manager imports the engine serializers
    from cvat.apps.lambda_manager.gateways import AIEngineGateway
    from cvat.apps.lambda_manager.models import FunctionKind

    try:
        functions = list(AIEngineGateway().list())
    except requests.RequestException as ex:
        raise ModelCodeCheckUnavailable() from ex

    function = next((f for f in functions if f.code == value), None)
    if function is None:
        raise serializers.ValidationError(f"There is no model with the code {value}.")
    if function.kind != FunctionKind.DETECTOR:
        raise serializers.ValidationError(f"The model with the code {value} is not a detector.")

    return value
