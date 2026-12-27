# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import os
import shutil
from pathlib import Path

import yaml
from django.conf import settings
from django.contrib.auth.models import Group
from django.core.cache import caches
from django.db import connection
from django.test.utils import CaptureQueriesContext
from drf_spectacular.generators import SchemaGenerator
from rest_framework import status

from cvat.apps.engine import models
from cvat.apps.engine.tests.utils import ApiTestBase, ForceLogin
from cvat.apps.iam.models import User
from cvat.apps.organizations.models import Membership, Organization


def _create_data_with_images(
    *,
    size: int,
    resolutions: list[tuple[int, int]],
    deleted_frames: list[int] | None = None,
) -> models.Data:
    assert len(resolutions) == size
    data = models.Data.objects.create(
        size=size,
        start_frame=0,
        stop_frame=max(0, size - 1),
        image_quality=75,
        deleted_frames=deleted_frames or [],
    )
    shutil.rmtree(data.get_data_dirname(), ignore_errors=True)
    os.makedirs(data.get_upload_dirname(), exist_ok=True)
    models.Image.objects.bulk_create(
        [
            models.Image(
                data=data,
                path=f"frame_{idx:04d}.jpg",
                frame=idx,
                width=w,
                height=h,
            )
            for idx, (w, h) in enumerate(resolutions)
        ]
    )
    return data


def _create_data_with_video(
    *,
    size: int,
    width: int,
    height: int,
    deleted_frames: list[int] | None = None,
) -> models.Data:
    data = models.Data.objects.create(
        size=size,
        start_frame=0,
        stop_frame=max(0, size - 1),
        image_quality=75,
        deleted_frames=deleted_frames or [],
    )
    shutil.rmtree(data.get_data_dirname(), ignore_errors=True)
    os.makedirs(data.get_upload_dirname(), exist_ok=True)
    models.Video.objects.create(
        data=data,
        path="video.mp4",
        width=width,
        height=height,
    )
    return data


def _create_task_dir(task: models.Task) -> models.Task:
    shutil.rmtree(task.get_dirname(), ignore_errors=True)
    os.makedirs(task.get_dirname(), exist_ok=True)
    return task


def _create_job_with_segment(
    *,
    task: models.Task,
    start_frame: int,
    stop_frame: int,
    job_type: models.JobType = models.JobType.ANNOTATION,
    stage: models.StageChoice = models.StageChoice.ANNOTATION,
    state: models.StateChoice = models.StateChoice.NEW,
    assignee: User | None = None,
    parent_job: models.Job | None = None,
    segment_type: models.SegmentType = models.SegmentType.RANGE,
    frames: list[int] | None = None,
) -> models.Job:
    segment = models.Segment.objects.create(
        task=task,
        start_frame=start_frame,
        stop_frame=stop_frame,
        type=segment_type,
        frames=frames or [],
    )
    job = models.Job.objects.create(
        segment=segment,
        type=job_type,
        stage=stage,
        state=state,
        assignee=assignee,
        parent_job=parent_job,
    )
    os.makedirs(job.get_dirname(), exist_ok=True)
    return job


