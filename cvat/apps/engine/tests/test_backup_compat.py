# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import base64
import io
import json
import zipfile
from typing import Any

from django.conf import settings
from django.contrib.auth.models import Group
from PIL import Image
from rest_framework import status
from rest_framework.test import APIClient

from cvat.apps.engine import models
from cvat.apps.engine.tests.utils import ExportApiTestBase, ImportApiTestBase
from cvat.apps.iam.models import User


def _make_jpeg_bytes(color: tuple[int, int, int] = (20, 40, 60), size: tuple[int, int] = (64, 64)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size=size, color=color).save(buf, format="JPEG")
    return buf.getvalue()


def _build_task_backup_zip(
    *,
    task_manifest: dict[str, Any],
    annotations: list[dict[str, Any]],
    images: dict[str, bytes],
    filename: str = "backup.zip",
) -> io.BytesIO:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel_path, content in images.items():
            zf.writestr(f"data/{rel_path}", content)
        zf.writestr("task.json", json.dumps(task_manifest))
        zf.writestr("annotations.json", json.dumps(annotations))
    buf.seek(0)
    buf.name = filename
    return buf


def _build_project_backup_zip(
    *,
    project_manifest: dict[str, Any],
    tasks: list[tuple[dict[str, Any], list[dict[str, Any]], dict[str, bytes]]],
    filename: str = "project_backup.zip",
) -> io.BytesIO:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("project.json", json.dumps(project_manifest))
        for idx, (task_manifest, annotations, images) in enumerate(tasks):
            prefix = f"task_{idx}"
            for rel_path, content in images.items():
                zf.writestr(f"{prefix}/data/{rel_path}", content)
            zf.writestr(f"{prefix}/task.json", json.dumps(task_manifest))
            zf.writestr(f"{prefix}/annotations.json", json.dumps(annotations))
    buf.seek(0)
    buf.name = filename
    return buf


def _basic_labels() -> list[dict[str, Any]]:
    return [
        {
            "name": "car",
            "color": "#ff0000",
            "attributes": [
                {
                    "name": "tag_attr",
                    "mutable": False,
                    "input_type": "text",
                    "default_value": "",
                    "values": [""],
                }
            ],
            "type": "any",
            "sublabels": [],
        },
        {
            "name": "person",
            "color": "#00ff00",
            "attributes": [],
            "type": "any",
            "sublabels": [],
        },
    ]


def _make_rect_shape(
    *,
    label: str,
    frame: int,
    points: list[float],
    source: str = "manual",
    attr_value: str | None = None,
) -> dict[str, Any]:
    attributes = [{"name": "tag_attr", "value": attr_value}] if attr_value is not None else []
    return {
        "type": "rectangle",
        "occluded": False,
        "outside": False,
        "z_order": 0,
        "rotation": 0.0,
        "points": points,
        "frame": frame,
        "group": 0,
        "source": source,
        "attributes": attributes,
        "elements": [],
        "label": label,
    }


def _make_track(
    *,
    label: str,
    frame: int,
    points_a: list[float],
    points_b: list[float],
    next_frame: int,
    source: str = "manual",
) -> dict[str, Any]:
    return {
        "frame": frame,
        "group": 0,
        "source": source,
        "attributes": [],
        "shapes": [
            {
                "type": "rectangle",
                "occluded": False,
                "outside": False,
                "z_order": 0,
                "rotation": 0.0,
                "points": points_a,
                "frame": frame,
                "attributes": [],
            },
            {
                "type": "rectangle",
                "occluded": False,
                "outside": False,
                "z_order": 0,
                "rotation": 0.0,
                "points": points_b,
                "frame": next_frame,
                "attributes": [],
            },
        ],
        "elements": [],
        "label": label,
    }


