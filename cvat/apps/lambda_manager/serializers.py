# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

import math
from typing import Any

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from drf_spectacular.utils import extend_schema_serializer
from rest_framework import serializers

from cvat.apps.engine.models import Project
from cvat.apps.engine.serializers import BasicUserSerializer
from cvat.apps.lambda_manager import models
from cvat.apps.lambda_manager.reauto import ExistingLabelsMode
from cvat.apps.lambda_manager.validation import validate_safe_model_name


class SublabelMappingEntrySerializer(serializers.Serializer):
    name = serializers.CharField()
    attributes = serializers.DictField(child=serializers.CharField(max_length=64), required=False)


class LabelMappingEntrySerializer(serializers.Serializer):
    name = serializers.CharField()
    attributes = serializers.DictField(child=serializers.CharField(), required=False)
    sublabels = serializers.DictField(
        child=SublabelMappingEntrySerializer(),
        required=False,
        help_text="Label mapping for from the model to the task sublabels within a parent label",
    )


@extend_schema_serializer(
    # The "Request" suffix is added by drf-spectacular automatically
    component_name="FunctionCall"
)
class FunctionCallRequestSerializer(serializers.Serializer):
    function = serializers.CharField(help_text="The name of the function to execute")
    task = serializers.IntegerField(help_text="The id of the task to be annotated")
    job = serializers.IntegerField(required=False, help_text="The id of the job to be annotated")
    max_distance = serializers.IntegerField(required=False)
    threshold = serializers.FloatField(required=False)
    cleanup = serializers.BooleanField(
        help_text="Whether existing annotations should be removed", default=False
    )
    convMaskToPoly = serializers.BooleanField(
        required=False,
        source="conv_mask_to_poly",
        write_only=True,
        help_text="Deprecated; use conv_mask_to_poly instead",
    )
    conv_mask_to_poly = serializers.BooleanField(
        required=False, help_text="Convert mask shapes to polygons"
    )
    mapping = serializers.DictField(
        child=LabelMappingEntrySerializer(),
        required=False,
        help_text="Label mapping from the model to the task labels",
    )
    roi = serializers.ListField(
        child=serializers.IntegerField(),
        min_length=4,
        max_length=4,
        required=False,
        help_text="Region of interest as [xtl, ytl, xbr, ybr]",
    )
    only_unannotated = serializers.BooleanField(
        required=False,
        default=False,
        help_text="Process only the frames that have no annotations when the run starts",
    )
    existing_labels = serializers.ChoiceField(
        choices=ExistingLabelsMode.choices,
        required=False,
        help_text="What to do with the labels of every processed frame of a job. "
        "Without it new annotations are just added",
    )
    start_frame = serializers.IntegerField(
        required=False, min_value=0, help_text="The first frame of a job to process"
    )
    stop_frame = serializers.IntegerField(
        required=False, min_value=0, help_text="The last frame of a job to process"
    )


class FunctionCallParamsSerializer(serializers.Serializer):
    id = serializers.CharField(allow_null=True, help_text="The name of the function")

    task = serializers.IntegerField(allow_null=True, help_text="The id of the task")
    job = serializers.IntegerField(required=False, help_text="The id of the job")

    threshold = serializers.FloatField(allow_null=True)


class FunctionCallSerializer(serializers.Serializer):
    id = serializers.CharField(help_text="Request id")

    function = FunctionCallParamsSerializer()
    status = serializers.CharField(allow_null=True)
    progress = serializers.IntegerField(default=0, allow_null=True)
    processed_frames = serializers.IntegerField(
        default=0, min_value=0, required=False, help_text="Number of processed frames"
    )
    total_frames = serializers.IntegerField(
        min_value=0,
        required=False,
        allow_null=True,
        help_text="Total number of frames to process",
    )
    failed_frames = serializers.ListField(
        child=serializers.IntegerField(), required=False, default=list
    )
    failed_frames_count = serializers.IntegerField(
        default=0, min_value=0, required=False, help_text="Number of failed frames"
    )
    speed = serializers.FloatField(
        min_value=0.0,
        required=False,
        allow_null=True,
        help_text="Processing speed in frames per second",
    )
    enqueued = serializers.DateTimeField(allow_null=True)
    started = serializers.DateTimeField(allow_null=True)
    ended = serializers.DateTimeField(allow_null=True)
    exc_info = serializers.CharField(required=False, allow_null=True)


class AutolabelPresetReadSerializer(serializers.ModelSerializer):
    created_by = BasicUserSerializer(required=False, allow_null=True, read_only=True)
    updated_by = BasicUserSerializer(required=False, allow_null=True, read_only=True)

    class Meta:
        model = models.AutolabelPreset
        fields = (
            "id",
            "project_id",
            "name",
            "function_id",
            "threshold",
            "mapping",
            "conv_mask_to_poly",
            "cleanup",
            "is_default",
            "created_by",
            "updated_by",
            "created_date",
            "updated_date",
        )
        read_only_fields = fields


