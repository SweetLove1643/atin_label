# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from django.db.models import Model

from cvat.apps.engine.rq import (
    BaseRQMeta,
    ImmutableRQMetaAttribute,
    MutableRQMetaAttribute,
    RQJobMetaField,
)

if TYPE_CHECKING:
    from cvat.apps.engine.types import ExtendedRequest
    from cvat.apps.redis_handler.background import AbstractRequestManager


FAILED_FRAMES_META_FIELD = "failed_frames"
PROCESSED_FRAMES_META_FIELD = "processed_frames"
TOTAL_FRAMES_META_FIELD = "total_frames"
SPEED_META_FIELD = "speed"


def _is_non_negative_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_non_negative_finite_number(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
    )


class LambdaRQMeta(BaseRQMeta):
    # immutable fields
    function_id: str = ImmutableRQMetaAttribute(RQJobMetaField.FUNCTION_ID)
    lambda_: bool | None = ImmutableRQMetaAttribute(RQJobMetaField.LAMBDA, optional=True)
    # FUTURE-FIXME: progress should be in [0, 1] range
    progress: int | None = MutableRQMetaAttribute(
        RQJobMetaField.PROGRESS, validator=lambda x: isinstance(x, int), optional=True
    )
    failed_frames: list[int] | None = MutableRQMetaAttribute(
        FAILED_FRAMES_META_FIELD,
        validator=lambda x: isinstance(x, list)
        and all(isinstance(f, int) and not isinstance(f, bool) for f in x),
        optional=True,
    )
    processed_frames: int | None = MutableRQMetaAttribute(
        PROCESSED_FRAMES_META_FIELD, validator=_is_non_negative_int, optional=True
    )
    total_frames: int | None = MutableRQMetaAttribute(
        TOTAL_FRAMES_META_FIELD, validator=_is_non_negative_int, optional=True
    )
    speed: float | None = MutableRQMetaAttribute(
        SPEED_META_FIELD, validator=_is_non_negative_finite_number, optional=True
    )

    @staticmethod
    def _get_resettable_fields() -> list[str]:
        return BaseRQMeta._get_resettable_fields() + [
            FAILED_FRAMES_META_FIELD,
            PROCESSED_FRAMES_META_FIELD,
            TOTAL_FRAMES_META_FIELD,
            SPEED_META_FIELD,
        ]

    @classmethod
    def build_for(
        cls,
        *,
        request: ExtendedRequest,
        request_manager_cls: type[AbstractRequestManager],
        instance: Model,
        function_id: str,
        total_frames: int | None = None,
    ):
        base_meta = BaseRQMeta.build_from_instance(
            request=request,
            instance=instance,
            request_manager_cls=request_manager_cls,
        )
        return {
            **base_meta,
            RQJobMetaField.FUNCTION_ID: function_id,
            RQJobMetaField.LAMBDA: True,
            RQJobMetaField.PROGRESS: 0,
            FAILED_FRAMES_META_FIELD: [],
            PROCESSED_FRAMES_META_FIELD: 0,
            TOTAL_FRAMES_META_FIELD: total_frames,
            SPEED_META_FIELD: None,
        }
