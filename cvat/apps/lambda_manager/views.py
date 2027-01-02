# Copyright (C) 2022 Intel Corporation
# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import base64
import hashlib
import io
import json
import math
import re
import textwrap
import time
import urllib.parse
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from datetime import timedelta
from functools import wraps
from typing import Any

import datumaro.util.mask_tools as mask_tools
import django_rq
import numpy as np
import requests
import rq
from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.core.signing import BadSignature, TimestampSigner
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import (
    OpenApiParameter,
    OpenApiResponse,
    extend_schema,
    extend_schema_view,
    inline_serializer,
)
from PIL import Image
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.parsers import BaseParser
from rest_framework.permissions import SAFE_METHODS
from rest_framework.response import Response

import cvat.apps.dataset_manager as dm
from cvat.apps.dataset_manager.task import PatchAction
from cvat.apps.engine.log import ServerLogManager
from cvat.apps.engine.media_io.frame_provider import FrameOutputType, TaskFrameProvider
from cvat.apps.engine.mixins import PartialUpdateModelMixin
from cvat.apps.engine.models import (
    Job,
    Label,
    MediaType,
    ShapeType,
    SourceType,
    Task,
)
from cvat.apps.engine.permissions import JobPermission, TaskPermission
from cvat.apps.engine.rq import define_dependent_job
from cvat.apps.engine.serializers import LabeledDataSerializer
from cvat.apps.engine.task import ensure_task_is_initialized
from cvat.apps.engine.types import ExtendedRequest
from cvat.apps.engine.utils import get_rq_lock_by_user, get_rq_lock_for_job, take_by
from cvat.apps.events.handlers import handle_function_call
from cvat.apps.iam.filters import ORGANIZATION_OPEN_API_PARAMETERS
from cvat.apps.lambda_manager.execution import (
    get_annotated_frames,
    get_valid_frames,
    invoke_with_retry,
    run_detector,
)
from cvat.apps.lambda_manager.gateways import (
    AIEngineAuthError,
    AIEngineGateway,
    InvalidFunctionMetadataError,
    make_request_stream,
    sanitize_error_message,
)
from cvat.apps.lambda_manager.models import AutolabelPreset, FunctionKind
from cvat.apps.lambda_manager.permissions import (
    LambdaHubPermission,
    LambdaPermission,
    LambdaPresetPermission,
    LambdaRequestPermission,
    LambdaSnapshotPermission,
    create_update_annotations_permission,
    resolve_snapshot_target,
)
from cvat.apps.lambda_manager.reauto import ReautoCollector
from cvat.apps.lambda_manager.request_queue import (
    build_request_id,
    check_and_clear_conflicts,
    ensure_no_active_runs,
    ensure_run_is_unchanged,
    is_rq_job_active,
)
from cvat.apps.lambda_manager.rq import LambdaRQMeta
from cvat.apps.lambda_manager.serializers import (
    AutolabelPresetReadSerializer,
    AutolabelPresetWriteSerializer,
    FunctionCallRequestSerializer,
    FunctionCallSerializer,
    SnapshotRestoreRequestSerializer,
    SnapshotRestoreResponseSerializer,
    SnapshotSummarySerializer,
)
from cvat.apps.lambda_manager.signals import internal_ai_agent_function_call_signal
from cvat.apps.lambda_manager.snapshots import (
    create_snapshot,
    find_snapshot,
    list_snapshot_summaries,
    record_snapshot_post_run,
    safe_restore_snapshot,
)
from cvat.apps.lambda_manager.utils import ROIHelper
from cvat.apps.lambda_manager.validation import (
    validate_safe_model_name,
    validate_sha256_hex,
    validate_upload_filename,
    validate_upload_id,
)

slogger = ServerLogManager(__name__)
DEFAULT_ANNOTATION_SCORE = 1.0
MAX_TEXT_PROMPTS = 10
MAX_TEXT_PROMPT_LENGTH = 64


@dataclass
class PreparedInvocation:
    payload: dict[str, Any]
    data: dict[str, Any]
    mapping: dict[str, Any]
    roi: dict[str, Any] | None
    converter: DetectionResultConverter | None
    signer: TimestampSigner | None
    is_interactive: bool
    request: ExtendedRequest | None


