# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import threading
from functools import partial
from unittest import mock

from django.conf import settings
from django.test import SimpleTestCase, override_settings
from rest_framework import status
from rest_framework.test import APIClient

from cvat.apps.engine.models import Task
from cvat.apps.engine.rq import define_dependent_job
from cvat.apps.engine.tests.utils import get_paginated_collection, set_rq_async_mode
from cvat.apps.lambda_manager.execution import get_annotated_frames
from cvat.apps.lambda_manager.reauto import get_bounding_box
from cvat.apps.lambda_manager.tests.test_lambda import (
    LAMBDA_REQUESTS_PATH,
    id_function_detector,
    id_function_reid_with_response_data,
)
from cvat.apps.lambda_manager.tests.test_safety import _make_http_error, _SafetyTestBase
from cvat.apps.lambda_manager.views import LambdaFunction, LambdaQueue

DETECTION = {"confidence": "0.9", "label": "car", "points": [2, 2, 10, 10], "type": "rectangle"}


class _BatchTestBase(_SafetyTestBase):
    def setUp(self):
        super().setUp()
        self.failing_frames: set[int] = set()
        self.invoked_frames: list[int] = []
        lock = threading.Lock()
        local = threading.local()
        original_infer = LambdaFunction.infer
        original_prepare = LambdaFunction.prepare

        def prepare(func, db_task, data, **kwargs):
            prepared = original_prepare(func, db_task, data, **kwargs)
            frames_by_payload[id(prepared)] = data["frame"]
            return prepared

        def infer(func, prepared):
            local.frame = frames_by_payload[id(prepared)]
            return original_infer(func, prepared)

        def invoke(func, payload):
            with lock:
                self.invoked_frames.append(local.frame)
            if local.frame in self.failing_frames:
                raise _make_http_error(503)
            return [dict(DETECTION)]

        frames_by_payload: dict[int, int] = {}
        for patcher in (
            mock.patch.object(LambdaFunction, "prepare", autospec=True, side_effect=prepare),
            mock.patch.object(LambdaFunction, "infer", autospec=True, side_effect=infer),
            mock.patch(
                "cvat.apps.lambda_manager.gateways.AIEngineGateway.invoke", side_effect=invoke
            ),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _create_car_task(self, *, image_count: int = 6, segment_size: int = 3):
        task = self._create_task(
            {"name": "batch", "labels": [{"name": "car"}], "segment_size": segment_size},
            self._generate_task_images(image_count),
            owner=self.owner,
        )
        jobs = sorted(
            get_paginated_collection(
                lambda page: self._get_request(
                    "/api/jobs", self.admin, query_params={"task_id": task["id"], "page": page}
                )
            ),
            key=lambda job: job["start_frame"],
        )
        return task, jobs

    def _shape_frames(self, task_id: int) -> list[int]:
        data = self._get_request(f"/api/tasks/{task_id}/annotations", self.admin).json()
        return sorted(shape["frame"] for shape in data["shapes"])

    def _run(self, task_id: int, **kwargs) -> dict:
        return self._run_request(
            {
                "function": id_function_detector,
                "task": task_id,
                "mapping": {"car": {"name": "car"}},
                **kwargs,
            }
        )

    def _retry(self, request_id: str, user):
        return self._post_request(f"{LAMBDA_REQUESTS_PATH}/{request_id}/retry", user)

    def _assign_job(self, job_id: int, user) -> None:
        response = self._patch_request(
            f"/api/jobs/{job_id}", self.admin, data={"assignee": user.id}
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)


class RetryFailedFramesTests(_BatchTestBase):
    def test_retry_runs_only_failed_frames_and_keeps_other_annotations(self):
        task, _ = self._create_car_task()
        self.failing_frames = {1, 4}
        run = self._run(task["id"], cleanup=True, threshold=0.0)
        self.assertEqual(run["failed_frames"], [1, 4])
        self.assertEqual(self._shape_frames(task["id"]), [0, 2, 3, 5])

        self.failing_frames = {4}
        self.invoked_frames.clear()
        response = self._retry(run["id"], self.owner)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertEqual(response.json()["id"], run["id"])
        self.assertEqual(response.json()["function"]["threshold"], 0.0)
        self._wait_lambda_request(run["id"])
        retried = self._get_request(f"{LAMBDA_REQUESTS_PATH}/{run['id']}", self.owner).json()
        self.assertEqual(set(self.invoked_frames), {1, 4})
        self.assertEqual(retried["total_frames"], 2)
        self.assertEqual(retried["failed_frames"], [4])
        self.assertEqual(self._shape_frames(task["id"]), [0, 1, 2, 3, 5])

        self.failing_frames = set()
        self.assertEqual(self._retry(run["id"], self.owner).status_code, status.HTTP_200_OK)
        self.assertEqual(self._shape_frames(task["id"]), [0, 1, 2, 3, 4, 5])

        # Nothing left to retry
        response = self._retry(run["id"], self.owner)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self._delete_lambda_request(run["id"])
        self.assertEqual(
            self._retry(run["id"], self.owner).status_code, status.HTTP_404_NOT_FOUND
        )

    def test_retry_of_job_run_stays_in_the_job(self):
        task, jobs = self._create_car_task()
        self.failing_frames = {4}
        run = self._run(task["id"], job=jobs[1]["id"])
        self.assertEqual(run["failed_frames"], [4])

        self.failing_frames = set()
        self.invoked_frames.clear()
        response = self._retry(run["id"], self.owner)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertEqual(response.json()["function"]["job"], jobs[1]["id"])
        self.assertEqual(self.invoked_frames, [4])
        self.assertEqual(self._shape_frames(task["id"]), [3, 4, 5])

    def test_retry_is_refused_while_the_run_is_active(self):
        task, _ = self._create_car_task()
        set_rq_async_mode(is_async=True)
        self.addCleanup(set_rq_async_mode, is_async=False)
        response = self._post_request(
            LAMBDA_REQUESTS_PATH,
            self.owner,
            data={"function": id_function_detector, "task": task["id"]},
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            self._retry(response.data["id"], self.owner).status_code, status.HTTP_409_CONFLICT
        )
        self._delete_lambda_request(response.data["id"])

    def test_retry_needs_a_csrf_token_in_a_browser_session(self):
        task, _ = self._create_car_task()
        self.failing_frames = {0}
        run = self._run(task["id"])
        self.failing_frames = set()
        self.owner.set_password("batch-password")
        self.owner.save()
        client = APIClient(enforce_csrf_checks=True)
        self.assertTrue(client.login(username=self.owner.username, password="batch-password"))
        path = f"{LAMBDA_REQUESTS_PATH}/{run['id']}/retry"
        self.assertEqual(client.post(path).status_code, status.HTTP_403_FORBIDDEN)

        client.cookies[settings.CSRF_COOKIE_NAME] = "a" * 32
        response = client.post(path, HTTP_X_CSRFTOKEN="a" * 32)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)


