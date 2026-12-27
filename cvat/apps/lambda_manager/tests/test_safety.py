# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import base64
import tempfile
import threading
from copy import deepcopy
from pathlib import Path
from unittest import mock

import requests
from django.conf import settings
from django.http import HttpResponseBadRequest, HttpResponseServerError
from django.test import override_settings
from rest_framework import status

from cvat.apps.engine.models import Data, Job, Label, RequestAction, RequestTarget, Segment, Task
from cvat.apps.engine.rq import RequestId
from cvat.apps.engine.tests.utils import get_paginated_collection, set_rq_async_mode
from cvat.apps.lambda_manager.execution import AutoAnnotationAbortedError
from cvat.apps.lambda_manager.snapshots import (
    _SNAPSHOT_FILENAME_RE,
    list_snapshots,
    restore_snapshot,
)
from cvat.apps.lambda_manager.tests.test_lambda import (
    LAMBDA_FUNCTIONS_PATH,
    LAMBDA_REQUESTS_PATH,
    _LambdaTestCaseBase,
    id_function_detector,
)
from cvat.apps.lambda_manager.views import DetectionResultCollector, LambdaFunction, LambdaJob


def _make_http_error(status_code: int) -> requests.HTTPError:
    response = (
        HttpResponseBadRequest() if 400 <= status_code < 500 else HttpResponseServerError()
    )
    response.status_code = status_code
    err = requests.HTTPError(f"HTTP {status_code}")
    err.response = response
    return err


def _strip_ids(data: dict) -> dict:
    """Strip DB primary keys recursively for annotation equality checks."""
    cleaned = deepcopy(data)

    def strip_shape(shape: dict) -> None:
        shape.pop("id", None)
        for element in shape.get("elements") or ():
            strip_shape(element)

    def strip_track(track: dict) -> None:
        track.pop("id", None)
        for tracked_shape in track.get("shapes") or ():
            tracked_shape.pop("id", None)
        for element in track.get("elements") or ():
            strip_track(element)

    for tag in cleaned.get("tags") or ():
        tag.pop("id", None)
    for shape in cleaned.get("shapes") or ():
        strip_shape(shape)
    for track in cleaned.get("tracks") or ():
        strip_track(track)
    for interval in cleaned.get("intervals") or ():
        interval.pop("id", None)

    return cleaned