class StatisticsHandCountedAPITestCase(ApiTestBase):
    @classmethod
    def setUpTestData(cls):
        group_user, _ = Group.objects.get_or_create(name="user")
        group_worker, _ = Group.objects.get_or_create(name="worker")

        cls.admin = User.objects.create_superuser(username="stats_admin", email="", password="pw")
        cls.owner = User.objects.create_user(username="stats_owner", password="pw")
        cls.owner.groups.set([group_user])
        cls.worker1 = User.objects.create_user(username="stats_worker1", password="pw")
        cls.worker1.groups.set([group_worker])
        cls.worker2 = User.objects.create_user(username="stats_worker2", password="pw")
        cls.worker2.groups.set([group_worker])

        cls.project = models.Project.objects.create(name="Stats Hand Project", owner=cls.owner)
        os.makedirs(cls.project.get_dirname(), exist_ok=True)

        cls.label_car = models.Label.objects.create(
            project=cls.project, name="car", color="#ff0000"
        )
        cls.label_person = models.Label.objects.create(
            project=cls.project, name="person", color="#00ff00"
        )
        cls.label_bike = models.Label.objects.create(
            project=cls.project, name="bike", color="#0000ff"
        )

        # Task 1: 10 images (6x 640x480, 4x 1920x1080), deleted_frames=[2, 8], overlapping segments
        data1 = _create_data_with_images(
            size=10,
            resolutions=[(640, 480)] * 6 + [(1920, 1080)] * 4,
            deleted_frames=[2, 8],
        )
        cls.task1 = _create_task_dir(
            models.Task.objects.create(
                name="Stats Task 1",
                project=cls.project,
                owner=cls.owner,
                data=data1,
                media_type=models.MediaType.IMAGE,
                mode=models.TaskMode.ANNOTATION,
                overlap=2,
                segment_size=6,
            )
        )

        # Job 1: annotation [0, 5], completed at acceptance, assigned to worker1
        cls.job1 = _create_job_with_segment(
            task=cls.task1,
            start_frame=0,
            stop_frame=5,
            stage=models.StageChoice.ACCEPTANCE,
            state=models.StateChoice.COMPLETED,
            assignee=cls.worker1,
        )
        models.LabeledShape.objects.bulk_create(
            [
                models.LabeledShape(
                    job=cls.job1,
                    label=cls.label_car,
                    frame=0,
                    type=models.ShapeType.RECTANGLE,
                    source=models.SourceType.MANUAL,
                    score=1.0,
                    points=[0, 0, 20, 20],  # area 400 (small)
                ),
                models.LabeledShape(
                    job=cls.job1,
                    label=cls.label_car,
                    frame=0,
                    type=models.ShapeType.RECTANGLE,
                    source=models.SourceType.AUTO,
                    score=0.25,
                    points=[0, 0, 50, 50],  # area 2500 (medium)
                ),
                models.LabeledShape(
                    job=cls.job1,
                    label=cls.label_person,
                    frame=1,
                    type=models.ShapeType.POLYGON,
                    source=models.SourceType.SEMI_AUTO,
                    score=0.75,
                    points=[0, 0, 100, 0, 100, 100],
                ),
                models.LabeledShape(
                    job=cls.job1,
                    label=cls.label_car,
                    frame=2,  # deleted frame -> excluded
                    type=models.ShapeType.RECTANGLE,
                    source=models.SourceType.AUTO,
                    score=0.15,
                    points=[0, 0, 200, 200],
                ),
                models.LabeledShape(
                    job=cls.job1,
                    label=cls.label_person,
                    frame=4,  # overlap frame
                    type=models.ShapeType.RECTANGLE,
                    source=models.SourceType.AUTO,
                    score=0.95,
                    points=[0, 0, 100, 100],  # area 10000 (large)
                ),
            ]
        )
        models.LabeledImage.objects.bulk_create(
            [
                models.LabeledImage(
                    job=cls.job1,
                    label=cls.label_car,
                    frame=0,
                    source=models.SourceType.FILE,
                ),
                models.LabeledImage(
                    job=cls.job1,
                    label=cls.label_person,
                    frame=2,  # deleted frame -> excluded
                    source=models.SourceType.MANUAL,
                ),
                models.LabeledImage(
                    job=cls.job1,
                    label=cls.label_person,
                    frame=3,
                    source=models.SourceType.MANUAL,
                ),
            ]
        )
        track1 = models.LabeledTrack.objects.create(
            job=cls.job1,
            label=cls.label_car,
            frame=1,
            source=models.SourceType.MANUAL,
        )
        models.TrackedShape.objects.bulk_create(
            [
                models.TrackedShape(
                    track=track1,
                    frame=1,
                    type=models.ShapeType.RECTANGLE,
                    outside=False,
                    points=[0, 0, 10, 10],
                ),
                models.TrackedShape(
                    track=track1,
                    frame=3,
                    type=models.ShapeType.RECTANGLE,
                    outside=True,
                    points=[0, 0, 10, 10],
                ),
                models.TrackedShape(
                    track=track1,
                    frame=5,
                    type=models.ShapeType.RECTANGLE,
                    outside=False,
                    points=[0, 0, 10, 10],
                ),
            ]
        )
        models.Issue.objects.create(job=cls.job1, frame=0, position=[0, 0], resolved=False)
        models.Issue.objects.create(job=cls.job1, frame=1, position=[0, 0], resolved=True)

        # Job 2: annotation [4, 9] (overlaps [4, 5]), in progress, assigned to worker2
        cls.job2 = _create_job_with_segment(
            task=cls.task1,
            start_frame=4,
            stop_frame=9,
            stage=models.StageChoice.ANNOTATION,
            state=models.StateChoice.IN_PROGRESS,
            assignee=cls.worker2,
        )
        models.LabeledShape.objects.create(
            job=cls.job2,
            label=cls.label_car,
            frame=4,  # overlap frame
            type=models.ShapeType.RECTANGLE,
            source=models.SourceType.AUTO,
            score=0.55,
            points=[0, 0, 10, 10],  # area 100 (small)
        )
        track2 = models.LabeledTrack.objects.create(
            job=cls.job2,
            label=cls.label_person,
            frame=6,
            source=models.SourceType.SEMI_AUTO,
        )
        models.TrackedShape.objects.bulk_create(
            [
                models.TrackedShape(
                    track=track2,
                    frame=6,
                    type=models.ShapeType.RECTANGLE,
                    outside=False,
                    points=[0, 0, 20, 20],
                ),
                models.TrackedShape(
                    track=track2,
                    frame=9,
                    type=models.ShapeType.RECTANGLE,
                    outside=True,
                    points=[0, 0, 20, 20],
                ),
            ]
        )
        models.Issue.objects.create(job=cls.job2, frame=6, position=[0, 0], resolved=False)

        # Job 3: Ground Truth (frames [0, 5, 9])
        models.ValidationLayout.objects.create(
            task_data=data1,
            mode=models.ValidationMode.GT,
            frames=[0, 5, 9],
        )
        cls.gt_job = _create_job_with_segment(
            task=cls.task1,
            start_frame=0,
            stop_frame=9,
            job_type=models.JobType.GROUND_TRUTH,
            stage=models.StageChoice.ACCEPTANCE,
            state=models.StateChoice.COMPLETED,
            segment_type=models.SegmentType.SPECIFIC_FRAMES,
            frames=[0, 5, 9],
        )
        models.LabeledShape.objects.bulk_create(
            [
                models.LabeledShape(
                    job=cls.gt_job,
                    label=cls.label_car,
                    frame=0,
                    type=models.ShapeType.RECTANGLE,
                    source=models.SourceType.MANUAL,
                    points=[0, 0, 10, 10],
                ),
                models.LabeledShape(
                    job=cls.gt_job,
                    label=cls.label_person,
                    frame=5,
                    type=models.ShapeType.RECTANGLE,
                    source=models.SourceType.MANUAL,
                    points=[0, 0, 40, 40],
                ),
            ]
        )
        models.LabeledImage.objects.create(
            job=cls.gt_job,
            label=cls.label_bike,
            frame=9,
            source=models.SourceType.MANUAL,
        )
        models.Issue.objects.create(job=cls.gt_job, frame=9, position=[0, 0], resolved=False)

        # Job 4: Replica of Job 1 (shares segment with parent_job, matching create_replica_jobs)
        cls.replica_job = models.Job.objects.create(
            segment=cls.job1.segment,
            type=models.JobType.REPLICA,
            stage=models.StageChoice.ANNOTATION,
            state=models.StateChoice.NEW,
            assignee=cls.worker2,
            parent_job=cls.job1,
        )
        os.makedirs(cls.replica_job.get_dirname(), exist_ok=True)
        models.LabeledShape.objects.bulk_create(
            [
                models.LabeledShape(
                    job=cls.replica_job,
                    label=cls.label_car,
                    frame=0,
                    type=models.ShapeType.RECTANGLE,
                    source=models.SourceType.CONSENSUS,
                    points=[0, 0, 15, 15],
                ),
                models.LabeledShape(
                    job=cls.replica_job,
                    label=cls.label_car,
                    frame=1,
                    type=models.ShapeType.RECTANGLE,
                    source=models.SourceType.MANUAL,
                    points=[0, 0, 15, 15],
                ),
                models.LabeledShape(
                    job=cls.replica_job,
                    label=cls.label_person,
                    frame=5,
                    type=models.ShapeType.RECTANGLE,
                    source=models.SourceType.MANUAL,
                    points=[0, 0, 15, 15],
                ),
            ]
        )
        models.LabeledImage.objects.create(
            job=cls.replica_job,
            label=cls.label_person,
            frame=5,
            source=models.SourceType.MANUAL,
        )
        models.Issue.objects.create(job=cls.replica_job, frame=0, position=[0, 0], resolved=False)
        models.Issue.objects.create(job=cls.replica_job, frame=1, position=[0, 0], resolved=False)

        # Task 2: 5 video frames 1280x720, completed at VALIDATION (not acceptance!)
        data2 = _create_data_with_video(size=5, width=1280, height=720)
        cls.task2 = _create_task_dir(
            models.Task.objects.create(
                name="Stats Task 2",
                project=cls.project,
                owner=cls.owner,
                data=data2,
                media_type=models.MediaType.IMAGE,
                mode=models.TaskMode.INTERPOLATION,
                segment_size=5,
            )
        )
        cls.job5 = _create_job_with_segment(
            task=cls.task2,
            start_frame=0,
            stop_frame=4,
            stage=models.StageChoice.VALIDATION,
            state=models.StateChoice.COMPLETED,
            assignee=cls.worker1,
        )
        models.LabeledShape.objects.create(
            job=cls.job5,
            label=cls.label_car,
            frame=0,
            type=models.ShapeType.RECTANGLE,
            source=models.SourceType.FILE,
            score=1.0,
            points=[0, 0, 40, 40],  # area 1600 (medium)
        )

    def test_job1_statistics(self):
        response = self._get_request(f"/api/jobs/{self.job1.id}/statistics", self.owner)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        body = response.json()

        self.assertEqual(body["scope"], "job")
        self.assertEqual(body["object_id"], self.job1.id)
        self.assertEqual(body["included_job_types"], ["annotation"])
        self.assertEqual(
            body["data"],
            {
                "total_frames": 6,
                "annotated_frames": 5,
                "empty_frames": 0,
                "deleted_frames": 1,
                "resolutions": [{"width": 640, "height": 480, "count": 6}],
            },
        )
        self.assertEqual(body["objects"]["total"], 7)
        self.assertEqual(body["objects"]["shapes"], 4)
        self.assertEqual(body["objects"]["tags"], 2)
        self.assertEqual(body["objects"]["tracks"], 1)
        self.assertEqual(body["objects"]["keyframes"], 3)
        self.assertEqual(body["objects"]["average_per_frame"], 1.4)
        self.assertEqual(body["objects"]["average_per_annotated_frame"], 1.4)
        self.assertEqual(
            body["objects"]["by_label"],
            [
                {
                    "label_id": self.label_car.id,
                    "label_name": "car",
                    "color": "#ff0000",
                    "shapes": 2,
                    "tags": 1,
                    "tracks": 1,
                    "keyframes": 3,
                    "total": 4,
                },
                {
                    "label_id": self.label_person.id,
                    "label_name": "person",
                    "color": "#00ff00",
                    "shapes": 2,
                    "tags": 1,
                    "tracks": 0,
                    "keyframes": 0,
                    "total": 3,
                },
                {
                    "label_id": self.label_bike.id,
                    "label_name": "bike",
                    "color": "#0000ff",
                    "shapes": 0,
                    "tags": 0,
                    "tracks": 0,
                    "keyframes": 0,
                    "total": 0,
                },
            ],
        )
        self.assertEqual(
            body["objects"]["by_type"],
            {
                "rectangle": 4,
                "polygon": 1,
                "polyline": 0,
                "points": 0,
                "ellipse": 0,
                "cuboid": 0,
                "mask": 0,
                "skeleton": 0,
                "tag": 2,
            },
        )
        self.assertEqual(
            body["sources"],
            {
                "manual": 3,
                "auto": 2,
                "semi-auto": 1,
                "file": 1,
                "consensus": 0,
            },
        )
        self.assertEqual(body["ai_quality"]["auto_count"], 2)
        self.assertEqual(body["ai_quality"]["semi_auto_count"], 1)
        self.assertEqual(body["ai_quality"]["edited_rate"], 0.3333)
        self.assertEqual(body["ai_quality"]["average_score"], 0.6)
        self.assertEqual(
            [b["count"] for b in body["ai_quality"]["score_distribution"]],
            [0, 0, 1, 0, 0, 0, 0, 0, 0, 1],
        )
        self.assertEqual(
            body["sizes"],
            {
                "small": 1,
                "medium": 1,
                "large": 1,
                "thresholds": {"small_max": 1024, "medium_max": 9216},
            },
        )
        self.assertEqual(body["progress"]["jobs_total"], 1)
        self.assertEqual(body["progress"]["jobs_completed"], 1)
        self.assertEqual(body["progress"]["open_issues"], 1)
        self.assertEqual(body["progress"]["resolved_issues"], 1)

    def test_job2_gt_and_replica_statistics(self):
        res_j2 = self._get_request(f"/api/jobs/{self.job2.id}/statistics", self.owner)
        self.assertEqual(res_j2.status_code, status.HTTP_200_OK)
        j2 = res_j2.json()
        self.assertEqual(
            j2["data"],
            {
                "total_frames": 6,
                "annotated_frames": 3,  # shape at 4 + track2 at {6, 7} (8 deleted, 9 outside=True)
                "empty_frames": 2,
                "deleted_frames": 1,
                "resolutions": [
                    {"width": 1920, "height": 1080, "count": 4},
                    {"width": 640, "height": 480, "count": 2},
                ],
            },
        )
        self.assertEqual(j2["objects"]["total"], 2)
        self.assertEqual(j2["ai_quality"]["edited_rate"], 0.5)
        self.assertEqual(j2["ai_quality"]["average_score"], 0.55)

        res_gt = self._get_request(f"/api/jobs/{self.gt_job.id}/statistics", self.owner)
        self.assertEqual(res_gt.status_code, status.HTTP_200_OK)
        gt = res_gt.json()
        self.assertEqual(gt["included_job_types"], ["ground_truth"])
        self.assertEqual(
            gt["data"],
            {
                "total_frames": 3,
                "annotated_frames": 3,
                "empty_frames": 0,
                "deleted_frames": 0,
                "resolutions": [
                    {"width": 640, "height": 480, "count": 2},
                    {"width": 1920, "height": 1080, "count": 1},
                ],
            },
        )
        self.assertEqual(gt["objects"]["total"], 3)

        res_rep = self._get_request(f"/api/jobs/{self.replica_job.id}/statistics", self.owner)
        self.assertEqual(res_rep.status_code, status.HTTP_200_OK)
        rep = res_rep.json()
        self.assertEqual(rep["included_job_types"], ["replica"])
        self.assertEqual(rep["data"]["annotated_frames"], 3)
        self.assertEqual(rep["data"]["empty_frames"], 2)
        self.assertEqual(rep["objects"]["total"], 4)
        self.assertEqual(rep["sources"]["consensus"], 1)
        self.assertEqual(rep["sources"]["manual"], 3)

    def test_task1_statistics_defaults_and_opt_in(self):
        response = self._get_request(f"/api/tasks/{self.task1.id}/statistics", self.owner)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        body = response.json()

        self.assertEqual(body["scope"], "task")
        self.assertEqual(body["object_id"], self.task1.id)
        self.assertEqual(body["included_job_types"], ["annotation"])
        self.assertEqual(
            body["data"],
            {
                "total_frames": 10,
                "annotated_frames": 7,  # {0, 1, 3, 4, 5, 6, 7}
                "empty_frames": 1,  # frame 9
                "deleted_frames": 2,
                "resolutions": [
                    {"width": 640, "height": 480, "count": 6},
                    {"width": 1920, "height": 1080, "count": 4},
                ],
            },
        )
        self.assertEqual(body["objects"]["shapes"], 5)
        self.assertEqual(body["objects"]["tags"], 2)
        self.assertEqual(body["objects"]["tracks"], 2)
        self.assertEqual(body["objects"]["keyframes"], 5)
        self.assertEqual(body["objects"]["total"], 9)
        self.assertEqual(body["objects"]["average_per_frame"], 1.125)
        self.assertEqual(body["objects"]["average_per_annotated_frame"], 1.2857)
        self.assertEqual(body["ai_quality"]["auto_count"], 3)
        self.assertEqual(body["ai_quality"]["semi_auto_count"], 2)
        self.assertEqual(body["ai_quality"]["edited_rate"], 0.4)
        self.assertEqual(body["ai_quality"]["average_score"], 0.5833)
        self.assertEqual(body["progress"]["jobs_total"], 2)
        self.assertEqual(body["progress"]["jobs_completed"], 1)
        self.assertEqual(body["progress"]["open_issues"], 2)
        self.assertEqual(body["progress"]["resolved_issues"], 1)
        self.assertEqual(body["sizes"]["small"], 2)
        self.assertEqual(body["sizes"]["medium"], 1)
        self.assertEqual(body["sizes"]["large"], 1)

        res_all = self._get_request(
            f"/api/tasks/{self.task1.id}/statistics",
            self.owner,
            query_params={"include_ground_truth": "true", "include_replicas": "true"},
        )
        self.assertEqual(res_all.status_code, status.HTTP_200_OK)
        all_body = res_all.json()
        self.assertEqual(
            all_body["included_job_types"], ["annotation", "ground_truth", "replica"]
        )
        self.assertEqual(all_body["data"]["annotated_frames"], 8)
        self.assertEqual(all_body["data"]["empty_frames"], 0)
        self.assertEqual(all_body["objects"]["total"], 16)
        self.assertEqual(all_body["progress"]["jobs_total"], 4)
        self.assertEqual(all_body["progress"]["jobs_completed"], 2)
        self.assertEqual(all_body["progress"]["open_issues"], 5)

    def test_project_statistics_and_list_summaries(self):
        response = self._get_request(f"/api/projects/{self.project.id}/statistics", self.owner)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        body = response.json()

        self.assertEqual(body["scope"], "project")
        self.assertEqual(body["object_id"], self.project.id)
        self.assertEqual(body["included_job_types"], ["annotation"])
        self.assertEqual(
            body["data"],
            {
                "total_frames": 15,
                "annotated_frames": 8,
                "empty_frames": 5,
                "deleted_frames": 2,
                "resolutions": [
                    {"width": 640, "height": 480, "count": 6},
                    {"width": 1280, "height": 720, "count": 5},
                    {"width": 1920, "height": 1080, "count": 4},
                ],
            },
        )
        self.assertEqual(body["objects"]["shapes"], 6)
        self.assertEqual(body["objects"]["tags"], 2)
        self.assertEqual(body["objects"]["tracks"], 2)
        self.assertEqual(body["objects"]["keyframes"], 5)
        self.assertEqual(body["objects"]["total"], 10)
        self.assertEqual(body["objects"]["average_per_frame"], 0.7692)
        self.assertEqual(body["objects"]["average_per_annotated_frame"], 1.25)
        self.assertEqual(
            body["sources"],
            {
                "manual": 3,
                "auto": 3,
                "semi-auto": 2,
                "file": 2,
                "consensus": 0,
            },
        )
        self.assertEqual(body["ai_quality"]["edited_rate"], 0.4)
        self.assertEqual(
            body["progress"],
            {
                "jobs_total": 3,
                "jobs_completed": 1,
                "by_stage": {"annotation": 1, "validation": 1, "acceptance": 1},
                "by_state": {"new": 0, "in progress": 1, "completed": 2, "rejected": 0},
                "by_assignee": [
                    {
                        "user_id": self.worker1.id,
                        "username": "stats_worker1",
                        "jobs_total": 2,
                        "jobs_completed": 1,
                        "by_state": {"new": 0, "in progress": 0, "completed": 2, "rejected": 0},
                    },
                    {
                        "user_id": self.worker2.id,
                        "username": "stats_worker2",
                        "jobs_total": 1,
                        "jobs_completed": 0,
                        "by_state": {"new": 0, "in progress": 1, "completed": 0, "rejected": 0},
                    },
                ],
                "open_issues": 2,
                "resolved_issues": 1,
            },
        )
        self.assertEqual(
            body["sizes"],
            {
                "small": 2,
                "medium": 2,
                "large": 1,
                "thresholds": {"small_max": 1024, "medium_max": 9216},
            },
        )

        # Verify list summaries match statistics exactly
        projects_res = self._get_request("/api/projects", self.owner)
        self.assertEqual(projects_res.status_code, status.HTTP_200_OK)
        proj_item = next(
            item for item in projects_res.json()["results"] if item["id"] == self.project.id
        )
        self.assertEqual(
            proj_item["summary"],
            {
                "total_frames": 15,
                "annotated_frames": 8,
                "jobs_completed": 1,
                "jobs_total": 3,
            },
        )

        tasks_res = self._get_request(
            "/api/tasks", self.owner, query_params={"project_id": self.project.id}
        )
        self.assertEqual(tasks_res.status_code, status.HTTP_200_OK)
        tasks_by_id = {item["id"]: item for item in tasks_res.json()["results"]}
        self.assertEqual(
            tasks_by_id[self.task1.id]["summary"],
            {
                "total_frames": 10,
                "annotated_frames": 7,
                "jobs_completed": 1,
                "jobs_total": 2,
            },
        )
        self.assertEqual(
            tasks_by_id[self.task2.id]["summary"],
            {
                "total_frames": 5,
                "annotated_frames": 1,
                "jobs_completed": 0,
                "jobs_total": 1,
            },
        )


