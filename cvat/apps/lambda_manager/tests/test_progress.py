# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import math
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import requests
import rq
from django.http import HttpResponseServerError
from django.test import override_settings
from rest_framework import status

from cvat.apps.engine.models import Task
from cvat.apps.engine.tests.utils import get_paginated_collection, set_rq_async_mode
from cvat.apps.lambda_manager.execution import SPEED_WINDOW_SIZE
from cvat.apps.lambda_manager.rq import (
    FAILED_FRAMES_META_FIELD,
    PROCESSED_FRAMES_META_FIELD,
    SPEED_META_FIELD,
    TOTAL_FRAMES_META_FIELD,
    LambdaRQMeta,
)
from cvat.apps.lambda_manager.serializers import FunctionCallSerializer
from cvat.apps.lambda_manager.tests.test_lambda import (
    LAMBDA_REQUESTS_PATH,
    _LambdaTestCaseBase,
    id_function_detector,
)
from cvat.apps.lambda_manager.views import LambdaFunction, LambdaJob, LambdaQueue


def _make_5xx_error(status_code: int = 503) -> requests.HTTPError:
    response = HttpResponseServerError()
    response.status_code = status_code
    err = requests.HTTPError(f"HTTP {status_code}")
    err.response = response
    return err


class AutoAnnotationProgressAPITests(_LambdaTestCaseBase):
    def setUp(self):
        super().setUp()
        tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(tmp_dir.cleanup)
        data_root_override = override_settings(DATA_ROOT=Path(tmp_dir.name))
        data_root_override.enable()
        self.addCleanup(data_root_override.disable)

    def _create_task_and_jobs(self, *, image_count: int = 6, segment_size: int = 6):
        task = self._create_task(
            {
                "name": "progress_test_task",
                "segment_size": segment_size,
                "labels": [{"name": "car"}],
            },
            self._generate_task_images(image_count),
            owner=self.owner,
        )
        jobs = sorted(
            get_paginated_collection(
                lambda page: self._get_request(
                    "/api/jobs",
                    self.admin,
                    query_params={"task_id": task["id"], "page": page},
                )
            ),
            key=lambda job: job["start_frame"],
        )
        return task, jobs

    def _patch_gateway_with_frame_tracking(self, handler):
        orig_prepare = LambdaFunction.prepare
        payload_frames: dict[int, int] = {}
        lock = threading.Lock()

        def track_frame(fn_self, db_task, data, **kwargs):
            prepared = orig_prepare(fn_self, db_task, data, **kwargs)
            with lock:
                payload_frames[id(prepared.payload)] = data["frame"]
            return prepared

        def dispatch(func, payload):
            with lock:
                frame = payload_frames[id(payload)]
            return handler(frame, func, payload)

        return (
            mock.patch.object(LambdaFunction, "prepare", autospec=True, side_effect=track_frame),
            mock.patch(
                "cvat.apps.lambda_manager.gateways.AIEngineGateway.invoke",
                side_effect=dispatch,
            ),
        )

    def test_queued_task_and_job_requests_expose_initial_counts_and_null_speed(self):
        task, jobs = self._create_task_and_jobs(image_count=6, segment_size=3)
        db_task = Task.objects.get(pk=task["id"])
        db_task.data.deleted_frames = [0, 4]
        db_task.data.save(update_fields=["deleted_frames"])

        set_rq_async_mode(is_async=True)
        self.addCleanup(set_rq_async_mode, is_async=False)

        job1_id = jobs[1]["id"]
        job_post = self._post_request(
            LAMBDA_REQUESTS_PATH,
            self.admin,
            data={"function": id_function_detector, "task": task["id"], "job": job1_id},
        )
        self.assertEqual(job_post.status_code, status.HTTP_200_OK, job_post.content)
        job_req_id = job_post.data["id"]

        for source_name, payload in (
            ("post_job", job_post.json()),
            ("get_job", self._get_request(f"{LAMBDA_REQUESTS_PATH}/{job_req_id}", self.admin).json()),
        ):
            with self.subTest(source=source_name):
                self.assertEqual(payload["status"], "queued")
                self.assertEqual(payload["progress"], 0)
                self.assertEqual(payload["processed_frames"], 0)
                self.assertEqual(payload["total_frames"], 2)
                self.assertEqual(payload["failed_frames"], [])
                self.assertEqual(payload["failed_frames_count"], 0)
                self.assertIsNone(payload["speed"])

        list_resp = self._get_request(LAMBDA_REQUESTS_PATH, self.admin).json()
        listed_job = next(item for item in list_resp if item["id"] == job_req_id)
        self.assertEqual(listed_job["processed_frames"], 0)
        self.assertEqual(listed_job["total_frames"], 2)
        self.assertEqual(listed_job["failed_frames_count"], 0)
        self.assertIsNone(listed_job["speed"])
        self._delete_lambda_request(job_req_id)

        task_post = self._post_request(
            LAMBDA_REQUESTS_PATH,
            self.admin,
            data={"function": id_function_detector, "task": task["id"]},
        )
        self.assertEqual(task_post.status_code, status.HTTP_200_OK, task_post.content)
        task_req_id = task_post.data["id"]
        task_get = self._get_request(f"{LAMBDA_REQUESTS_PATH}/{task_req_id}", self.admin).json()
        for source_name, payload in (("post_task", task_post.json()), ("get_task", task_get)):
            with self.subTest(source=source_name):
                self.assertEqual(payload["processed_frames"], 0)
                self.assertEqual(payload["total_frames"], 4)
                self.assertEqual(payload["failed_frames"], [])
                self.assertEqual(payload["failed_frames_count"], 0)
                self.assertIsNone(payload["speed"])
        self._delete_lambda_request(task_req_id)

    def test_completed_detector_request_counts_and_speed_exclude_snapshot_and_delete(self):
        task, _ = self._create_task_and_jobs(image_count=4, segment_size=4)
        clock = [100.0]

        def fake_invoke(frame, func, payload):
            clock[0] += 0.25
            return [
                {
                    "confidence": "0.9",
                    "label": "car",
                    "points": [1, 1, 10, 10],
                    "type": "rectangle",
                }
            ]

        def slow_snapshot(*args, **kwargs):
            clock[0] += 10.0

        def slow_delete(*args, **kwargs):
            clock[0] += 5.0

        fake_time = SimpleNamespace(sleep=lambda *_a, **_kw: None, monotonic=lambda: clock[0])
        recorded_updates: list[dict] = []
        orig_update_progress = LambdaJob._update_progress

        def spy_update(progress, failed_frames=None, **kwargs):
            recorded_updates.append(
                {
                    "progress": progress,
                    "failed_frames": list(failed_frames or []),
                    **kwargs,
                }
            )
            return orig_update_progress(progress, failed_frames, **kwargs)

        for cleanup in (False, True):
            with self.subTest(cleanup=cleanup):
                clock[0] = 100.0
                recorded_updates.clear()
                p_fn, p_gw = self._patch_gateway_with_frame_tracking(fake_invoke)
                with (
                    override_settings(AUTOLABEL_CONCURRENCY=1),
                    mock.patch("cvat.apps.lambda_manager.execution.time", fake_time),
                    mock.patch("cvat.apps.lambda_manager.execution.create_snapshot", side_effect=slow_snapshot),
                    mock.patch("cvat.apps.dataset_manager.task.delete_task_data", side_effect=slow_delete),
                    mock.patch.object(LambdaJob, "_update_progress", side_effect=spy_update),
                    p_fn,
                    p_gw,
                ):
                    post_resp = self._post_request(
                        LAMBDA_REQUESTS_PATH,
                        self.admin,
                        data={
                            "function": id_function_detector,
                            "task": task["id"],
                            "cleanup": cleanup,
                            "mapping": {"car": {"name": "car"}},
                        },
                    )
                    self.assertEqual(post_resp.status_code, status.HTTP_200_OK, post_resp.content)
                    req_id = post_resp.data["id"]
                    self.assertEqual(self._wait_lambda_request(req_id), "finished")
                    status_data = self._get_request(
                        f"{LAMBDA_REQUESTS_PATH}/{req_id}", self.admin
                    ).json()
                    self._delete_lambda_request(req_id)

                self.assertEqual(status_data["progress"], 100)
                self.assertEqual(status_data["processed_frames"], 4)
                self.assertEqual(status_data["total_frames"], 4)
                self.assertEqual(status_data["failed_frames"], [])
                self.assertEqual(status_data["failed_frames_count"], 0)
                self.assertAlmostEqual(status_data["speed"], 4.0, places=6)

                # Initial call has 0/4 and speed=None; subsequent calls show 1..4/4 at 4.0 fps
                # regardless of 10s snapshot + 5s delete pauses.
                self.assertEqual(recorded_updates[0]["processed_frames"], 0)
                self.assertEqual(recorded_updates[0]["total_frames"], 4)
                self.assertIsNone(recorded_updates[0]["speed"])
                for idx in range(1, 5):
                    self.assertEqual(recorded_updates[idx]["processed_frames"], idx)
                    self.assertEqual(recorded_updates[idx]["total_frames"], 4)
                    self.assertAlmostEqual(recorded_updates[idx]["speed"], 4.0, places=6)

    def test_rolling_speed_window_reflects_recent_frames_after_slow_start(self):
        total_count = SPEED_WINDOW_SIZE + 5
        task, _ = self._create_task_and_jobs(image_count=total_count, segment_size=total_count)
        clock = [0.0]

        def variable_speed_invoke(frame, func, payload):
            clock[0] += 1.0 if frame < 5 else 0.1
            return []

        fake_time = SimpleNamespace(sleep=lambda *_a, **_kw: None, monotonic=lambda: clock[0])
        p_fn, p_gw = self._patch_gateway_with_frame_tracking(variable_speed_invoke)
        with (
            override_settings(AUTOLABEL_CONCURRENCY=1),
            mock.patch("cvat.apps.lambda_manager.execution.time", fake_time),
            p_fn,
            p_gw,
        ):
            post_resp = self._post_request(
                LAMBDA_REQUESTS_PATH,
                self.admin,
                data={"function": id_function_detector, "task": task["id"], "cleanup": False},
            )
            self.assertEqual(post_resp.status_code, status.HTTP_200_OK)
            req_id = post_resp.data["id"]
            self.assertEqual(self._wait_lambda_request(req_id), "finished")
            status_data = self._get_request(
                f"{LAMBDA_REQUESTS_PATH}/{req_id}", self.admin
            ).json()
            self._delete_lambda_request(req_id)

        self.assertEqual(status_data["processed_frames"], total_count)
        self.assertEqual(status_data["total_frames"], total_count)
        # Last 20 frames (frames 5..24) each took 0.1s -> 10.0 fps (overall avg would be ~3.57 fps).
        self.assertAlmostEqual(status_data["speed"], 10.0, places=6)

    def test_retryable_failures_update_mid_run_and_final_counts_and_speed(self):
        task, _ = self._create_task_and_jobs(image_count=4, segment_size=4)
        clock = [10.0]

        def flaky_invoke(frame, func, payload):
            clock[0] += 0.5
            if frame == 1:
                raise _make_5xx_error(503)
            return [
                {
                    "confidence": "0.9",
                    "label": "car",
                    "points": [1, 1, 10, 10],
                    "type": "rectangle",
                }
            ]

        fake_time = SimpleNamespace(sleep=lambda *_a, **_kw: None, monotonic=lambda: clock[0])
        mid_run_snapshots: list[dict] = []
        orig_update_progress = LambdaJob._update_progress

        def spy_update(progress, failed_frames=None, **kwargs):
            keep_going = orig_update_progress(progress, failed_frames, **kwargs)
            current_job = rq.get_current_job()
            if current_job is not None:
                mid_run_snapshots.append(LambdaJob(current_job).to_dict())
            return keep_going

        p_fn, p_gw = self._patch_gateway_with_frame_tracking(flaky_invoke)
        with (
            override_settings(AUTOLABEL_CONCURRENCY=1),
            mock.patch("cvat.apps.lambda_manager.execution.time", fake_time),
            mock.patch.object(LambdaJob, "_update_progress", side_effect=spy_update),
            p_fn,
            p_gw,
        ):
            post_resp = self._post_request(
                LAMBDA_REQUESTS_PATH,
                self.admin,
                data={
                    "function": id_function_detector,
                    "task": task["id"],
                    "cleanup": False,
                    "mapping": {"car": {"name": "car"}},
                },
            )
            self.assertEqual(post_resp.status_code, status.HTTP_200_OK)
            req_id = post_resp.data["id"]
            self.assertEqual(self._wait_lambda_request(req_id), "finished")
            status_data = self._get_request(
                f"{LAMBDA_REQUESTS_PATH}/{req_id}", self.admin
            ).json()
            self._delete_lambda_request(req_id)

        self.assertEqual(len(mid_run_snapshots), 5)
        self.assertEqual(mid_run_snapshots[2]["processed_frames"], 2)
        self.assertEqual(mid_run_snapshots[2]["total_frames"], 4)
        self.assertEqual(mid_run_snapshots[2]["failed_frames"], [1])
        self.assertEqual(mid_run_snapshots[2]["failed_frames_count"], 1)
        self.assertIsNotNone(mid_run_snapshots[2]["speed"])

        self.assertEqual(status_data["progress"], 100)
        self.assertEqual(status_data["processed_frames"], 4)
        self.assertEqual(status_data["total_frames"], 4)
        self.assertEqual(status_data["failed_frames"], [1])
        self.assertEqual(status_data["failed_frames_count"], 1)
        # Frame 0 (0.5s) + Frame 1 (3 attempts * 0.5s = 1.5s) + Frame 2 (0.5s) + Frame 3 (0.5s) = 3.0s
        self.assertAlmostEqual(status_data["speed"], 4.0 / 3.0, places=6)

    def test_aborted_after_ten_consecutive_failures_preserves_counts_and_speed(self):
        task, _ = self._create_task_and_jobs(image_count=12, segment_size=12)
        clock = [0.0]

        def fail_after_zero(frame, func, payload):
            clock[0] += 0.5
            if frame >= 1:
                raise requests.Timeout("timed out")
            return []

        fake_time = SimpleNamespace(sleep=lambda *_a, **_kw: None, monotonic=lambda: clock[0])
        p_fn, p_gw = self._patch_gateway_with_frame_tracking(fail_after_zero)
        with (
            override_settings(AUTOLABEL_CONCURRENCY=1),
            mock.patch("cvat.apps.lambda_manager.execution.time", fake_time),
            p_fn,
            p_gw,
        ):
            post_resp = self._post_request(
                LAMBDA_REQUESTS_PATH,
                self.admin,
                data={"function": id_function_detector, "task": task["id"], "cleanup": False},
            )
            self.assertEqual(post_resp.status_code, status.HTTP_200_OK)
            req_id = post_resp.data["id"]
            self.assertEqual(self._wait_lambda_request(req_id), "failed")
            status_data = self._get_request(
                f"{LAMBDA_REQUESTS_PATH}/{req_id}", self.admin
            ).json()
            self._delete_lambda_request(req_id)

        self.assertEqual(status_data["status"], "failed")
        self.assertEqual(status_data["processed_frames"], 11)
        self.assertEqual(status_data["total_frames"], 12)
        self.assertEqual(status_data["failed_frames"], list(range(1, 11)))
        self.assertEqual(status_data["failed_frames_count"], 10)
        self.assertIsNotNone(status_data["speed"])
        self.assertGreater(status_data["speed"], 0.0)

    def test_all_deleted_frames_completes_with_zero_counts_and_null_speed(self):
        task, _ = self._create_task_and_jobs(image_count=2, segment_size=2)
        db_task = Task.objects.get(pk=task["id"])
        db_task.data.deleted_frames = [0, 1]
        db_task.data.save(update_fields=["deleted_frames"])

        post_resp = self._post_request(
            LAMBDA_REQUESTS_PATH,
            self.admin,
            data={"function": id_function_detector, "task": task["id"], "cleanup": False},
        )
        self.assertEqual(post_resp.status_code, status.HTTP_200_OK)
        req_id = post_resp.data["id"]
        self.assertEqual(self._wait_lambda_request(req_id), "finished")
        status_data = self._get_request(f"{LAMBDA_REQUESTS_PATH}/{req_id}", self.admin).json()
        self._delete_lambda_request(req_id)

        self.assertEqual(status_data["progress"], 100)
        self.assertEqual(status_data["processed_frames"], 0)
        self.assertEqual(status_data["total_frames"], 0)
        self.assertEqual(status_data["failed_frames"], [])
        self.assertEqual(status_data["failed_frames_count"], 0)
        self.assertIsNone(status_data["speed"])

    def test_zero_elapsed_monotonic_clock_sets_speed_none_without_error(self):
        task, _ = self._create_task_and_jobs(image_count=2, segment_size=2)
        fake_time = SimpleNamespace(sleep=lambda *_a, **_kw: None, monotonic=lambda: 50.0)

        with (
            override_settings(AUTOLABEL_CONCURRENCY=1),
            mock.patch("cvat.apps.lambda_manager.execution.time", fake_time),
        ):
            post_resp = self._post_request(
                LAMBDA_REQUESTS_PATH,
                self.admin,
                data={"function": id_function_detector, "task": task["id"], "cleanup": False},
            )
            self.assertEqual(post_resp.status_code, status.HTTP_200_OK)
            req_id = post_resp.data["id"]
            self.assertEqual(self._wait_lambda_request(req_id), "finished")
            status_data = self._get_request(
                f"{LAMBDA_REQUESTS_PATH}/{req_id}", self.admin
            ).json()
            self._delete_lambda_request(req_id)

        self.assertEqual(status_data["processed_frames"], 2)
        self.assertEqual(status_data["total_frames"], 2)
        self.assertIsNone(status_data["speed"])

    def test_legacy_rq_job_metadata_without_new_keys_serializes_cleanly(self):
        queue = LambdaQueue()._get_queue()
        legacy_job = queue.create_job(
            lambda: None,
            job_id="autoannotate-task-legacy",
            meta={
                "function_id": id_function_detector,
                "lambda": True,
                "progress": 42,
            },
            kwargs={"task": 1},
        )
        dict_data = LambdaJob(legacy_job).to_dict()
        self.assertEqual(dict_data["processed_frames"], 0)
        self.assertIsNone(dict_data["total_frames"])
        self.assertEqual(dict_data["failed_frames"], [])
        self.assertEqual(dict_data["failed_frames_count"], 0)
        self.assertIsNone(dict_data["speed"])

        serialized = FunctionCallSerializer(dict_data).data
        self.assertEqual(serialized["processed_frames"], 0)
        self.assertIsNone(serialized["total_frames"])
        self.assertEqual(serialized["failed_frames"], [])
        self.assertEqual(serialized["failed_frames_count"], 0)
        self.assertIsNone(serialized["speed"])

    def test_lambda_rq_meta_validators_and_reset_on_retry(self):
        meta_dict = {
            FAILED_FRAMES_META_FIELD: [1, 2],
            PROCESSED_FRAMES_META_FIELD: 3,
            TOTAL_FRAMES_META_FIELD: 10,
            SPEED_META_FIELD: 2.5,
        }
        rq_meta = LambdaRQMeta.for_meta(meta_dict)

        rq_meta.processed_frames = 0
        rq_meta.total_frames = 5
        rq_meta.speed = 0.0
        rq_meta.speed = None
        self.assertEqual(rq_meta.processed_frames, 0)
        self.assertEqual(rq_meta.total_frames, 5)
        self.assertIsNone(rq_meta.speed)

        for bad_int in (True, False, -1, "3", 1.5):
            with self.subTest(bad_int=bad_int):
                with self.assertRaises(ValueError):
                    rq_meta.processed_frames = bad_int  # type: ignore[assignment]
                with self.assertRaises(ValueError):
                    rq_meta.total_frames = bad_int  # type: ignore[assignment]

        for bad_speed in (True, False, -0.1, math.nan, math.inf, -math.inf, "2.5"):
            with self.subTest(bad_speed=bad_speed):
                with self.assertRaises(ValueError):
                    rq_meta.speed = bad_speed  # type: ignore[assignment]

        rq_meta.reset_on_retry()
        for field_name in (
            FAILED_FRAMES_META_FIELD,
            PROCESSED_FRAMES_META_FIELD,
            TOTAL_FRAMES_META_FIELD,
            SPEED_META_FIELD,
        ):
            self.assertNotIn(field_name, meta_dict)