class _SafetyTestBase(_LambdaTestCaseBase):
    def setUp(self):
        super().setUp()
        tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(tmp_dir.cleanup)
        self.data_root = Path(tmp_dir.name)
        data_root_override = override_settings(DATA_ROOT=self.data_root)
        data_root_override.enable()
        self.addCleanup(data_root_override.disable)

        sleep_patcher = mock.patch("cvat.apps.lambda_manager.execution.time.sleep")
        self.mock_sleep = sleep_patcher.start()
        self.addCleanup(sleep_patcher.stop)

    def _create_rich_task(self, *, image_count: int = 6, segment_size: int = 6):
        task_spec = {
            "name": "safety_test_task",
            "segment_size": segment_size,
            "labels": [
                {
                    "name": "car",
                    "type": "any",
                    "attributes": [
                        {
                            "name": "color",
                            "mutable": False,
                            "input_type": "select",
                            "default_value": "red",
                            "values": ["red", "blue", "black"],
                        },
                        {
                            "name": "moving",
                            "mutable": True,
                            "input_type": "checkbox",
                            "default_value": "false",
                            "values": ["false", "true"],
                        },
                    ],
                },
                {
                    "name": "weather",
                    "type": "tag",
                    "attributes": [
                        {
                            "name": "condition",
                            "mutable": False,
                            "input_type": "text",
                            "default_value": "clear",
                            "values": [""],
                        }
                    ],
                },
            ],
        }
        task = self._create_task(
            task_spec, self._generate_task_images(image_count), owner=self.owner
        )
        labels = {
            label["name"]: label
            for label in get_paginated_collection(
                lambda page: self._get_request(
                    "/api/labels",
                    self.admin,
                    query_params={"task_id": task["id"], "page": page, "sort": "id"},
                )
            )
        }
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
        return task, labels, jobs

    def _build_rich_annotations(self, labels: dict, frames: list[int]) -> dict:
        car_label = labels["car"]
        car_attrs = {a["name"]: a["id"] for a in car_label["attributes"]}
        weather_label = labels["weather"]
        weather_attrs = {a["name"]: a["id"] for a in weather_label["attributes"]}

        f0 = frames[0]
        f1 = frames[1]
        return {
            "version": 0,
            "tags": [
                {
                    "frame": f0,
                    "label_id": weather_label["id"],
                    "source": "manual",
                    "group": 0,
                    "attributes": [{"spec_id": weather_attrs["condition"], "value": "rainy"}],
                }
            ],
            "shapes": [
                {
                    "type": "rectangle",
                    "frame": f0,
                    "label_id": car_label["id"],
                    "points": [10.0, 20.0, 40.0, 60.0],
                    "occluded": False,
                    "outside": False,
                    "z_order": 1,
                    "rotation": 15.0,
                    "source": "manual",
                    "group": 0,
                    "score": 0.85,
                    "attributes": [
                        {"spec_id": car_attrs["color"], "value": "blue"},
                        {"spec_id": car_attrs["moving"], "value": "true"},
                    ],
                },
                {
                    "type": "polygon",
                    "frame": f1,
                    "label_id": car_label["id"],
                    "points": [5.0, 5.0, 25.0, 5.0, 25.0, 25.0],
                    "occluded": True,
                    "outside": False,
                    "z_order": 2,
                    "rotation": 0.0,
                    "source": "manual",
                    "group": 0,
                    "score": 1.0,
                    "attributes": [
                        {"spec_id": car_attrs["color"], "value": "black"},
                        {"spec_id": car_attrs["moving"], "value": "false"},
                    ],
                },
            ],
            "tracks": [
                {
                    "frame": f0,
                    "label_id": car_label["id"],
                    "source": "manual",
                    "group": 0,
                    "attributes": [{"spec_id": car_attrs["color"], "value": "blue"}],
                    "shapes": [
                        {
                            "type": "rectangle",
                            "frame": f0,
                            "points": [1.0, 2.0, 11.0, 12.0],
                            "occluded": False,
                            "outside": False,
                            "z_order": 0,
                            "rotation": 0.0,
                            "attributes": [{"spec_id": car_attrs["moving"], "value": "false"}],
                        },
                        {
                            "type": "rectangle",
                            "frame": f1,
                            "points": [2.0, 3.0, 12.0, 13.0],
                            "occluded": False,
                            "outside": False,
                            "z_order": 0,
                            "rotation": 0.0,
                            "attributes": [{"spec_id": car_attrs["moving"], "value": "true"}],
                        },
                    ],
                }
            ],
        }

    def _run_request(self, data: dict) -> dict:
        response = self._post_request(LAMBDA_REQUESTS_PATH, self.admin, data=data)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        request_id = response.data["id"]
        self._wait_lambda_request(request_id)
        status_resp = self._get_request(f"{LAMBDA_REQUESTS_PATH}/{request_id}", self.admin)
        self.assertEqual(status_resp.status_code, status.HTTP_200_OK)
        return status_resp.json()


