# Copyright (C) 2022 Intel Corporation
# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

from django.conf import settings
import django.db.models as models

from cvat.apps.engine.models import Project


class FunctionKind(models.TextChoices):
    DETECTOR = "detector"
    INTERACTOR = "interactor"
    REID = "reid"
    TRACKER = "tracker"


class AutolabelPreset(models.Model):
    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        related_name="autolabel_presets",
        related_query_name="autolabel_preset",
    )
    name = models.CharField(max_length=256)
    function_id = models.CharField(max_length=128)
    threshold = models.FloatField(null=True, blank=True, default=None)
    mapping = models.JSONField(default=dict, blank=True)
    conv_mask_to_poly = models.BooleanField(default=False)
    cleanup = models.BooleanField(default=False)
    is_default = models.BooleanField(default=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_date = models.DateTimeField(auto_now_add=True)
    updated_date = models.DateTimeField(auto_now=True)

    class Meta:
        default_permissions = ()
        ordering = ("-is_default", "id")
        constraints = [
            models.UniqueConstraint(
                fields=("project", "name"),
                name="lambda_unique_preset_name_per_project",
            ),
            models.UniqueConstraint(
                fields=("project",),
                condition=models.Q(is_default=True),
                name="lambda_unique_default_preset_per_project",
            ),
        ]

    @property
    def organization_id(self):
        return self.project.organization_id

    @property
    def organization(self):
        return self.project.organization

    def __str__(self) -> str:
        return f"AutolabelPreset(id={self.id}, project={self.project_id}, name={self.name!r})"
