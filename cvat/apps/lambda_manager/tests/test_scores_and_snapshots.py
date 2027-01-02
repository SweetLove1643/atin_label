# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import math
from unittest import mock

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework import status
from rest_framework.test import APIClient

import cvat.apps.dataset_manager as dm
from cvat.apps.dataset_manager.task import JobAnnotation
from cvat.apps.engine.tests.utils import (
    ExportApiTestBase,
    ImportApiTestBase,
    get_paginated_collection,
    set_rq_async_mode,
)
from cvat.apps.iam.models import User
from cvat.apps.lambda_manager.snapshots import (
    MAX_SNAPSHOTS_PER_TARGET,
    find_snapshot,
    list_snapshots,
)
from cvat.apps.lambda_manager.tests.test_lambda import LAMBDA_FUNCTIONS_PATH, LAMBDA_ROOT_PATH
from cvat.apps.lambda_manager.tests.test_safety import _SafetyTestBase, _strip_ids
from cvat.apps.lambda_manager.views import DetectionResultConverter

SNAPSHOTS_PATH = f"{LAMBDA_ROOT_PATH}/snapshots"
RICH_DETECTOR_ID = "test-rich-detector"
RICH_SKELETON_SVG = (
    '<line x1="10" y1="10" x2="20" y2="20" stroke="black" data-type="edge" '
    'data-node-from="1" stroke-width="0.5" data-node-to="2"></line>'
    '<circle r="1.5" stroke="black" fill="#b3b3b3" cx="10" cy="10" stroke-width="0.1" '
    'data-type="element node" data-element-id="1" data-node-id="1" data-label-name="1"></circle>'
    '<circle r="1.5" stroke="black" fill="#b3b3b3" cx="20" cy="20" stroke-width="0.1" '
    'data-type="element node" data-element-id="2" data-node-id="2" data-label-name="2"></circle>'
    '<circle r="1.5" stroke="black" fill="#b3b3b3" cx="30" cy="30" stroke-width="0.1" '
    'data-type="element node" data-element-id="3" data-node-id="3" data-label-name="3"></circle>'
)
RICH_DETECTOR_META = {
    "id": RICH_DETECTOR_ID,
    "name": "Rich Detector",
    "kind": "detector",
    "version": 1,
    "description": "Test detector supporting shapes, tags, masks, and skeletons",
    "labels": [
        {"id": 0, "name": "car", "type": "any", "attributes": []},
        {"id": 1, "name": "weather", "type": "tag", "attributes": []},
        {
            "id": 2,
            "name": "pose",
            "type": "skeleton",
            "attributes": [],
            "sublabels": [
                {"id": 0, "name": "1", "type": "points", "attributes": []},
                {"id": 1, "name": "2", "type": "points", "attributes": []},
                {"id": 2, "name": "3", "type": "points", "attributes": []},
            ],
            "svg": RICH_SKELETON_SVG,
        },
    ],
}

TEXT_DETECTOR_ID = "test-text-detector"
TEXT_DETECTOR_META = {
    "id": TEXT_DETECTOR_ID,
    "name": "Open Vocabulary Detector",
    "kind": "detector",
    "version": 1,
    "labels": [],
    "supports_text_prompts": True,
}