class AutoAnnotationSnapshotAndSafetyTests(_SafetyTestBase):
    def test_first_frame_failure_keeps_existing_annotations(self):
        task, labels, _ = self._create_rich_task(image_count=4, segment_size=4)
        seed = self._build_rich_annotations(labels, [0, 1])
        put_resp = self._put_request(f"/api/tasks/{task['id']}/annotations", self.admin, data=seed)
        self.assertEqual(put_resp.status_code, status.HTTP_200_OK, put_resp.content)
        original = self._get_request(f"/api/tasks/{task['id']}/annotations", self.admin).json()

        for case_name, exc in (
            ("http_400", _make_http_error(400)),
            ("http_500", _make_http_error(500)),
        ):
            with self.subTest(case=case_name):
                with mock.patch(
                    "cvat.apps.lambda_manager.gateways.AIEngineGateway.invoke",
                    side_effect=exc,
                ):
                    req = self._run_request(
                        {
                            "function": id_function_detector,
                            "task": task["id"],
                            "cleanup": True,
                            "mapping": {"car": {"name": "car"}},
                        }
                    )
                    self.assertEqual(req["status"], "failed")
                    self._delete_lambda_request(req["id"])

                after = self._get_request(
                    f"/api/tasks/{task['id']}/annotations", self.admin
                ).json()
                self.assertEqual(_strip_ids(after), _strip_ids(original))
                self.assertEqual(list_snapshots(task["id"]), [])

    def test_first_valid_frame_after_deleted_frame_failure_keeps_annotations(self):
        task, labels, _ = self._create_rich_task(image_count=4, segment_size=4)
        seed = self._build_rich_annotations(labels, [1, 2])
        put_resp = self._put_request(f"/api/tasks/{task['id']}/annotations", self.admin, data=seed)
        self.assertEqual(put_resp.status_code, status.HTTP_200_OK, put_resp.content)
        original = self._get_request(f"/api/tasks/{task['id']}/annotations", self.admin).json()

        db_task = Task.objects.get(pk=task["id"])
        db_task.data.deleted_frames = [0]
        db_task.data.save(update_fields=["deleted_frames"])

        invoked_frames = []

        def fail_on_first_valid(func, payload):
            invoked_frames.append(len(invoked_frames))
            raise _make_http_error(400)

        with mock.patch(
            "cvat.apps.lambda_manager.gateways.AIEngineGateway.invoke",
            side_effect=fail_on_first_valid,
        ):
            req = self._run_request(
                {
                    "function": id_function_detector,
                    "task": task["id"],
                    "cleanup": True,
                    "mapping": {"car": {"name": "car"}},
                }
            )
            self.assertEqual(req["status"], "failed")
            self.assertEqual(len(invoked_frames), 1)
            self._delete_lambda_request(req["id"])

        after = self._get_request(f"/api/tasks/{task['id']}/annotations", self.admin).json()
        self.assertEqual(_strip_ids(after), _strip_ids(original))

    def test_snapshot_write_failure_stops_without_deleting_annotations(self):
        task, labels, _ = self._create_rich_task(image_count=4, segment_size=4)
        seed = self._build_rich_annotations(labels, [0, 1])
        put_resp = self._put_request(f"/api/tasks/{task['id']}/annotations", self.admin, data=seed)
        self.assertEqual(put_resp.status_code, status.HTTP_200_OK, put_resp.content)
        original = self._get_request(f"/api/tasks/{task['id']}/annotations", self.admin).json()

        with mock.patch(
            "cvat.apps.lambda_manager.snapshots.os.replace",
            side_effect=OSError("disk full"),
        ):
            req = self._run_request(
                {
                    "function": id_function_detector,
                    "task": task["id"],
                    "cleanup": True,
                    "mapping": {"car": {"name": "car"}},
                }
            )
            self.assertEqual(req["status"], "failed")
            self._delete_lambda_request(req["id"])

        after = self._get_request(f"/api/tasks/{task['id']}/annotations", self.admin).json()
        self.assertEqual(_strip_ids(after), _strip_ids(original))

    def test_failure_in_middle_then_restore_task_recovers_original_annotations(self):
        task, labels, _ = self._create_rich_task(image_count=5, segment_size=5)
        seed = self._build_rich_annotations(labels, [0, 1])
        put_resp = self._put_request(f"/api/tasks/{task['id']}/annotations", self.admin, data=seed)
        self.assertEqual(put_resp.status_code, status.HTTP_200_OK, put_resp.content)
        original = self._get_request(f"/api/tasks/{task['id']}/annotations", self.admin).json()

        calls = 0
        calls_lock = threading.Lock()

        def fail_on_frame_2(func, payload):
            nonlocal calls
            with calls_lock:
                calls += 1
                call_num = calls
            if call_num == 3:
                raise _make_http_error(400)
            return [
                {
                    "confidence": "0.9",
                    "label": "car",
                    "points": [1, 1, 10, 10],
                    "type": "rectangle",
                }
            ]

        with mock.patch(
            "cvat.apps.lambda_manager.gateways.AIEngineGateway.invoke",
            side_effect=fail_on_frame_2,
        ):
            req = self._run_request(
                {
                    "function": id_function_detector,
                    "task": task["id"],
                    "cleanup": True,
                    "mapping": {"car": {"name": "car"}},
                }
            )
            self.assertEqual(req["status"], "failed")
            self._delete_lambda_request(req["id"])

        corrupted = self._get_request(f"/api/tasks/{task['id']}/annotations", self.admin).json()
        self.assertEqual(len(corrupted["tags"]), 0)
        self.assertEqual(len(corrupted["tracks"]), 0)
        self.assertNotEqual(_strip_ids(corrupted), _strip_ids(original))

        snapshots = list_snapshots(task["id"])
        self.assertEqual(len(snapshots), 1)
        snap = snapshots[0]
        self.assertTrue(snap.is_relative_to(self.data_root))
        self.assertRegex(snap.name, _SNAPSHOT_FILENAME_RE)
        self.assertTrue(snap.name.startswith("all-"))

        restore_snapshot(snap)
        restored = self._get_request(f"/api/tasks/{task['id']}/annotations", self.admin).json()
        self.assertEqual(_strip_ids(restored), _strip_ids(original))

    def test_failure_in_middle_then_restore_job_recovers_original_annotations(self):
        task, labels, jobs = self._create_rich_task(image_count=6, segment_size=3)
        job0, job1 = jobs[0], jobs[1]

        job0_seed = self._build_rich_annotations(labels, [0, 1])
        job1_seed = self._build_rich_annotations(labels, [3, 4])
        self.assertEqual(
            self._put_request(f"/api/jobs/{job0['id']}/annotations", self.admin, data=job0_seed).status_code,
            status.HTTP_200_OK,
        )
        self.assertEqual(
            self._put_request(f"/api/jobs/{job1['id']}/annotations", self.admin, data=job1_seed).status_code,
            status.HTTP_200_OK,
        )
        original_job0 = self._get_request(f"/api/jobs/{job0['id']}/annotations", self.admin).json()
        original_job1 = self._get_request(f"/api/jobs/{job1['id']}/annotations", self.admin).json()

        calls = 0
        calls_lock = threading.Lock()

        def fail_on_second_job_frame(func, payload):
            nonlocal calls
            with calls_lock:
                calls += 1
                call_num = calls
            if call_num == 2:
                raise _make_http_error(400)
            return [
                {
                    "confidence": "0.9",
                    "label": "car",
                    "points": [1, 1, 10, 10],
                    "type": "rectangle",
                }
            ]

        with mock.patch(
            "cvat.apps.lambda_manager.gateways.AIEngineGateway.invoke",
            side_effect=fail_on_second_job_frame,
        ):
            req = self._run_request(
                {
                    "function": id_function_detector,
                    "task": task["id"],
                    "job": job1["id"],
                    "cleanup": True,
                    "mapping": {"car": {"name": "car"}},
                }
            )
            self.assertEqual(req["status"], "failed")
            self._delete_lambda_request(req["id"])

        after_job0 = self._get_request(f"/api/jobs/{job0['id']}/annotations", self.admin).json()
        self.assertEqual(_strip_ids(after_job0), _strip_ids(original_job0))

        snapshots = list_snapshots(task["id"], job1["id"])
        self.assertEqual(len(snapshots), 1)
        self.assertTrue(snapshots[0].name.startswith(f"{job1['id']}-"))

        restore_snapshot(snapshots[0])
        restored_job1 = self._get_request(f"/api/jobs/{job1['id']}/annotations", self.admin).json()
        self.assertEqual(_strip_ids(restored_job1), _strip_ids(original_job1))

    def test_snapshot_created_when_cleanup_false_and_retention_keeps_five(self):
        task, _, jobs = self._create_rich_task(image_count=2, segment_size=2)
        job_id = jobs[0]["id"]

        for _ in range(7):
            req = self._run_request(
                {
                    "function": id_function_detector,
                    "task": task["id"],
                    "cleanup": False,
                    "mapping": {"car": {"name": "car"}},
                }
            )
            self.assertEqual(req["status"], "finished")
            self._delete_lambda_request(req["id"])

        for _ in range(6):
            req = self._run_request(
                {
                    "function": id_function_detector,
                    "task": task["id"],
                    "job": job_id,
                    "cleanup": False,
                    "mapping": {"car": {"name": "car"}},
                }
            )
            self.assertEqual(req["status"], "finished")
            self._delete_lambda_request(req["id"])

        task_snaps = list_snapshots(task["id"])
        job_snaps = list_snapshots(task["id"], job_id)
        self.assertEqual(len(task_snaps), 5)
        self.assertEqual(len(job_snaps), 5)
        for snap in task_snaps + job_snaps:
            self.assertRegex(snap.name, _SNAPSHOT_FILENAME_RE)

    def test_restore_snapshot_rejects_outside_path_and_target_mismatch(self):
        task, _, jobs = self._create_rich_task(image_count=2, segment_size=2)
        job_id = jobs[0]["id"]

        req = self._run_request(
            {
                "function": id_function_detector,
                "task": task["id"],
                "job": job_id,
                "cleanup": False,
                "mapping": {"car": {"name": "car"}},
            }
        )
        self._delete_lambda_request(req["id"])
        snap = list_snapshots(task["id"], job_id)[0]

        outside_path = self.data_root / "outside.json.gz"
        outside_path.write_bytes(snap.read_bytes())
        with self.assertRaises(ValueError):
            restore_snapshot(outside_path)

        with self.assertRaises(ValueError):
            restore_snapshot(snap, task_id=task["id"] + 999)

        with self.assertRaises(ValueError):
            restore_snapshot(snap, job_id=None)

        with self.assertRaises(ValueError):
            restore_snapshot(snap, job_id=job_id + 999)