class LambdaFunction:
    FRAME_PARAMETERS = (
        ("frame", "frame"),
        ("frame0", "start frame"),
        ("frame1", "end frame"),
    )

    TRACKER_STATE_MAX_AGE = timedelta(hours=8)

    def __init__(self, gateway, data):
        if not isinstance(data, dict):
            raise InvalidFunctionMetadataError("Function metadata must be a mapping")

        # ID of the function (e.g. model_yolo26_person_detection)
        func_id = data.get("id")
        if not isinstance(func_id, str) or not func_id:
            raise InvalidFunctionMetadataError("Function metadata is missing 'id'")
        self.id = func_id

        # type of the function (e.g. detector, interactor)
        kind = data.get("kind")
        try:
            self.kind = FunctionKind(kind)
        except ValueError as e:
            raise InvalidFunctionMetadataError(
                f"{self.id} lambda function has unknown type: {kind!r}"
            ) from e

        # dictionary of labels for the function (e.g. car, person)
        spec = data.get("labels")
        if spec is None:
            spec = []
        if not isinstance(spec, list):
            raise InvalidFunctionMetadataError(
                f"{self.id} lambda function has invalid labels format"
            )

        def parse_labels(spec):
            def parse_attributes(attrs_spec):
                parsed_attributes = [
                    {
                        "name": attr["name"],
                        "input_type": attr["input_type"],
                        "values": attr["values"],
                    }
                    for attr in attrs_spec
                ]

                if len(parsed_attributes) != len({attr["name"] for attr in attrs_spec}):
                    raise InvalidFunctionMetadataError(
                        f"{self.id} lambda function has non-unique attributes"
                    )

                return parsed_attributes

            parsed_labels = []
            for label in spec:
                parsed_label = {
                    "name": label["name"],
                    "type": label.get("type", "any"),
                    "attributes": parse_attributes(label.get("attributes", [])),
                }
                if parsed_label["type"] == "skeleton":
                    parsed_label.update(
                        {"sublabels": parse_labels(label["sublabels"]), "svg": label["svg"]}
                    )
                parsed_labels.append(parsed_label)

            if len(parsed_labels) != len({label["name"] for label in spec}):
                raise InvalidFunctionMetadataError(
                    f"{self.id} lambda function has non-unique labels"
                )

            return parsed_labels

        self.labels = parse_labels(spec)
        # mapping of labels and corresponding supported attributes
        self.func_attributes = {item["name"]: item.get("attributes", []) for item in spec}
        for label, attributes in self.func_attributes.items():
            if len([attr["name"] for attr in attributes]) != len(
                set([attr["name"] for attr in attributes])
            ):
                raise InvalidFunctionMetadataError(
                    "`{}` lambda function has non-unique attributes for label {}".format(
                        self.id, label
                    )
                )
        # description of the function
        self.description = data.get("description") or ""
        # display name for the function
        self.name = data.get("name") or self.id
        self.output_type = data.get("output_type") or "auto"
        self.defaults = data.get("defaults") or {}
        self.min_pos_points = int(data.get("min_pos_points", 1))
        self.min_neg_points = int(data.get("min_neg_points", -1))
        self.startswith_box = bool(data.get("startswith_box", False))
        self.startswith_box_optional = bool(data.get("startswith_box_optional", False))
        self.animated_gif = data.get("animated_gif", "")
        raw_version = data.get("version")
        self.version = 1 if raw_version is None else int(raw_version)
        # 5 digit model code of the AI engine, older engines do not send it
        code = data.get("code")
        self.code = code if isinstance(code, str) and re.fullmatch(r"[1-9][0-9]{4}", code) else None
        self.help_message = data.get("help_message", "")
        self.supports_text_prompts = self.kind == FunctionKind.DETECTOR and bool(
            data.get("supports_text_prompts", False)
        )
        self.gateway = gateway

        if "supported_shape_types" in data and data["supported_shape_types"] is not None:
            raw_shapes = data["supported_shape_types"]
            if isinstance(raw_shapes, str):
                shape_items = raw_shapes.split(",")
            elif isinstance(raw_shapes, list):
                shape_items = [str(st) for st in raw_shapes]
            else:
                raise InvalidFunctionMetadataError(
                    f"{self.id!r} lambda function has invalid supported shape types"
                )
            self.supported_shape_types = [
                stripped for st in shape_items for stripped in [st.strip()] if stripped
            ]
            if not self.supported_shape_types:
                raise InvalidFunctionMetadataError(
                    f"{self.id!r} lambda function has no supported shape types"
                )
        else:
            # This means that the function only supports rectangles, and that it
            # implements the legacy interface where "shapes" only contains point arrays.
            self.supported_shape_types = None

    def to_dict(self):
        response = {
            "id": self.id,
            "kind": str(self.kind),
            "labels_v2": self.labels,
            "description": self.description,
            "name": self.name,
            "version": self.version,
        }

        if self.code:
            response["code"] = self.code

        if self.supports_text_prompts:
            response["supports_text_prompts"] = True

        if self.kind is FunctionKind.INTERACTOR:
            response.update(
                {
                    "min_pos_points": self.min_pos_points,
                    "min_neg_points": self.min_neg_points,
                    "startswith_box": self.startswith_box,
                    "startswith_box_optional": self.startswith_box_optional,
                    "help_message": self.help_message,
                    "animated_gif": self.animated_gif,
                }
            )
        elif self.kind is FunctionKind.TRACKER:
            response.update(
                {
                    "supported_shape_types": self.supported_shape_types or ["rectangle"],
                }
            )

        return response

    def _parse_text_prompts(self, text_prompts: Any) -> list[str]:
        if not self.supports_text_prompts:
            raise ValidationError(
                f"`{self.id}` lambda function does not support text prompts",
                code=status.HTTP_400_BAD_REQUEST,
            )
        if (
            not isinstance(text_prompts, list)
            or len(text_prompts) > MAX_TEXT_PROMPTS
            or not all(
                isinstance(prompt, str)
                and prompt.strip()
                and len(prompt.strip()) <= MAX_TEXT_PROMPT_LENGTH
                for prompt in text_prompts
            )
        ):
            raise ValidationError(
                f"text_prompts must be a list of at most {MAX_TEXT_PROMPTS} non-empty strings, "
                f"up to {MAX_TEXT_PROMPT_LENGTH} characters each",
                code=status.HTTP_400_BAD_REQUEST,
            )
        return list(dict.fromkeys(prompt.strip() for prompt in text_prompts))

    def invoke(
        self,
        db_task: Task,
        data: dict[str, Any],
        *,
        db_job: Job | None = None,
        is_interactive: bool | None = False,
        request: ExtendedRequest | None = None,
        converter: DetectionResultConverter | None = None,
        frame_provider: TaskFrameProvider | None = None,
    ):
        prepared = self.prepare(
            db_task,
            data,
            db_job=db_job,
            is_interactive=is_interactive,
            request=request,
            converter=converter,
            frame_provider=frame_provider,
        )
        response = self.infer(prepared)
        return self.postprocess(prepared, response)

    def prepare(
        self,
        db_task: Task,
        data: dict[str, Any],
        *,
        db_job: Job | None = None,
        is_interactive: bool | None = False,
        request: ExtendedRequest | None = None,
        converter: DetectionResultConverter | None = None,
        frame_provider: TaskFrameProvider | None = None,
    ) -> PreparedInvocation:
        if db_job is not None and db_job.get_task_id() != db_task.id:
            raise ValidationError(
                "Job task ID does not match task ID", code=status.HTTP_400_BAD_REQUEST
            )

        payload = {}
        data = {k: v for k, v in data.items() if v is not None}

        def mandatory_arg(name: str) -> Any:
            try:
                return data[name]
            except KeyError:
                raise ValidationError(
                    "`{}` lambda function was called without mandatory argument: {}".format(
                        self.id, name
                    ),
                    code=status.HTTP_400_BAD_REQUEST,
                )

        threshold = data.get("threshold")
        if threshold is not None:
            payload.update({"threshold": threshold})
        mapping = data.get("mapping", {})
        requested_roi = data.get("roi")
        roi = None
        signer = None

        model_labels = self.labels
        text_prompts = None
        if self.kind == FunctionKind.DETECTOR and data.get("text_prompts"):
            # An open-vocabulary detector labels its results with the prompts themselves
            text_prompts = self._parse_text_prompts(data["text_prompts"])
            model_labels = [
                {"name": prompt, "type": "any", "attributes": []} for prompt in text_prompts
            ]
        task_labels = db_task.get_labels(prefetch=True)

        def labels_compatible(model_label: dict, task_label: Label) -> bool:
            model_type = model_label["type"]
            db_type = task_label.type
            compatible_types = [[ShapeType.MASK, ShapeType.POLYGON]]
            return (
                model_type == db_type
                or (db_type == "any" and model_type != "skeleton")
                or (model_type == "any" and db_type != "skeleton")
                or any(
                    [
                        model_type in compatible and db_type in compatible
                        for compatible in compatible_types
                    ]
                )
            )

        def make_default_mapping(model_labels, task_labels):
            mapping_by_default = {}
            for model_label in model_labels:
                for task_label in task_labels:
                    if task_label.name == model_label["name"] and labels_compatible(
                        model_label, task_label
                    ):
                        attributes_default_mapping = {}
                        for model_attr in model_label.get("attributes", {}):
                            for db_attr in task_label.attributespec_set.all():
                                if db_attr.name == model_attr["name"]:
                                    attributes_default_mapping[model_attr["name"]] = db_attr.name

                        mapping_by_default[model_label["name"]] = {
                            "name": task_label.name,
                            "attributes": attributes_default_mapping,
                        }

                        if model_label["type"] == "skeleton" and task_label.type == "skeleton":
                            mapping_by_default[model_label["name"]]["sublabels"] = (
                                make_default_mapping(
                                    model_label["sublabels"],
                                    task_label.sublabels.all(),
                                )
                            )

            return mapping_by_default

        def update_mapping(_mapping, _model_labels, _db_labels):
            copy = deepcopy(_mapping)
            for model_label_name, mapping_item in copy.items():
                md_label = next(filter(lambda x: x["name"] == model_label_name, _model_labels))
                db_label = next(filter(lambda x: x.name == mapping_item["name"], _db_labels))
                mapping_item.setdefault("attributes", {})
                mapping_item["md_label"] = md_label
                mapping_item["db_label"] = db_label
                if md_label["type"] == "skeleton" and db_label.type == "skeleton":
                    mapping_item["sublabels"] = update_mapping(
                        mapping_item["sublabels"], md_label["sublabels"], db_label.sublabels.all()
                    )
            return copy

        def validate_labels_mapping(_mapping, _model_labels, _db_labels):
            def validate_attributes_mapping(attributes_mapping, model_attributes, db_attributes):
                db_attr_names = [attr.name for attr in db_attributes]
                model_attr_names = [attr["name"] for attr in model_attributes]
                for model_attr in attributes_mapping:
                    task_attr = attributes_mapping[model_attr]
                    if model_attr not in model_attr_names:
                        raise ValidationError(
                            f'Invalid mapping. Unknown model attribute "{model_attr}"'
                        )
                    if task_attr not in db_attr_names:
                        raise ValidationError(
                            f'Invalid mapping. Unknown db attribute "{task_attr}"'
                        )

            for model_label_name, mapping_item in _mapping.items():
                db_label_name = mapping_item["name"]

                md_label = None
                db_label = None
                try:
                    md_label = next(x for x in _model_labels if x["name"] == model_label_name)
                except StopIteration:
                    raise ValidationError(
                        f'Invalid mapping. Unknown model label "{model_label_name}"'
                    )

                try:
                    db_label = next(x for x in _db_labels if x.name == db_label_name)
                except StopIteration:
                    raise ValidationError(f'Invalid mapping. Unknown db label "{db_label_name}"')

                if not labels_compatible(md_label, db_label):
                    raise ValidationError(
                        f'Invalid mapping. Model label "{model_label_name}" and'
                        + f' database label "{db_label_name}" are not compatible'
                    )

                validate_attributes_mapping(
                    mapping_item.get("attributes", {}),
                    md_label["attributes"],
                    db_label.attributespec_set.all(),
                )

                if md_label["type"] == "skeleton" and db_label.type == "skeleton":
                    if "sublabels" not in mapping_item:
                        raise ValidationError(
                            f'Mapping for elements was not specified in skeleton "{model_label_name}" '
                        )

                    validate_labels_mapping(
                        mapping_item["sublabels"], md_label["sublabels"], db_label.sublabels.all()
                    )

        if not mapping:
            mapping = make_default_mapping(model_labels, task_labels)
        else:
            validate_labels_mapping(mapping, model_labels, task_labels)

        mapping = update_mapping(mapping, model_labels, task_labels)

        # Check job frame boundaries
        if db_job:
            task_data = db_task.data
            data_start_frame = task_data.start_frame
            step = task_data.get_frame_step()

            for key, desc in self.FRAME_PARAMETERS:
                if key not in data:
                    continue

                abs_frame_id = data_start_frame + data[key] * step
                if not db_job.segment.contains_frame(abs_frame_id):
                    raise ValidationError(
                        f"The {desc} is outside the job range", code=status.HTTP_400_BAD_REQUEST
                    )

        if requested_roi is not None and self.kind not in {
            FunctionKind.DETECTOR,
            FunctionKind.INTERACTOR,
        }:
            raise ValidationError(
                f"ROI is not supported for {self.kind} functions",
                code=status.HTTP_400_BAD_REQUEST,
            )

        if self.kind in {FunctionKind.DETECTOR, FunctionKind.INTERACTOR}:
            frame = mandatory_arg("frame")
            if self.kind == FunctionKind.DETECTOR:
                if requested_roi is not None:
                    image_bytes, image_mime, roi = self._get_roi_bytes(
                        db_task, frame, requested_roi, frame_provider=frame_provider
                    )
                else:
                    image_bytes, image_mime = self._get_image_bytes(
                        db_task, frame, frame_provider=frame_provider
                    )
            else:
                if isinstance(frame, bool) or not isinstance(frame, int):
                    raise ValidationError(
                        f"Invalid frame '{frame}'", code=status.HTTP_400_BAD_REQUEST
                    )
                if db_task.data is not None and frame not in range(0, db_task.data.size):
                    raise ValidationError(
                        f"Invalid frame '{frame}'. The frame number should be in the [0, {db_task.data.size}] range",
                        code=status.HTTP_400_BAD_REQUEST,
                    )

                preloaded_image: tuple[bytes, str] | None = None
                if requested_roi is not None:
                    parsed_roi = ROIHelper.parse_roi(requested_roi)
                    dims = self._get_frame_dimensions(db_task, frame)
                    if dims is not None:
                        img_w, img_h = dims
                        if parsed_roi["xbr"] > img_w or parsed_roi["ybr"] > img_h:
                            raise ValidationError(
                                "ROI is outside the image", code=status.HTTP_400_BAD_REQUEST
                            )
                        roi = {**parsed_roi, "image_width": img_w, "image_height": img_h}
                    else:
                        roi_bytes, roi_mime, roi = self._get_roi_bytes(
                            db_task, frame, requested_roi, frame_provider=frame_provider
                        )
                        preloaded_image = (roi_bytes, roi_mime)

                def _load_interactor_image(
                    _preloaded: tuple[bytes, str] | None = preloaded_image,
                    _frame: int = frame,
                    _requested_roi: list | None = requested_roi,
                ) -> tuple[bytes, str]:
                    if _preloaded is not None:
                        return _preloaded
                    if _requested_roi is not None:
                        raw_bytes, raw_mime, _ = self._get_roi_bytes(
                            db_task, _frame, _requested_roi, frame_provider=frame_provider
                        )
                        return raw_bytes, raw_mime
                    return self._get_image_bytes(
                        db_task, _frame, frame_provider=frame_provider
                    )

                frame_key = self._build_interactor_frame_key(db_task, frame, roi)

        if self.kind == FunctionKind.DETECTOR:
            payload.update({"image": image_bytes, "image_mime": image_mime})
            if text_prompts:
                payload["text_prompts"] = text_prompts
        elif self.kind == FunctionKind.INTERACTOR:
            point_dx = -roi["xtl"] if roi else 0
            point_dy = -roi["ytl"] if roi else 0
            payload.update(
                {
                    "frame_key": frame_key,
                    "image_loader": _load_interactor_image,
                    "pos_points": ROIHelper.translate_prompt_points(
                        data.get("pos_points", []),
                        dx=point_dx,
                        dy=point_dy,
                    ),
                    "neg_points": ROIHelper.translate_prompt_points(
                        data.get("neg_points", []),
                        dx=point_dx,
                        dy=point_dy,
                    ),
                    "obj_bbox": ROIHelper.translate_prompt_points(
                        data.get("obj_bbox", None),
                        dx=point_dx,
                        dy=point_dy,
                    ),
                }
            )
            if "output_type" in data:
                payload["output_type"] = data["output_type"]
            text_prompts = data.get("text_prompts", None)
            if text_prompts:
                payload["text_prompts"] = text_prompts
        elif self.kind == FunctionKind.REID:
            payload.update(
                {
                    "image0": self._get_image(
                        db_task, mandatory_arg("frame0"), frame_provider=frame_provider
                    ),
                    "image1": self._get_image(
                        db_task, mandatory_arg("frame1"), frame_provider=frame_provider
                    ),
                    "boxes0": mandatory_arg("boxes0"),
                    "boxes1": mandatory_arg("boxes1"),
                }
            )
            max_distance = data.get("max_distance")
            if max_distance is not None:
                payload.update({"max_distance": max_distance})
        elif self.kind == FunctionKind.TRACKER:
            signer = TimestampSigner(salt=f"cvat-tracker-state:{self.id}")

            def prepare_shape(shape):
                if shape is None:
                    return None

                supported_shape_types = self.supported_shape_types or [ShapeType.RECTANGLE]
                if shape["type"] not in supported_shape_types:
                    raise ValidationError(
                        f"This function does not support shapes of type {shape['type']!r}"
                    )

                if self.supported_shape_types is None:
                    # If the function does not declare supported shape types,
                    # it uses the legacy behavior where "shapes" only contains point arrays
                    # and the "rectangle" type is implied.
                    return shape["points"]

                return shape

            try:
                if "states" not in data:
                    # initializing tracking
                    shapes = mandatory_arg("shapes")
                    states = []
                elif "shapes" not in data:
                    # continuing tracking
                    states = mandatory_arg("states")

                    # Previously, the UI used to pass the previous-frame shapes when continuing
                    # tracking. It doesn't do that anymore, but to support old tracking functions
                    # that rely on the length of the "shapes" array, we'll pad it out with nulls.
                    # If a function relies on the _contents_ of the "shapes" array, it will not
                    # work anymore.
                    shapes = [None] * len(states)
                else:
                    # We should not normally get here, but it's possible if e.g. someone is still
                    # running an old UI version.
                    states = data["states"]
                    shapes = data["shapes"]

                payload.update(
                    {
                        "image": self._get_image(
                            db_task, mandatory_arg("frame"), frame_provider=frame_provider
                        ),
                        "shapes": list(map(prepare_shape, shapes)),
                        "states": [
                            (
                                None
                                if state is None
                                else json.loads(
                                    signer.unsign(state, max_age=self.TRACKER_STATE_MAX_AGE)
                                )
                            )
                            for state in states
                        ],
                    }
                )
            except BadSignature as ex:
                raise ValidationError("Invalid or expired tracker state") from ex
        else:
            raise ValidationError(
                "`{}` lambda function has incorrect type: {}".format(self.id, self.kind),
                code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        return PreparedInvocation(
            payload=payload,
            data=data,
            mapping=mapping,
            roi=roi,
            converter=converter,
            signer=signer,
            is_interactive=bool(is_interactive),
            request=request,
        )

    def infer(self, prepared: PreparedInvocation) -> Any:
        return self.gateway.invoke(self, prepared.payload)

    def postprocess(self, prepared: PreparedInvocation, response: Any) -> Any:
        data = prepared.data
        mapping = prepared.mapping
        roi = prepared.roi
        converter = prepared.converter
        signer = prepared.signer

        def check_attr_value(value, db_attr):
            if db_attr is None:
                return False

            db_attr_type = db_attr["input_type"]
            if db_attr_type == "number":
                min_value, max_value, step = map(int, db_attr["values"].split("\n"))

                try:
                    value_num = int(value)
                except ValueError:
                    return False

                return min_value <= value_num <= max_value and (value_num - min_value) % step == 0
            elif db_attr_type == "checkbox":
                return value in ["true", "false"]
            elif db_attr_type == "text":
                return True
            elif db_attr_type in ["select", "radio"]:
                return value in db_attr["values"]
            else:
                return False

        def transform_attributes(input_attributes, attr_mapping, db_attributes):
            attributes = []
            for attr in input_attributes:
                if attr["name"] not in attr_mapping:
                    continue
                db_attr_name = attr_mapping[attr["name"]]
                db_attr = next(filter(lambda x: x["name"] == db_attr_name, db_attributes), None)
                if db_attr is not None and check_attr_value(attr["value"], db_attr):
                    attributes.append({"name": db_attr["name"], "value": attr["value"]})
            return attributes

        if self.kind == FunctionKind.DETECTOR:
            response_filtered = []

            for item in response:
                item_label = item["label"]
                if item_label not in mapping:
                    continue
                db_label = mapping[item_label]["db_label"]
                item["label"] = db_label.name
                item["attributes"] = transform_attributes(
                    item.get("attributes", {}),
                    mapping[item_label]["attributes"],
                    db_label.attributespec_set.values(),
                )

                if "elements" in item:
                    sublabels = mapping[item_label]["sublabels"]
                    item["elements"] = [x for x in item["elements"] if x["label"] in sublabels]
                    for element in item["elements"]:
                        element_label = element["label"]
                        db_label = sublabels[element_label]["db_label"]
                        element["label"] = db_label.name
                        element["attributes"] = transform_attributes(
                            element.get("attributes", {}),
                            sublabels[element_label]["attributes"],
                            db_label.attributespec_set.values(),
                        )
                response_filtered.append(item)

            response = converter.convert(
                conv_mask_to_poly=data.get("conv_mask_to_poly", False),
                frame=data["frame"],
                annotations=response_filtered,
            )

            if roi:
                ROIHelper.translate_detector_shapes(
                    response["shapes"], dx=roi["xtl"], dy=roi["ytl"]
                )
        elif self.kind == FunctionKind.TRACKER:
            if "shapes" in response and not self.supported_shape_types:
                response["shapes"] = [
                    None if points is None else {"type": ShapeType.RECTANGLE, "points": points}
                    for points in response["shapes"]
                ]
            response["states"] = [
                # We could've used .sign_object, but that unconditionally applies
                # an extra layer of Base64 encoding, bloating each state by 33%.
                # So we just encode the state manually instead.
                signer.sign(json.dumps(state, separators=(",", ":")))
                for state in response["states"]
            ]
        elif self.kind == FunctionKind.INTERACTOR and roi:
            response = ROIHelper.translate_interactor_response(
                response,
                roi=roi,
                image_width=roi["image_width"],
                image_height=roi["image_height"],
            )

        if prepared.is_interactive and prepared.request:
            org_id = getattr(prepared.request.iam_context["organization"], "id", None)
            internal_ai_agent_function_call_signal.send(
                sender=self,
                user_id=prepared.request.user.id,
                org_id=org_id,
            )

        return response

    def _use_bmp_frames(self) -> bool:
        # JPEG changed the number of detected boxes by 4% on a real model, PNG takes ~100 ms per frame.
        return self is not None and self.kind == FunctionKind.DETECTOR

    @staticmethod
    def _build_interactor_frame_key(
        db_task: Task,
        frame: int,
        roi: dict[str, Any] | None,
    ) -> str:
        key = f"task:{db_task.id}:data:{db_task.data_id or 0}:frame:{frame}"
        # A validation (honeypot) frame can be replaced by another image under the same number.
        image = (
            db_task.data.images.filter(frame=frame).values_list("path", "real_frame").first()
            if db_task.data
            else None
        )
        if image is not None:
            path_hash = hashlib.sha256(image[0].encode()).hexdigest()[:16]
            key += f":image:{path_hash}:{image[1]}"
        if roi is not None:
            return f"{key}:roi:{roi['xtl']},{roi['ytl']},{roi['xbr']},{roi['ybr']}"
        return f"{key}:full"

    @staticmethod
    def _get_frame_dimensions(db_task: Task, frame: int) -> tuple[int, int] | None:
        db_data = getattr(db_task, "data", None)
        if db_data is None:
            return None
        db_video = getattr(db_data, "video", None)
        if db_video is not None:
            return int(db_video.width), int(db_video.height)
        image_row = (
            db_data.images.filter(frame=frame, is_placeholder=False)
            .only("width", "height")
            .first()
        )
        if image_row is not None:
            return int(image_row.width), int(image_row.height)
        return None

    def _get_roi_bytes(
        self,
        db_task,
        frame,
        roi: list,
        *,
        frame_provider: TaskFrameProvider | None = None,
    ) -> tuple[bytes, str, dict]:
        use_bmp = self is not None and self._use_bmp_frames()
        own_provider = frame_provider is None
        provider = TaskFrameProvider(db_task) if own_provider else frame_provider
        try:
            frame_data = provider.get_frame(frame, out_type=FrameOutputType.PIL)
        finally:
            if own_provider:
                provider.unload()

        with frame_data.data as image:
            parsed_roi = ROIHelper.parse_roi(roi)
            parsed_roi.update({"image_width": image.width, "image_height": image.height})
            cropped_image = ROIHelper.crop_image(image, parsed_roi)

            with io.BytesIO() as output:
                if cropped_image.format:
                    cropped_image.save(output, format=cropped_image.format)
                    mime = (
                        Image.MIME.get(cropped_image.format.upper())
                        or "application/octet-stream"
                    )
                elif use_bmp:
                    to_save = (
                        cropped_image
                        if cropped_image.mode in ("RGB", "L")
                        else cropped_image.convert("RGB")
                    )
                    to_save.save(output, format="BMP")
                    mime = "image/bmp"
                else:
                    cropped_image.save(output, format="PNG")
                    mime = "image/png"
                return output.getvalue(), mime, parsed_roi

    def _get_roi(
        self,
        db_task,
        frame,
        roi: list,
        *,
        frame_provider: TaskFrameProvider | None = None,
    ) -> tuple[str, dict]:
        raw_bytes, _, parsed_roi = LambdaFunction._get_roi_bytes(
            self, db_task, frame, roi, frame_provider=frame_provider
        )
        return base64.b64encode(raw_bytes).decode("utf-8"), parsed_roi

    def _get_image_bytes(
        self,
        db_task,
        frame,
        *,
        frame_provider: TaskFrameProvider | None = None,
    ) -> tuple[bytes, str]:
        use_bmp = self is not None and self._use_bmp_frames()
        own_provider = frame_provider is None
        provider = TaskFrameProvider(db_task) if own_provider else frame_provider
        try:
            image = provider.get_frame(frame, video_as_bmp=use_bmp)
            return image.data.getvalue(), image.mime or "application/octet-stream"
        finally:
            if own_provider:
                provider.unload()

    def _get_image(
        self,
        db_task,
        frame,
        *,
        frame_provider: TaskFrameProvider | None = None,
    ):
        raw_bytes, _ = LambdaFunction._get_image_bytes(
            self, db_task, frame, frame_provider=frame_provider
        )
        return base64.b64encode(raw_bytes).decode("utf-8")


class LambdaQueue:
    RESULT_TTL = timedelta(minutes=30)
    FAILED_TTL = timedelta(hours=3)

    def _get_queue(self):
        return django_rq.get_queue(settings.CVAT_QUEUES.AUTO_ANNOTATION.value)

    def get_jobs(self):
        queue = self._get_queue()
        # Only failed jobs are not included in the list below.
        job_ids = set(
            queue.get_job_ids()
            + queue.started_job_registry.get_job_ids()
            + queue.finished_job_registry.get_job_ids()
            + queue.scheduled_job_registry.get_job_ids()
            + queue.deferred_job_registry.get_job_ids()
        )
        jobs = queue.job_class.fetch_many(job_ids, queue.connection)

        return [LambdaJob(job) for job in jobs if job and LambdaRQMeta.for_job(job).lambda_]

    def enqueue(
        self,
        lambda_func,
        threshold,
        task,
        mapping,
        cleanup,
        conv_mask_to_poly,
        max_distance,
        request: ExtendedRequest,
        *,
        job: int | None = None,
        roi: list | None = None,
        frames: list[int] | None = None,
        only_unannotated: bool = False,
        existing_labels: str | None = None,
        retry_of: LambdaJob | None = None,
    ) -> LambdaJob:
        queue = self._get_queue()
        task_rq_id = build_request_id(task)

        # Ensure that there is no race condition when processing parallel requests,
        # including task vs child-job conflicts, by locking on the parent task.
        with get_rq_lock_for_job(queue, task_rq_id):
            if retry_of is not None:
                ensure_run_is_unchanged(
                    queue, rq_id=retry_of.job.id, enqueued_at=retry_of.job.enqueued_at
                )
            rq_id = check_and_clear_conflicts(queue, task_id=task, job_id=job)

            # LambdaJob(None) is a workaround for python-rq. It has multiple issues
            # with invocation of non-trivial functions. For example, it cannot run
            # staticmethod, it cannot run a callable class. Thus I provide an object
            # which has __call__ function.
            user_id = request.user.id

            with get_rq_lock_by_user(queue, user_id):
                db_task = Task.objects.select_related("data").get(pk=task)
                db_job = Job.objects.select_related("segment").get(pk=job) if job else None
                total_frames: int | None = None
                if db_task.data is not None:
                    if only_unannotated:
                        # Known only when the run starts: earlier runs in the queue add labels
                        total_frames = None
                    elif lambda_func.kind == FunctionKind.DETECTOR:
                        total_frames = len(
                            get_valid_frames(
                                LambdaJob._select_frames(db_task, db_job, frames=frames),
                                db_task.data.deleted_frames,
                            )
                        )
                    elif lambda_func.kind == FunctionKind.REID:
                        total_frames = len(LambdaJob._get_frame_set(db_task, db_job))

                meta = LambdaRQMeta.build_for(
                    request=request,
                    request_manager_cls=type(self),
                    instance=db_job if db_job is not None else db_task,
                    function_id=lambda_func.id,
                    total_frames=total_frames,
                )
                rq_job = queue.create_job(
                    LambdaJob(None),
                    job_id=rq_id,
                    meta=meta,
                    kwargs={
                        "function": lambda_func,
                        "threshold": threshold,
                        "task": task,
                        "job": job,
                        "cleanup": cleanup,
                        "conv_mask_to_poly": conv_mask_to_poly,
                        "mapping": mapping,
                        "max_distance": max_distance,
                        "roi": roi,
                        "frames": frames,
                        "only_unannotated": only_unannotated,
                        "existing_labels": existing_labels,
                    },
                    depends_on=define_dependent_job(queue, user_id, rq_id=rq_id),
                    result_ttl=self.RESULT_TTL.total_seconds(),
                    failure_ttl=self.FAILED_TTL.total_seconds(),
                )

                queue.enqueue_job(rq_job)

        return LambdaJob(rq_job)

    def fetch_job(self, pk):
        queue = self._get_queue()
        rq_job = queue.fetch_job(pk)
        if rq_job is None or not LambdaRQMeta.for_job(rq_job).lambda_:
            raise ValidationError(
                "{} lambda job is not found".format(pk), code=status.HTTP_404_NOT_FOUND
            )

        return LambdaJob(rq_job)


class DetectionResultConverter:
    def __init__(self, db_task: Task) -> None:
        self._labels = self._convert_labels(db_task.get_labels(prefetch=True))

    @staticmethod
    def _parse_score(raw_value: Any) -> float:
        if raw_value is None or isinstance(raw_value, bool):
            return DEFAULT_ANNOTATION_SCORE
        try:
            score = float(raw_value)
        except (TypeError, ValueError):
            return DEFAULT_ANNOTATION_SCORE
        if not math.isfinite(score):
            return DEFAULT_ANNOTATION_SCORE
        score = min(1.0, max(0.0, score))
        if score == 0.0:
            score = 0.0
        return score

    @classmethod
    def _convert_labels(cls, db_labels) -> dict:
        labels = {}
        for label in db_labels:
            labels[label.name] = {"id": label.id, "attributes": {}, "type": label.type}
            if label.type == "skeleton":
                labels[label.name]["sublabels"] = cls._convert_labels(label.sublabels.all())
            for attr in label.attributespec_set.values():
                labels[label.name]["attributes"][attr["name"]] = attr["id"]
        return labels

    def convert(self, *, conv_mask_to_poly: bool, frame: int, annotations: list) -> dict:
        data = {"tags": [], "shapes": []}

        for anno in annotations:
            if parsed := self._parse_anno(
                labels=self._labels, conv_mask_to_poly=conv_mask_to_poly, frame=frame, anno=anno
            ):
                if anno["type"].lower() == "tag":
                    data["tags"].append(parsed)
                else:
                    data["shapes"].append(parsed)

        serializer = LabeledDataSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data

    def _parse_anno(
        self, *, labels: dict, conv_mask_to_poly: bool, frame: int, anno: dict
    ) -> dict | None:
        label = labels.get(anno["label"])
        if label is None:
            # Invalid label provided
            return None

        attrs = [
            {"spec_id": label["attributes"][attr["name"]], "value": attr["value"]}
            for attr in anno.get("attributes", [])
            if attr["name"] in label["attributes"]
        ]

        if anno["type"].lower() == "tag":
            return {
                "frame": frame,
                "label_id": label["id"],
                "source": "auto",
                "attributes": attrs,
                "group": None,
                "score": self._parse_score(anno.get("confidence")),
            }
        else:
            shape = {
                "frame": frame,
                "label_id": label["id"],
                "source": "auto",
                "attributes": attrs,
                "group": anno["group_id"] if "group_id" in anno else None,
                "type": anno["type"],
                "occluded": False,
                "outside": anno.get("outside", False),
                "points": (
                    anno.get("mask", []) if anno["type"] == "mask" else anno.get("points", [])
                ),
                "z_order": 0,
                "score": self._parse_score(anno.get("confidence")),
            }

            if shape["type"] in ("rectangle", "ellipse"):
                shape["rotation"] = anno.get("rotation", 0)

            if anno["type"] == "mask" and "points" in anno and conv_mask_to_poly:
                shape["type"] = "polygon"
                shape["points"] = anno["points"]
            elif anno["type"] == "mask":
                [xtl, ytl, xbr, ybr] = shape["points"][-4:]
                cut_points = shape["points"][:-4]
                rle = mask_tools.mask_to_rle(np.array(cut_points)[:, np.newaxis])["counts"].tolist()
                rle.extend([xtl, ytl, xbr, ybr])
                shape["points"] = rle

            if shape["type"] == "skeleton":
                parsed_elements = [
                    parsed
                    for x in anno.get("elements", [])
                    if (
                        parsed := self._parse_anno(
                            labels=label["sublabels"],
                            conv_mask_to_poly=conv_mask_to_poly,
                            frame=frame,
                            anno=x,
                        )
                    )
                    is not None
                ]

                # find a center to set position of missing points
                center = [0, 0]
                for element in parsed_elements:
                    center[0] += element["points"][0]
                    center[1] += element["points"][1]
                center[0] /= len(parsed_elements) or 1
                center[1] /= len(parsed_elements) or 1

                def _map(sublabel_body):
                    try:
                        return next(
                            filter(lambda x: x["label_id"] == sublabel_body["id"], parsed_elements)
                        )
                    except StopIteration:
                        return {
                            "frame": frame,
                            "label_id": sublabel_body["id"],
                            "source": "auto",
                            "attributes": [],
                            "group": None,
                            "type": sublabel_body["type"],
                            "occluded": False,
                            "points": center,
                            "outside": True,
                            "z_order": 0,
                            "score": DEFAULT_ANNOTATION_SCORE,
                        }

                shape["elements"] = list(map(_map, label["sublabels"].values()))
                if all(element["outside"] for element in shape["elements"]):
                    return None

            return shape


class DetectionResultCollector:
    def __init__(self, task: Task, job: Job | None) -> None:
        self._task = task
        self._job = job

        self._reset()

    def add(self, data: dict) -> None:
        self._data["tags"] += data["tags"]
        self._data["shapes"] += data["shapes"]

        assert not data["tracks"]

    def submit(self):
        if self._is_empty():
            return

        if self._job:
            dm.task.patch_job_data(self._job.id, self._data, PatchAction.CREATE)
        else:
            dm.task.patch_task_data(self._task.id, self._data, PatchAction.CREATE)

        self._reset()

    def _is_empty(self) -> bool:
        return not (self._data["tags"] or self._data["shapes"])

    def _reset(self) -> None:
        s = LabeledDataSerializer(data={})
        s.is_valid(raise_exception=True)

        self._data = s.validated_data


class LambdaJob:
    def __init__(self, job):
        self.job = job

    def to_dict(self):
        lambda_func = self.job.kwargs.get("function")
        rq_meta = LambdaRQMeta.for_job(self.job)
        failed_frames = rq_meta.failed_frames or []
        processed_frames = rq_meta.processed_frames if rq_meta.processed_frames is not None else 0
        speed = rq_meta.speed
        dict_ = {
            "id": self.job.id,
            "function": {
                "id": lambda_func.id if lambda_func else None,
                "threshold": self.job.kwargs.get("threshold"),
                "task": self.job.kwargs.get("task"),
                **(
                    {
                        "job": self.job.kwargs["job"],
                    }
                    if self.job.kwargs.get("job")
                    else {}
                ),
            },
            "status": self.job.get_status(),
            "progress": rq_meta.progress,
            "processed_frames": processed_frames,
            "total_frames": rq_meta.total_frames,
            "failed_frames": failed_frames,
            "failed_frames_count": len(failed_frames),
            "speed": float(speed) if speed is not None else None,
            "enqueued": self.job.enqueued_at,
            "started": self.job.started_at,
            "ended": self.job.ended_at,
            "exc_info": self.job.exc_info,
        }
        if dict_["status"] == rq.job.JobStatus.DEFERRED:
            dict_["status"] = rq.job.JobStatus.QUEUED.value

        return dict_

    def get_task(self):
        return self.job.kwargs.get("task")

    def get_job(self):
        return self.job.kwargs.get("job")

    def get_owner(self):
        return LambdaRQMeta.for_job(self.job).user

    def get_status(self):
        return self.job.get_status()

    @property
    def is_finished(self):
        return self.get_status() == rq.job.JobStatus.FINISHED

    @property
    def is_queued(self):
        return self.get_status() == rq.job.JobStatus.QUEUED

    @property
    def is_failed(self):
        return self.get_status() == rq.job.JobStatus.FAILED

    @property
    def is_started(self):
        return self.get_status() == rq.job.JobStatus.STARTED

    @property
    def is_deferred(self):
        return self.get_status() == rq.job.JobStatus.DEFERRED

    @property
    def is_scheduled(self):
        return self.get_status() == rq.job.JobStatus.SCHEDULED

    def delete(self):
        if settings.ONE_RUNNING_JOB_IN_QUEUE_PER_USER and is_rq_job_active(self.job):
            # Later runs of the user wait for this one and would never start after its deletion
            self.job.cancel(enqueue_dependents=True)
        self.job.delete()

    @classmethod
    def _call_detector(
        cls,
        function: LambdaFunction,
        db_task: Task,
        threshold: float,
        mapping: dict[str, str] | None,
        conv_mask_to_poly: bool,
        *,
        db_job: Job | None = None,
        roi: list | None = None,
        cleanup: bool = False,
        delete_existing: Callable[[], None] | None = None,
        frames: list[int] | None = None,
        only_unannotated: bool = False,
        existing_labels: str | None = None,
    ) -> int:
        if existing_labels:
            collector = ReautoCollector(db_job, existing_labels, roi)
            on_frame = collector.start_frame
        else:
            collector = DetectionResultCollector(db_task, db_job)
            on_frame = lambda frame: None
        converter = DetectionResultConverter(db_task)
        frame_set = cls._select_frames(
            db_task, db_job, frames=frames, only_unannotated=only_unannotated
        )

        return run_detector(
            function,
            db_task,
            threshold=threshold,
            mapping=mapping,
            conv_mask_to_poly=conv_mask_to_poly,
            cleanup=cleanup,
            db_job=db_job,
            roi=roi,
            frame_set=frame_set,
            collector=collector,
            converter=converter,
            update_progress=cls._update_progress,
            delete_existing=delete_existing or (lambda: None),
            on_frame=on_frame,
        )

    @staticmethod
    # progress is in [0, 1] range
    def _update_progress(
        progress: float,
        failed_frames: list[int] | None = None,
        *,
        processed_frames: int | None = None,
        total_frames: int | None = None,
        speed: float | None = None,
    ):
        job = rq.get_current_job()
        if job is None:
            return True

        rq_job_meta = LambdaRQMeta.for_job(job)
        # If the job has been deleted, get_status will return None. Thus it will
        # exit the loop.
        rq_job_meta.progress = int(progress * 100)
        if failed_frames is not None:
            rq_job_meta.failed_frames = list(failed_frames)
        if processed_frames is not None:
            rq_job_meta.processed_frames = processed_frames
        if total_frames is not None:
            rq_job_meta.total_frames = total_frames
        rq_job_meta.speed = speed
        rq_job_meta.save()

        return job.get_status()

    @classmethod
    def _get_frame_set(cls, db_task: Task, db_job: Job | None):
        if db_job:
            task_data = db_task.data
            data_start_frame = task_data.start_frame
            step = task_data.get_frame_step()
            frame_set = sorted(
                (abs_id - data_start_frame) // step for abs_id in db_job.segment.frame_set
            )
        else:
            frame_set = range(db_task.data.size)

        return frame_set

    @classmethod
    def _select_frames(
        cls,
        db_task: Task,
        db_job: Job | None,
        *,
        frames: list[int] | None = None,
        only_unannotated: bool = False,
    ):
        frame_set = cls._get_frame_set(db_task, db_job)
        if frames is not None:
            requested = set(frames)
            frame_set = [frame for frame in frame_set if frame in requested]
        if only_unannotated:
            annotated = get_annotated_frames(db_task, db_job)
            frame_set = [frame for frame in frame_set if frame not in annotated]

        return frame_set

    @classmethod
    def _call_reid(
        cls,
        function: LambdaFunction,
        db_task: Task,
        threshold: float,
        max_distance: int,
        *,
        db_job: Job | None = None,
    ) -> int:
        if db_job:
            data = dm.task.get_job_data(db_job.id)
        else:
            data = dm.task.get_task_data(db_task.id)

        frame_set = cls._get_frame_set(db_task, db_job)
        total_frames = len(frame_set)
        if not frame_set:
            cls._update_progress(1.0, processed_frames=0, total_frames=0, speed=None)
            return 0

        if not cls._update_progress(0.0, processed_frames=0, total_frames=total_frames, speed=None):
            return 0

        boxes_by_frame = {frame: [] for frame in frame_set}
        shapes_without_boxes = []
        for shape in data["shapes"]:
            if shape["type"] == str(ShapeType.RECTANGLE):
                boxes_by_frame[shape["frame"]].append(shape)
            else:
                shapes_without_boxes.append(shape)

        paths = {}
        invocation_count = 0
        total_pairs = len(frame_set) - 1
        if total_pairs == 0:
            cls._update_progress(
                1.0, processed_frames=total_frames, total_frames=total_frames, speed=None
            )
        frame_provider = TaskFrameProvider(db_task)
        started_at = time.monotonic()
        try:
            for i, (frame0, frame1) in enumerate(zip(frame_set[:-1], frame_set[1:])):
                boxes0 = boxes_by_frame[frame0]
                for box in boxes0:
                    if "path_id" not in box:
                        path_id = len(paths)
                        paths[path_id] = [box]
                        box["path_id"] = path_id

                boxes1 = boxes_by_frame[frame1]
                if boxes0 and boxes1:
                    matching = invoke_with_retry(
                        lambda f0=frame0, f1=frame1, b0=boxes0, b1=boxes1: function.invoke(
                            db_task,
                            db_job=db_job,
                            data={
                                "frame0": f0,
                                "frame1": f1,
                                "boxes0": b0,
                                "boxes1": b1,
                                "threshold": threshold,
                                "max_distance": max_distance,
                            },
                            frame_provider=frame_provider,
                        )
                    )
                    invocation_count += 1

                    for idx0, idx1 in enumerate(matching):
                        if idx1 >= 0:
                            path_id = boxes0[idx0]["path_id"]
                            boxes1[idx1]["path_id"] = path_id
                            paths[path_id].append(boxes1[idx1])

                processed = i + 2
                elapsed = time.monotonic() - started_at
                speed = (processed / elapsed) if elapsed > 0 else None
                if not LambdaJob._update_progress(
                    (i + 1) / total_pairs,
                    processed_frames=processed,
                    total_frames=total_frames,
                    speed=speed,
                ):
                    break
        finally:
            frame_provider.unload()

        for box in boxes_by_frame[frame_set[-1]]:
            if "path_id" not in box:
                path_id = len(paths)
                paths[path_id] = [box]
                box["path_id"] = path_id

        tracks = []
        for path_id in paths:
            box0 = paths[path_id][0]
            tracks.append(
                {
                    "label_id": box0["label_id"],
                    "group": None,
                    "attributes": [],
                    "frame": box0["frame"],
                    "shapes": paths[path_id],
                    "source": str(SourceType.AUTO),
                }
            )

            for box in tracks[-1]["shapes"]:
                box.pop("id", None)
                box.pop("path_id")
                box.pop("group")
                box.pop("label_id")
                box.pop("source")
                box["outside"] = False
                box["attributes"] = []

        for track in tracks:
            if track["shapes"][-1]["frame"] != frame_set[-1]:
                box = track["shapes"][-1].copy()
                box["outside"] = True
                box["frame"] += 1
                track["shapes"].append(box)

        if tracks:
            data["shapes"] = shapes_without_boxes
            data["tracks"].extend(tracks)

            serializer = LabeledDataSerializer(data=data)
            if serializer.is_valid(raise_exception=True):
                if db_job:
                    dm.task.put_job_data(db_job.id, serializer.data)
                else:
                    dm.task.put_task_data(db_task.id, serializer.data)

        return invocation_count

    @classmethod
    def __call__(cls, function, task: int, cleanup: bool, **kwargs):
        # TODO: need logging
        db_job = None
        if job := kwargs.get("job"):
            db_job = Job.objects.select_related("segment", "segment__task").get(pk=job)
            db_task = db_job.segment.task
        else:
            db_task = Task.objects.get(pk=task)

        def delete_existing() -> None:
            if db_job:
                dm.task.delete_job_data(db_job.id)
            else:
                dm.task.delete_task_data(db_task.id)

        count = 0
        if function.kind == FunctionKind.DETECTOR:
            count = cls._call_detector(
                function,
                db_task,
                kwargs.get("threshold"),
                kwargs.get("mapping"),
                kwargs.get("conv_mask_to_poly"),
                db_job=db_job,
                roi=kwargs.get("roi"),
                cleanup=cleanup,
                delete_existing=delete_existing,
                frames=kwargs.get("frames"),
                only_unannotated=kwargs.get("only_unannotated", False),
                existing_labels=kwargs.get("existing_labels"),
            )
        else:
            snapshot_path = create_snapshot(
                db_task.id,
                db_job.id if db_job else None,
                function_id=getattr(function, "id", None),
            )
            try:
                if cleanup:
                    delete_existing()

                if function.kind == FunctionKind.REID:
                    count = cls._call_reid(
                        function,
                        db_task,
                        kwargs.get("threshold"),
                        kwargs.get("max_distance"),
                        db_job=db_job,
                    )
            finally:
                if snapshot_path is not None:
                    try:
                        record_snapshot_post_run(
                            snapshot_path,
                            task_id=db_task.id,
                            job_id=db_job.id if db_job else None,
                        )
                    except Exception:
                        slogger.glob.warning(
                            "Failed to record post-run snapshot digest for task %s%s",
                            db_task.id,
                            f" job {db_job.id}" if db_job else "",
                            exc_info=True,
                        )

        if count:
            rq_job = rq.get_current_job()
            if rq_job is not None:
                rq_job_meta = LambdaRQMeta.for_job(rq_job)
                internal_ai_agent_function_call_signal.send(
                    sender=function,
                    user_id=rq_job_meta.user.id,
                    org_id=rq_job_meta.org_id,
                    count=count,
                )


def return_response(success_code=status.HTTP_200_OK):
    def wrap_response(func):
        @wraps(func)
        def func_wrapper(*args, **kwargs):
            data = None
            status_code = success_code
            api_key = getattr(settings, "AI_ENGINE_API_KEY", "")
            base_url = getattr(settings, "AI_ENGINE_URL", "")
            try:
                data = func(*args, **kwargs)
            except AIEngineAuthError as err:
                status_code = status.HTTP_502_BAD_GATEWAY
                data = sanitize_error_message(str(err), api_key, base_url)
            except requests.ConnectionError as err:
                status_code = status.HTTP_503_SERVICE_UNAVAILABLE
                data = sanitize_error_message(str(err), api_key, base_url)
            except requests.HTTPError as err:
                status_code = err.response.status_code
                data = sanitize_error_message(str(err), api_key, base_url)
            except requests.Timeout as err:
                status_code = status.HTTP_504_GATEWAY_TIMEOUT
                data = sanitize_error_message(str(err), api_key, base_url)
            except requests.RequestException as err:
                status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
                data = sanitize_error_message(str(err), api_key, base_url)
            except ValidationError as err:
                status_code = err.code or status.HTTP_400_BAD_REQUEST
                data = err.message
            except ObjectDoesNotExist as err:
                status_code = status.HTTP_400_BAD_REQUEST
                data = str(err)

            return Response(data=data, status=status_code)

        return func_wrapper

    return wrap_response


@extend_schema(tags=["lambda"])
@extend_schema_view(
    retrieve=extend_schema(
        operation_id="lambda_retrieve_functions",
        summary="Method returns the information about the function",
        responses={
            "200": OpenApiResponse(
                response=OpenApiTypes.OBJECT, description="Information about the function"
            ),
        },
    ),
    list=extend_schema(
        operation_id="lambda_list_functions", summary="Method returns a list of functions"
    ),
)
class FunctionViewSet(viewsets.ViewSet):
    lookup_value_regex = "[a-zA-Z0-9][a-zA-Z0-9_.-]*"
    lookup_field = "func_id"
    iam_supports_organization_params = False
    iam_permission_class = LambdaPermission
    serializer_class = None

    @return_response()
    def list(self, request):
        gateway = AIEngineGateway()
        return [f.to_dict() for f in gateway.list()]

    @return_response()
    def retrieve(self, request, func_id):
        self.check_object_permissions(request, func_id)
        safe_id = validate_safe_model_name(func_id)
        gateway = AIEngineGateway()
        return gateway.get(safe_id).to_dict()

    @extend_schema(
        description=textwrap.dedent("""\
            Allows to execute a function for immediate computation.

            Intended for short-lived executions, useful for interactive calls.

            When executed for interactive annotation, the job id must be specified
            in the 'job' input field. The task id is not required in this case,
            but if it is specified, it must match the job task id.
        """),
        request=inline_serializer(
            "OnlineFunctionCall",
            fields={
                "job": serializers.IntegerField(required=False),
                "task": serializers.IntegerField(required=False),
            },
        ),
        responses=OpenApiResponse(description="Returns function invocation results"),
    )
    @return_response()
    def call(self, request, func_id):
        self.check_object_permissions(request, func_id)
        safe_id = validate_safe_model_name(func_id)
        try:
            job_id = request.data.get("job")
            job = None
            if job_id is not None:
                job = Job.objects.get(id=job_id)
                task_id = job.get_task_id()
            else:
                task_id = request.data["task"]

            db_task = Task.objects.get(pk=task_id)
        except (KeyError, ObjectDoesNotExist) as err:
            raise ValidationError(
                "`{}` lambda function was run ".format(safe_id)
                + "with wrong arguments ({})".format(str(err)),
                code=status.HTTP_400_BAD_REQUEST,
            )

        if db_task.media_type == MediaType.AUDIO:
            raise serializers.ValidationError("Auto-annotation is not available in audio tasks")

        gateway = AIEngineGateway()
        lambda_func = gateway.get(safe_id)

        converter = None

        if lambda_func.kind == FunctionKind.DETECTOR:
            converter = DetectionResultConverter(db_task)

        response = lambda_func.invoke(
            db_task,
            request.data,  # TODO: better to add validation via serializer for these data
            db_job=job,
            converter=converter,
            is_interactive=True,
            request=request,
        )

        handle_function_call(
            safe_id,
            db_task,
            category="interactive",
            parameters={
                param_name: param_value
                for param_name, _ in LambdaFunction.FRAME_PARAMETERS
                for param_value in [request.data.get(param_name)]
                if param_value is not None
            },
        )

        return response


@extend_schema(tags=["lambda"])
@extend_schema_view(
    retrieve=extend_schema(
        operation_id="lambda_retrieve_requests",
        summary="Method returns the status of the request",
        parameters=[
            OpenApiParameter(
                "id",
                location=OpenApiParameter.PATH,
                type=OpenApiTypes.STR,
                description="Request id",
            ),
        ],
        responses={"200": FunctionCallSerializer},
    ),
    list=extend_schema(
        operation_id="lambda_list_requests",
        summary="Method returns a list of requests",
        responses={"200": FunctionCallSerializer(many=True)},
    ),
    create=extend_schema(
        parameters=ORGANIZATION_OPEN_API_PARAMETERS,
        summary="Method calls the function",
        request=FunctionCallRequestSerializer,
        responses={"200": FunctionCallSerializer},
    ),
    destroy=extend_schema(
        operation_id="lambda_delete_requests",
        summary="Method cancels the request",
        parameters=[
            OpenApiParameter(
                "id",
                location=OpenApiParameter.PATH,
                type=OpenApiTypes.STR,
                description="Request id",
            ),
        ],
    ),
)
class RequestViewSet(viewsets.ViewSet):
    iam_supports_organization_params = False
    iam_permission_class = LambdaRequestPermission
    serializer_class = None

    @return_response()
    def list(self, request):
        queue = LambdaQueue()
        queued_jobs = queue.get_jobs()
        queued_task_ids = set(
            job.get_task() for job in queued_jobs if job.get_task() and job.get_job() is None
        )
        queued_job_ids = set(job.get_job() for job in queued_jobs if job.get_job() is not None)
        visible_task_ids = set()
        if queued_task_ids:
            perm = TaskPermission.create_scope_list(request)

            queryset = perm.filter(Task.objects).values_list("id", flat=True)

            # Avoid big DB requests
            for queued_task_ids_chunk in take_by(sorted(queued_task_ids), 1000):
                visible_task_ids.update(queryset.filter(id__in=queued_task_ids_chunk))

        # An assignee of a job does not have to see the whole task
        visible_job_ids = set()
        if queued_job_ids:
            perm = JobPermission.create_scope_list(request)

            queryset = perm.filter(Job.objects).values_list("id", flat=True)

            for queued_job_ids_chunk in take_by(sorted(queued_job_ids), 1000):
                visible_job_ids.update(queryset.filter(id__in=queued_job_ids_chunk))

        # Runs are shown only to users who may change annotations of their target
        editable_targets: dict[tuple[int, int | None], bool] = {}

        def is_visible(job: LambdaJob) -> bool:
            if job.get_job() is not None:
                return job.get_job() in visible_job_ids
            return job.get_task() in visible_task_ids

        def is_editable(job: LambdaJob) -> bool:
            target = (job.get_task(), job.get_job())
            if target not in editable_targets:
                try:
                    permission = create_update_annotations_permission(request, *target)
                    editable_targets[target] = permission.check_access().allow
                except NotFound:
                    editable_targets[target] = False
            return editable_targets[target]

        rq_jobs = [
            job.to_dict()
            for job in queued_jobs
            if is_visible(job) and is_editable(job)
        ]

        response_serializer = FunctionCallSerializer(rq_jobs, many=True)
        return response_serializer.data

    @return_response()
    def create(self, request):
        request_serializer = FunctionCallRequestSerializer(data=request.data)
        request_serializer.is_valid(raise_exception=True)
        request_data = request_serializer.validated_data

        try:
            function = request_data["function"]
            threshold = request_data.get("threshold")
            task = request_data["task"]
            job = request_data.get("job", None)
            cleanup = request_data.get("cleanup", False)
            conv_mask_to_poly = request_data.get("conv_mask_to_poly", False)
            mapping = request_data.get("mapping")
            max_distance = request_data.get("max_distance")
            roi = request_data.get("roi")
            only_unannotated = request_data.get("only_unannotated", False)
            existing_labels = request_data.get("existing_labels")
            start_frame = request_data.get("start_frame")
            stop_frame = request_data.get("stop_frame")
        except KeyError as err:
            raise ValidationError(
                "`{}` lambda function was run ".format(request_data.get("function", "undefined"))
                + "with wrong arguments ({})".format(str(err)),
                code=status.HTTP_400_BAD_REQUEST,
            )

        if only_unannotated and cleanup:
            raise ValidationError(
                "Existing annotations cannot be removed in a run on frames without annotations",
                code=status.HTTP_400_BAD_REQUEST,
            )

        if existing_labels and (cleanup or only_unannotated):
            raise ValidationError(
                "existing_labels cannot be used together with cleanup or only_unannotated",
                code=status.HTTP_400_BAD_REQUEST,
            )

        has_frame_range = start_frame is not None or stop_frame is not None
        if has_frame_range and cleanup:
            raise ValidationError(
                "Cleanup removes the annotations of all frames, it cannot be used with a frame range",
                code=status.HTTP_400_BAD_REQUEST,
            )
        if (existing_labels or has_frame_range) and job is None:
            raise ValidationError(
                "existing_labels, start_frame and stop_frame need a job",
                code=status.HTTP_400_BAD_REQUEST,
            )

        function = validate_safe_model_name(function)

        db_task = Task.objects.get(pk=task)

        if job is not None:
            db_job = Job.objects.select_related("segment").get(pk=job)
            if db_job.segment.task_id != db_task.id:
                raise serializers.ValidationError(f"Job task ID does not match task ID")

        ensure_task_is_initialized(task=db_task)

        if db_task.media_type == MediaType.AUDIO:
            raise serializers.ValidationError("Auto-annotation is not available in audio tasks")

        gateway = AIEngineGateway()
        queue = LambdaQueue()
        lambda_func = gateway.get(function)
        if roi is not None and lambda_func.kind != FunctionKind.DETECTOR:
            raise ValidationError(
                f"ROI is not supported for {lambda_func.kind} functions",
                code=status.HTTP_400_BAD_REQUEST,
            )
        if roi is not None and lambda_func.kind == FunctionKind.DETECTOR:
            ROIHelper.validate_task_roi(task, roi)
        if (
            only_unannotated or existing_labels or has_frame_range
        ) and lambda_func.kind != FunctionKind.DETECTOR:
            raise ValidationError(
                f"Frames cannot be selected for {lambda_func.kind} functions",
                code=status.HTTP_400_BAD_REQUEST,
            )

        frames = None
        if has_frame_range:
            frames = [
                frame
                for frame in LambdaJob._get_frame_set(db_task, db_job)
                if (start_frame is None or frame >= start_frame)
                and (stop_frame is None or frame <= stop_frame)
            ]
            if not frames:
                raise ValidationError(
                    "The job has no frames in this range", code=status.HTTP_400_BAD_REQUEST
                )

        rq_job = queue.enqueue(
            lambda_func,
            threshold,
            task,
            mapping,
            cleanup,
            conv_mask_to_poly,
            max_distance,
            request,
            job=job,
            roi=roi,
            frames=frames,
            only_unannotated=only_unannotated,
            existing_labels=existing_labels,
        )

        handle_function_call(function, job or task, category="batch")

        response_serializer = FunctionCallSerializer(rq_job.to_dict())
        return response_serializer.data

    @extend_schema(
        operation_id="lambda_retry_requests",
        summary="Method runs the function again on the failed frames of a finished request",
        parameters=[
            OpenApiParameter(
                "id",
                location=OpenApiParameter.PATH,
                type=OpenApiTypes.STR,
                description="Request id",
            ),
        ],
        request=None,
        responses={
            "200": FunctionCallSerializer,
            "409": OpenApiResponse(description="The request is active or has been replaced"),
        },
    )
    @action(detail=True, methods=["POST"], serializer_class=None)
    @return_response()
    def retry(self, request, pk):
        queue = LambdaQueue()
        previous_run = queue.fetch_job(pk)
        self.check_object_permissions(request, previous_run)

        if is_rq_job_active(previous_run.job):
            raise ValidationError(
                "The request has not finished yet", code=status.HTTP_409_CONFLICT
            )

        failed_frames = LambdaRQMeta.for_job(previous_run.job).failed_frames
        if not failed_frames:
            raise ValidationError(
                "The request has no failed frames", code=status.HTTP_400_BAD_REQUEST
            )

        params = previous_run.job.kwargs
        lambda_func = AIEngineGateway().get(params["function"].id)
        rq_job = queue.enqueue(
            lambda_func,
            params.get("threshold"),
            params["task"],
            params.get("mapping"),
            False,  # the other frames of the run must keep their annotations
            params.get("conv_mask_to_poly", False),
            params.get("max_distance"),
            request,
            job=params.get("job"),
            roi=params.get("roi"),
            frames=list(failed_frames),
            existing_labels=params.get("existing_labels"),
            retry_of=previous_run,
        )

        handle_function_call(
            lambda_func.id, params.get("job") or params["task"], category="batch"
        )

        response_serializer = FunctionCallSerializer(rq_job.to_dict())
        return response_serializer.data

    @return_response()
    def retrieve(self, request, pk):
        queue = LambdaQueue()
        rq_job = queue.fetch_job(pk)
        self.check_object_permissions(request, rq_job)

        response_serializer = FunctionCallSerializer(rq_job.to_dict())
        return response_serializer.data

    @return_response(status.HTTP_204_NO_CONTENT)
    def destroy(self, request, pk):
        queue = LambdaQueue()
        rq_job = queue.fetch_job(pk)
        self.check_object_permissions(request, rq_job)
        rq_job.delete()


class UnreadBodyParser(BaseParser):
    """Accepts any body and leaves it unread, so that the view can stream it.

    The CSRF check of session authentication asks for the parsed body before the view runs.
    """

    media_type = "*/*"

    def parse(self, stream, media_type=None, parser_context=None):
        return {}


@extend_schema(tags=["lambda"])
class LambdaHubViewSet(viewsets.ViewSet):
    basename = "lambda_hub"
    detail = False
    iam_supports_organization_params = False
    iam_permission_class = LambdaHubPermission
    serializer_class = None

    @staticmethod
    def _handle_hub_call(fn: Callable[[], tuple[int, Any]]) -> Response:
        api_key = getattr(settings, "AI_ENGINE_API_KEY", "")
        base_url = getattr(settings, "AI_ENGINE_URL", "")
        try:
            status_code, data = fn()
            return Response(data=data, status=status_code)
        except ValidationError as err:
            msg = sanitize_error_message(str(err.message), api_key, base_url)
            return Response(
                data={"detail": msg},
                status=err.code or status.HTTP_400_BAD_REQUEST,
            )
        except AIEngineAuthError as err:
            return Response(
                data={"detail": sanitize_error_message(str(err), api_key, base_url)},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        except requests.ConnectionError as err:
            return Response(
                data={"detail": sanitize_error_message(str(err), api_key, base_url)},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except requests.Timeout as err:
            return Response(
                data={"detail": sanitize_error_message(str(err), api_key, base_url)},
                status=status.HTTP_504_GATEWAY_TIMEOUT,
            )
        except requests.RequestException as err:
            return Response(
                data={"detail": sanitize_error_message(str(err), api_key, base_url)},
                status=status.HTTP_502_BAD_GATEWAY,
            )

    @staticmethod
    def _json_dict_body(request: ExtendedRequest, *, required: bool = False) -> dict[str, Any]:
        data = request.data
        if data is None or data == {}:
            if required:
                raise ValidationError(
                    "Request body must be a non-empty JSON object",
                    code=status.HTTP_400_BAD_REQUEST,
                )
            return {}
        if not isinstance(data, dict):
            raise ValidationError(
                "Request body must be a JSON object",
                code=status.HTTP_400_BAD_REQUEST,
            )
        return dict(data)

    @extend_schema(
        operation_id="lambda_hub_system_info",
        summary="Return Model Hub GPU, VRAM, loaded model, and disk info",
        responses={"200": OpenApiResponse(response=OpenApiTypes.OBJECT)},
    )
    def system_info(self, request: ExtendedRequest) -> Response:
        def _call():
            gateway = AIEngineGateway()
            return gateway.hub_request("GET", "/v1/system", timeout=gateway._metadata_timeout)

        return self._handle_hub_call(_call)

    @extend_schema(
        operation_id="lambda_hub_upload_weights",
        summary="Stream model weights upload to Model Hub staging",
        responses={"201": OpenApiResponse(response=OpenApiTypes.OBJECT)},
    )
    def upload(self, request: ExtendedRequest) -> Response:
        def _call():
            params: dict[str, Any] = {}
            headers: dict[str, str] = {}

            content_type = request._request.META.get("CONTENT_TYPE")
            if content_type:
                headers["Content-Type"] = content_type
            is_multipart = "multipart/form-data" in (content_type or "").lower()

            raw_filename = request.query_params.get("filename")
            raw_x_filename = request.headers.get("X-Filename")
            if raw_filename is not None:
                params["filename"] = validate_upload_filename(raw_filename)
            if raw_x_filename is not None:
                headers["X-Filename"] = validate_upload_filename(raw_x_filename)
            if not is_multipart and raw_filename is None and raw_x_filename is None:
                raise ValidationError(
                    "Missing filename query parameter or X-Filename header",
                    code=status.HTTP_400_BAD_REQUEST,
                )

            expected_sha256 = request.query_params.get("expected_sha256")
            if expected_sha256 is not None:
                params["expected_sha256"] = validate_sha256_hex(expected_sha256)

            stream = make_request_stream(request._request)
            if stream == b"":
                raise ValidationError(
                    "Uploaded weight file is empty (0 bytes)",
                    code=status.HTTP_400_BAD_REQUEST,
                )

            gateway = AIEngineGateway()
            return gateway.hub_request(
                "POST",
                "/v1/uploads",
                timeout=(gateway.connect_timeout, gateway.upload_timeout),
                params=params or None,
                headers=headers or None,
                data=stream,
            )

        return self._handle_hub_call(_call)

    @extend_schema(
        operation_id="lambda_hub_delete_upload",
        summary="Delete a staged weight upload in Model Hub",
        responses={"200": OpenApiResponse(response=OpenApiTypes.OBJECT)},
    )
    def delete_upload(self, request: ExtendedRequest, upload_id: str) -> Response:
        def _call():
            valid_id = validate_upload_id(upload_id)
            gateway = AIEngineGateway()
            quoted_id = urllib.parse.quote(valid_id, safe="")
            return gateway.hub_request(
                "DELETE",
                f"/v1/uploads/{quoted_id}",
                timeout=(gateway.connect_timeout, gateway.read_timeout),
            )

        return self._handle_hub_call(_call)

    @extend_schema(
        operation_id="lambda_hub_inspect_upload",
        summary="Inspect staged model weights in Model Hub",
        responses={"200": OpenApiResponse(response=OpenApiTypes.OBJECT)},
    )
    def inspect_upload(self, request: ExtendedRequest, upload_id: str) -> Response:
        def _call():
            valid_id = validate_upload_id(upload_id)
            body = self._json_dict_body(request, required=False)
            gateway = AIEngineGateway()
            quoted_id = urllib.parse.quote(valid_id, safe="")
            return gateway.hub_request(
                "POST",
                f"/v1/uploads/{quoted_id}/inspect",
                timeout=(gateway.connect_timeout, gateway.management_timeout),
                json_body=body or None,
            )

        return self._handle_hub_call(_call)

    @extend_schema(
        operation_id="lambda_hub_list_models",
        summary="List all registered models in Model Hub",
        responses={"200": OpenApiResponse(response=OpenApiTypes.OBJECT)},
    )
    def list_models(self, request: ExtendedRequest) -> Response:
        def _call():
            gateway = AIEngineGateway()
            return gateway.hub_request("GET", "/v1/models", timeout=gateway._metadata_timeout)

        return self._handle_hub_call(_call)

    @extend_schema(
        operation_id="lambda_hub_register_model",
        summary="Register a staged model in Model Hub",
        responses={"201": OpenApiResponse(response=OpenApiTypes.OBJECT)},
    )
    def register_model(self, request: ExtendedRequest) -> Response:
        def _call():
            body = self._json_dict_body(request, required=True)
            if "upload_id" in body and body["upload_id"] is not None:
                body["upload_id"] = validate_upload_id(body["upload_id"])
            if "name" in body and body["name"] is not None:
                body["name"] = validate_safe_model_name(body["name"])
            gateway = AIEngineGateway()
            return gateway.hub_request(
                "POST",
                "/v1/models",
                timeout=(gateway.connect_timeout, gateway.management_timeout),
                json_body=body,
            )

        return self._handle_hub_call(_call)

    @extend_schema(
        operation_id="lambda_hub_reload_models",
        summary="Reload Model Hub registry and model cache",
        responses={"200": OpenApiResponse(response=OpenApiTypes.OBJECT)},
    )
    def reload_models(self, request: ExtendedRequest) -> Response:
        def _call():
            body = self._json_dict_body(request, required=False)
            if "model" in body and body["model"] is not None:
                body["model"] = validate_safe_model_name(body["model"])
            gateway = AIEngineGateway()
            return gateway.hub_request(
                "POST",
                "/v1/models/reload",
                timeout=(gateway.connect_timeout, gateway.read_timeout),
                json_body=body or None,
            )

        return self._handle_hub_call(_call)

    @extend_schema(
        operation_id="lambda_hub_retrieve_model",
        summary="Retrieve detailed Model Hub model metadata",
        responses={"200": OpenApiResponse(response=OpenApiTypes.OBJECT)},
    )
    def retrieve_model(self, request: ExtendedRequest, model_name: str) -> Response:
        def _call():
            safe_name = validate_safe_model_name(model_name)
            gateway = AIEngineGateway()
            quoted_name = urllib.parse.quote(safe_name, safe="")
            return gateway.hub_request(
                "GET",
                f"/v1/models/{quoted_name}",
                timeout=gateway._metadata_timeout,
            )

        return self._handle_hub_call(_call)

    @extend_schema(
        operation_id="lambda_hub_update_model",
        summary="Update Model Hub model metadata and defaults",
        responses={"200": OpenApiResponse(response=OpenApiTypes.OBJECT)},
    )
    def update_model(self, request: ExtendedRequest, model_name: str) -> Response:
        def _call():
            safe_name = validate_safe_model_name(model_name)
            body = self._json_dict_body(request, required=True)
            gateway = AIEngineGateway()
            quoted_name = urllib.parse.quote(safe_name, safe="")
            return gateway.hub_request(
                "PATCH",
                f"/v1/models/{quoted_name}",
                timeout=(gateway.connect_timeout, gateway.read_timeout),
                json_body=body,
            )

        return self._handle_hub_call(_call)

    @extend_schema(
        operation_id="lambda_hub_delete_model",
        summary="Unregister a model in Model Hub and optionally trash weights",
        responses={"200": OpenApiResponse(response=OpenApiTypes.OBJECT)},
    )
    def delete_model(self, request: ExtendedRequest, model_name: str) -> Response:
        def _call():
            safe_name = validate_safe_model_name(model_name)
            params: dict[str, Any] = {}
            raw_delete_weights = request.query_params.get("delete_weights")
            if raw_delete_weights is not None:
                normalized = raw_delete_weights.strip().lower()
                if normalized not in {"true", "false", "1", "0"}:
                    raise ValidationError(
                        "delete_weights must be a boolean",
                        code=status.HTTP_400_BAD_REQUEST,
                    )
                params["delete_weights"] = "true" if normalized in {"true", "1"} else "false"
            gateway = AIEngineGateway()
            quoted_name = urllib.parse.quote(safe_name, safe="")
            return gateway.hub_request(
                "DELETE",
                f"/v1/models/{quoted_name}",
                timeout=(gateway.connect_timeout, gateway.read_timeout),
                params=params or None,
            )

        return self._handle_hub_call(_call)

    @extend_schema(
        operation_id="lambda_hub_load_model",
        summary="Load a model into VRAM on Model Hub",
        responses={"200": OpenApiResponse(response=OpenApiTypes.OBJECT)},
    )
    def load_model(self, request: ExtendedRequest, model_name: str) -> Response:
        def _call():
            safe_name = validate_safe_model_name(model_name)
            gateway = AIEngineGateway()
            quoted_name = urllib.parse.quote(safe_name, safe="")
            return gateway.hub_request(
                "POST",
                f"/v1/models/{quoted_name}/load",
                timeout=(gateway.connect_timeout, gateway.management_timeout),
            )

        return self._handle_hub_call(_call)

    @extend_schema(
        operation_id="lambda_hub_unload_model",
        summary="Unload a model from VRAM on Model Hub",
        responses={"200": OpenApiResponse(response=OpenApiTypes.OBJECT)},
    )
    def unload_model(self, request: ExtendedRequest, model_name: str) -> Response:
        def _call():
            safe_name = validate_safe_model_name(model_name)
            gateway = AIEngineGateway()
            quoted_name = urllib.parse.quote(safe_name, safe="")
            return gateway.hub_request(
                "POST",
                f"/v1/models/{quoted_name}/unload",
                timeout=(gateway.connect_timeout, gateway.read_timeout),
            )

        return self._handle_hub_call(_call)

    @extend_schema(
        operation_id="lambda_hub_list_versions",
        summary="List retained versions for a model in Model Hub",
        responses={"200": OpenApiResponse(response=OpenApiTypes.OBJECT)},
    )
    def list_versions(self, request: ExtendedRequest, model_name: str) -> Response:
        def _call():
            safe_name = validate_safe_model_name(model_name)
            gateway = AIEngineGateway()
            quoted_name = urllib.parse.quote(safe_name, safe="")
            return gateway.hub_request(
                "GET",
                f"/v1/models/{quoted_name}/versions",
                timeout=gateway._metadata_timeout,
            )

        return self._handle_hub_call(_call)

    @extend_schema(
        operation_id="lambda_hub_replace_weights",
        summary="Replace weights of an existing model in Model Hub",
        responses={"200": OpenApiResponse(response=OpenApiTypes.OBJECT)},
    )
    def replace_weights(self, request: ExtendedRequest, model_name: str) -> Response:
        def _call():
            safe_name = validate_safe_model_name(model_name)
            body = self._json_dict_body(request, required=True)
            if "upload_id" in body and body["upload_id"] is not None:
                body["upload_id"] = validate_upload_id(body["upload_id"])
            gateway = AIEngineGateway()
            quoted_name = urllib.parse.quote(safe_name, safe="")
            return gateway.hub_request(
                "POST",
                f"/v1/models/{quoted_name}/weights",
                timeout=(gateway.connect_timeout, gateway.management_timeout),
                json_body=body,
            )

        return self._handle_hub_call(_call)

    @extend_schema(
        operation_id="lambda_hub_rollback_model",
        summary="Roll back a Model Hub model to a previous version",
        responses={"200": OpenApiResponse(response=OpenApiTypes.OBJECT)},
    )
    def rollback_model(self, request: ExtendedRequest, model_name: str) -> Response:
        def _call():
            safe_name = validate_safe_model_name(model_name)
            body = self._json_dict_body(request, required=False)
            gateway = AIEngineGateway()
            quoted_name = urllib.parse.quote(safe_name, safe="")
            return gateway.hub_request(
                "POST",
                f"/v1/models/{quoted_name}/rollback",
                timeout=(gateway.connect_timeout, gateway.management_timeout),
                json_body=body or None,
            )

        return self._handle_hub_call(_call)

    @extend_schema(
        operation_id="lambda_hub_predict",
        summary="Run base64 image test prediction on Model Hub",
        responses={"200": OpenApiResponse(response=OpenApiTypes.OBJECT)},
    )
    def predict(self, request: ExtendedRequest, model_name: str) -> Response:
        def _call():
            safe_name = validate_safe_model_name(model_name)
            body = self._json_dict_body(request, required=True)
            gateway = AIEngineGateway()
            quoted_name = urllib.parse.quote(safe_name, safe="")
            return gateway.hub_request(
                "POST",
                f"/v1/models/{quoted_name}/predict",
                timeout=(gateway.connect_timeout, gateway.read_timeout),
                json_body=body,
            )

        return self._handle_hub_call(_call)

    @extend_schema(
        operation_id="lambda_hub_predict_file",
        summary="Stream image file test prediction to Model Hub",
        responses={"200": OpenApiResponse(response=OpenApiTypes.OBJECT)},
    )
    def predict_file(self, request: ExtendedRequest, model_name: str) -> Response:
        def _call():
            safe_name = validate_safe_model_name(model_name)
            headers: dict[str, str] = {}
            content_type = request._request.META.get("CONTENT_TYPE")
            if content_type:
                headers["Content-Type"] = content_type

            allowed_params = (
                "conf",
                "iou",
                "imgsz",
                "device",
                "format",
                "output_type",
                "polygon_epsilon",
            )
            params = {
                key: request.query_params[key]
                for key in allowed_params
                if key in request.query_params
            }

            stream = make_request_stream(request._request)
            if stream == b"":
                raise ValidationError(
                    "Request body must not be empty",
                    code=status.HTTP_400_BAD_REQUEST,
                )

            gateway = AIEngineGateway()
            quoted_name = urllib.parse.quote(safe_name, safe="")
            return gateway.hub_request(
                "POST",
                f"/v1/models/{quoted_name}/predict-file",
                timeout=(gateway.connect_timeout, gateway.read_timeout),
                params=params or None,
                headers=headers or None,
                data=stream,
            )

        return self._handle_hub_call(_call)


@extend_schema(tags=["lambda"])
@extend_schema_view(
    retrieve=extend_schema(
        operation_id="lambda_retrieve_preset",
        summary="Method returns details of an autolabel preset",
        responses={"200": AutolabelPresetReadSerializer},
    ),
    list=extend_schema(
        operation_id="lambda_list_presets",
        summary="Method returns a paginated list of autolabel presets",
        parameters=ORGANIZATION_OPEN_API_PARAMETERS,
        responses={"200": AutolabelPresetReadSerializer(many=True)},
    ),
    create=extend_schema(
        operation_id="lambda_create_preset",
        summary="Method creates a project autolabel preset",
        parameters=ORGANIZATION_OPEN_API_PARAMETERS,
        request=AutolabelPresetWriteSerializer,
        responses={"201": AutolabelPresetReadSerializer},
    ),
    partial_update=extend_schema(
        operation_id="lambda_partial_update_preset",
        summary="Method updates a project autolabel preset",
        request=AutolabelPresetWriteSerializer(partial=True),
        responses={"200": AutolabelPresetReadSerializer},
    ),
    destroy=extend_schema(
        operation_id="lambda_delete_preset",
        summary="Method deletes a project autolabel preset",
        responses={"204": OpenApiResponse(description="The preset has been deleted")},
    ),
)
class AutolabelPresetViewSet(
    viewsets.GenericViewSet,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.DestroyModelMixin,
    PartialUpdateModelMixin,
):
    queryset = AutolabelPreset.objects.select_related(
        "project",
        "project__owner",
        "project__assignee",
        "project__organization",
        "created_by",
        "updated_by",
    )

    search_fields = ("name", "function_id")
    simple_filters = (*search_fields, "project_id", "is_default")
    filter_fields = (*simple_filters, "id", "created_date", "updated_date")
    ordering_fields = list(filter_fields)
    ordering = ("-is_default", "id")

    iam_supports_organization_params = True
    iam_permission_class = LambdaPresetPermission

    def get_serializer_class(self):
        if self.request.method in SAFE_METHODS:
            return AutolabelPresetReadSerializer
        return AutolabelPresetWriteSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        if self.action == "list":
            perm = LambdaPresetPermission.create_scope_list(self.request)
            queryset = perm.filter(queryset)
        return queryset


@extend_schema(tags=["lambda"])
class LambdaSnapshotViewSet(viewsets.ViewSet):
    basename = "lambda_snapshot"
    detail = False
    iam_supports_organization_params = False
    iam_permission_class = LambdaSnapshotPermission
    serializer_class = None

    @extend_schema(
        operation_id="lambda_list_snapshots",
        summary="List auto-annotation snapshots for a task or job",
        parameters=[
            OpenApiParameter(
                "task",
                location=OpenApiParameter.QUERY,
                type=OpenApiTypes.INT,
                required=False,
                description="Task ID to list snapshots for",
            ),
            OpenApiParameter(
                "job",
                location=OpenApiParameter.QUERY,
                type=OpenApiTypes.INT,
                required=False,
                description="Job ID to list snapshots for",
            ),
        ],
        responses={"200": SnapshotSummarySerializer(many=True)},
    )
    def list(self, request: ExtendedRequest) -> Response:
        db_task, db_job = resolve_snapshot_target(request, self)
        summaries = list_snapshot_summaries(db_task.id, db_job.id if db_job else None)
        serializer = SnapshotSummarySerializer(summaries, many=True)
        return Response(data=serializer.data, status=status.HTTP_200_OK)

    @extend_schema(
        operation_id="lambda_restore_snapshot",
        summary="Restore annotations from an auto-annotation snapshot",
        parameters=[
            OpenApiParameter(
                "snapshot_id",
                location=OpenApiParameter.PATH,
                type=OpenApiTypes.STR,
                required=True,
                description="Snapshot identifier",
            ),
        ],
        request=SnapshotRestoreRequestSerializer,
        responses={
            "200": SnapshotRestoreResponseSerializer,
            "409": OpenApiResponse(description="An auto-annotation request is currently active"),
        },
    )
    def restore(self, request: ExtendedRequest, snapshot_id: str) -> Response:
        db_task, db_job = resolve_snapshot_target(request, self)
        job_id = db_job.id if db_job else None

        try:
            snapshot_path = find_snapshot(db_task.id, snapshot_id, job_id)
        except ValidationError as err:
            return Response(
                data={"detail": err.message},
                status=err.code or status.HTTP_400_BAD_REQUEST,
            )

        if snapshot_path is None:
            return Response(
                data={"detail": "Snapshot not found"},
                status=status.HTTP_404_NOT_FOUND,
            )

        queue = LambdaQueue()._get_queue()
        task_rq_id = build_request_id(db_task.id)
        with get_rq_lock_for_job(queue, task_rq_id):
            try:
                ensure_no_active_runs(queue, task_id=db_task.id, job_id=job_id)
                snapshot_path = find_snapshot(db_task.id, snapshot_id, job_id)
            except ValidationError as err:
                return Response(
                    data={"detail": err.message},
                    status=err.code or status.HTTP_400_BAD_REQUEST,
                )

            if snapshot_path is None:
                return Response(
                    data={"detail": "Snapshot not found"},
                    status=status.HTTP_404_NOT_FOUND,
                )

            try:
                result = safe_restore_snapshot(
                    snapshot_path,
                    task_id=db_task.id,
                    job_id=job_id,
                )
            except (OSError, EOFError):
                slogger.glob.error(
                    "Failed to read or write autolabel snapshot for task %s%s",
                    db_task.id,
                    f" job {job_id}" if job_id is not None else "",
                    exc_info=True,
                )
                return Response(
                    data={"detail": "Failed to read or write snapshot"},
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR,
                )
            except (ValueError, json.JSONDecodeError) as err:
                return Response(
                    data={"detail": str(err)},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        serializer = SnapshotRestoreResponseSerializer(result)
        return Response(data=serializer.data, status=status.HTTP_200_OK)