class StatisticsEdgeCasesTestCase(ApiTestBase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user(username="edge_owner", password="pw")

    def test_empty_project_and_uninitialized_task(self):
        project = models.Project.objects.create(name="Empty Project", owner=self.owner)
        os.makedirs(project.get_dirname(), exist_ok=True)

        task_uninit = _create_task_dir(
            models.Task.objects.create(name="Uninitialized", project=project, owner=self.owner)
        )

        proj_res = self._get_request(f"/api/projects/{project.id}/statistics", self.owner)
        self.assertEqual(proj_res.status_code, status.HTTP_200_OK)
        proj_body = proj_res.json()
        self.assertEqual(proj_body["data"]["total_frames"], 0)
        self.assertEqual(proj_body["data"]["annotated_frames"], 0)
        self.assertEqual(proj_body["data"]["empty_frames"], 0)
        self.assertEqual(proj_body["objects"]["total"], 0)
        self.assertIsNone(proj_body["ai_quality"]["edited_rate"])
        self.assertIsNone(proj_body["ai_quality"]["average_score"])

        task_res = self._get_request(f"/api/tasks/{task_uninit.id}/statistics", self.owner)
        self.assertEqual(task_res.status_code, status.HTTP_200_OK)
        self.assertEqual(task_res.json()["data"]["total_frames"], 0)

        # List summary handles 0-task and uninitialized tasks cleanly
        empty_proj = models.Project.objects.create(name="Zero Task Project", owner=self.owner)
        os.makedirs(empty_proj.get_dirname(), exist_ok=True)
        list_proj = self._get_request("/api/projects", self.owner)
        self.assertEqual(list_proj.status_code, status.HTTP_200_OK)
        by_id = {p["id"]: p for p in list_proj.json()["results"]}
        self.assertEqual(
            by_id[empty_proj.id]["summary"],
            {"total_frames": 0, "annotated_frames": 0, "jobs_completed": 0, "jobs_total": 0},
        )

    def test_all_frames_deleted_and_track_edge_cases(self):
        data = _create_data_with_images(
            size=8,
            resolutions=[(100, 100)] * 8,
            deleted_frames=[2, 6],
        )
        task = _create_task_dir(
            models.Task.objects.create(
                name="Track Edge Task",
                owner=self.owner,
                data=data,
                media_type=models.MediaType.IMAGE,
                mode=models.TaskMode.ANNOTATION,
                segment_size=8,
            )
        )
        label_main = models.Label.objects.create(task=task, name="person", color="#112233")
        label_sub = models.Label.objects.create(
            task=task, name="head", color="#445566", parent=label_main
        )
        job = _create_job_with_segment(task=task, start_frame=0, stop_frame=7)

        # 1) Track with keyframe on deleted frame 2: (1, False), (2, True -> deleted), (4, True)
        # Since keyframe at 2 is deleted, (1, False) spans [1, 3] minus deleted 2 -> {1, 3}
        t_del_kf = models.LabeledTrack.objects.create(job=job, label=label_main, frame=1)
        models.TrackedShape.objects.bulk_create(
            [
                models.TrackedShape(
                    track=t_del_kf, frame=1, type=models.ShapeType.RECTANGLE, outside=False
                ),
                models.TrackedShape(
                    track=t_del_kf, frame=2, type=models.ShapeType.RECTANGLE, outside=True
                ),
                models.TrackedShape(
                    track=t_del_kf, frame=4, type=models.ShapeType.RECTANGLE, outside=True
                ),
            ]
        )

        # 2) Track with all outside=True keyframes -> contributes 0 visible frames
        t_outside = models.LabeledTrack.objects.create(job=job, label=label_main, frame=0)
        models.TrackedShape.objects.create(
            track=t_outside, frame=0, type=models.ShapeType.RECTANGLE, outside=True
        )

        # 3) Single-frame visible track: [(5, False), (6, True -> deleted)], wait use 7 so not deleted: [(5, False), (7, True)] -> {5} (6 is deleted)
        t_single = models.LabeledTrack.objects.create(job=job, label=label_main, frame=5)
        models.TrackedShape.objects.bulk_create(
            [
                models.TrackedShape(
                    track=t_single, frame=5, type=models.ShapeType.RECTANGLE, outside=False
                ),
                models.TrackedShape(
                    track=t_single, frame=7, type=models.ShapeType.RECTANGLE, outside=True
                ),
            ]
        )

        # 4) Skeleton shape (parent + 1 child element) -> counts as 1 object on frame 0
        skel_parent = models.LabeledShape.objects.create(
            job=job,
            label=label_main,
            frame=0,
            type=models.ShapeType.SKELETON,
            points=[],
        )
        models.LabeledShape.objects.create(
            job=job,
            label=label_sub,
            frame=0,
            type=models.ShapeType.POINTS,
            points=[5, 5],
            parent=skel_parent,
        )

        # 5) Skeleton track (parent + child element track) -> counts as 1 object, visible on {7}
        skel_track = models.LabeledTrack.objects.create(job=job, label=label_main, frame=7)
        models.TrackedShape.objects.create(
            track=skel_track, frame=7, type=models.ShapeType.SKELETON, outside=False
        )
        skel_elem_track = models.LabeledTrack.objects.create(
            job=job, label=label_sub, frame=7, parent=skel_track
        )
        models.TrackedShape.objects.create(
            track=skel_elem_track,
            frame=7,
            type=models.ShapeType.POINTS,
            outside=False,
            points=[10, 10],
        )

        res = self._get_request(f"/api/tasks/{task.id}/statistics", self.owner)
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        body = res.json()
        # Visible frames: {0} (skel_parent), {1, 3} (t_del_kf), {5} (t_single), {7} (skel_track) -> 5
        self.assertEqual(body["data"]["annotated_frames"], 5)
        self.assertEqual(body["data"]["deleted_frames"], 2)
        self.assertEqual(body["data"]["empty_frames"], 1)  # frame 4
        # Objects: 1 skel shape + 4 parent tracks = 5
        self.assertEqual(body["objects"]["shapes"], 1)
        self.assertEqual(body["objects"]["tracks"], 4)
        self.assertEqual(body["objects"]["total"], 5)

        # Check summary matches
        list_res = self._get_request("/api/tasks", self.owner)
        task_item = next(t for t in list_res.json()["results"] if t["id"] == task.id)
        self.assertEqual(task_item["summary"]["annotated_frames"], 5)

        # All frames deleted case
        data_all_del = _create_data_with_images(
            size=3, resolutions=[(50, 50)] * 3, deleted_frames=[0, 1, 2]
        )
        task_all_del = _create_task_dir(
            models.Task.objects.create(
                name="All Deleted",
                owner=self.owner,
                data=data_all_del,
                media_type=models.MediaType.IMAGE,
                mode=models.TaskMode.ANNOTATION,
                segment_size=3,
            )
        )
        lbl = models.Label.objects.create(task=task_all_del, name="obj")
        job_del = _create_job_with_segment(task=task_all_del, start_frame=0, stop_frame=2)
        models.LabeledShape.objects.create(
            job=job_del, label=lbl, frame=1, type=models.ShapeType.RECTANGLE, points=[0, 0, 10, 10]
        )
        res_del = self._get_request(f"/api/tasks/{task_all_del.id}/statistics", self.owner)
        self.assertEqual(res_del.status_code, status.HTTP_200_OK)
        self.assertEqual(
            res_del.json()["data"],
            {
                "total_frames": 3,
                "annotated_frames": 0,
                "empty_frames": 0,
                "deleted_frames": 3,
                "resolutions": [{"width": 50, "height": 50, "count": 3}],
            },
        )
        self.assertEqual(res_del.json()["objects"]["total"], 0)


class StatisticsPermissionsTestCase(ApiTestBase):
    @classmethod
    def setUpTestData(cls):
        group_user, _ = Group.objects.get_or_create(name="user")
        group_worker, _ = Group.objects.get_or_create(name="worker")

        cls.admin = User.objects.create_superuser(username="perm_admin", email="", password="pw")
        cls.owner = User.objects.create_user(username="perm_owner", password="pw")
        cls.owner.groups.set([group_user])
        cls.job_assignee = User.objects.create_user(username="perm_job_assignee", password="pw")
        cls.job_assignee.groups.set([group_worker])
        cls.outsider = User.objects.create_user(username="perm_outsider", password="pw")
        cls.outsider.groups.set([group_worker])

        cls.project = models.Project.objects.create(name="Perm Project", owner=cls.owner)
        os.makedirs(cls.project.get_dirname(), exist_ok=True)
        data = _create_data_with_images(size=4, resolutions=[(100, 100)] * 4)
        cls.task = _create_task_dir(
            models.Task.objects.create(
                name="Perm Task",
                project=cls.project,
                owner=cls.owner,
                data=data,
                media_type=models.MediaType.IMAGE,
                mode=models.TaskMode.ANNOTATION,
                segment_size=2,
            )
        )
        cls.job1 = _create_job_with_segment(
            task=cls.task, start_frame=0, stop_frame=1, assignee=cls.job_assignee
        )
        cls.job2 = _create_job_with_segment(task=cls.task, start_frame=2, stop_frame=3)

        # Organization project
        cls.org_owner = User.objects.create_user(username="perm_org_owner", password="pw")
        cls.org_owner.groups.set([group_user])
        cls.org_maintainer = User.objects.create_user(username="perm_org_maint", password="pw")
        cls.org_maintainer.groups.set([group_user])
        cls.org_worker = User.objects.create_user(username="perm_org_worker", password="pw")
        cls.org_worker.groups.set([group_worker])

        cls.org = Organization.objects.create(slug="statstest", name="Stats Org", owner=cls.org_owner)
        Membership.objects.create(
            user=cls.org_owner, organization=cls.org, role=Membership.OWNER, is_active=True
        )
        Membership.objects.create(
            user=cls.org_maintainer,
            organization=cls.org,
            role=Membership.MAINTAINER,
            is_active=True,
        )
        Membership.objects.create(
            user=cls.org_worker, organization=cls.org, role=Membership.WORKER, is_active=True
        )

        cls.org_project = models.Project.objects.create(
            name="Org Project", owner=cls.org_owner, organization=cls.org
        )
        os.makedirs(cls.org_project.get_dirname(), exist_ok=True)

    def test_sandbox_permissions(self):
        # Unauthenticated -> 401
        for url in (
            f"/api/projects/{self.project.id}/statistics",
            f"/api/tasks/{self.task.id}/statistics",
            f"/api/jobs/{self.job1.id}/statistics",
        ):
            self.assertEqual(
                self._get_request(url, None).status_code, status.HTTP_401_UNAUTHORIZED
            )
            self.assertEqual(
                self._get_request(url, self.outsider).status_code, status.HTTP_403_FORBIDDEN
            )
            self.assertEqual(self._get_request(url, self.owner).status_code, status.HTTP_200_OK)
            self.assertEqual(self._get_request(url, self.admin).status_code, status.HTTP_200_OK)

        # Job assignee can view assigned job statistics, but not sibling job, task, or project
        self.assertEqual(
            self._get_request(
                f"/api/jobs/{self.job1.id}/statistics", self.job_assignee
            ).status_code,
            status.HTTP_200_OK,
        )
        self.assertEqual(
            self._get_request(
                f"/api/jobs/{self.job2.id}/statistics", self.job_assignee
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self._get_request(
                f"/api/tasks/{self.task.id}/statistics", self.job_assignee
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self._get_request(
                f"/api/projects/{self.project.id}/statistics", self.job_assignee
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_organization_permissions(self):
        url = f"/api/projects/{self.org_project.id}/statistics"
        params = {"org": self.org.slug}
        self.assertEqual(
            self._get_request(url, self.org_maintainer, query_params=params).status_code,
            status.HTTP_200_OK,
        )
        self.assertEqual(
            self._get_request(url, self.org_worker, query_params=params).status_code,
            status.HTTP_403_FORBIDDEN,
        )


class StatisticsCacheTestCase(ApiTestBase):
    @classmethod
    def setUpTestData(cls):
        group_user, _ = Group.objects.get_or_create(name="user")
        cls.owner = User.objects.create_user(username="cache_owner", password="pw")
        cls.owner.groups.set([group_user])

        cls.project = models.Project.objects.create(name="Cache Project", owner=cls.owner)
        os.makedirs(cls.project.get_dirname(), exist_ok=True)
        cls.label = models.Label.objects.create(project=cls.project, name="box", color="#abcdef")

        data = _create_data_with_images(size=5, resolutions=[(100, 100)] * 5)
        cls.task = _create_task_dir(
            models.Task.objects.create(
                name="Cache Task",
                project=cls.project,
                owner=cls.owner,
                data=data,
                media_type=models.MediaType.IMAGE,
                mode=models.TaskMode.ANNOTATION,
                segment_size=5,
            )
        )
        cls.job = _create_job_with_segment(task=cls.task, start_frame=0, stop_frame=4)

    def _get_all(self):
        return (
            self._get_request(f"/api/jobs/{self.job.id}/statistics", self.owner).json(),
            self._get_request(f"/api/tasks/{self.task.id}/statistics", self.owner).json(),
            self._get_request(f"/api/projects/{self.project.id}/statistics", self.owner).json(),
        )

    def test_cache_hit_and_invalidation(self):
        j1, t1, p1 = self._get_all()
        self.assertEqual(j1["objects"]["total"], 0)
        self.assertEqual(t1["objects"]["total"], 0)
        self.assertEqual(p1["objects"]["total"], 0)

        # Uncached vs cached request in the same session: cache hit skips all stats queries
        caches["default"].clear()
        with ForceLogin(self.owner, self.client):
            self.client.get("/api/users/self")
            with CaptureQueriesContext(connection) as ctx_uncached:
                res_uncached = self.client.get(f"/api/projects/{self.project.id}/statistics")
            with CaptureQueriesContext(connection) as ctx_cached:
                res_cached = self.client.get(f"/api/projects/{self.project.id}/statistics")
        self.assertEqual(res_uncached.status_code, status.HTTP_200_OK)
        self.assertEqual(res_cached.status_code, status.HTTP_200_OK)
        self.assertEqual(res_cached.json()["computed_at"], res_uncached.json()["computed_at"])
        self.assertLess(len(ctx_cached), len(ctx_uncached))
        self.assertLessEqual(len(ctx_cached), 7)

        # 1) Annotation save invalidates job, task, project
        patch_res = self._patch_request(
            f"/api/jobs/{self.job.id}/annotations?action=create",
            self.owner,
            data={
                "shapes": [
                    {
                        "type": "rectangle",
                        "frame": 0,
                        "label_id": self.label.id,
                        "points": [0, 0, 20, 20],
                    }
                ]
            },
        )
        self.assertEqual(patch_res.status_code, status.HTTP_200_OK)
        j2, t2, p2 = self._get_all()
        self.assertEqual(j2["objects"]["total"], 1)
        self.assertEqual(t2["objects"]["total"], 1)
        self.assertEqual(p2["objects"]["total"], 1)

        # 2) Deleted frame update invalidates caches
        meta_res = self._patch_request(
            f"/api/tasks/{self.task.id}/data/meta",
            self.owner,
            data={"deleted_frames": [0]},
        )
        self.assertEqual(meta_res.status_code, status.HTTP_200_OK)
        j3, t3, p3 = self._get_all()
        self.assertEqual(j3["data"]["deleted_frames"], 1)
        self.assertEqual(j3["objects"]["total"], 0)
        self.assertEqual(t3["data"]["deleted_frames"], 1)
        self.assertEqual(p3["data"]["deleted_frames"], 1)

        # 3) Issue create & resolve invalidates caches
        issue_res = self._post_request(
            "/api/issues",
            self.owner,
            data={
                "job": self.job.id,
                "frame": 1,
                "position": [1, 1],
                "message": "check",
            },
        )
        self.assertEqual(issue_res.status_code, status.HTTP_201_CREATED)
        issue_id = issue_res.json()["id"]
        j4, t4, p4 = self._get_all()
        self.assertEqual(j4["progress"]["open_issues"], 1)
        self.assertEqual(t4["progress"]["open_issues"], 1)
        self.assertEqual(p4["progress"]["open_issues"], 1)

        self.assertEqual(
            self._patch_request(
                f"/api/issues/{issue_id}", self.owner, data={"resolved": True}
            ).status_code,
            status.HTTP_200_OK,
        )
        j5, t5, p5 = self._get_all()
        self.assertEqual(j5["progress"]["open_issues"], 0)
        self.assertEqual(j5["progress"]["resolved_issues"], 1)
        self.assertEqual(p5["progress"]["resolved_issues"], 1)

        # 4) Job stage/state update invalidates caches
        self.assertEqual(
            self._patch_request(
                f"/api/jobs/{self.job.id}",
                self.owner,
                data={"stage": "acceptance", "state": "completed"},
            ).status_code,
            status.HTTP_200_OK,
        )
        j6, t6, p6 = self._get_all()
        self.assertEqual(j6["progress"]["jobs_completed"], 1)
        self.assertEqual(t6["progress"]["jobs_completed"], 1)
        self.assertEqual(p6["progress"]["jobs_completed"], 1)


class StatisticsQueryCountTestCase(ApiTestBase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser(username="qc_admin", email="", password="pw")

        def _make_populated_project(name: str, num_tasks: int, jobs_per_task: int) -> models.Project:
            project = models.Project.objects.create(name=name, owner=cls.admin)
            os.makedirs(project.get_dirname(), exist_ok=True)
            label = models.Label.objects.create(project=project, name="obj", color="#ff0000")
            for t_idx in range(num_tasks):
                frames_count = jobs_per_task * 4
                data = _create_data_with_images(
                    size=frames_count,
                    resolutions=[(640, 480)] * frames_count,
                    deleted_frames=[1],
                )
                task = _create_task_dir(
                    models.Task.objects.create(
                        name=f"{name}-task-{t_idx}",
                        project=project,
                        owner=cls.admin,
                        data=data,
                        media_type=models.MediaType.IMAGE,
                        mode=models.TaskMode.ANNOTATION,
                        segment_size=4,
                    )
                )
                for j_idx in range(jobs_per_task):
                    start = j_idx * 4
                    stop = start + 3
                    job = _create_job_with_segment(task=task, start_frame=start, stop_frame=stop)
                    models.LabeledShape.objects.create(
                        job=job,
                        label=label,
                        frame=start,
                        type=models.ShapeType.RECTANGLE,
                        source=models.SourceType.AUTO,
                        score=0.8,
                        points=[0, 0, 20, 20],
                    )
                    models.LabeledImage.objects.create(
                        job=job, label=label, frame=start + 2, source=models.SourceType.MANUAL
                    )
                    track = models.LabeledTrack.objects.create(job=job, label=label, frame=start)
                    models.TrackedShape.objects.create(
                        track=track,
                        frame=start,
                        type=models.ShapeType.RECTANGLE,
                        outside=False,
                        points=[0, 0, 10, 10],
                    )
                    models.Issue.objects.create(job=job, frame=start, position=[0, 0])
            return project

        cls.small_project = _make_populated_project("SmallProj", num_tasks=1, jobs_per_task=1)
        cls.large_project = _make_populated_project("LargeProj", num_tasks=6, jobs_per_task=3)
        cls.small_task = cls.small_project.tasks.first()
        cls.eight_job_task = _make_populated_project(
            "EightJobProj", num_tasks=1, jobs_per_task=8
        ).tasks.first()

        # Additional projects for list-page query scaling test (total >= 6 projects)
        cls.extra_projects = [
            _make_populated_project(f"ListProj-{i}", num_tasks=2, jobs_per_task=2)
            for i in range(4)
        ]

    def test_project_and_task_statistics_query_count_is_constant(self):
        caches["default"].clear()
        with ForceLogin(self.admin, self.client):
            self.client.get("/api/users/self")
            with CaptureQueriesContext(connection) as q_small:
                res_small = self.client.get(f"/api/projects/{self.small_project.id}/statistics")
            with CaptureQueriesContext(connection) as q_large:
                res_large = self.client.get(f"/api/projects/{self.large_project.id}/statistics")

        self.assertEqual(res_small.status_code, status.HTTP_200_OK)
        self.assertEqual(res_large.status_code, status.HTTP_200_OK)
        self.assertEqual(len(q_large), len(q_small))
        self.assertLessEqual(len(q_large), 19)

        caches["default"].clear()
        with ForceLogin(self.admin, self.client):
            self.client.get("/api/users/self")
            with CaptureQueriesContext(connection) as q_task_small:
                res_t_small = self.client.get(f"/api/tasks/{self.small_task.id}/statistics")
            with CaptureQueriesContext(connection) as q_task_large:
                res_t_large = self.client.get(f"/api/tasks/{self.eight_job_task.id}/statistics")

        self.assertEqual(res_t_small.status_code, status.HTTP_200_OK)
        self.assertEqual(res_t_large.status_code, status.HTTP_200_OK)
        self.assertEqual(len(q_task_large), len(q_task_small))
        self.assertLessEqual(len(q_task_large), 19)

    def test_list_summary_query_count_is_constant_per_page(self):
        with ForceLogin(self.admin, self.client):
            self.client.get("/api/users/self")
            with CaptureQueriesContext(connection) as q_proj_one:
                res_one = self.client.get("/api/projects", {"page_size": 1})
            with CaptureQueriesContext(connection) as q_proj_many:
                res_many = self.client.get("/api/projects", {"page_size": 10})

        self.assertEqual(res_one.status_code, status.HTTP_200_OK)
        self.assertEqual(res_many.status_code, status.HTTP_200_OK)
        self.assertEqual(len(res_one.json()["results"]), 1)
        self.assertGreaterEqual(len(res_many.json()["results"]), 6)
        self.assertEqual(len(q_proj_many), len(q_proj_one))

        with ForceLogin(self.admin, self.client):
            self.client.get("/api/users/self")
            with CaptureQueriesContext(connection) as q_task_one:
                res_t_one = self.client.get("/api/tasks", {"page_size": 1})
            with CaptureQueriesContext(connection) as q_task_many:
                res_t_many = self.client.get("/api/tasks", {"page_size": 10})

        self.assertEqual(res_t_one.status_code, status.HTTP_200_OK)
        self.assertEqual(res_t_many.status_code, status.HTTP_200_OK)
        self.assertEqual(len(res_t_one.json()["results"]), 1)
        self.assertGreaterEqual(len(res_t_many.json()["results"]), 6)
        self.assertEqual(len(q_task_many), len(q_task_one))


class StatisticsSchemaTestCase(ApiTestBase):
    def test_schema_matches_generated_statistics_definitions(self):
        self.maxDiff = None
        schema_path = Path(settings.BASE_DIR).parent / "cvat" / "schema.yml"
        if not schema_path.exists():
            # Inside test container BASE_DIR is a temp dir; source is at /opt/cvat/cvat/schema.yml
            schema_path = Path("/opt/cvat/cvat/schema.yml")
        with open(schema_path, encoding="utf-8") as f:
            file_schema = yaml.safe_load(f)

        generator = SchemaGenerator()
        generated = generator.get_schema(request=None, public=True)

        for path in (
            "/api/projects/{id}/statistics",
            "/api/tasks/{id}/statistics",
            "/api/jobs/{id}/statistics",
        ):
            self.assertIn(path, file_schema["paths"])
            self.assertEqual(file_schema["paths"][path], generated["paths"][path])

        for existing_component in ("ProjectRead", "TaskRead"):
            self.assertIn(existing_component, file_schema["components"]["schemas"])
            self.assertEqual(
                file_schema["components"]["schemas"][existing_component]["properties"]["summary"],
                generated["components"]["schemas"][existing_component]["properties"]["summary"],
                f"Schema mismatch for {existing_component}.properties.summary",
            )
            self.assertEqual(
                file_schema["components"]["schemas"][existing_component]["required"],
                generated["components"]["schemas"][existing_component]["required"],
                f"Schema mismatch for {existing_component}.required",
            )

        for component in (
            "ResourceStatistics",
            "ResourceStatisticsSummary",
            "ScopeEnum",
            "StatisticsAIQuality",
            "StatisticsAssigneeProgress",
            "StatisticsData",
            "StatisticsLabelCount",
            "StatisticsObjects",
            "StatisticsProgress",
            "StatisticsResolution",
            "StatisticsScoreBucket",
            "StatisticsSizeThresholds",
            "StatisticsSizes",
        ):
            self.assertIn(component, file_schema["components"]["schemas"])
            self.assertEqual(
                file_schema["components"]["schemas"][component],
                generated["components"]["schemas"][component],
                f"Schema mismatch for component {component}",
            )