class AutoAnnotationRetryAndErrorTests(_SafetyTestBase):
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
                "cvat.apps.lambda_manager.gateways.AIEngineGateway.invoke", side_effect=dispatch
            ),
        )

    def test_retry_succeeds_after_two_transient_failures(self):
        task = self._create_task(
            {"name": "retry_ok", "labels": [{"name": "car"}]},
            self._generate_task_images(2),
            owner=self.owner,
        )
        attempts = []
        attempts_lock = threading.Lock()

        def flaky_then_ok(func, payload):
            with attempts_lock:
                idx = len(attempts)
                attempts.append(idx)
            if idx == 0:
                raise requests.ConnectionError("connection reset")
            if idx == 1:
                raise requests.Timeout("timed out")
            return [
                {
                    "confidence": "0.95",
                    "label": "car",
                    "points": [2, 2, 10, 10],
                    "type": "rectangle",
                }
            ]

        with mock.patch(
            "cvat.apps.lambda_manager.gateways.AIEngineGateway.invoke",
            side_effect=flaky_then_ok,
        ):
            req = self._run_request(
                {
                    "function": id_function_detector,
                    "task": task["id"],
                    "cleanup": True,
                    "mapping": {"car": {"name": "car"}},
                }
            )

        self.assertEqual(req["status"], "finished")
        self.assertEqual(req["progress"], 100)
        self.assertEqual(req["failed_frames"], [])
        self.assertEqual(len(attempts), 4)
        self.assertEqual(self.mock_sleep.call_count, 2)
        self._delete_lambda_request(req["id"])

        shapes = self._get_request(f"/api/tasks/{task['id']}/annotations", self.admin).json()[
            "shapes"
        ]
        self.assertEqual([s["frame"] for s in shapes], [0, 1])

    def test_persistent_5xx_retries_twice_records_failed_frame_and_continues(self):
        task = self._create_task(
            {"name": "skip_5xx", "labels": [{"name": "car"}]},
            self._generate_task_images(4),
            owner=self.owner,
        )
        calls_by_frame: dict[int, int] = {}
        calls_lock = threading.Lock()

        def fail_second_frame(frame, func, payload):
            with calls_lock:
                calls_by_frame[frame] = calls_by_frame.get(frame, 0) + 1
            if frame == 1:
                raise _make_http_error(503)
            return [
                {
                    "confidence": "0.9",
                    "label": "car",
                    "points": [2, 2, 10, 10],
                    "type": "rectangle",
                }
            ]

        p_fn, p_gw = self._patch_gateway_with_frame_tracking(fail_second_frame)
        with p_fn, p_gw:
            req = self._run_request(
                {
                    "function": id_function_detector,
                    "task": task["id"],
                    "cleanup": False,
                    "mapping": {"car": {"name": "car"}},
                }
            )

        self.assertEqual(req["status"], "finished")
        self.assertEqual(req["progress"], 100)
        self.assertEqual(req["failed_frames"], [1])
        self.assertEqual(calls_by_frame, {0: 1, 1: 3, 2: 1, 3: 1})
        self.assertEqual(self.mock_sleep.call_count, 2)
        self._delete_lambda_request(req["id"])

        shapes = self._get_request(f"/api/tasks/{task['id']}/annotations", self.admin).json()[
            "shapes"
        ]
        self.assertEqual([s["frame"] for s in shapes], [0, 2, 3])

    def test_stops_after_ten_consecutive_failures(self):
        task = self._create_task(
            {"name": "stop_after_10", "labels": [{"name": "car"}]},
            self._generate_task_images(15),
            owner=self.owner,
        )

        def run_case(*, concurrency: int | None):
            calls_by_frame: dict[int, int] = {}
            calls_lock = threading.Lock()

            def fail_after_frame_0(frame, func, payload):
                with calls_lock:
                    calls_by_frame[frame] = calls_by_frame.get(frame, 0) + 1
                if frame >= 1:
                    raise requests.Timeout("engine timeout")
                return [
                    {
                        "confidence": "0.9",
                        "label": "car",
                        "points": [2, 2, 10, 10],
                        "type": "rectangle",
                    }
                ]

            p_fn, p_gw = self._patch_gateway_with_frame_tracking(fail_after_frame_0)
            ctx = (
                override_settings(AUTOLABEL_CONCURRENCY=concurrency)
                if concurrency is not None
                else mock.MagicMock()
            )
            with ctx, p_fn, p_gw:
                req = self._run_request(
                    {
                        "function": id_function_detector,
                        "task": task["id"],
                        "cleanup": True,
                        "mapping": {"car": {"name": "car"}},
                    }
                )
            self._delete_lambda_request(req["id"])
            return req, calls_by_frame

        req, calls_by_frame = run_case(concurrency=None)
        self.assertEqual(req["status"], "failed")
        self.assertEqual(req["failed_frames"], list(range(1, 11)))
        self.assertIn(AutoAnnotationAbortedError.__name__, req["exc_info"])
        self.assertEqual(calls_by_frame[0], 1)
        for f in range(1, 11):
            self.assertEqual(calls_by_frame[f], 3)
        for f in range(11 + settings.AUTOLABEL_CONCURRENCY - 1, 15):
            self.assertNotIn(f, calls_by_frame)
        self.assertEqual(len(list_snapshots(task["id"])), 1)
        shapes = self._get_request(f"/api/tasks/{task['id']}/annotations", self.admin).json()[
            "shapes"
        ]
        self.assertEqual([s["frame"] for s in shapes], [0])

        req_seq, calls_seq = run_case(concurrency=1)
        self.assertEqual(req_seq["status"], "failed")
        self.assertEqual(req_seq["failed_frames"], list(range(1, 11)))
        # Frame 0 + 10 failing frames (3 attempts each); frames 11..14 were never called.
        self.assertEqual(calls_seq, {0: 1, **{f: 3 for f in range(1, 11)}})

    def test_consecutive_failure_counter_resets_on_success(self):
        task = self._create_task(
            {"name": "reset_counter", "labels": [{"name": "car"}]},
            self._generate_task_images(20),
            owner=self.owner,
        )
        calls_by_frame: dict[int, int] = {}
        calls_lock = threading.Lock()

        def fail_9_then_ok_twice(frame, func, payload):
            with calls_lock:
                calls_by_frame[frame] = calls_by_frame.get(frame, 0) + 1
            if frame in (9, 19):
                return [
                    {
                        "confidence": "0.9",
                        "label": "car",
                        "points": [2, 2, 10, 10],
                        "type": "rectangle",
                    }
                ]
            raise _make_http_error(502)

        p_fn, p_gw = self._patch_gateway_with_frame_tracking(fail_9_then_ok_twice)
        with p_fn, p_gw:
            req = self._run_request(
                {
                    "function": id_function_detector,
                    "task": task["id"],
                    "cleanup": False,
                    "mapping": {"car": {"name": "car"}},
                }
            )

        self.assertEqual(req["status"], "finished")
        self.assertEqual(req["progress"], 100)
        self.assertEqual(req["failed_frames"], list(range(0, 9)) + list(range(10, 19)))
        self.assertEqual(len(calls_by_frame), 20)
        self._delete_lambda_request(req["id"])

        shapes = self._get_request(f"/api/tasks/{task['id']}/annotations", self.admin).json()[
            "shapes"
        ]
        self.assertEqual([s["frame"] for s in shapes], [9, 19])

    def test_4xx_error_stops_immediately_without_retries(self):
        task = self._create_task(
            {"name": "stop_4xx", "labels": [{"name": "car"}]},
            self._generate_task_images(4),
            owner=self.owner,
        )

        def run_case(*, concurrency: int | None):
            calls_by_frame: dict[int, int] = {}
            calls_lock = threading.Lock()

            def fail_frame_1_with_400(frame, func, payload):
                with calls_lock:
                    calls_by_frame[frame] = calls_by_frame.get(frame, 0) + 1
                if frame == 1:
                    raise _make_http_error(400)
                return [
                    {
                        "confidence": "0.9",
                        "label": "car",
                        "points": [2, 2, 10, 10],
                        "type": "rectangle",
                    }
                ]

            p_fn, p_gw = self._patch_gateway_with_frame_tracking(fail_frame_1_with_400)
            ctx = (
                override_settings(AUTOLABEL_CONCURRENCY=concurrency)
                if concurrency is not None
                else mock.MagicMock()
            )
            with ctx, p_fn, p_gw:
                req = self._run_request(
                    {
                        "function": id_function_detector,
                        "task": task["id"],
                        "cleanup": True,
                        "mapping": {"car": {"name": "car"}},
                    }
                )
            self._delete_lambda_request(req["id"])
            return req, calls_by_frame

        req, calls_by_frame = run_case(concurrency=None)
        self.assertEqual(req["status"], "failed")
        self.assertEqual(calls_by_frame[1], 1)
        self.mock_sleep.assert_not_called()

        req_seq, calls_seq = run_case(concurrency=1)
        self.assertEqual(req_seq["status"], "failed")
        self.assertEqual(calls_seq, {0: 1, 1: 1})
        self.mock_sleep.assert_not_called()