class LegacyConsensusBackupCompatTestCase(ImportApiTestBase, ExportApiTestBase):
    ADMIN_PASSWORD = "AdminPassword123!"
    OWNER_PASSWORD = "OwnerPassword123!"

    @classmethod
    def setUpTestData(cls):
        group_user, _ = Group.objects.get_or_create(name="user")
        cls.admin = User.objects.create_superuser(
            username="compat_admin", email="compat_admin@example.com", password=cls.ADMIN_PASSWORD
        )
        cls.owner = User.objects.create_user(
            username="compat_owner", email="compat_owner@example.com", password=cls.OWNER_PASSWORD
        )
        cls.owner.groups.set([group_user])

    def _standard_images(self, count: int = 4) -> dict[str, bytes]:
        return {
            f"{idx:02d}.jpg": _make_jpeg_bytes(color=(idx * 30, 50, 90))
            for idx in range(count)
        }

    def _legacy_task_manifest(
        self,
        *,
        name: str = "Legacy consensus task",
        consensus_replicas: int | None = 2,
        jobs: list[dict[str, Any]],
        include_labels: bool = True,
        deleted_frames: list[int] | None = None,
        stop_frame: int = 3,
    ) -> dict[str, Any]:
        manifest: dict[str, Any] = {
            "name": name,
            "bug_tracker": "",
            "status": "annotation",
            "subset": "train",
            "labels": _basic_labels() if include_labels else [],
            "version": "1.0",
            "data": {
                "chunk_size": 72,
                "image_quality": 70,
                "start_frame": 0,
                "stop_frame": stop_frame,
                "storage_method": "cache",
                "sorting_method": "lexicographical",
                "chunk_type": "imageset",
                "deleted_frames": deleted_frames or [],
                "storage": "local",
            },
            "jobs": jobs,
        }
        if consensus_replicas is not None:
            manifest["consensus_replicas"] = consensus_replicas
        return manifest

    def test_import_task_backup_with_consensus_replica_jobs_and_consensus_replicas(self):
        jobs = [
            {"status": "annotation", "type": "annotation", "start_frame": 0, "stop_frame": 1},
            {"status": "annotation", "type": "consensus_replica", "start_frame": 0, "stop_frame": 1},
            {"status": "completed", "type": "consensus_replica", "start_frame": 0, "stop_frame": 1},
            {"status": "annotation", "type": "annotation", "start_frame": 2, "stop_frame": 3},
            {"status": "annotation", "type": "consensus_replica", "start_frame": 2, "stop_frame": 3},
            {"status": "annotation", "type": "consensus_replica", "start_frame": 2, "stop_frame": 3},
        ]
        # Deliberately omit "intervals" to mirror pre-audio CVAT backups.
        annotations = [
            {
                "version": 0,
                "tags": [{"frame": 0, "group": 0, "source": "manual", "attributes": [], "label": "person"}],
                "shapes": [
                    _make_rect_shape(
                        label="car", frame=0, points=[1, 1, 10, 10], source="consensus", attr_value="j0"
                    )
                ],
                "tracks": [],
            },
            {
                "version": 0,
                "tags": [],
                "shapes": [
                    _make_rect_shape(
                        label="car", frame=0, points=[2, 2, 12, 12], source="manual", attr_value="j0r1"
                    )
                ],
                "tracks": [],
            },
            {
                "version": 0,
                "tags": [],
                "shapes": [
                    _make_rect_shape(
                        label="car", frame=1, points=[3, 3, 13, 13], source="manual", attr_value="j0r2"
                    )
                ],
                "tracks": [],
            },
            {
                "version": 0,
                "tags": [],
                "shapes": [
                    _make_rect_shape(
                        label="car", frame=2, points=[4, 4, 14, 14], source="consensus", attr_value="j1"
                    )
                ],
                "tracks": [
                    _make_track(
                        label="person",
                        frame=2,
                        points_a=[5, 5, 15, 15],
                        points_b=[6, 6, 16, 16],
                        next_frame=3,
                    )
                ],
            },
            {
                "version": 0,
                "tags": [],
                "shapes": [
                    _make_rect_shape(
                        label="car", frame=2, points=[7, 7, 17, 17], source="manual", attr_value="j1r1"
                    )
                ],
                "tracks": [],
            },
            {
                "version": 0,
                "tags": [],
                "shapes": [
                    _make_rect_shape(
                        label="car", frame=3, points=[8, 8, 18, 18], source="manual", attr_value="j1r2"
                    )
                ],
                "tracks": [],
            },
        ]

        backup_zip = _build_task_backup_zip(
            task_manifest=self._legacy_task_manifest(consensus_replicas=2, jobs=jobs),
            annotations=annotations,
            images=self._standard_images(4),
        )

        task_id = self._import_task_backup(self.owner, backup_zip)
        self.assertIsNotNone(task_id)

        db_task = models.Task.objects.get(pk=task_id)
        self.assertEqual(db_task.initial_replicas, 2)
        self.assertEqual(db_task.data.size, 4)

        db_jobs = list(
            models.Job.objects.filter(segment__task_id=task_id).order_by("id")
        )
        self.assertEqual(len(db_jobs), 6)

        annotation_jobs = [j for j in db_jobs if j.type == models.JobType.ANNOTATION]
        replica_jobs = [j for j in db_jobs if j.type == models.JobType.REPLICA]
        self.assertEqual(len(annotation_jobs), 2)
        self.assertEqual(len(replica_jobs), 4)

        ann_job_0, ann_job_1 = annotation_jobs
        j0_replicas = [j for j in replica_jobs if j.parent_job_id == ann_job_0.id]
        j1_replicas = [j for j in replica_jobs if j.parent_job_id == ann_job_1.id]
        self.assertEqual(len(j0_replicas), 2)
        self.assertEqual(len(j1_replicas), 2)
        self.assertEqual(j0_replicas[1].status, models.StatusChoice.COMPLETED)

        # Verify legacy "consensus_replica" query filter on /api/jobs works for imported replicas.
        legacy_filter_resp = self._get_request(
            "/api/jobs",
            self.owner,
            query_params={"task_id": task_id, "type": "consensus_replica"},
        )
        self.assertEqual(legacy_filter_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(legacy_filter_resp.json()["count"], 4)

        # Verify annotations (including source="consensus", tags, and tracks) per job.
        ann_0 = self._get_request(f"/api/jobs/{ann_job_0.id}/annotations", self.owner).json()
        self.assertEqual(len(ann_0["tags"]), 1)
        self.assertEqual(len(ann_0["shapes"]), 1)
        self.assertEqual(ann_0["shapes"][0]["source"], "consensus")
        self.assertEqual(ann_0["shapes"][0]["points"], [1.0, 1.0, 10.0, 10.0])

        ann_0_r1 = self._get_request(f"/api/jobs/{j0_replicas[0].id}/annotations", self.owner).json()
        self.assertEqual(ann_0_r1["shapes"][0]["points"], [2.0, 2.0, 12.0, 12.0])
        ann_0_r2 = self._get_request(f"/api/jobs/{j0_replicas[1].id}/annotations", self.owner).json()
        self.assertEqual(ann_0_r2["shapes"][0]["points"], [3.0, 3.0, 13.0, 13.0])

        ann_1 = self._get_request(f"/api/jobs/{ann_job_1.id}/annotations", self.owner).json()
        self.assertEqual(ann_1["shapes"][0]["source"], "consensus")
        self.assertEqual(len(ann_1["tracks"]), 1)
        ann_1_r1 = self._get_request(f"/api/jobs/{j1_replicas[0].id}/annotations", self.owner).json()
        self.assertEqual(ann_1_r1["shapes"][0]["points"], [7.0, 7.0, 17.0, 17.0])
        ann_1_r2 = self._get_request(f"/api/jobs/{j1_replicas[1].id}/annotations", self.owner).json()
        self.assertEqual(ann_1_r2["shapes"][0]["points"], [8.0, 8.0, 18.0, 18.0])

    def test_import_task_backup_with_unequal_consensus_replica_counts_preserves_consensus_replicas(
        self,
    ):
        jobs = [
            {"status": "annotation", "type": "annotation", "start_frame": 0, "stop_frame": 1},
            {"status": "annotation", "type": "consensus_replica", "start_frame": 0, "stop_frame": 1},
            {"status": "annotation", "type": "annotation", "start_frame": 2, "stop_frame": 3},
            {"status": "annotation", "type": "consensus_replica", "start_frame": 2, "stop_frame": 3},
            {"status": "annotation", "type": "consensus_replica", "start_frame": 2, "stop_frame": 3},
        ]
        annotations = [
            {
                "version": 0,
                "tags": [],
                "shapes": [_make_rect_shape(label="car", frame=0, points=[10, 10, 20, 20])],
                "tracks": [],
            },
            {
                "version": 0,
                "tags": [],
                "shapes": [_make_rect_shape(label="car", frame=0, points=[11, 11, 21, 21])],
                "tracks": [],
            },
            {
                "version": 0,
                "tags": [],
                "shapes": [_make_rect_shape(label="car", frame=2, points=[30, 30, 40, 40])],
                "tracks": [],
            },
            {
                "version": 0,
                "tags": [],
                "shapes": [_make_rect_shape(label="car", frame=2, points=[31, 31, 41, 41])],
                "tracks": [],
            },
            {
                "version": 0,
                "tags": [],
                "shapes": [_make_rect_shape(label="car", frame=3, points=[32, 32, 42, 42])],
                "tracks": [],
            },
        ]
        backup_zip = _build_task_backup_zip(
            task_manifest=self._legacy_task_manifest(consensus_replicas=3, jobs=jobs),
            annotations=annotations,
            images=self._standard_images(4),
        )

        task_id = self._import_task_backup(self.owner, backup_zip)
        db_task = models.Task.objects.get(pk=task_id)
        # Task manifest's legacy consensus_replicas=3 is preserved rather than min(1, 2)=1.
        self.assertEqual(db_task.initial_replicas, 3)

        ann_jobs = list(
            models.Job.objects.filter(
                segment__task_id=task_id, type=models.JobType.ANNOTATION
            ).order_by("segment__start_frame")
        )
        self.assertEqual(len(ann_jobs), 2)
        self.assertEqual(
            models.Job.objects.filter(parent_job=ann_jobs[0], type=models.JobType.REPLICA).count(),
            1,
        )
        self.assertEqual(
            models.Job.objects.filter(parent_job=ann_jobs[1], type=models.JobType.REPLICA).count(),
            2,
        )

    def test_import_task_backup_with_consensus_replica_gt_pool_and_legacy_gt_source(self):
        # Mirrors pre-rename CVAT backups like task_30_backup_pre_consensus_replica_removal.zip.
        jobs = [
            {
                "status": "annotation",
                "type": "annotation",
                "start_frame": 0,
                "stop_frame": 1,
                "files": ["00.jpg", "01.jpg"],
            },
            {
                "status": "annotation",
                "type": "consensus_replica",
                "start_frame": 0,
                "stop_frame": 1,
                "files": ["00.jpg", "01.jpg"],
            },
            {
                "status": "annotation",
                "type": "consensus_replica",
                "start_frame": 0,
                "stop_frame": 1,
                "files": ["00.jpg", "01.jpg"],
            },
            {
                "status": "annotation",
                "type": "annotation",
                "start_frame": 2,
                "stop_frame": 3,
                "files": ["03.jpg", "02.jpg"],
            },
            {
                "status": "annotation",
                "type": "consensus_replica",
                "start_frame": 2,
                "stop_frame": 3,
                "files": ["03.jpg", "02.jpg"],
            },
            {
                "status": "annotation",
                "type": "consensus_replica",
                "start_frame": 2,
                "stop_frame": 3,
                "files": ["03.jpg", "02.jpg"],
            },
            {
                "status": "annotation",
                "type": "ground_truth",
                "start_frame": 4,
                "stop_frame": 5,
                "files": ["00.jpg", "03.jpg"],
            },
        ]
        manifest = {
            "name": "task with consensus and gt pool",
            "bug_tracker": "",
            "status": "annotation",
            "subset": "",
            "labels": _basic_labels(),
            "consensus_replicas": 2,
            "version": "1.0",
            "data": {
                "chunk_size": 72,
                "image_quality": 70,
                "start_frame": 0,
                "stop_frame": 5,
                "storage_method": "cache",
                "sorting_method": "random",
                "chunk_type": "imageset",
                "deleted_frames": [],
                "custom_segments": True,
                "validation_layout": {
                    "mode": "gt_pool",
                    "frames_per_job_count": 1,
                    "frames": ["00.jpg", "03.jpg"],
                },
                "storage": "local",
            },
            "jobs": jobs,
        }
        annotations = [
            {
                "version": 0,
                "tags": [],
                "shapes": [
                    _make_rect_shape(label="car", frame=0, points=[1, 1, 10, 10], source="consensus")
                ],
                "tracks": [],
            },
            {"version": 0, "tags": [], "shapes": [], "tracks": []},
            {"version": 0, "tags": [], "shapes": [], "tracks": []},
            {
                "version": 0,
                "tags": [],
                "shapes": [
                    _make_rect_shape(label="person", frame=2, points=[2, 2, 12, 12], source="manual")
                ],
                "tracks": [],
            },
            {"version": 0, "tags": [], "shapes": [], "tracks": []},
            {"version": 0, "tags": [], "shapes": [], "tracks": []},
            {
                "version": 0,
                "tags": [],
                "shapes": [
                    _make_rect_shape(
                        label="car", frame=4, points=[5, 5, 25, 25], source="Ground truth"
                    )
                ],
                "tracks": [],
            },
        ]

        backup_zip = _build_task_backup_zip(
            task_manifest=manifest,
            annotations=annotations,
            images=self._standard_images(4),
        )
        task_id = self._import_task_backup(self.owner, backup_zip)

        db_task = models.Task.objects.get(pk=task_id)
        self.assertEqual(db_task.initial_replicas, 2)
        self.assertEqual(db_task.data.validation_layout.mode, models.ValidationMode.GT_POOL)

        db_jobs = list(models.Job.objects.filter(segment__task_id=task_id).order_by("id"))
        self.assertEqual(len(db_jobs), 7)
        gt_jobs = [j for j in db_jobs if j.type == models.JobType.GROUND_TRUTH]
        self.assertEqual(len(gt_jobs), 1)
        self.assertEqual(
            len([j for j in db_jobs if j.type == models.JobType.REPLICA]),
            4,
        )

        gt_ann = self._get_request(f"/api/jobs/{gt_jobs[0].id}/annotations", self.owner).json()
        self.assertEqual(len(gt_ann["shapes"]), 1)
        self.assertEqual(gt_ann["shapes"][0]["source"], "manual")

    def test_import_task_backup_without_replica_manifest_field_derives_initial_replicas(self):
        jobs = [
            {"status": "annotation", "type": "annotation", "start_frame": 0, "stop_frame": 1},
            {"status": "annotation", "type": "consensus_replica", "start_frame": 0, "stop_frame": 1},
            {"status": "annotation", "type": "consensus_replica", "start_frame": 0, "stop_frame": 1},
        ]
        annotations = [
            {"version": 0, "tags": [], "shapes": [], "tracks": []},
            {
                "version": 0,
                "tags": [],
                "shapes": [_make_rect_shape(label="car", frame=0, points=[1, 1, 8, 8])],
                "tracks": [],
            },
            {"version": 0, "tags": [], "shapes": [], "tracks": []},
        ]
        backup_zip = _build_task_backup_zip(
            task_manifest=self._legacy_task_manifest(
                consensus_replicas=None,
                jobs=jobs,
                stop_frame=1,
            ),
            annotations=annotations,
            images=self._standard_images(2),
        )

        task_id = self._import_task_backup(self.owner, backup_zip)
        db_task = models.Task.objects.get(pk=task_id)
        self.assertEqual(db_task.initial_replicas, 2)
        self.assertEqual(
            models.Job.objects.filter(segment__task_id=task_id, type=models.JobType.REPLICA).count(),
            2,
        )

    def test_import_project_backup_with_consensus_replicas_and_consensus_replica_jobs(self):
        project_manifest = {
            "name": "Legacy Consensus Project",
            "bug_tracker": "",
            "status": "annotation",
            "labels": _basic_labels(),
            "version": "1.0",
        }
        jobs = [
            {"status": "annotation", "type": "annotation", "start_frame": 0, "stop_frame": 3},
            {"status": "annotation", "type": "consensus_replica", "start_frame": 0, "stop_frame": 3},
            {"status": "annotation", "type": "consensus_replica", "start_frame": 0, "stop_frame": 3},
        ]
        task_manifest = self._legacy_task_manifest(
            name="Project Task 0",
            consensus_replicas=2,
            jobs=jobs,
            include_labels=False,
            deleted_frames=[1],
        )
        task_annotations = [
            {
                "version": 0,
                "tags": [{"frame": 0, "group": 0, "source": "manual", "attributes": [], "label": "car"}],
                "shapes": [
                    _make_rect_shape(label="car", frame=0, points=[1, 2, 30, 40], source="consensus")
                ],
                "tracks": [
                    _make_track(
                        label="person",
                        frame=2,
                        points_a=[5, 5, 15, 15],
                        points_b=[8, 8, 18, 18],
                        next_frame=3,
                    )
                ],
            },
            {
                "version": 0,
                "tags": [],
                "shapes": [_make_rect_shape(label="car", frame=0, points=[2, 3, 20, 30])],
                "tracks": [],
            },
            {"version": 0, "tags": [], "shapes": [], "tracks": []},
        ]
        project_zip = _build_project_backup_zip(
            project_manifest=project_manifest,
            tasks=[(task_manifest, task_annotations, self._standard_images(4))],
        )

        project_id = self._import_project_backup(self.owner, project_zip)
        db_project = models.Project.objects.get(pk=project_id)
        self.assertEqual(db_project.name, "Legacy Consensus Project")
        self.assertEqual(db_project.tasks.count(), 1)

        db_task = db_project.tasks.first()
        self.assertEqual(db_task.initial_replicas, 2)
        self.assertEqual(db_task.data.deleted_frames, [1])
        self.assertEqual(
            models.Job.objects.filter(segment__task=db_task, type=models.JobType.REPLICA).count(),
            2,
        )

        ann_job = models.Job.objects.get(segment__task=db_task, type=models.JobType.ANNOTATION)
        ann_data = self._get_request(f"/api/jobs/{ann_job.id}/annotations", self.owner).json()
        self.assertEqual(len(ann_data["tags"]), 1)
        self.assertEqual(len(ann_data["shapes"]), 1)
        self.assertEqual(ann_data["shapes"][0]["source"], "consensus")
        self.assertEqual(len(ann_data["tracks"]), 1)

    def test_backup_import_and_task_create_with_session_login_and_csrf_enforced(self):
        client = APIClient(enforce_csrf_checks=True)
        login_resp = client.post(
            "/api/auth/login",
            data={"username": self.owner.username, "password": self.OWNER_PASSWORD},
            format="json",
        )
        self.assertEqual(login_resp.status_code, status.HTTP_200_OK)
        csrf_token = client.cookies[settings.CSRF_COOKIE_NAME].value
        self.assertTrue(csrf_token)

        jobs = [
            {"status": "annotation", "type": "annotation", "start_frame": 0, "stop_frame": 1},
            {"status": "annotation", "type": "consensus_replica", "start_frame": 0, "stop_frame": 1},
            {"status": "annotation", "type": "consensus_replica", "start_frame": 0, "stop_frame": 1},
        ]
        annotations = [
            {
                "version": 0,
                "tags": [],
                "shapes": [_make_rect_shape(label="car", frame=0, points=[1, 1, 9, 9])],
                "tracks": [],
            },
            {"version": 0, "tags": [], "shapes": [], "tracks": []},
            {"version": 0, "tags": [], "shapes": [], "tracks": []},
        ]
        backup_zip = _build_task_backup_zip(
            task_manifest=self._legacy_task_manifest(consensus_replicas=2, jobs=jobs, stop_frame=1),
            annotations=annotations,
            images=self._standard_images(2),
            filename="csrf_legacy.zip",
        )

        # Verify CSRF checks are actually enforced when token is omitted.
        no_csrf_resp = client.post(
            "/api/tasks/backup",
            data={"task_file": backup_zip},
            format="multipart",
        )
        self.assertEqual(no_csrf_resp.status_code, status.HTTP_403_FORBIDDEN)
        backup_zip.seek(0)

        # 1. Multipart backup import with session + CSRF header.
        import_resp = client.post(
            "/api/tasks/backup",
            data={"task_file": backup_zip},
            format="multipart",
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(import_resp.status_code, status.HTTP_202_ACCEPTED)
        rq_id = import_resp.json()["rq_id"]
        status_resp = client.get(f"/api/requests/{rq_id}")
        self.assertEqual(status_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(status_resp.json()["status"], "finished")
        task_id_1 = status_resp.json()["result_id"]
        self.assertEqual(models.Task.objects.get(pk=task_id_1).initial_replicas, 2)

        # 2. TUS chunked backup upload with session + CSRF header.
        payload = backup_zip.getvalue()
        start_resp = client.post(
            "/api/tasks/backup",
            HTTP_UPLOAD_START="true",
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(start_resp.status_code, status.HTTP_202_ACCEPTED)

        encoded_name = base64.b64encode(b"tus_legacy.zip").decode()
        create_resp = client.post(
            "/api/tasks/backup/",
            HTTP_TUS_RESUMABLE="1.0.0",
            HTTP_UPLOAD_LENGTH=str(len(payload)),
            HTTP_UPLOAD_METADATA=f"filename {encoded_name}",
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(create_resp.status_code, status.HTTP_201_CREATED)
        upload_location = create_resp["Location"]
        upload_filename = create_resp["Upload-Filename"]

        split_idx = len(payload) // 2
        for offset, chunk in ((0, payload[:split_idx]), (split_idx, payload[split_idx:])):
            patch_resp = client.generic(
                "PATCH",
                upload_location,
                chunk,
                content_type="application/offset+octet-stream",
                HTTP_TUS_RESUMABLE="1.0.0",
                HTTP_UPLOAD_OFFSET=str(offset),
                HTTP_X_CSRFTOKEN=csrf_token,
            )
            self.assertEqual(patch_resp.status_code, status.HTTP_204_NO_CONTENT)

        finish_resp = client.post(
            f"/api/tasks/backup?filename={upload_filename}",
            HTTP_UPLOAD_FINISH="true",
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(finish_resp.status_code, status.HTTP_202_ACCEPTED)
        tus_status_resp = client.get(f"/api/requests/{finish_resp.json()['rq_id']}")
        self.assertEqual(tus_status_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(tus_status_resp.json()["status"], "finished")
        task_id_2 = tus_status_resp.json()["result_id"]
        self.assertEqual(models.Task.objects.get(pk=task_id_2).initial_replicas, 2)
        self.assertEqual(
            models.Job.objects.filter(segment__task_id=task_id_2, type=models.JobType.REPLICA).count(),
            2,
        )

        # 3. Direct task creation with deprecated consensus_replicas field under CSRF check.
        create_task_resp = client.post(
            "/api/tasks",
            data={
                "name": "legacy consensus_replicas create",
                "labels": [{"name": "car"}],
                "consensus_replicas": 2,
            },
            format="json",
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(create_task_resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(create_task_resp.json()["initial_replicas"], 2)

    def test_export_reimport_roundtrip_from_legacy_consensus_backup(self):
        jobs = [
            {"status": "annotation", "type": "annotation", "start_frame": 0, "stop_frame": 1},
            {"status": "annotation", "type": "consensus_replica", "start_frame": 0, "stop_frame": 1},
        ]
        annotations = [
            {
                "version": 0,
                "tags": [{"frame": 1, "group": 0, "source": "manual", "attributes": [], "label": "car"}],
                "shapes": [_make_rect_shape(label="car", frame=0, points=[4, 5, 24, 25])],
                "tracks": [],
            },
            {
                "version": 0,
                "tags": [],
                "shapes": [_make_rect_shape(label="person", frame=0, points=[8, 9, 18, 19])],
                "tracks": [],
            },
        ]
        legacy_zip = _build_task_backup_zip(
            task_manifest=self._legacy_task_manifest(consensus_replicas=1, jobs=jobs, stop_frame=1),
            annotations=annotations,
            images=self._standard_images(2),
        )

        first_task_id = self._import_task_backup(self.owner, legacy_zip)

        export_resp = self._export_task_backup(self.owner, first_task_id)
        exported_bytes = export_resp.getvalue()
        with zipfile.ZipFile(io.BytesIO(exported_bytes), "r") as zf:
            exported_manifest = json.loads(zf.read("task.json"))
        self.assertEqual(exported_manifest["initial_replicas"], 1)
        self.assertEqual(
            [j["type"] for j in exported_manifest["jobs"]],
            ["annotation", "replica"],
        )

        reimported_buf = io.BytesIO(exported_bytes)
        reimported_buf.name = "roundtrip.zip"
        second_task_id = self._import_task_backup(self.owner, reimported_buf)

        second_task = models.Task.objects.get(pk=second_task_id)
        self.assertEqual(second_task.initial_replicas, 1)
        self.assertEqual(second_task.data.size, 2)
        second_jobs = list(models.Job.objects.filter(segment__task_id=second_task_id).order_by("id"))
        self.assertEqual([j.type for j in second_jobs], [models.JobType.ANNOTATION, models.JobType.REPLICA])

    def test_invalid_consensus_replicas_in_backup_fails_cleanly(self):
        jobs = [
            {"status": "annotation", "type": "annotation", "start_frame": 0, "stop_frame": 1},
        ]
        annotations = [{"version": 0, "tags": [], "shapes": [], "tracks": []}]
        bad_zip = _build_task_backup_zip(
            task_manifest=self._legacy_task_manifest(
                consensus_replicas=-1, jobs=jobs, stop_frame=1
            ),
            annotations=annotations,
            images=self._standard_images(2),
        )

        response = self._post_request(
            "/api/tasks/backup",
            self.owner,
            data={"task_file": bad_zip},
            format="multipart",
        )
        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        rq_id = response.json()["rq_id"]
        status_resp = self._get_request(f"/api/requests/{rq_id}", self.owner)
        self.assertEqual(status_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(status_resp.json()["status"], "failed")
        self.assertIn("consensus_replicas", status_resp.json()["message"])

    def test_import_project_backup_with_consensus_replicas_session_login_and_csrf(self):
        client = APIClient(enforce_csrf_checks=True)
        login_resp = client.post(
            "/api/auth/login",
            data={"username": self.owner.username, "password": self.OWNER_PASSWORD},
            format="json",
        )
        self.assertEqual(login_resp.status_code, status.HTTP_200_OK)
        csrf_token = client.cookies[settings.CSRF_COOKIE_NAME].value
        self.assertTrue(csrf_token)

        project_manifest = {
            "name": "CSRF Legacy Consensus Project",
            "bug_tracker": "",
            "status": "annotation",
            "labels": _basic_labels(),
            "version": "1.0",
        }
        jobs = [
            {"status": "annotation", "type": "annotation", "start_frame": 0, "stop_frame": 1},
            {"status": "annotation", "type": "consensus_replica", "start_frame": 0, "stop_frame": 1},
            {"status": "annotation", "type": "consensus_replica", "start_frame": 0, "stop_frame": 1},
        ]
        task_manifest = self._legacy_task_manifest(
            name="Project CSRF Task",
            consensus_replicas=2,
            jobs=jobs,
            include_labels=False,
            stop_frame=1,
        )
        task_annotations = [
            {
                "version": 0,
                "tags": [],
                "shapes": [_make_rect_shape(label="car", frame=0, points=[1, 1, 9, 9])],
                "tracks": [],
            },
            {"version": 0, "tags": [], "shapes": [], "tracks": []},
            {"version": 0, "tags": [], "shapes": [], "tracks": []},
        ]
        project_zip = _build_project_backup_zip(
            project_manifest=project_manifest,
            tasks=[(task_manifest, task_annotations, self._standard_images(2))],
            filename="csrf_project_legacy.zip",
        )

        # Missing CSRF token must be rejected.
        no_csrf_resp = client.post(
            "/api/projects/backup",
            data={"project_file": project_zip},
            format="multipart",
        )
        self.assertEqual(no_csrf_resp.status_code, status.HTTP_403_FORBIDDEN)
        project_zip.seek(0)

        # 1. Multipart project backup import with CSRF header.
        import_resp = client.post(
            "/api/projects/backup",
            data={"project_file": project_zip},
            format="multipart",
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(import_resp.status_code, status.HTTP_202_ACCEPTED)
        status_resp = client.get(f"/api/requests/{import_resp.json()['rq_id']}")
        self.assertEqual(status_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(status_resp.json()["status"], "finished")
        proj_id_1 = status_resp.json()["result_id"]
        task_1 = models.Project.objects.get(pk=proj_id_1).tasks.get()
        self.assertEqual(task_1.initial_replicas, 2)
        self.assertEqual(
            models.Job.objects.filter(segment__task=task_1, type=models.JobType.REPLICA).count(),
            2,
        )

        # 2. TUS chunked project backup upload with CSRF header.
        payload = project_zip.getvalue()
        start_resp = client.post(
            "/api/projects/backup",
            HTTP_UPLOAD_START="true",
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(start_resp.status_code, status.HTTP_202_ACCEPTED)

        encoded_name = base64.b64encode(b"tus_project_legacy.zip").decode()
        create_resp = client.post(
            "/api/projects/backup/",
            HTTP_TUS_RESUMABLE="1.0.0",
            HTTP_UPLOAD_LENGTH=str(len(payload)),
            HTTP_UPLOAD_METADATA=f"filename {encoded_name}",
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(create_resp.status_code, status.HTTP_201_CREATED)
        upload_location = create_resp["Location"]
        upload_filename = create_resp["Upload-Filename"]

        split_idx = len(payload) // 2
        for offset, chunk in ((0, payload[:split_idx]), (split_idx, payload[split_idx:])):
            patch_resp = client.generic(
                "PATCH",
                upload_location,
                chunk,
                content_type="application/offset+octet-stream",
                HTTP_TUS_RESUMABLE="1.0.0",
                HTTP_UPLOAD_OFFSET=str(offset),
                HTTP_X_CSRFTOKEN=csrf_token,
            )
            self.assertEqual(patch_resp.status_code, status.HTTP_204_NO_CONTENT)

        finish_resp = client.post(
            f"/api/projects/backup?filename={upload_filename}",
            HTTP_UPLOAD_FINISH="true",
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(finish_resp.status_code, status.HTTP_202_ACCEPTED)
        tus_status_resp = client.get(f"/api/requests/{finish_resp.json()['rq_id']}")
        self.assertEqual(tus_status_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(tus_status_resp.json()["status"], "finished")
        proj_id_2 = tus_status_resp.json()["result_id"]
        task_2 = models.Project.objects.get(pk=proj_id_2).tasks.get()
        self.assertEqual(task_2.initial_replicas, 2)
        self.assertEqual(
            models.Job.objects.filter(segment__task=task_2, type=models.JobType.REPLICA).count(),
            2,
        )

    def test_import_task_backup_with_consensus_replica_mask_shape_and_standalone_gt(self):
        jobs = [
            {"status": "annotation", "type": "annotation", "start_frame": 0, "stop_frame": 1},
            {"status": "annotation", "type": "consensus_replica", "start_frame": 0, "stop_frame": 1},
            {
                "status": "annotation",
                "type": "ground_truth",
                "start_frame": 0,
                "stop_frame": 1,
                "frames": [0],
            },
        ]
        mask_shape = {
            "type": "mask",
            "occluded": False,
            "outside": False,
            "z_order": 0,
            "rotation": 0.0,
            "points": [0, 4, 0, 0, 1, 1],
            "frame": 0,
            "group": 0,
            "source": "manual",
            "attributes": [],
            "elements": [],
            "label": "car",
        }
        annotations = [
            {"version": 0, "tags": [], "shapes": [mask_shape], "tracks": []},
            {"version": 0, "tags": [], "shapes": [], "tracks": []},
            {
                "version": 0,
                "tags": [],
                "shapes": [_make_rect_shape(label="person", frame=0, points=[2, 2, 10, 10])],
                "tracks": [],
            },
        ]
        backup_zip = _build_task_backup_zip(
            task_manifest=self._legacy_task_manifest(
                name="Consensus mask + standalone GT",
                consensus_replicas=1,
                jobs=jobs,
                stop_frame=1,
            ),
            annotations=annotations,
            images=self._standard_images(2),
        )

        task_id = self._import_task_backup(self.owner, backup_zip)
        db_task = models.Task.objects.get(pk=task_id)
        self.assertEqual(db_task.initial_replicas, 1)

        ann_job = models.Job.objects.get(segment__task=db_task, type=models.JobType.ANNOTATION)
        gt_job = models.Job.objects.get(segment__task=db_task, type=models.JobType.GROUND_TRUTH)
        self.assertEqual(
            models.Job.objects.filter(segment__task=db_task, type=models.JobType.REPLICA).count(),
            1,
        )

        ann_data = self._get_request(f"/api/jobs/{ann_job.id}/annotations", self.owner).json()
        self.assertEqual(len(ann_data["shapes"]), 1)
        self.assertEqual(ann_data["shapes"][0]["type"], "mask")
        self.assertEqual(ann_data["shapes"][0]["points"], [0.0, 4.0, 0.0, 0.0, 1.0, 1.0])

        gt_data = self._get_request(f"/api/jobs/{gt_job.id}/annotations", self.owner).json()
        self.assertEqual(len(gt_data["shapes"]), 1)

        # Also verify consensus_replicas=0 preserves initial_replicas=0.
        zero_zip = _build_task_backup_zip(
            task_manifest=self._legacy_task_manifest(
                name="Zero consensus_replicas",
                consensus_replicas=0,
                jobs=[{"status": "annotation", "type": "annotation", "start_frame": 0, "stop_frame": 1}],
                stop_frame=1,
            ),
            annotations=[{"version": 0, "tags": [], "shapes": [], "tracks": []}],
            images=self._standard_images(2),
        )
        zero_task_id = self._import_task_backup(self.owner, zero_zip)
        self.assertEqual(models.Task.objects.get(pk=zero_task_id).initial_replicas, 0)
