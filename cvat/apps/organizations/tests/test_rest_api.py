# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

import os
import shutil

from django.conf import settings
from django.contrib.auth.models import Group
from rest_framework import status
from rest_framework.test import APIClient

from cvat.apps.engine import models
from cvat.apps.engine.tests.test_rest_api import create_db_users
from cvat.apps.engine.tests.utils import ApiTestBase, ForceLogin
from cvat.apps.iam.models import User
from cvat.apps.organizations.models import Membership, Organization


class OrganizationsEndpointsDisabledAPITestCase(ApiTestBase):
    @classmethod
    def setUpTestData(cls):
        create_db_users(cls)
        user_group, _ = Group.objects.get_or_create(name="user")
        cls.normal_user = User.objects.create_user(
            username="org_disabled_user", password="org_disabled_user_pw"
        )
        cls.normal_user.groups.set([user_group])

    def test_organization_and_invitation_endpoints_return_404(self):
        list_paths = (
            "/api/organizations",
            "/api/invitations",
            "/api/memberships",
        )
        detail_paths = (
            "/api/organizations/1",
            "/api/invitations/testkey",
            "/api/memberships/1",
        )
        invitation_action_paths = (
            "/api/invitations/testkey/accept",
            "/api/invitations/testkey/decline",
            "/api/invitations/testkey/resend",
        )

        for user in (self.admin, self.normal_user):
            with ForceLogin(user, self.client):
                for path in list_paths:
                    self.assertEqual(self.client.get(path).status_code, status.HTTP_404_NOT_FOUND)
                    self.assertEqual(
                        self.client.post(path, data={}, format="json").status_code,
                        status.HTTP_404_NOT_FOUND,
                    )

                for path in detail_paths:
                    self.assertEqual(self.client.get(path).status_code, status.HTTP_404_NOT_FOUND)
                    self.assertEqual(
                        self.client.patch(path, data={}, format="json").status_code,
                        status.HTTP_404_NOT_FOUND,
                    )
                    self.assertEqual(self.client.delete(path).status_code, status.HTTP_404_NOT_FOUND)

                for path in invitation_action_paths:
                    self.assertEqual(
                        self.client.post(path, data={}, format="json").status_code,
                        status.HTTP_404_NOT_FOUND,
                    )

    def test_write_requests_with_real_session_and_csrf_enforced(self):
        client = APIClient(enforce_csrf_checks=True)
        login_resp = client.post(
            "/api/auth/login",
            data={"username": self.normal_user.username, "password": "org_disabled_user_pw"},
            format="json",
        )
        self.assertEqual(login_resp.status_code, status.HTTP_200_OK, login_resp.content)
        csrf_token = client.cookies[settings.CSRF_COOKIE_NAME].value
        self.assertTrue(csrf_token)

        create_project_resp = client.post(
            "/api/projects",
            data={"name": "csrf_no_org_project"},
            format="json",
            headers={"X-CSRFTOKEN": csrf_token},
        )
        self.assertEqual(
            create_project_resp.status_code, status.HTTP_201_CREATED, create_project_resp.content
        )
        created_project = models.Project.objects.get(id=create_project_resp.json()["id"])
        self.addCleanup(shutil.rmtree, created_project.get_dirname(), ignore_errors=True)

        disabled_org_resp = client.post(
            "/api/organizations",
            data={"slug": "blockedorg", "name": "Blocked Org"},
            format="json",
            headers={"X-CSRFTOKEN": csrf_token},
        )
        self.assertEqual(disabled_org_resp.status_code, status.HTTP_404_NOT_FOUND)


