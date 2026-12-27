# Copyright (C) 2022 Intel Corporation
# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

from collections.abc import Mapping
from enum import StrEnum

from django.conf import settings
from django.db.models import Q
from rest_framework.exceptions import ValidationError

from cvat.apps.engine.models import Project
from cvat.apps.engine.permissions import JobPermission, TaskPermission
from cvat.apps.iam.permissions import OpenPolicyAgentPermission


def _is_project_job_staff(project: Project, user_id: int) -> bool:
    if project.owner_id == user_id or project.assignee_id == user_id:
        return True
    return project.tasks.filter(
        Q(owner_id=user_id) | Q(assignee_id=user_id) | Q(segment__job__assignee_id=user_id)
    ).exists()


class LambdaPermission(OpenPolicyAgentPermission):
    class Scopes(StrEnum):
        LIST = "list"
        VIEW = "view"
        CALL_ONLINE = "call:online"

    @classmethod
    def create(cls, request, view, obj, iam_context):
        permissions = []
        scopes = cls.get_scopes(request, view, obj)
        for scope in scopes:
            self = cls.create_base_perm(request, view, scope, iam_context, obj)
            permissions.append(self)

        if job_id := request.data.get("job"):
            perm = JobPermission.create_scope_view_data(iam_context, job_id)
            permissions.append(perm)
        elif task_id := request.data.get("task"):
            perm = TaskPermission.create_scope_view_data(iam_context, task_id)
            permissions.append(perm)

        return permissions

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.url = settings.IAM_OPA_DATA_URL + "/lambda/allow"

    @classmethod
    def _get_scopes(cls, request, view, obj):
        Scopes = cls.Scopes
        return [
            {
                "list": Scopes.LIST,
                "retrieve": Scopes.VIEW,
                "call": Scopes.CALL_ONLINE,
            }[view.action]
        ]

    def get_resource(self):
        return None


class LambdaRequestPermission(OpenPolicyAgentPermission):
    class Scopes(StrEnum):
        LIST = "list"
        CREATE = "create"
        VIEW = "view"
        DELETE = "delete"

    @classmethod
    def create(cls, request, view, obj, iam_context):
        permissions = []
        for scope in cls.get_scopes(request, view, obj):
            self = cls.create_base_perm(request, view, scope, iam_context, obj)
            permissions.append(self)

            if scope == cls.Scopes.CREATE:
                for field, target_permission_class in (
                    ("job", JobPermission),
                    ("task", TaskPermission),
                ):
                    if (target_id := request.data.get(field)) is not None:
                        target_view_data_perm = target_permission_class.create_scope_view_data(
                            iam_context, target_id
                        )
                        permissions.append(target_view_data_perm)
                        permissions.append(
                            target_permission_class(
                                **iam_context,
                                obj=target_view_data_perm.obj,
                                scope=target_view_data_perm.Scopes.UPDATE_ANNOTATIONS,
                            )
                        )
                        break

        if obj:
            if (job_id := obj.get_job()) is not None:
                permissions.append(JobPermission.create_scope_view(request, job_id, iam_context))
            else:
                permissions.append(
                    TaskPermission.create_scope_view(request, obj.get_task(), iam_context)
                )

        return permissions

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.url = settings.IAM_OPA_DATA_URL + "/lambda_requests/allow"

    @classmethod
    def _get_scopes(cls, request, view, obj):
        Scopes = cls.Scopes
        return [
            {
                "list": Scopes.LIST,
                "create": Scopes.CREATE,
                "retrieve": Scopes.VIEW,
                "destroy": Scopes.DELETE,
            }[view.action]
        ]

    def get_resource(self):
        if self.obj:
            return {
                "id": self.obj.job.id,
                "owner": {"id": self.obj.get_owner().id},
            }
        elif self.scope == self.Scopes.CREATE:
            return {
                "id": None,
                "owner": {"id": self.user_id},
            }

        return None