class ConfidenceScoreTests(_SafetyTestBase, ExportApiTestBase, ImportApiTestBase):
    def _get_data_from_ai_engine(self, method, path, **kwargs):
        if path == "/v1/functions":
            base = super()._get_data_from_ai_engine(method, path, **kwargs)
            return {
                "functions": [*base["functions"], RICH_DETECTOR_META, TEXT_DETECTOR_META],
                "count": base["count"] + 2,
            }
        if path.rsplit("/", 1)[-1] == TEXT_DETECTOR_ID:
            return TEXT_DETECTOR_META
        if path.rsplit("/", 1)[-1] == RICH_DETECTOR_ID:
            return RICH_DETECTOR_META
        return super()._get_data_from_ai_engine(method, path, **kwargs)

    def _create_rich_score_task(self, *, image_count: int = 1):
        task_spec = {
            "name": "rich_score_task",
            "segment_size": image_count,
            "labels": [
                {"name": "car", "type": "any", "attributes": []},
                {"name": "weather", "type": "tag", "attributes": []},
                {
                    "name": "pose",
                    "type": "skeleton",
                    "attributes": [],
                    "sublabels": [
                        {"name": "1", "type": "points", "attributes": []},
                        {"name": "2", "type": "points", "attributes": []},
                        {"name": "3", "type": "points", "attributes": []},
                    ],
                    "svg": RICH_SKELETON_SVG,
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
        return task, labels

    def test_text_prompts_single_frame(self):
        task, labels = self._create_rich_score_task(image_count=1)

        response = self._get_request(LAMBDA_FUNCTIONS_PATH, self.admin)
        flags = {item["id"]: item.get("supports_text_prompts") for item in response.json()}
        self.assertTrue(flags[TEXT_DETECTOR_ID])
        self.assertIsNone(flags[RICH_DETECTOR_ID])

        prompts = ["person with helmet", "forklift"]
        body = {
            "task": task["id"],
            "frame": 0,
            "text_prompts": prompts,
            "mapping": {prompt: {"name": "car"} for prompt in prompts},
        }

        def invoke(func, payload):
            self.assertEqual(payload["text_prompts"], prompts)
            return [
                {
                    "confidence": "0.42",
                    "label": "person with helmet",
                    "points": [5, 5, 30, 30],
                    "type": "rectangle",
                },
                {
                    "confidence": "0.9",
                    "label": "something else",
                    "points": [5, 5, 30, 30],
                    "type": "rectangle",
                },
            ]

        with mock.patch(
            "cvat.apps.lambda_manager.gateways.AIEngineGateway.invoke", side_effect=invoke
        ) as mock_invoke:
            response = self._post_request(
                f"{LAMBDA_FUNCTIONS_PATH}/{TEXT_DETECTOR_ID}", self.admin, data=body
            )
            self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
            shapes = response.json()["shapes"]
            self.assertEqual(
                [(shape["label_id"], shape["score"]) for shape in shapes],
                [(labels["car"]["id"], 0.42)],
            )
            mock_invoke.reset_mock()

            for invalid in ["car", ["x" * 65], [f"p{i}" for i in range(11)], [1], [" "]]:
                with self.subTest(text_prompts=invalid):
                    response = self._post_request(
                        f"{LAMBDA_FUNCTIONS_PATH}/{TEXT_DETECTOR_ID}",
                        self.admin,
                        data={"task": task["id"], "frame": 0, "text_prompts": invalid},
                    )
                    self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

            response = self._post_request(
                f"{LAMBDA_FUNCTIONS_PATH}/{RICH_DETECTOR_ID}",
                self.admin,
                data={"task": task["id"], "frame": 0, "text_prompts": ["car"]},
            )
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            mock_invoke.assert_not_called()

    def test_scores_kept_for_shapes_masks_skeletons_single_frame_reload_and_task_backup(self):
        task, labels = self._create_rich_score_task(image_count=1)
        sublabel_ids = {s["name"]: s["id"] for s in labels["pose"]["sublabels"]}

        detections = [
            {
                "confidence": "0.73",
                "label": "car",
                "points": [5, 5, 30, 30],
                "type": "rectangle",
            },
            {
                "confidence": "0.61",
                "label": "car",
                "mask": [255, 255, 0, 0, 255, 255, 0, 0, 255, 255, 0, 0, 0, 0, 2, 3],
                "points": [40, 40, 60, 40, 60, 60],
                "type": "mask",
            },
            {
                "confidence": 0.88,
                "label": "pose",
                "type": "skeleton",
                "elements": [
                    {
                        "confidence": "0.31",
                        "label": "1",
                        "type": "points",
                        "points": [10, 10],
                    },
                    {
                        "confidence": 0.92,
                        "label": "2",
                        "type": "points",
                        "points": [20, 20],
                    },
                ],
            },
            {
                "confidence": "0.65",
                "label": "weather",
                "type": "tag",
            },
        ]

        def assert_expected_scores(annotations: dict, *, mask_type: str = "mask") -> None:
            self.assertEqual(len(annotations["tags"]), 1)
            self.assertAlmostEqual(annotations["tags"][0]["score"], 0.65, places=6)

            by_type = {shape["type"]: shape for shape in annotations["shapes"]}
            self.assertAlmostEqual(by_type["rectangle"]["score"], 0.73, places=6)
            self.assertAlmostEqual(by_type[mask_type]["score"], 0.61, places=6)

            skeleton = by_type["skeleton"]
            self.assertAlmostEqual(skeleton["score"], 0.88, places=6)
            elements_by_label = {el["label_id"]: el for el in skeleton["elements"]}
            self.assertAlmostEqual(elements_by_label[sublabel_ids["1"]]["score"], 0.31, places=6)
            self.assertAlmostEqual(elements_by_label[sublabel_ids["2"]]["score"], 0.92, places=6)
            self.assertTrue(elements_by_label[sublabel_ids["3"]]["outside"])
            self.assertEqual(elements_by_label[sublabel_ids["3"]]["score"], 1.0)

        with mock.patch(
            "cvat.apps.lambda_manager.gateways.AIEngineGateway.invoke",
            return_value=detections,
        ):
            # 1. Single-frame path preserves score (RLE mask and conv_mask_to_poly=True)
            single_resp = self._post_request(
                f"{LAMBDA_FUNCTIONS_PATH}/{RICH_DETECTOR_ID}",
                self.owner,
                data={"task": task["id"], "frame": 0},
            )
            self.assertEqual(single_resp.status_code, status.HTTP_200_OK, single_resp.content)
            assert_expected_scores(single_resp.json(), mask_type="mask")

            poly_resp = self._post_request(
                f"{LAMBDA_FUNCTIONS_PATH}/{RICH_DETECTOR_ID}",
                self.owner,
                data={"task": task["id"], "frame": 0, "conv_mask_to_poly": True},
            )
            self.assertEqual(poly_resp.status_code, status.HTTP_200_OK, poly_resp.content)
            assert_expected_scores(poly_resp.json(), mask_type="polygon")

            # 2. Batch autolabel run + DB load
            req = self._run_request(
                {
                    "function": RICH_DETECTOR_ID,
                    "task": task["id"],
                    "cleanup": True,
                }
            )
            self.assertEqual(req["status"], "finished")
            self._delete_lambda_request(req["id"])

        loaded = self._get_request(f"/api/tasks/{task['id']}/annotations", self.owner)
        self.assertEqual(loaded.status_code, status.HTTP_200_OK)
        loaded_data = loaded.json()
        assert_expected_scores(loaded_data, mask_type="mask")

        # 3. PUT save & reload keeps scores
        stripped = _strip_ids(loaded_data)
        put_resp = self._put_request(
            f"/api/tasks/{task['id']}/annotations",
            self.owner,
            data=stripped,
        )
        self.assertEqual(put_resp.status_code, status.HTTP_200_OK, put_resp.content)
        reloaded = self._get_request(f"/api/tasks/{task['id']}/annotations", self.owner)
        self.assertEqual(reloaded.status_code, status.HTTP_200_OK)
        assert_expected_scores(reloaded.json(), mask_type="mask")

        # 4. Task backup & import preserves scores (including skeleton elements)
        backup_resp = self._export_task_backup(self.owner, task["id"])
        backup_file = SimpleUploadedFile(
            "task_scores_backup.zip", backup_resp.getvalue(), content_type="application/zip"
        )
        imported_task_id = self._import_task_backup(self.owner, backup_file)
        imported_labels = {
            label["name"]: label
            for label in get_paginated_collection(
                lambda page: self._get_request(
                    "/api/labels",
                    self.owner,
                    query_params={"task_id": imported_task_id, "page": page, "sort": "id"},
                )
            )
        }
        imported_sublabels = {s["name"]: s["id"] for s in imported_labels["pose"]["sublabels"]}
        imported_ann = self._get_request(
            f"/api/tasks/{imported_task_id}/annotations", self.owner
        )
        self.assertEqual(imported_ann.status_code, status.HTTP_200_OK)
        imported_data = imported_ann.json()
        self.assertEqual(len(imported_data["tags"]), 1)
        self.assertAlmostEqual(imported_data["tags"][0]["score"], 0.65, places=6)

        imp_by_type = {shape["type"]: shape for shape in imported_data["shapes"]}
        self.assertAlmostEqual(imp_by_type["rectangle"]["score"], 0.73, places=6)
        self.assertAlmostEqual(imp_by_type["mask"]["score"], 0.61, places=6)
        self.assertAlmostEqual(imp_by_type["skeleton"]["score"], 0.88, places=6)
        imp_elements = {el["label_id"]: el for el in imp_by_type["skeleton"]["elements"]}
        self.assertAlmostEqual(imp_elements[imported_sublabels["1"]]["score"], 0.31, places=6)
        self.assertAlmostEqual(imp_elements[imported_sublabels["2"]]["score"], 0.92, places=6)
        self.assertAlmostEqual(imp_elements[imported_sublabels["3"]]["score"], 1.0, places=6)

    def test_missing_invalid_and_out_of_range_confidences_and_tag_with_confidence(self):
        # Unit check on _parse_score edge cases
        self.assertEqual(DetectionResultConverter._parse_score(None), 1.0)
        self.assertEqual(DetectionResultConverter._parse_score("bad"), 1.0)
        self.assertEqual(DetectionResultConverter._parse_score(""), 1.0)
        self.assertEqual(DetectionResultConverter._parse_score(True), 1.0)
        self.assertEqual(DetectionResultConverter._parse_score(False), 1.0)
        self.assertEqual(DetectionResultConverter._parse_score("nan"), 1.0)
        self.assertEqual(DetectionResultConverter._parse_score(math.nan), 1.0)
        self.assertEqual(DetectionResultConverter._parse_score("inf"), 1.0)
        self.assertEqual(DetectionResultConverter._parse_score("-inf"), 1.0)
        self.assertEqual(DetectionResultConverter._parse_score(-0.5), 0.0)
        self.assertEqual(DetectionResultConverter._parse_score(-0.0), 0.0)
        self.assertEqual(DetectionResultConverter._parse_score(1.5), 1.0)
        self.assertEqual(DetectionResultConverter._parse_score("0.42"), 0.42)

        task, _ = self._create_rich_score_task(image_count=1)
        detections = [
            {"label": "car", "points": [1, 1, 5, 5], "type": "rectangle"},  # missing
            {"confidence": None, "label": "car", "points": [6, 1, 10, 5], "type": "rectangle"},
            {"confidence": "not-a-num", "label": "car", "points": [11, 1, 15, 5], "type": "rectangle"},
            {"confidence": True, "label": "car", "points": [16, 1, 20, 5], "type": "rectangle"},
            {"confidence": "nan", "label": "car", "points": [21, 1, 25, 5], "type": "rectangle"},
            {"confidence": "-inf", "label": "car", "points": [26, 1, 30, 5], "type": "rectangle"},
            {"confidence": -0.25, "label": "car", "points": [31, 1, 35, 5], "type": "rectangle"},
            {"confidence": "1.75", "label": "car", "points": [36, 1, 40, 5], "type": "rectangle"},
            {"confidence": 0, "label": "car", "points": [41, 1, 45, 5], "type": "rectangle"},
            {"confidence": "nan", "label": "weather", "type": "tag"},
        ]

        with mock.patch(
            "cvat.apps.lambda_manager.gateways.AIEngineGateway.invoke",
            return_value=detections,
        ):
            req = self._run_request({"function": RICH_DETECTOR_ID, "task": task["id"]})
            self.assertEqual(req["status"], "finished")
            self._delete_lambda_request(req["id"])

        loaded = self._get_request(f"/api/tasks/{task['id']}/annotations", self.owner).json()
        self.assertEqual(len(loaded["tags"]), 1)
        self.assertEqual(loaded["tags"][0]["score"], 1.0)

        scores_by_xtl = {shape["points"][0]: shape["score"] for shape in loaded["shapes"]}
        self.assertEqual(
            scores_by_xtl,
            {
                1.0: 1.0,
                6.0: 1.0,
                11.0: 1.0,
                16.0: 1.0,
                21.0: 1.0,
                26.0: 1.0,
                31.0: 0.0,
                36.0: 1.0,
                41.0: 0.0,
            },
        )


class SnapshotApiTests(_SafetyTestBase):
    def _create_two_job_task(self):
        return self._create_rich_task(image_count=4, segment_size=2)

    def _list_snapshots(self, user, *, task_id: int | None = None, job_id: int | None = None):
        query = {}
        if task_id is not None:
            query["task"] = task_id
        if job_id is not None:
            query["job"] = job_id
        return self._get_request(SNAPSHOTS_PATH, user, query_params=query)

    def _restore_snapshot_api(
        self,
        user,
        snapshot_id: str,
        *,
        task_id: int | None = None,
        job_id: int | None = None,
    ):
        body = {}
        if task_id is not None:
            body["task"] = task_id
        if job_id is not None:
            body["job"] = job_id
        return self._post_request(
            f"{SNAPSHOTS_PATH}/{snapshot_id}/restore",
            user,
            data=body,
        )

    def test_list_and_restore_task_and_job_snapshots_and_annotations_changed(self):
        task, labels, jobs = self._create_two_job_task()
        job0, job1 = jobs[0], jobs[1]

        seed = self._build_rich_annotations(labels, [0, 2])
        seed["shapes"][1]["score"] = 0.45
        self.assertEqual(
            self._put_request(f"/api/tasks/{task['id']}/annotations", self.owner, data=seed).status_code,
            status.HTTP_200_OK,
        )
        original_task_ann = self._get_request(
            f"/api/tasks/{task['id']}/annotations", self.owner
        ).json()

        req = self._run_request(
            {"function": "test-openvino-omz-public-yolo-v3-tf", "task": task["id"], "cleanup": True}
        )
        self.assertEqual(req["status"], "finished")
        self._delete_lambda_request(req["id"])

        # Task snapshot list: annotations_changed is False right after the run
        list_resp = self._list_snapshots(self.owner, task_id=task["id"])
        self.assertEqual(list_resp.status_code, status.HTTP_200_OK, list_resp.content)
        snaps = list_resp.json()
        self.assertEqual(len(snaps), 1)
        snap = snaps[0]
        self.assertFalse(snap["annotations_changed"])
        self.assertEqual(snap["task_id"], task["id"])
        self.assertIsNone(snap["job_id"])
        self.assertIsNotNone(snap["created_at"])
        self.assertIsNotNone(snap["run_finished_at"])
        self.assertEqual(snap["reason"], "autolabel")
        self.assertEqual(snap["counts"]["shapes"], 2)

        # Edit annotations -> annotations_changed becomes True
        post_run_ann = self._get_request(f"/api/tasks/{task['id']}/annotations", self.owner).json()
        edited = _strip_ids(post_run_ann)
        edited["shapes"][0]["score"] = 0.12
        self.assertEqual(
            self._put_request(
                f"/api/tasks/{task['id']}/annotations", self.owner, data=edited
            ).status_code,
            status.HTTP_200_OK,
        )
        after_edit_snaps = self._list_snapshots(self.owner, task_id=task["id"]).json()
        self.assertTrue(after_edit_snaps[0]["annotations_changed"])

        # Restore task snapshot -> restores original pre-run annotations & reports changed=True
        restore_resp = self._restore_snapshot_api(self.owner, snap["id"], task_id=task["id"])
        self.assertEqual(restore_resp.status_code, status.HTTP_200_OK, restore_resp.content)
        restore_data = restore_resp.json()
        self.assertTrue(restore_data["annotations_changed"])
        self.assertEqual(restore_data["restored_snapshot_id"], snap["id"])
        backup_id = restore_data["backup_snapshot_id"]

        restored_task_ann = self._get_request(
            f"/api/tasks/{task['id']}/annotations", self.owner
        ).json()
        self.assertEqual(_strip_ids(restored_task_ann), _strip_ids(original_task_ann))

        # Restoring backup_snapshot_id recovers the edited state
        undo_resp = self._restore_snapshot_api(self.owner, backup_id, task_id=task["id"])
        self.assertEqual(undo_resp.status_code, status.HTTP_200_OK, undo_resp.content)
        self.assertFalse(undo_resp.json()["annotations_changed"])
        undone_ann = self._get_request(f"/api/tasks/{task['id']}/annotations", self.owner).json()
        self.assertEqual(_strip_ids(undone_ann), edited)

        # Job snapshot list/restore is isolated from task snapshots and sibling jobs
        job1_before = self._get_request(f"/api/jobs/{job1['id']}/annotations", self.owner).json()
        job0_before = self._get_request(f"/api/jobs/{job0['id']}/annotations", self.owner).json()
        job_req = self._run_request(
            {
                "function": "test-openvino-omz-public-yolo-v3-tf",
                "task": task["id"],
                "job": job0["id"],
                "cleanup": True,
            }
        )
        self.assertEqual(job_req["status"], "finished")
        self._delete_lambda_request(job_req["id"])

        job_snaps_resp = self._list_snapshots(self.owner, job_id=job0["id"])
        self.assertEqual(job_snaps_resp.status_code, status.HTTP_200_OK)
        job_snaps = job_snaps_resp.json()
        self.assertEqual(len(job_snaps), 1)
        self.assertEqual(job_snaps[0]["job_id"], job0["id"])
        self.assertFalse(job_snaps[0]["annotations_changed"])

        job_restore = self._restore_snapshot_api(
            self.owner, job_snaps[0]["id"], task_id=task["id"], job_id=job0["id"]
        )
        self.assertEqual(job_restore.status_code, status.HTTP_200_OK, job_restore.content)
        self.assertFalse(job_restore.json()["annotations_changed"])
        self.assertEqual(
            _strip_ids(self._get_request(f"/api/jobs/{job0['id']}/annotations", self.owner).json()),
            _strip_ids(job0_before),
        )
        self.assertEqual(
            _strip_ids(self._get_request(f"/api/jobs/{job1['id']}/annotations", self.owner).json()),
            _strip_ids(job1_before),
        )

    def test_restore_oldest_of_five_snapshots_not_pruned_while_used(self):
        task, labels, _ = self._create_two_job_task()
        car_id = labels["car"]["id"]

        for idx in range(MAX_SNAPSHOTS_PER_TARGET):
            marker_score = round(0.1 * (idx + 1), 2)
            self.assertEqual(
                self._put_request(
                    f"/api/tasks/{task['id']}/annotations",
                    self.owner,
                    data={
                        "tags": [],
                        "tracks": [],
                        "shapes": [
                            {
                                "type": "rectangle",
                                "frame": 0,
                                "label_id": car_id,
                                "points": [1.0 + idx, 2.0, 10.0 + idx, 12.0],
                                "score": marker_score,
                            }
                        ],
                    },
                ).status_code,
                status.HTTP_200_OK,
            )
            req = self._run_request(
                {"function": "test-openvino-omz-public-yolo-v3-tf", "task": task["id"], "cleanup": True}
            )
            self.assertEqual(req["status"], "finished")
            self._delete_lambda_request(req["id"])

        snaps = self._list_snapshots(self.owner, task_id=task["id"]).json()
        self.assertEqual(len(snaps), MAX_SNAPSHOTS_PER_TARGET)
        oldest_id = snaps[-1]["id"]

        restore_resp = self._restore_snapshot_api(self.owner, oldest_id, task_id=task["id"])
        self.assertEqual(restore_resp.status_code, status.HTTP_200_OK, restore_resp.content)
        restored = self._get_request(f"/api/tasks/{task['id']}/annotations", self.owner).json()
        self.assertEqual(len(restored["shapes"]), 1)
        self.assertAlmostEqual(restored["shapes"][0]["score"], 0.1, places=6)

        after_snaps = self._list_snapshots(self.owner, task_id=task["id"]).json()
        self.assertEqual(len(after_snaps), MAX_SNAPSHOTS_PER_TARGET)
        self.assertEqual(after_snaps[0]["id"], restore_resp.json()["backup_snapshot_id"])
        self.assertEqual(len(list_snapshots(task["id"])), MAX_SNAPSHOTS_PER_TARGET)

    def test_restore_failure_safety_backup_error_and_mid_restore_rollback(self):
        task, labels, jobs = self._create_two_job_task()
        job0, job1 = jobs[0], jobs[1]
        seed = self._build_rich_annotations(labels, [0, 2])
        self.assertEqual(
            self._put_request(f"/api/tasks/{task['id']}/annotations", self.owner, data=seed).status_code,
            status.HTTP_200_OK,
        )

        # Take a task snapshot and a job0 snapshot
        req_task = self._run_request(
            {"function": "test-openvino-omz-public-yolo-v3-tf", "task": task["id"], "cleanup": False}
        )
        self._delete_lambda_request(req_task["id"])
        req_job0 = self._run_request(
            {
                "function": "test-openvino-omz-public-yolo-v3-tf",
                "task": task["id"],
                "job": job0["id"],
                "cleanup": False,
            }
        )
        self._delete_lambda_request(req_job0["id"])

        task_snap_id = self._list_snapshots(self.owner, task_id=task["id"]).json()[0]["id"]
        job0_snap_id = self._list_snapshots(self.owner, job_id=job0["id"]).json()[0]["id"]

        # Edit current state so any unintended deletion/change is obvious
        current = self._build_rich_annotations(labels, [1, 3])
        self.assertEqual(
            self._put_request(
                f"/api/tasks/{task['id']}/annotations", self.owner, data=current
            ).status_code,
            status.HTTP_200_OK,
        )
        current_task_ann = self._get_request(
            f"/api/tasks/{task['id']}/annotations", self.owner
        ).json()
        current_job0_ann = self._get_request(
            f"/api/jobs/{job0['id']}/annotations", self.owner
        ).json()

        # 1. Pre-restore snapshot creation fails -> 500, DB unchanged
        with mock.patch(
            "cvat.apps.lambda_manager.snapshots.os.replace",
            side_effect=OSError("disk full"),
        ):
            fail_backup = self._restore_snapshot_api(self.owner, task_snap_id, task_id=task["id"])
            self.assertEqual(fail_backup.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

        self.assertEqual(
            _strip_ids(self._get_request(f"/api/tasks/{task['id']}/annotations", self.owner).json()),
            _strip_ids(current_task_ann),
        )
        self.assertIsNotNone(find_snapshot(task["id"], task_snap_id))

        # 2. Job restore fails halfway after _delete() -> rolled back, current job0 intact
        with mock.patch.object(
            JobAnnotation,
            "_save_shapes_to_db",
            side_effect=RuntimeError("halfway job db error"),
        ):
            fail_job = self._restore_snapshot_api(self.owner, job0_snap_id, job_id=job0["id"])
            self.assertEqual(fail_job.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

        self.assertEqual(
            _strip_ids(self._get_request(f"/api/jobs/{job0['id']}/annotations", self.owner).json()),
            _strip_ids(current_job0_ann),
        )
        self.assertIsNotNone(find_snapshot(task["id"], job0_snap_id, job0["id"]))

        # 3. Multi-job task restore fails on second job -> both jobs stay intact
        orig_put_job_data = dm.task.put_job_data
        call_count = 0

        def fail_on_second_job(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            if call_count == 2:
                raise RuntimeError("second job failed")
            return orig_put_job_data(*args, **kwargs)

        with mock.patch(
            "cvat.apps.lambda_manager.snapshots.dm.task.put_job_data",
            side_effect=fail_on_second_job,
        ):
            fail_task = self._restore_snapshot_api(self.owner, task_snap_id, task_id=task["id"])
            self.assertEqual(fail_task.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

        self.assertEqual(
            _strip_ids(self._get_request(f"/api/tasks/{task['id']}/annotations", self.owner).json()),
            _strip_ids(current_task_ann),
        )

    def test_restore_refused_with_409_while_autolabel_run_is_active(self):
        task, _, jobs = self._create_two_job_task()
        job0_id, job1_id = jobs[0]["id"], jobs[1]["id"]

        for req_payload in (
            {"function": "test-openvino-omz-public-yolo-v3-tf", "task": task["id"]},
            {"function": "test-openvino-omz-public-yolo-v3-tf", "task": task["id"], "job": job0_id},
            {"function": "test-openvino-omz-public-yolo-v3-tf", "task": task["id"], "job": job1_id},
        ):
            req = self._run_request(req_payload)
            self._delete_lambda_request(req["id"])

        task_snap = self._list_snapshots(self.owner, task_id=task["id"]).json()[0]["id"]
        job0_snap = self._list_snapshots(self.owner, job_id=job0_id).json()[0]["id"]
        job1_snap = self._list_snapshots(self.owner, job_id=job1_id).json()[0]["id"]

        set_rq_async_mode(is_async=True)
        self.addCleanup(set_rq_async_mode, is_async=False)

        # Active run on job 0 blocks job 0 and task restore (409), allows sibling job 1 (200)
        job0_run = self._post_request(
            f"{LAMBDA_ROOT_PATH}/requests",
            self.owner,
            data={"function": "test-openvino-omz-public-yolo-v3-tf", "task": task["id"], "job": job0_id},
        )
        self.assertEqual(job0_run.status_code, status.HTTP_200_OK)
        snaps_before = len(list_snapshots(task["id"]))

        r_job0 = self._restore_snapshot_api(self.owner, job0_snap, job_id=job0_id)
        self.assertEqual(r_job0.status_code, status.HTTP_409_CONFLICT)
        r_task = self._restore_snapshot_api(self.owner, task_snap, task_id=task["id"])
        self.assertEqual(r_task.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(len(list_snapshots(task["id"])), snaps_before)

        r_job1 = self._restore_snapshot_api(self.owner, job1_snap, job_id=job1_id)
        self.assertEqual(r_job1.status_code, status.HTTP_200_OK)
        self._delete_lambda_request(job0_run.data["id"], self.owner)

        # Active run on task blocks task and child job 0 restore (409)
        task_run = self._post_request(
            f"{LAMBDA_ROOT_PATH}/requests",
            self.owner,
            data={"function": "test-openvino-omz-public-yolo-v3-tf", "task": task["id"]},
        )
        self.assertEqual(task_run.status_code, status.HTTP_200_OK)
        self.assertEqual(
            self._restore_snapshot_api(self.owner, task_snap, task_id=task["id"]).status_code,
            status.HTTP_409_CONFLICT,
        )
        self.assertEqual(
            self._restore_snapshot_api(self.owner, job0_snap, job_id=job0_id).status_code,
            status.HTTP_409_CONFLICT,
        )
        self._delete_lambda_request(task_run.data["id"], self.owner)

        # Succeeds once active run is gone
        self.assertEqual(
            self._restore_snapshot_api(self.owner, task_snap, task_id=task["id"]).status_code,
            status.HTTP_200_OK,
        )

    def test_snapshot_security_traversal_cross_task_and_permissions(self):
        task_a, labels_a, jobs_a = self._create_two_job_task()
        task_b, _, _ = self._create_two_job_task()
        job_a0, job_a1 = jobs_a[0], jobs_a[1]

        self.assertEqual(
            self._patch_request(
                f"/api/jobs/{job_a0['id']}",
                self.admin,
                data={"assignee": self.job_assignee.id},
            ).status_code,
            status.HTTP_200_OK,
        )

        # Create task-level and job-level snapshots for Task A, and task-level snapshot for Task B
        for payload in (
            {"function": "test-openvino-omz-public-yolo-v3-tf", "task": task_a["id"]},
            {"function": "test-openvino-omz-public-yolo-v3-tf", "task": task_a["id"], "job": job_a0["id"]},
            {"function": "test-openvino-omz-public-yolo-v3-tf", "task": task_b["id"]},
        ):
            req = self._run_request(payload)
            self._delete_lambda_request(req["id"])

        snap_a = self._list_snapshots(self.owner, task_id=task_a["id"]).json()[0]["id"]
        snap_a_job0 = self._list_snapshots(self.owner, job_id=job_a0["id"]).json()[0]["id"]
        snap_b = self._list_snapshots(self.owner, task_id=task_b["id"]).json()[0]["id"]

        # 1. Direct lookup rejects traversal and malformed IDs
        for bad_id in (
            f"../{task_b['id']}/{snap_b}",
            "../../etc/passwd",
            f"..\\{task_b['id']}\\{snap_b}",
            f"{snap_a}.json.gz",
            f"{snap_a}\x00",
            "",
        ):
            with self.subTest(direct_bad_id=bad_id):
                with self.assertRaises(ValidationError):
                    find_snapshot(task_a["id"], bad_id)

        # 2. API rejects traversal, malformed IDs, cross-task IDs, and cross-job IDs
        task_a_before = self._get_request(
            f"/api/tasks/{task_a['id']}/annotations", self.owner
        ).json()
        for bad_id in ("..", "..evil", "foo..bar", f"..%5C{task_b['id']}%5C{snap_b}", f"{snap_a}.json.gz"):
            with self.subTest(api_bad_id=bad_id):
                resp = self._restore_snapshot_api(self.owner, bad_id, task_id=task_a["id"])
                self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

        self.assertEqual(
            self._restore_snapshot_api(self.owner, snap_b, task_id=task_a["id"]).status_code,
            status.HTTP_404_NOT_FOUND,
        )
        self.assertEqual(
            self._restore_snapshot_api(self.owner, snap_a_job0, job_id=job_a1["id"]).status_code,
            status.HTTP_404_NOT_FOUND,
        )
        self.assertEqual(
            self._restore_snapshot_api(self.owner, snap_a_job0, task_id=task_a["id"]).status_code,
            status.HTTP_404_NOT_FOUND,
        )
        self.assertEqual(
            self._restore_snapshot_api(
                self.owner, snap_a, task_id=task_b["id"], job_id=job_a0["id"]
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(self._list_snapshots(self.owner).status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            _strip_ids(
                self._get_request(f"/api/tasks/{task_a['id']}/annotations", self.owner).json()
            ),
            _strip_ids(task_a_before),
        )

        # 3. Permissions match UPDATE_ANNOTATIONS
        self.assertEqual(
            self._list_snapshots(None, task_id=task_a["id"]).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        self.assertEqual(
            self._restore_snapshot_api(None, snap_a, task_id=task_a["id"]).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        self.assertEqual(
            self._list_snapshots(self.user, task_id=task_a["id"]).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self._restore_snapshot_api(self.user, snap_a, task_id=task_a["id"]).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # job_assignee can list & restore assigned job 0, forbidden on parent task & sibling job 1
        self.assertEqual(
            self._list_snapshots(self.job_assignee, task_id=task_a["id"]).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self._list_snapshots(self.job_assignee, job_id=job_a1["id"]).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self._list_snapshots(self.job_assignee, job_id=job_a0["id"]).status_code,
            status.HTTP_200_OK,
        )
        self.assertEqual(
            self._restore_snapshot_api(self.job_assignee, snap_a_job0, job_id=job_a0["id"]).status_code,
            status.HTTP_200_OK,
        )

        # User with no privilege group cannot update annotations even when task assignee
        no_priv_user = User.objects.create_user(
            username="snap_no_priv", password="pw", email="snap_nopriv@example.com"
        )
        no_priv_user.groups.clear()
        self.assertEqual(
            self._patch_request(
                f"/api/tasks/{task_a['id']}",
                self.admin,
                data={"assignee_id": no_priv_user.id},
            ).status_code,
            status.HTTP_200_OK,
        )
        self.assertEqual(
            self._list_snapshots(no_priv_user, task_id=task_a["id"]).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self._restore_snapshot_api(no_priv_user, snap_a, task_id=task_a["id"]).status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_restore_with_real_session_login_and_csrf_enforcement(self):
        task, labels, _ = self._create_two_job_task()
        seed = self._build_rich_annotations(labels, [0, 1])
        self.assertEqual(
            self._put_request(f"/api/tasks/{task['id']}/annotations", self.owner, data=seed).status_code,
            status.HTTP_200_OK,
        )
        original = self._get_request(f"/api/tasks/{task['id']}/annotations", self.owner).json()

        req = self._run_request(
            {"function": "test-openvino-omz-public-yolo-v3-tf", "task": task["id"], "cleanup": True}
        )
        self._delete_lambda_request(req["id"])
        snap_id = self._list_snapshots(self.owner, task_id=task["id"]).json()[0]["id"]
        edited = self._get_request(f"/api/tasks/{task['id']}/annotations", self.owner).json()

        client = APIClient(enforce_csrf_checks=True)
        login_resp = client.post(
            "/api/auth/login",
            data={"username": self.owner.username, "password": "owner"},
            format="json",
        )
        self.assertEqual(login_resp.status_code, status.HTTP_200_OK, login_resp.content)
        csrf_token = client.cookies[settings.CSRF_COOKIE_NAME].value
        self.assertTrue(csrf_token)

        restore_url = f"{SNAPSHOTS_PATH}/{snap_id}/restore"

        # Without CSRF token -> 403 and annotations remain untouched
        no_csrf = client.post(restore_url, data={"task": task["id"]}, format="json")
        self.assertEqual(no_csrf.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(
            _strip_ids(self._get_request(f"/api/tasks/{task['id']}/annotations", self.owner).json()),
            _strip_ids(edited),
        )

        # With CSRF token -> 200 and annotations restored
        with_csrf = client.post(
            restore_url,
            data={"task": task["id"]},
            format="json",
            headers={"X-CSRFToken": csrf_token},
        )
        self.assertEqual(with_csrf.status_code, status.HTTP_200_OK, with_csrf.content)
        self.assertEqual(
            _strip_ids(self._get_request(f"/api/tasks/{task['id']}/annotations", self.owner).json()),
            _strip_ids(original),
        )