class AutoAnnotationJobQueueAndProgressTests(_SafetyTestBase):
    def _create_multijob_task(self):
        task = self._create_task(
            {"name": "multijob_task", "labels": [{"name": "car"}], "segment_size": 2},
            self._generate_task_images(6),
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

    def test_job_request_id_and_concurrent_jobs_vs_task_conflicts(self):
        task, jobs = self._create_multijob_task()
        job0_id, job1_id = jobs[0]["id"], jobs[1]["id"]

        set_rq_async_mode(is_async=True)
        self.addCleanup(set_rq_async_mode, is_async=False)

        resp0 = self._post_request(
            LAMBDA_REQUESTS_PATH,
            self.admin,
            data={"function": id_function_detector, "task": task["id"], "job": job0_id},
        )
        self.assertEqual(resp0.status_code, status.HTTP_200_OK)
        expected_job0_rq_id = RequestId(
            action=RequestAction.AUTOANNOTATE, target=RequestTarget.JOB, target_id=job0_id
        ).render()
        self.assertEqual(resp0.data["id"], expected_job0_rq_id)

        # Two different jobs of the same task can run concurrently.
        resp1 = self._post_request(
            LAMBDA_REQUESTS_PATH,
            self.admin,
            data={"function": id_function_detector, "task": task["id"], "job": job1_id},
        )
        self.assertEqual(resp1.status_code, status.HTTP_200_OK)
        expected_job1_rq_id = RequestId(
            action=RequestAction.AUTOANNOTATE, target=RequestTarget.JOB, target_id=job1_id
        ).render()
        self.assertEqual(resp1.data["id"], expected_job1_rq_id)

        # Duplicate request for the same job conflicts.
        dup_job_resp = self._post_request(
            LAMBDA_REQUESTS_PATH,
            self.admin,
            data={"function": id_function_detector, "task": task["id"], "job": job0_id},
        )
        self.assertEqual(dup_job_resp.status_code, status.HTTP_409_CONFLICT)

        # Task-level request conflicts while any child job is running.
        task_while_job_resp = self._post_request(
            LAMBDA_REQUESTS_PATH,
            self.admin,
            data={"function": id_function_detector, "task": task["id"]},
        )
        self.assertEqual(task_while_job_resp.status_code, status.HTTP_409_CONFLICT)

        self._delete_lambda_request(resp0.data["id"])
        self._delete_lambda_request(resp1.data["id"])

        # Task-level request succeeds once child jobs are cleared, using TASK request ID.
        task_resp = self._post_request(
            LAMBDA_REQUESTS_PATH,
            self.admin,
            data={"function": id_function_detector, "task": task["id"]},
        )
        self.assertEqual(task_resp.status_code, status.HTTP_200_OK)
        expected_task_rq_id = RequestId(
            action=RequestAction.AUTOANNOTATE, target=RequestTarget.TASK, target_id=task["id"]
        ).render()
        self.assertEqual(task_resp.data["id"], expected_task_rq_id)

        # Duplicate task request and child job request both conflict while task is active.
        dup_task_resp = self._post_request(
            LAMBDA_REQUESTS_PATH,
            self.admin,
            data={"function": id_function_detector, "task": task["id"]},
        )
        self.assertEqual(dup_task_resp.status_code, status.HTTP_409_CONFLICT)

        job_while_task_resp = self._post_request(
            LAMBDA_REQUESTS_PATH,
            self.admin,
            data={"function": id_function_detector, "task": task["id"], "job": job0_id},
        )
        self.assertEqual(job_while_task_resp.status_code, status.HTTP_409_CONFLICT)

        self._delete_lambda_request(task_resp.data["id"])

    def test_terminal_request_does_not_block_subsequent_job_or_task_request(self):
        task, jobs = self._create_multijob_task()
        job0_id = jobs[0]["id"]

        first_job_req = self._run_request(
            {"function": id_function_detector, "task": task["id"], "job": job0_id}
        )
        self.assertEqual(first_job_req["status"], "finished")

        # Finished job must not block a subsequent task request or job request.
        task_req = self._run_request(
            {"function": id_function_detector, "task": task["id"]}
        )
        self.assertEqual(task_req["status"], "finished")

        second_job_req = self._run_request(
            {"function": id_function_detector, "task": task["id"], "job": job0_id}
        )
        self.assertEqual(second_job_req["status"], "finished")

        self._delete_lambda_request(task_req["id"])
        self._delete_lambda_request(second_job_req["id"])

    def test_job_progress_starts_at_0_ends_at_100_on_frames_750_to_999_and_submits_every_100(self):
        db_data = Data.objects.create(size=1000, start_frame=0, stop_frame=999)
        db_task = Task.objects.create(
            name="large_job_progress_task", owner=self.admin, data=db_data, dimension="2d"
        )
        Label.objects.create(task=db_task, name="car")
        db_segment = Segment.objects.create(task=db_task, start_frame=750, stop_frame=999)
        db_job = Job.objects.create(segment=db_segment)

        # Fetch the detector LambdaFunction via the existing gateway mock.
        from cvat.apps.lambda_manager.gateways import AIEngineGateway

        lambda_func = AIEngineGateway().get(id_function_detector)

        processed_frames_seen = []
        recorded_progress = []
        submit_at_processed_counts = []

        def fake_invoke(func, payload):
            return [
                {
                    "confidence": "0.9",
                    "label": "car",
                    "points": [1, 2, 3, 4],
                    "type": "rectangle",
                }
            ]

        orig_postprocess = lambda_func.postprocess

        def spy_postprocess(prepared, response):
            processed_frames_seen.append(prepared.data["frame"])
            return orig_postprocess(prepared, response)

        def record_progress(progress, failed_frames=None, **kwargs):
            recorded_progress.append(int(progress * 100))
            return True

        orig_submit = DetectionResultCollector.submit

        def spy_submit(collector_self):
            if not collector_self._is_empty():
                submit_at_processed_counts.append(len(processed_frames_seen))
            return orig_submit(collector_self)

        with (
            mock.patch.object(
                lambda_func,
                "_get_image_bytes",
                return_value=(b"fake-image-bytes", "image/jpeg"),
            ),
            mock.patch.object(lambda_func, "postprocess", side_effect=spy_postprocess),
            mock.patch(
                "cvat.apps.lambda_manager.gateways.AIEngineGateway.invoke",
                side_effect=fake_invoke,
            ),
            mock.patch.object(LambdaJob, "_update_progress", side_effect=record_progress),
            mock.patch.object(
                DetectionResultCollector, "submit", autospec=True, side_effect=spy_submit
            ),
        ):
            LambdaJob.__call__(
                lambda_func,
                db_task.id,
                cleanup=True,
                job=db_job.id,
                threshold=0.5,
                mapping={"car": {"name": "car"}},
                conv_mask_to_poly=False,
            )

        self.assertEqual(processed_frames_seen, list(range(750, 1000)))
        self.assertEqual(recorded_progress[0], 0)
        self.assertEqual(recorded_progress[-1], 100)
        self.assertEqual(recorded_progress[125], 50)
        self.assertEqual(recorded_progress, sorted(recorded_progress))
        # Batched at processed counts 100 (frame 849) and 200 (frame 949), plus final flush at 250.
        self.assertEqual(submit_at_processed_counts, [100, 200, 250])

    def test_api_job_progress_with_deleted_frames_reaches_100_percent(self):
        task, jobs = self._create_multijob_task()
        last_job = jobs[-1]
        db_task = Task.objects.get(pk=task["id"])
        db_task.data.deleted_frames = [last_job["start_frame"]]
        db_task.data.save(update_fields=["deleted_frames"])

        recorded_progress = []
        orig_update_progress = LambdaJob._update_progress

        def spy_update_progress(progress, failed_frames=None, **kwargs):
            recorded_progress.append(int(progress * 100))
            return orig_update_progress(progress, failed_frames, **kwargs)

        with mock.patch.object(LambdaJob, "_update_progress", side_effect=spy_update_progress):
            req = self._run_request(
                {
                    "function": id_function_detector,
                    "task": task["id"],
                    "job": last_job["id"],
                    "cleanup": True,
                }
            )

        self.assertEqual(req["status"], "finished")
        self.assertEqual(req["progress"], 100)
        self.assertEqual(recorded_progress, [0, 100])
        self._delete_lambda_request(req["id"])

    def test_threshold_zero_preserved_online_and_offline(self):
        task, _ = self._create_multijob_task()
        captured_payloads = []

        def capture_payload(func, payload):
            captured_payloads.append(dict(payload))
            return [
                {
                    "confidence": "0.5",
                    "label": "car",
                    "points": [1, 2, 10, 12],
                    "type": "rectangle",
                }
            ]

        with mock.patch(
            "cvat.apps.lambda_manager.gateways.AIEngineGateway.invoke",
            side_effect=capture_payload,
        ):
            online_resp = self._post_request(
                f"{LAMBDA_FUNCTIONS_PATH}/{id_function_detector}",
                self.admin,
                data={"task": task["id"], "frame": 0, "threshold": 0},
            )
            self.assertEqual(online_resp.status_code, status.HTTP_200_OK)
            self.assertIn("threshold", captured_payloads[-1])
            self.assertEqual(captured_payloads[-1]["threshold"], 0)

            offline_req = self._run_request(
                {
                    "function": id_function_detector,
                    "task": task["id"],
                    "threshold": 0,
                }
            )
            self.assertEqual(offline_req["status"], "finished")
            self.assertEqual(offline_req["function"]["threshold"], 0.0)
            self.assertIn("threshold", captured_payloads[-1])
            self.assertEqual(captured_payloads[-1]["threshold"], 0.0)
            self._delete_lambda_request(offline_req["id"])

            omitted_resp = self._post_request(
                f"{LAMBDA_FUNCTIONS_PATH}/{id_function_detector}",
                self.admin,
                data={"task": task["id"], "frame": 0},
            )
            self.assertEqual(omitted_resp.status_code, status.HTTP_200_OK)
            self.assertNotIn("threshold", captured_payloads[-1])