class AutolabelPresetWriteSerializer(serializers.ModelSerializer):
    project_id = serializers.IntegerField(required=True)
    name = serializers.CharField(max_length=256, required=False, default="Default")
    function_id = serializers.CharField(max_length=128)
    threshold = serializers.FloatField(required=False, allow_null=True, default=None)
    mapping = serializers.DictField(
        child=LabelMappingEntrySerializer(),
        required=False,
        default=dict,
    )
    conv_mask_to_poly = serializers.BooleanField(required=False, default=False)
    cleanup = serializers.BooleanField(required=False, default=False)
    is_default = serializers.BooleanField(required=False, default=False)

    class Meta:
        model = models.AutolabelPreset
        fields = (
            "project_id",
            "name",
            "function_id",
            "threshold",
            "mapping",
            "conv_mask_to_poly",
            "cleanup",
            "is_default",
        )

    # pylint: disable=no-self-use
    def validate_name(self, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise serializers.ValidationError("Preset name must not be blank.")
        return cleaned

    # pylint: disable=no-self-use
    def validate_function_id(self, value: str) -> str:
        try:
            return validate_safe_model_name(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message) from exc

    # pylint: disable=no-self-use
    def validate_threshold(self, value: float | None) -> float | None:
        if value is not None and (not math.isfinite(value) or not (0.0 <= value <= 1.0)):
            raise serializers.ValidationError("threshold must be between 0.0 and 1.0.")
        return value

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if self.instance is not None:
            if "project_id" in attrs and attrs["project_id"] != self.instance.project_id:
                raise serializers.ValidationError(
                    {"project_id": "Changing preset project_id is not allowed."}
                )
            target_project_id = self.instance.project_id
            target_name = attrs.get("name", self.instance.name)
            dup_qs = models.AutolabelPreset.objects.filter(
                project_id=target_project_id, name=target_name
            ).exclude(pk=self.instance.pk)
        else:
            target_project_id = attrs["project_id"]
            if not Project.objects.filter(pk=target_project_id).exists():
                raise serializers.ValidationError(
                    {"project_id": f"The specified project #{target_project_id} does not exist."}
                )
            target_name = attrs.get("name", "Default")
            dup_qs = models.AutolabelPreset.objects.filter(
                project_id=target_project_id, name=target_name
            )

        if dup_qs.exists():
            raise serializers.ValidationError(
                {"name": f"A preset named '{target_name}' already exists for this project."}
            )
        return attrs

    def _current_user(self):
        request = self.context.get("request")
        user = getattr(request, "user", None)
        if user is not None and getattr(user, "is_authenticated", False):
            return user
        return None

    def to_representation(self, instance: models.AutolabelPreset) -> dict[str, Any]:
        return AutolabelPresetReadSerializer(context=self.context).to_representation(instance)

    @transaction.atomic
    def create(self, validated_data: dict[str, Any]) -> models.AutolabelPreset:
        project_id = validated_data.pop("project_id")
        if validated_data.get("is_default"):
            models.AutolabelPreset.objects.filter(
                project_id=project_id, is_default=True
            ).update(is_default=False)

        user = self._current_user()
        try:
            return models.AutolabelPreset.objects.create(
                project_id=project_id,
                created_by=user,
                updated_by=user,
                **validated_data,
            )
        except IntegrityError as exc:
            raise serializers.ValidationError(
                "Could not save preset due to a conflicting preset name or default setting."
            ) from exc

    @transaction.atomic
    def update(
        self, instance: models.AutolabelPreset, validated_data: dict[str, Any]
    ) -> models.AutolabelPreset:
        validated_data.pop("project_id", None)
        if validated_data.get("is_default") is True:
            models.AutolabelPreset.objects.filter(
                project_id=instance.project_id, is_default=True
            ).exclude(pk=instance.pk).update(is_default=False)

        for attr, val in validated_data.items():
            setattr(instance, attr, val)
        user = self._current_user()
        if user is not None:
            instance.updated_by = user

        try:
            instance.save()
        except IntegrityError as exc:
            raise serializers.ValidationError(
                "Could not update preset due to a conflicting preset name or default setting."
            ) from exc
        return instance


class SnapshotCountsSerializer(serializers.Serializer):
    shapes = serializers.IntegerField(min_value=0)
    tags = serializers.IntegerField(min_value=0)
    tracks = serializers.IntegerField(min_value=0)
    intervals = serializers.IntegerField(min_value=0)


class SnapshotSummarySerializer(serializers.Serializer):
    id = serializers.CharField()
    task_id = serializers.IntegerField()
    job_id = serializers.IntegerField(allow_null=True)
    created_at = serializers.DateTimeField(allow_null=True)
    run_finished_at = serializers.DateTimeField(allow_null=True)
    function_id = serializers.CharField(allow_null=True)
    reason = serializers.CharField()
    annotations_changed = serializers.BooleanField()
    counts = SnapshotCountsSerializer()


class SnapshotRestoreRequestSerializer(serializers.Serializer):
    task = serializers.IntegerField(required=False, min_value=0)
    job = serializers.IntegerField(required=False, min_value=0)


class SnapshotRestoreResponseSerializer(serializers.Serializer):
    restored_snapshot_id = serializers.CharField()
    backup_snapshot_id = serializers.CharField()
    task_id = serializers.IntegerField()
    job_id = serializers.IntegerField(allow_null=True)
    annotations_changed = serializers.BooleanField()
    counts = SnapshotCountsSerializer()
