# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

from unittest import mock

import requests
from django.contrib.auth.models import Group
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework import status

from cvat.apps.engine.backup import ProjectImporter, TaskImporter
from cvat.apps.engine.models import Job, Project, Task
from cvat.apps.engine.tests.test_rest_api import create_db_project, create_db_task
from cvat.apps.engine.tests.utils import ApiTestBase, ForceLogin
from cvat.apps.iam.models import User
from cvat.apps.lambda_manager.gateways import AIEngineGateway
from cvat.apps.lambda_manager.models import FunctionKind


class ModelCodeAPITestCase(ApiTestBase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser(username="code_admin", password="Password!123")
        cls.user = User.objects.create_user(username="code_user", password="Password!123")
        cls.user.groups.set([Group.objects.get(name="user")])
        cls.project = create_db_project(
            {"name": "project", "owner": cls.admin, "labels": [{"name": "car"}]}
        )
        cls.task = create_db_task(
            {
                "name": "task",
                "owner": cls.admin,
                "project": cls.project,
                "segment_size": 100,
                "size": 10,
                "image_quality": 70,
            }
        )

    def setUp(self):
        super().setUp()
        functions = [
            mock.Mock(code="11111", kind=FunctionKind.DETECTOR),
            mock.Mock(code="22222", kind=FunctionKind.INTERACTOR),
            mock.Mock(code="33333", kind=FunctionKind.DETECTOR),
        ]
        patcher = mock.patch.object(AIEngineGateway, "list", return_value=functions)
        self.engine = patcher.start()
        self.addCleanup(patcher.stop)

    def _patch(self, url, data, user=None):
        with ForceLogin(user or self.admin, self.client):
            return self.client.patch(url, data, format="json")

    def _get(self, url):
        with ForceLogin(self.admin, self.client):
            response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        return response.data

    def test_set_inherit_override_and_clear(self):
        task_url = f"/api/tasks/{self.task.id}"
        response = self._patch(f"/api/projects/{self.project.id}", {"model_code": "11111"})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertEqual(response.data["model_code"], "11111")

        data = self._get(task_url)
        self.assertIsNone(data["model_code"])
        self.assertEqual(data["effective_model_code"], "11111")

        response = self._patch(task_url, {"model_code": "33333"})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertEqual(response.data["effective_model_code"], "33333")

        job = Job.objects.filter(segment__task=self.task).first()
        self.assertEqual(self._get(f"/api/jobs/{job.id}")["effective_model_code"], "33333")

        response = self._patch(task_url, {"model_code": None})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertEqual(response.data["effective_model_code"], "11111")

    def test_refused_codes(self):
        url = f"/api/projects/{self.project.id}"
        for code in ("1234", "123456", "abcde", "01234", "", "44444", "22222"):
            response = self._patch(url, {"model_code": code})
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, code)
            self.assertIn("model_code", response.data)

        self.project.refresh_from_db()
        self.assertIsNone(self.project.model_code)

    def test_unreachable_engine(self):
        self.engine.side_effect = requests.ConnectionError("down")
        response = self._patch(f"/api/tasks/{self.task.id}", {"model_code": "11111"})
        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertIn("cannot be checked", response.data["detail"])
        self.task.refresh_from_db()
        self.assertIsNone(self.task.model_code)

    def test_other_requests_do_not_call_the_engine(self):
        Project.objects.filter(pk=self.project.pk).update(model_code="99999")
        self.engine.side_effect = requests.ConnectionError("down")

        for url, data in (
            (f"/api/projects/{self.project.id}", {"name": "new name"}),
            (f"/api/projects/{self.project.id}", {"model_code": "99999"}),
            (f"/api/tasks/{self.task.id}", {"name": "new name"}),
        ):
            response = self._patch(url, data)
            self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

        self._get("/api/tasks")
        self.engine.assert_not_called()

    def test_create_with_code(self):
        with ForceLogin(self.admin, self.client):
            response = self.client.post(
                "/api/projects", {"name": "other", "model_code": "11111"}, format="json"
            )
            self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.content)
            self.assertEqual(response.data["model_code"], "11111")

            response = self.client.post(
                "/api/tasks", {"name": "other", "model_code": "44444"}, format="json"
            )
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_user_without_update_rights_is_refused(self):
        for url in (f"/api/projects/{self.project.id}", f"/api/tasks/{self.task.id}"):
            response = self._patch(url, {"model_code": "11111"}, user=self.user)
            self.assertIn(
                response.status_code, (status.HTTP_403_FORBIDDEN, status.HTTP_404_NOT_FOUND)
            )
        self.engine.assert_not_called()

    def test_lists_do_not_query_per_row(self):
        def count(url):
            with CaptureQueriesContext(connection) as queries:
                self._get(url)
            return len(queries)

        urls = ("/api/tasks", "/api/jobs", "/api/projects")
        before = [count(url) for url in urls]
        for i in range(3):
            project = create_db_project(
                {"name": f"p{i}", "owner": self.admin, "labels": [], "model_code": "11111"}
            )
            create_db_task(
                {
                    "name": f"t{i}",
                    "owner": self.admin,
                    "project": project,
                    "segment_size": 100,
                    "size": 10,
                    "image_quality": 70,
                }
            )

        for url, expected in zip(urls, before):
            self.assertLessEqual(count(url), expected, url)

    def test_backup_keeps_a_valid_code_without_asking_the_engine(self):
        for prepare in (TaskImporter._prepare_task_meta, ProjectImporter._prepare_project_meta):
            importer = mock.Mock(_logger=None)
            importer._prepare_meta.side_effect = lambda allowed, meta: {
                k: v for k, v in meta.items() if k in allowed
            }
            self.assertEqual(
                prepare(importer, {"name": "a", "model_code": "54321"})["model_code"], "54321"
            )
            for value in (None, "abc", 54321):
                self.assertNotIn("model_code", prepare(importer, {"model_code": value}))
        self.engine.assert_not_called()
