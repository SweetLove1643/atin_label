# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

from django.contrib.auth.models import Group
from rest_framework import status

from cvat.apps.engine.models import Project
from cvat.apps.engine.tests.utils import get_paginated_collection
from cvat.apps.iam.models import User
from cvat.apps.lambda_manager.models import AutolabelPreset
from cvat.apps.lambda_manager.tests.test_lambda import LAMBDA_ROOT_PATH, _LambdaTestCaseBase

PRESETS_PATH = f"{LAMBDA_ROOT_PATH}/presets"


class AutolabelPresetApiTests(_LambdaTestCaseBase):
    patch_gateway = False

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        worker_group, _ = Group.objects.get_or_create(name="worker")

        cls.project_owner = User.objects.create_user(
            username="preset_proj_owner", password="pw", email="preset_owner@example.com"
        )
        cls.project_assignee = User.objects.create_user(
            username="preset_proj_assignee", password="pw", email="preset_assignee@example.com"
        )
        cls.task_assignee = User.objects.create_user(
            username="preset_task_assignee", password="pw", email="preset_task@example.com"
        )
        cls.task_assignee.groups.set([worker_group])

        cls.job_assignee = User.objects.create_user(
            username="preset_job_assignee", password="pw", email="preset_job@example.com"
        )
        cls.job_assignee.groups.set([worker_group])

        cls.outsider = User.objects.create_user(
            username="preset_outsider", password="pw", email="preset_outsider@example.com"
        )

        cls.org_maintainer = User.objects.create_user(
            username="preset_org_maint", password="pw", email="preset_org_maint@example.com"
        )
        cls.org_job_worker = User.objects.create_user(
            username="preset_org_job_worker", password="pw", email="preset_org_job@example.com"
        )
        cls.org_job_worker.groups.set([worker_group])

        cls.org_unrelated_worker = User.objects.create_user(
            username="preset_org_other_worker",
            password="pw",
            email="preset_org_other@example.com",
        )
        cls.org_unrelated_worker.groups.set([worker_group])

    def _create_project(self, name: str, *, owner: User, assignee: User | None = None, org_id: int | None = None):
        payload = {"name": name, "labels": [{"name": "person"}, {"name": "car"}]}
        if assignee is not None:
            payload["assignee_id"] = assignee.id
        resp = self._post_request(
            "/api/projects",
            owner,
            data=payload,
            query_params={"org_id": org_id} if org_id is not None else None,
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.content)
        return resp.json()

    def _create_org_with_members(self, slug: str, owner: User, members: dict[User, str]) -> dict:
        org_resp = self._post_request(
            "/api/organizations",
            owner,
            data={"slug": slug, "name": f"Org {slug}"},
        )
        self.assertEqual(org_resp.status_code, status.HTTP_201_CREATED, org_resp.content)
        org = org_resp.json()
        for member_user, role in members.items():
            inv_resp = self._post_request(
                "/api/invitations",
                owner,
                data={"email": member_user.email, "role": role},
                query_params={"org_id": org["id"]},
            )
            self.assertEqual(inv_resp.status_code, status.HTTP_201_CREATED, inv_resp.content)
        return org

    def setUp(self):
        super().setUp()
        self.project_a = self._create_project("preset_proj_a", owner=self.project_owner)
        self.assertEqual(
            self._patch_request(
                f"/api/projects/{self.project_a['id']}",
                self.admin,
                data={"assignee_id": self.project_assignee.id},
            ).status_code,
            status.HTTP_200_OK,
        )
        self.project_b = self._create_project("preset_proj_b", owner=self.admin)

        self.task_a = self._create_task(
            {
                "name": "preset_task_a",
                "project_id": self.project_a["id"],
            },
            self._generate_task_images(2),
            owner=self.project_owner,
        )
        self.assertEqual(
            self._patch_request(
                f"/api/tasks/{self.task_a['id']}",
                self.admin,
                data={"assignee_id": self.task_assignee.id},
            ).status_code,
            status.HTTP_200_OK,
        )
        jobs = get_paginated_collection(
            lambda page: self._get_request(
                "/api/jobs",
                self.admin,
                query_params={"task_id": self.task_a["id"], "page": page},
            )
        )
        self.job_a = jobs[0]
        patch_job = self._patch_request(
            f"/api/jobs/{self.job_a['id']}",
            self.admin,
            data={"assignee": self.job_assignee.id},
        )
        self.assertEqual(patch_job.status_code, status.HTTP_200_OK)

        self.preset_a = AutolabelPreset.objects.create(
            project_id=self.project_a["id"],
            name="Default Detector",
            function_id="atin_model_yolo26_det",
            threshold=0.35,
            mapping={"person": {"name": "person"}},
            is_default=True,
            created_by=self.project_owner,
            updated_by=self.project_owner,
        )
        self.preset_b = AutolabelPreset.objects.create(
            project_id=self.project_b["id"],
            name="Other Project Preset",
            function_id="atin_model_yolo26_det",
            is_default=True,
            created_by=self.admin,
            updated_by=self.admin,
        )

    def test_presets_permissions_anonymous_user_project_members_and_admin(self):
        # 1. Anonymous gets 401 on all 5 preset endpoints
        self.assertEqual(self._get_request(PRESETS_PATH, None).status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(
            self._post_request(
                PRESETS_PATH,
                None,
                data={"project_id": self.project_a["id"], "name": "Anon", "function_id": "m1"},
            ).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        self.assertEqual(
            self._get_request(f"{PRESETS_PATH}/{self.preset_a.id}", None).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        self.assertEqual(
            self._patch_request(
                f"{PRESETS_PATH}/{self.preset_a.id}", None, data={"threshold": 0.5}
            ).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        self.assertEqual(
            self._delete_request(f"{PRESETS_PATH}/{self.preset_a.id}", None).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

        # 2. Unrelated normal user sees neither preset in list and gets 403 on detail/create/update/delete
        r_out_list = self._get_request(PRESETS_PATH, self.outsider)
        self.assertEqual(r_out_list.status_code, status.HTTP_200_OK)
        self.assertEqual(r_out_list.json()["results"], [])
        self.assertEqual(
            self._get_request(f"{PRESETS_PATH}/{self.preset_a.id}", self.outsider).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self._post_request(
                PRESETS_PATH,
                self.outsider,
                data={"project_id": self.project_a["id"], "name": "Outsider", "function_id": "m1"},
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self._patch_request(
                f"{PRESETS_PATH}/{self.preset_a.id}", self.outsider, data={"threshold": 0.5}
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self._delete_request(f"{PRESETS_PATH}/{self.preset_a.id}", self.outsider).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # 3. Project members who cannot edit the project (task assignee & job assignee) read only
        for member in (self.task_assignee, self.job_assignee):
            with self.subTest(member=member.username):
                r_list = self._get_request(PRESETS_PATH, member)
                self.assertEqual(r_list.status_code, status.HTTP_200_OK)
                self.assertEqual([item["id"] for item in r_list.json()["results"]], [self.preset_a.id])

                r_get = self._get_request(f"{PRESETS_PATH}/{self.preset_a.id}", member)
                self.assertEqual(r_get.status_code, status.HTTP_200_OK)
                self.assertEqual(r_get.json()["name"], "Default Detector")

                self.assertEqual(
                    self._post_request(
                        PRESETS_PATH,
                        member,
                        data={
                            "project_id": self.project_a["id"],
                            "name": f"Try_{member.username}",
                            "function_id": "m1",
                        },
                    ).status_code,
                    status.HTTP_403_FORBIDDEN,
                )
                self.assertEqual(
                    self._patch_request(
                        f"{PRESETS_PATH}/{self.preset_a.id}", member, data={"threshold": 0.8}
                    ).status_code,
                    status.HTTP_403_FORBIDDEN,
                )
                self.assertEqual(
                    self._delete_request(f"{PRESETS_PATH}/{self.preset_a.id}", member).status_code,
                    status.HTTP_403_FORBIDDEN,
                )

        # 4. Project editors (project owner & project assignee) can list, read, create, update, delete
        for editor in (self.project_owner, self.project_assignee):
            with self.subTest(editor=editor.username):
                r_list = self._get_request(PRESETS_PATH, editor)
                self.assertEqual(r_list.status_code, status.HTTP_200_OK)
                self.assertEqual([item["id"] for item in r_list.json()["results"]], [self.preset_a.id])

                r_create = self._post_request(
                    PRESETS_PATH,
                    editor,
                    data={
                        "project_id": self.project_a["id"],
                        "name": f"By_{editor.username}",
                        "function_id": "atin_model_yolo26_seg",
                        "threshold": 0.45,
                    },
                )
                self.assertEqual(r_create.status_code, status.HTTP_201_CREATED, r_create.content)
                created_id = r_create.json()["id"]

                r_patch = self._patch_request(
                    f"{PRESETS_PATH}/{created_id}",
                    editor,
                    data={"threshold": 0.65},
                )
                self.assertEqual(r_patch.status_code, status.HTTP_200_OK)
                self.assertEqual(r_patch.json()["threshold"], 0.65)
                self.assertEqual(r_patch.json()["updated_by"]["id"], editor.id)

                r_del = self._delete_request(f"{PRESETS_PATH}/{created_id}", editor)
                self.assertEqual(r_del.status_code, status.HTTP_204_NO_CONTENT)

                # Still 403 on project_b
                self.assertEqual(
                    self._get_request(f"{PRESETS_PATH}/{self.preset_b.id}", editor).status_code,
                    status.HTTP_403_FORBIDDEN,
                )

        # 5. Admin has full CRUD across all projects
        r_admin_list = self._get_request(PRESETS_PATH, self.admin)
        self.assertEqual(r_admin_list.status_code, status.HTTP_200_OK)
        self.assertEqual(
            {item["id"] for item in r_admin_list.json()["results"]},
            {self.preset_a.id, self.preset_b.id},
        )
        r_admin_create = self._post_request(
            PRESETS_PATH,
            self.admin,
            data={
                "project_id": self.project_a["id"],
                "name": "Admin Preset",
                "function_id": "atin_model_yolo26_det",
            },
        )
        self.assertEqual(r_admin_create.status_code, status.HTTP_201_CREATED)
        admin_pid = r_admin_create.json()["id"]
        self.assertEqual(
            self._patch_request(
                f"{PRESETS_PATH}/{admin_pid}", self.admin, data={"cleanup": True}
            ).status_code,
            status.HTTP_200_OK,
        )
        self.assertEqual(
            self._delete_request(f"{PRESETS_PATH}/{admin_pid}", self.admin).status_code,
            status.HTTP_204_NO_CONTENT,
        )

    def test_presets_organization_permissions(self):
        org = self._create_org_with_members(
            "presetorg",
            self.admin,
            {
                self.org_maintainer: "maintainer",
                self.org_job_worker: "worker",
                self.org_unrelated_worker: "worker",
            },
        )
        org_id = org["id"]
        org_project = self._create_project("org_proj", owner=self.admin, org_id=org_id)
        org_task = self._create_task(
            {"name": "org_task", "project_id": org_project["id"]},
            self._generate_task_images(2),
            owner=self.admin,
            org_id=org_id,
        )
        org_jobs = get_paginated_collection(
            lambda page: self._get_request(
                "/api/jobs",
                self.admin,
                query_params={"task_id": org_task["id"], "page": page, "org_id": org_id},
            )
        )
        self.assertEqual(
            self._patch_request(
                f"/api/jobs/{org_jobs[0]['id']}",
                self.admin,
                data={"assignee": self.org_job_worker.id},
            ).status_code,
            status.HTTP_200_OK,
        )

        # Maintainer creates preset in org
        r_create = self._post_request(
            PRESETS_PATH,
            self.org_maintainer,
            query_params={"org_id": org_id},
            data={
                "project_id": org_project["id"],
                "name": "Org Maintainer Preset",
                "function_id": "atin_model_yolo26_det",
            },
        )
        self.assertEqual(r_create.status_code, status.HTTP_201_CREATED, r_create.content)
        org_preset_id = r_create.json()["id"]

        # Job-assigned worker in org can list & view, cannot create/update/delete
        r_worker_list = self._get_request(
            PRESETS_PATH, self.org_job_worker, query_params={"org_id": org_id}
        )
        self.assertEqual(r_worker_list.status_code, status.HTTP_200_OK)
        self.assertEqual([p["id"] for p in r_worker_list.json()["results"]], [org_preset_id])
        self.assertEqual(
            self._get_request(f"{PRESETS_PATH}/{org_preset_id}", self.org_job_worker).status_code,
            status.HTTP_200_OK,
        )
        self.assertEqual(
            self._post_request(
                PRESETS_PATH,
                self.org_job_worker,
                query_params={"org_id": org_id},
                data={
                    "project_id": org_project["id"],
                    "name": "Worker Try",
                    "function_id": "m1",
                },
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self._patch_request(
                f"{PRESETS_PATH}/{org_preset_id}",
                self.org_job_worker,
                data={"threshold": 0.5},
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self._delete_request(
                f"{PRESETS_PATH}/{org_preset_id}", self.org_job_worker
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Unrelated org worker sees empty list and gets 403 on detail & write
        r_other_list = self._get_request(
            PRESETS_PATH, self.org_unrelated_worker, query_params={"org_id": org_id}
        )
        self.assertEqual(r_other_list.status_code, status.HTTP_200_OK)
        self.assertEqual(r_other_list.json()["results"], [])
        self.assertEqual(
            self._get_request(
                f"{PRESETS_PATH}/{org_preset_id}", self.org_unrelated_worker
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Non-member of org gets 403 even on list
        self.assertEqual(
            self._get_request(
                PRESETS_PATH, self.outsider, query_params={"org_id": org_id}
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self._get_request(f"{PRESETS_PATH}/{org_preset_id}", self.outsider).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Maintainer updates & deletes
        self.assertEqual(
            self._patch_request(
                f"{PRESETS_PATH}/{org_preset_id}",
                self.org_maintainer,
                data={"name": "Org Updated"},
            ).status_code,
            status.HTTP_200_OK,
        )
        self.assertEqual(
            self._delete_request(
                f"{PRESETS_PATH}/{org_preset_id}", self.org_maintainer
            ).status_code,
            status.HTTP_204_NO_CONTENT,
        )

    def test_presets_validation_defaults_filtering_and_cascade_delete(self):
        # 1. Create second preset with threshold=0.0, mapping, is_default=True -> clears previous default
        r_second = self._post_request(
            PRESETS_PATH,
            self.project_owner,
            data={
                "project_id": self.project_a["id"],
                "name": "Zero Threshold",
                "function_id": "atin_model_yolo26_seg",
                "threshold": 0.0,
                "conv_mask_to_poly": True,
                "cleanup": True,
                "is_default": True,
                "mapping": {
                    "person": {"name": "person", "attributes": {"pose": "posture"}},
                },
            },
        )
        self.assertEqual(r_second.status_code, status.HTTP_201_CREATED, r_second.content)
        second = r_second.json()
        self.assertEqual(second["threshold"], 0.0)
        self.assertTrue(second["conv_mask_to_poly"])
        self.assertTrue(second["cleanup"])
        self.assertTrue(second["is_default"])
        self.assertEqual(second["mapping"]["person"]["attributes"], {"pose": "posture"})

        self.preset_a.refresh_from_db()
        self.preset_b.refresh_from_db()
        self.assertFalse(self.preset_a.is_default)
        self.assertTrue(self.preset_b.is_default)  # Another project unaffected

        # 2. Partial PATCH switches default back and preserves untouched fields
        r_patch_default = self._patch_request(
            f"{PRESETS_PATH}/{self.preset_a.id}",
            self.project_owner,
            data={"is_default": True},
        )
        self.assertEqual(r_patch_default.status_code, status.HTTP_200_OK)
        self.preset_a.refresh_from_db()
        second_obj = AutolabelPreset.objects.get(pk=second["id"])
        self.assertTrue(self.preset_a.is_default)
        self.assertEqual(self.preset_a.name, "Default Detector")
        self.assertFalse(second_obj.is_default)

        # 3. Filtering by project_id, function_id, is_default
        r_filt = self._get_request(
            PRESETS_PATH,
            self.admin,
            query_params={
                "project_id": self.project_a["id"],
                "function_id": "atin_model_yolo26_seg",
            },
        )
        self.assertEqual(r_filt.status_code, status.HTTP_200_OK)
        self.assertEqual([p["id"] for p in r_filt.json()["results"]], [second["id"]])

        r_def = self._get_request(
            PRESETS_PATH,
            self.admin,
            query_params={"project_id": self.project_a["id"], "is_default": "true"},
        )
        self.assertEqual(r_def.status_code, status.HTTP_200_OK)
        self.assertEqual([p["id"] for p in r_def.json()["results"]], [self.preset_a.id])

        # 4. Validation errors return 400
        invalid_creates = [
            {"project_id": self.project_a["id"], "name": "BadThreshLow", "function_id": "m1", "threshold": -0.1},
            {"project_id": self.project_a["id"], "name": "BadThreshHigh", "function_id": "m1", "threshold": 1.1},
            {"project_id": self.project_a["id"], "name": "BadFn", "function_id": "../evil"},
            {"project_id": self.project_a["id"], "name": "   ", "function_id": "m1"},
            {"project_id": self.project_a["id"], "name": "Default Detector", "function_id": "m1"},
            {"project_id": self.project_a["id"], "name": "BadMap", "function_id": "m1", "mapping": {"car": "not-a-dict"}},
            {"project_id": 999999, "name": "MissingProj", "function_id": "m1"},
        ]
        for bad_payload in invalid_creates:
            with self.subTest(bad_payload=bad_payload):
                r_bad = self._post_request(PRESETS_PATH, self.admin, data=bad_payload)
                self.assertEqual(r_bad.status_code, status.HTTP_400_BAD_REQUEST)

        # Immutable project_id on PATCH & duplicate name on PATCH
        self.assertEqual(
            self._patch_request(
                f"{PRESETS_PATH}/{second['id']}",
                self.admin,
                data={"project_id": self.project_b["id"]},
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            self._patch_request(
                f"{PRESETS_PATH}/{second['id']}",
                self.admin,
                data={"name": "Default Detector"},
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # 5. Deleting project cascades to its presets
        Project.objects.get(pk=self.project_a["id"]).delete()
        self.assertFalse(AutolabelPreset.objects.filter(project_id=self.project_a["id"]).exists())
        self.assertTrue(AutolabelPreset.objects.filter(pk=self.preset_b.id).exists())