class LambdaHubPermission(OpenPolicyAgentPermission):
    class Scopes(StrEnum):
        LIST = "list"
        VIEW = "view"
        CALL_ONLINE = "call:online"
        MANAGE = "manage"

    @classmethod
    def create(cls, request, view, obj, iam_context):
        return [
            cls.create_base_perm(request, view, scope, iam_context, obj)
            for scope in cls.get_scopes(request, view, obj)
        ]

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.url = settings.IAM_OPA_DATA_URL + "/lambda_hub/allow"

    @classmethod
    def _get_scopes(cls, request, view, obj):
        Scopes = cls.Scopes
        return [
            {
                "list_models": Scopes.LIST,
                "system_info": Scopes.VIEW,
                "retrieve_model": Scopes.VIEW,
                "list_versions": Scopes.VIEW,
                "predict": Scopes.CALL_ONLINE,
                "predict_file": Scopes.CALL_ONLINE,
                "upload": Scopes.MANAGE,
                "delete_upload": Scopes.MANAGE,
                "inspect_upload": Scopes.MANAGE,
                "register_model": Scopes.MANAGE,
                "reload_models": Scopes.MANAGE,
                "update_model": Scopes.MANAGE,
                "delete_model": Scopes.MANAGE,
                "load_model": Scopes.MANAGE,
                "unload_model": Scopes.MANAGE,
                "replace_weights": Scopes.MANAGE,
                "rollback_model": Scopes.MANAGE,
            }[view.action]
        ]

    def get_resource(self):
        return None


class LambdaPresetPermission(OpenPolicyAgentPermission):
    class Scopes(StrEnum):
        LIST = "list"
        VIEW = "view"
        CREATE = "create"
        UPDATE = "update"
        DELETE = "delete"

    @classmethod
    def create(cls, request, view, obj, iam_context):
        permissions = []
        project_id = request.data.get("project_id") if isinstance(request.data, Mapping) else None
        for scope in cls.get_scopes(request, view, obj):
            params = {}
            if scope == cls.Scopes.CREATE:
                params["project_id"] = project_id
            self = cls.create_base_perm(request, view, scope, iam_context, obj, **params)
            permissions.append(self)
        return permissions

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.url = settings.IAM_OPA_DATA_URL + "/lambda_presets/allow"

    @classmethod
    def _get_scopes(cls, request, view, obj):
        Scopes = cls.Scopes
        return [
            {
                "list": Scopes.LIST,
                "retrieve": Scopes.VIEW,
                "create": Scopes.CREATE,
                "partial_update": Scopes.UPDATE,
                "destroy": Scopes.DELETE,
            }[view.action]
        ]

    def get_resource(self):
        if self.obj:
            project = self.obj.project
            return {
                "id": self.obj.id,
                "organization": self.make_id_dict(project.organization_id),
                "project": {
                    "owner": {"id": project.owner_id},
                    "assignee": {"id": project.assignee_id},
                    "is_job_staff": (
                        _is_project_job_staff(project, self.user_id)
                        if self.scope == self.Scopes.VIEW
                        else False
                    ),
                },
            }

        if self.scope == self.Scopes.CREATE:
            raw_project_id = getattr(self, "project_id", None)
            if isinstance(raw_project_id, bool) or not isinstance(raw_project_id, (int, str)):
                raise ValidationError("project_id must be a valid integer")
            try:
                project_id = int(raw_project_id)
            except ValueError as exc:
                raise ValidationError("project_id must be a valid integer") from exc

            try:
                project = Project.objects.select_related("organization").get(id=project_id)
            except Project.DoesNotExist as exc:
                raise ValidationError(str(exc)) from exc

            return {
                "id": None,
                "organization": self.make_id_dict(project.organization_id),
                "project": {
                    "owner": {"id": project.owner_id},
                    "assignee": {"id": project.assignee_id},
                    "is_job_staff": False,
                },
            }

        return None