class OnlyUnannotatedFramesTests(_BatchTestBase):
    def test_annotated_frames_include_shapes_tags_and_visible_tracks(self):
        task, jobs = self._create_car_task(image_count=8, segment_size=4)
        label_id = self._get_request(
            "/api/labels", self.admin, query_params={"task_id": task["id"]}
        ).json()["results"][0]["id"]
        box = {"type": "rectangle", "points": [1, 1, 5, 5], "occluded": False, "attributes": []}
        response = self._put_request(
            f"/api/jobs/{jobs[0]['id']}/annotations",
            self.admin,
            data={
                "tags": [{"frame": 0, "label_id": label_id, "group": 0, "attributes": []}],
                "shapes": [],
                "tracks": [
                    {
                        "frame": 2,
                        "label_id": label_id,
                        "group": 0,
                        "attributes": [],
                        "shapes": [{**box, "frame": 2, "outside": False}],
                    }
                ],
            },
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        response = self._put_request(
            f"/api/jobs/{jobs[1]['id']}/annotations",
            self.admin,
            data={
                "tags": [],
                "shapes": [{**box, "frame": 7, "label_id": label_id, "group": 0}],
                "tracks": [
                    {
                        "frame": 4,
                        "label_id": label_id,
                        "group": 0,
                        "attributes": [],
                        "shapes": [
                            {**box, "frame": 4, "outside": False},
                            {**box, "frame": 5, "outside": True},
                        ],
                    }
                ],
            },
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

        # The first track ends with its job, the second one is hidden from frame 5
        self.assertEqual(get_annotated_frames(Task.objects.get(pk=task["id"])), {0, 2, 3, 4, 7})

        run = self._run(task["id"], only_unannotated=True)
        self.assertEqual(run["status"], "finished")
        self.assertEqual(run["total_frames"], 3)
        self.assertEqual(sorted(self.invoked_frames), [1, 5, 6])

        self.invoked_frames.clear()
        run = self._run(task["id"], only_unannotated=True)
        self.assertEqual((run["status"], run["progress"]), ("finished", 100))
        self.assertEqual(self.invoked_frames, [])

    def test_only_unannotated_in_a_job(self):
        task, jobs = self._create_car_task()
        self.failing_frames = {4}
        self._run(task["id"], job=jobs[1]["id"])
        self.failing_frames = set()
        self.invoked_frames.clear()
        self._run(task["id"], job=jobs[1]["id"], only_unannotated=True)
        self.assertEqual(self.invoked_frames, [4])

    def test_invalid_combinations_are_refused(self):
        task, _ = self._create_car_task()
        for extra in (
            {"function": id_function_detector, "cleanup": True},
            {"function": id_function_reid_with_response_data},
        ):
            with self.subTest(extra=extra):
                response = self._post_request(
                    LAMBDA_REQUESTS_PATH,
                    self.owner,
                    data={"task": task["id"], "only_unannotated": True, **extra},
                )
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class ExistingLabelsTests(_BatchTestBase):
    """Running again on a job that has labels. The model finds one car at [2, 2, 10, 10]."""

    def setUp(self):
        super().setUp()
        self.task, self.jobs = self._create_car_task()
        self.job_id = self.jobs[0]["id"]
        label_id = self._get_request(
            "/api/labels", self.admin, query_params={"task_id": self.task["id"]}
        ).data["results"][0]["id"]

        def shape(frame, source, points):
            return {
                "type": "rectangle",
                "frame": frame,
                "label_id": label_id,
                "group": 0,
                "source": source,
                "points": points,
                "occluded": False,
                "z_order": 0,
                "attributes": [],
            }

        response = self._put_request(
            f"/api/jobs/{self.job_id}/annotations",
            self.admin,
            data={
                "tags": [],
                "tracks": [],
                "shapes": [
                    shape(0, "auto", [20, 20, 30, 30]),
                    shape(0, "manual", [40, 40, 50, 50]),
                    shape(1, "auto", [20, 20, 30, 30]),
                    shape(1, "semi-auto", [2, 2, 10, 11]),
                    shape(2, "auto", [20, 20, 30, 30]),
                ],
            },
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

    def _shapes(self):
        data = self._get_request(f"/api/jobs/{self.job_id}/annotations", self.admin).data
        return sorted((s["frame"], s["source"], int(s["points"][0])) for s in data["shapes"])

    def test_replace_auto_keeps_labels_of_people(self):
        self._run(self.task["id"], job=self.job_id, existing_labels="replace_auto")
        self.assertEqual(
            self._shapes(),
            # frame 1: the corrected object has the same place as the found one, no second copy
            [(0, "auto", 2), (0, "manual", 40), (1, "semi-auto", 2), (2, "auto", 2)],
        )

    def test_add_missing_in_a_range(self):
        run = self._run(
            self.task["id"],
            job=self.job_id,
            existing_labels="add_missing",
            start_frame=0,
            stop_frame=1,
        )
        self.assertEqual(run["total_frames"], 2)
        self.assertEqual(sorted(self.invoked_frames), [0, 1])
        self.assertEqual(
            self._shapes(),
            [
                (0, "auto", 2),
                (0, "auto", 20),
                (0, "manual", 40),
                (1, "auto", 20),
                (1, "semi-auto", 2),
                (2, "auto", 20),
            ],
        )

    def test_replace_all_keeps_failed_and_other_frames(self):
        self.failing_frames = {1}
        self._run(
            self.task["id"], job=self.job_id, existing_labels="replace_all", start_frame=1
        )
        before_retry = [
            (0, "auto", 20),
            (0, "manual", 40),
            (1, "auto", 20),
            (1, "semi-auto", 2),
            (2, "auto", 2),
        ]
        self.assertEqual(self._shapes(), before_retry)

        run = self._get_request(LAMBDA_REQUESTS_PATH, self.owner).data[0]
        self.failing_frames = set()
        response = self._retry(run["id"], self.owner)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertEqual(
            self._shapes(), [(0, "auto", 20), (0, "manual", 40), (1, "auto", 2), (2, "auto", 2)]
        )

    def test_frames_without_detections_lose_only_replaced_labels(self):
        with mock.patch("cvat.apps.lambda_manager.gateways.AIEngineGateway.invoke", return_value=[]):
            self._run(self.task["id"], job=self.job_id, existing_labels="replace_auto")
        self.assertEqual(self._shapes(), [(0, "manual", 40), (1, "semi-auto", 2)])

    def test_region_of_interest(self):
        self._run(
            self.task["id"], job=self.job_id, existing_labels="replace_all", roi=[0, 0, 35, 35]
        )
        self.assertIn((0, "manual", 40), self._shapes())
        self.assertNotIn((0, "auto", 20), self._shapes())

    def test_invalid_combinations_are_refused(self):
        job = {"job": self.job_id}
        for extra in (
            {"existing_labels": "replace_auto"},
            {"start_frame": 1},
            {**job, "existing_labels": "unknown"},
            {**job, "existing_labels": "replace_all", "cleanup": True},
            {**job, "existing_labels": "replace_all", "only_unannotated": True},
            {**job, "start_frame": 1, "cleanup": True},
            {**job, "start_frame": 2, "stop_frame": 1},
            {**job, "start_frame": 3},
        ):
            with self.subTest(extra=extra):
                response = self._post_request(
                    LAMBDA_REQUESTS_PATH,
                    self.owner,
                    data={"task": self.task["id"], "function": id_function_detector, **extra},
                )
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class ReautoGeometryTests(SimpleTestCase):
    def test_bounding_boxes(self):
        for shape, expected in (
            ({"type": "rectangle", "points": [0, 0, 10, 4], "rotation": 90}, (3, -3, 7, 7)),
            ({"type": "ellipse", "points": [10, 10, 14, 7]}, (6, 7, 14, 13)),
            ({"type": "mask", "points": [0, 4, 1, 2, 2, 3]}, (1, 2, 3, 4)),
            (
                {
                    "type": "skeleton",
                    "elements": [
                        {"points": [1, 2], "outside": False},
                        {"points": [5, 9], "outside": False},
                        {"points": [99, 99], "outside": True},
                    ],
                },
                (1, 2, 5, 9),
            ),
        ):
            with self.subTest(type=shape["type"]):
                for value, wanted in zip(get_bounding_box(shape), expected, strict=True):
                    self.assertAlmostEqual(value, wanted)


class CancelRunTests(_BatchTestBase):
    @override_settings(ONE_RUNNING_JOB_IN_QUEUE_PER_USER=True)
    def test_cancelled_run_does_not_block_later_runs_of_the_user(self):
        tasks = [self._create_car_task(image_count=2)[0] for _ in range(2)]
        set_rq_async_mode(is_async=True)
        self.addCleanup(set_rq_async_mode, is_async=False)
        with mock.patch(
            "cvat.apps.lambda_manager.views.define_dependent_job",
            side_effect=partial(define_dependent_job, should_be_dependent=True),
        ):
            first, second = (
                self._post_request(
                    LAMBDA_REQUESTS_PATH,
                    self.owner,
                    data={"function": id_function_detector, "task": task["id"]},
                ).data["id"]
                for task in tasks
            )

        second_job = LambdaQueue().fetch_job(second)
        self.assertTrue(second_job.is_deferred)
        self._delete_lambda_request(first, self.owner)
        self.assertTrue(LambdaQueue().fetch_job(second).is_queued)
        self._delete_lambda_request(second, self.owner)


class RunPermissionTests(_BatchTestBase):
    def test_runs_are_available_only_to_users_who_may_change_the_target(self):
        task, jobs = self._create_car_task()
        self._assign_job(jobs[0]["id"], self.job_assignee)
        self.failing_frames = {1, 4}
        task_run = self._run(task["id"])
        own_job_run = self._run(task["id"], job=jobs[0]["id"])
        other_job_run = self._run(task["id"], job=jobs[1]["id"])
        all_ids = {task_run["id"], own_job_run["id"], other_job_run["id"]}

        def listed(user) -> set[str]:
            response = self._get_request(LAMBDA_REQUESTS_PATH, user)
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            return {item["id"] for item in response.json()} & all_ids

        self.assertEqual(listed(self.owner), all_ids)
        self.assertEqual(listed(self.job_assignee), {own_job_run["id"]})
        self.assertEqual(listed(self.user), set())

        for user, forbidden in (
            (self.user, all_ids),
            (self.job_assignee, {task_run["id"], other_job_run["id"]}),
        ):
            for request_id in forbidden:
                with self.subTest(user=user.username, request=request_id):
                    self.assertEqual(
                        self._get_request(f"{LAMBDA_REQUESTS_PATH}/{request_id}", user).status_code,
                        status.HTTP_403_FORBIDDEN,
                    )
                    self.assertEqual(
                        self._retry(request_id, user).status_code, status.HTTP_403_FORBIDDEN
                    )

        for user, data in (
            (self.user, {"task": task["id"]}),
            (self.job_assignee, {"task": task["id"]}),
            (self.job_assignee, {"task": task["id"], "job": jobs[1]["id"]}),
        ):
            with self.subTest(user=user.username, data=data):
                response = self._post_request(
                    LAMBDA_REQUESTS_PATH,
                    user,
                    data={"function": id_function_detector, "only_unannotated": True, **data},
                )
                self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

        self.failing_frames = set()
        response = self._retry(own_job_run["id"], self.job_assignee)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