class OrganizationAccessIsolationAPITestCase(ApiTestBase):
    @classmethod
    def setUpTestData(cls):
        user_group, _ = Group.objects.get_or_create(name="user")
        cls.user_a = User.objects.create_user(username="isolation_user_a", password="pw")
        cls.user_a.groups.set([user_group])
        cls.user_b = User.objects.create_user(username="isolation_user_b", password="pw")
        cls.user_b.groups.set([user_group])

        cls.sandbox_project = models.Project.objects.create(
            name="user_a_sandbox_project", owner=cls.user_a
        )
        os.makedirs(cls.sandbox_project.get_dirname(), exist_ok=True)

        data = models.Data.objects.create(
            size=1,
            image_quality=75,
            compressed_chunk_type=models.DataChoice.IMAGESET,
            original_chunk_type=models.DataChoice.IMAGESET,
        )
        os.makedirs(data.get_data_dirname(), exist_ok=True)
        os.makedirs(data.get_upload_dirname(), exist_ok=True)
        cls.sandbox_task = models.Task.objects.create(
            name="user_a_sandbox_task",
            owner=cls.user_a,
            project=cls.sandbox_project,
            data=data,
            media_type=models.MediaType.IMAGE,
            mode=models.TaskMode.ANNOTATION,
        )
        os.makedirs(cls.sandbox_task.get_dirname(), exist_ok=True)
        segment = models.Segment.objects.create(
            task=cls.sandbox_task, start_frame=0, stop_frame=0
        )
        cls.sandbox_job = models.Job.objects.create(segment=segment)

        cls.legacy_org = Organization.objects.create(
            slug="legacyorg", name="Legacy Org", owner=cls.user_a
        )
        Membership.objects.create(
            user=cls.user_a, organization=cls.legacy_org, role=Membership.OWNER, is_active=True
        )
        cls.legacy_project = models.Project.objects.create(
            name="user_a_legacy_project", owner=cls.user_a, organization=cls.legacy_org
        )
        os.makedirs(cls.legacy_project.get_dirname(), exist_ok=True)

        legacy_data = models.Data.objects.create(size=1, image_quality=75)
        os.makedirs(legacy_data.get_data_dirname(), exist_ok=True)
        os.makedirs(legacy_data.get_upload_dirname(), exist_ok=True)
        cls.legacy_task = models.Task.objects.create(
            name="user_a_legacy_task",
            owner=cls.user_a,
            project=cls.legacy_project,
            organization=cls.legacy_org,
            data=legacy_data,
            media_type=models.MediaType.IMAGE,
            mode=models.TaskMode.ANNOTATION,
        )
        os.makedirs(cls.legacy_task.get_dirname(), exist_ok=True)
        cls.addClassCleanup(shutil.rmtree, cls.sandbox_project.get_dirname(), ignore_errors=True)
        cls.addClassCleanup(shutil.rmtree, cls.sandbox_task.get_dirname(), ignore_errors=True)
        cls.addClassCleanup(shutil.rmtree, data.get_data_dirname(), ignore_errors=True)
        cls.addClassCleanup(shutil.rmtree, cls.legacy_project.get_dirname(), ignore_errors=True)
        cls.addClassCleanup(shutil.rmtree, cls.legacy_task.get_dirname(), ignore_errors=True)
        cls.addClassCleanup(shutil.rmtree, legacy_data.get_data_dirname(), ignore_errors=True)

    def _get_as_user(
        self,
        path: str,
        user: User,
        *,
        query_params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ):
        with ForceLogin(user, self.client):
            return self.client.get(path, query_params=query_params, headers=headers)

    def test_ordinary_user_cannot_read_other_users_data_with_org_param_or_header(self):
        sandbox_and_empty_variants = (
            ("no_org", None, None),
            ("empty_org_query", {"org": ""}, None),
            ("empty_org_id_query", {"org_id": ""}, None),
            ("empty_org_header", None, {"X-Organization": ""}),
        )

        for label, query_params, headers in sandbox_and_empty_variants:
            with self.subTest(variant=label):
                projects_resp = self._get_as_user(
                    "/api/projects", self.user_b, query_params=query_params, headers=headers
                )
                self.assertEqual(projects_resp.status_code, status.HTTP_200_OK)
                self.assertEqual(projects_resp.json()["results"], [])

                tasks_resp = self._get_as_user(
                    "/api/tasks", self.user_b, query_params=query_params, headers=headers
                )
                self.assertEqual(tasks_resp.status_code, status.HTTP_200_OK)
                self.assertEqual(tasks_resp.json()["results"], [])

                jobs_resp = self._get_as_user(
                    "/api/jobs", self.user_b, query_params=query_params, headers=headers
                )
                self.assertEqual(jobs_resp.status_code, status.HTTP_200_OK)
                self.assertEqual(jobs_resp.json()["results"], [])

                users_resp = self._get_as_user(
                    "/api/users", self.user_b, query_params=query_params, headers=headers
                )
                self.assertEqual(users_resp.status_code, status.HTTP_200_OK)
                self.assertEqual(
                    [u["id"] for u in users_resp.json()["results"]], [self.user_b.id]
                )

                for detail_path in (
                    f"/api/projects/{self.sandbox_project.id}",
                    f"/api/tasks/{self.sandbox_task.id}",
                    f"/api/jobs/{self.sandbox_job.id}",
                    f"/api/projects/{self.legacy_project.id}",
                    f"/api/tasks/{self.legacy_task.id}",
                    f"/api/users/{self.user_a.id}",
                ):
                    detail_resp = self._get_as_user(
                        detail_path, self.user_b, query_params=query_params, headers=headers
                    )
                    self.assertEqual(detail_resp.status_code, status.HTTP_403_FORBIDDEN)

        legacy_org_variants = (
            ("legacy_org_query", {"org": self.legacy_org.slug}, None),
            ("legacy_org_id_query", {"org_id": str(self.legacy_org.id)}, None),
            ("legacy_org_header", None, {"X-Organization": self.legacy_org.slug}),
        )
        for label, query_params, headers in legacy_org_variants:
            with self.subTest(variant=label):
                for path in (
                    "/api/projects",
                    "/api/tasks",
                    "/api/jobs",
                    "/api/users",
                    f"/api/projects/{self.legacy_project.id}",
                    f"/api/tasks/{self.legacy_task.id}",
                    f"/api/projects/{self.sandbox_project.id}",
                    f"/api/tasks/{self.sandbox_task.id}",
                    f"/api/jobs/{self.sandbox_job.id}",
                    f"/api/users/{self.user_a.id}",
                ):
                    resp = self._get_as_user(
                        path, self.user_b, query_params=query_params, headers=headers
                    )
                    self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

        nonexistent_variants = (
            ("nonexistent_org_query", {"org": "nonexistent"}, None),
            ("nonexistent_org_header", None, {"X-Organization": "nonexistent"}),
        )
        for label, query_params, headers in nonexistent_variants:
            with self.subTest(variant=label):
                for path in ("/api/projects", "/api/tasks", "/api/jobs", "/api/users"):
                    resp = self._get_as_user(
                        path, self.user_b, query_params=query_params, headers=headers
                    )
                    self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_owner_can_still_read_own_sandbox_resources(self):
        for query_params in (None, {"org": ""}):
            self.assertEqual(
                self._get_as_user(
                    f"/api/projects/{self.sandbox_project.id}",
                    self.user_a,
                    query_params=query_params,
                ).status_code,
                status.HTTP_200_OK,
            )
            self.assertEqual(
                self._get_as_user(
                    f"/api/tasks/{self.sandbox_task.id}",
                    self.user_a,
                    query_params=query_params,
                ).status_code,
                status.HTTP_200_OK,
            )
            self.assertEqual(
                self._get_as_user(
                    f"/api/jobs/{self.sandbox_job.id}",
                    self.user_a,
                    query_params=query_params,
                ).status_code,
                status.HTTP_200_OK,
            )
