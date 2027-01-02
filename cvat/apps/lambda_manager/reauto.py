# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

"""Rules for running auto annotation again on images that already have labels.

They are the same as in the editor: cvat-core/src/reauto-merge.ts
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Sequence
from typing import Any

from django.db import models, transaction

import cvat.apps.dataset_manager as dm
from cvat.apps.dataset_manager.task import PatchAction
from cvat.apps.engine.models import Job, SourceType

DUPLICATE_IOU = 0.7

Box = tuple[float, float, float, float]


class ExistingLabelsMode(models.TextChoices):
    REPLACE_AUTO = "replace_auto"
    ADD_MISSING = "add_missing"
    REPLACE_ALL = "replace_all"


def _box_of_points(points: Sequence[float]) -> Box | None:
    if len(points) < 2:
        return None
    return min(points[::2]), min(points[1::2]), max(points[::2]), max(points[1::2])


def _rotate_box(box: Box, angle: float) -> Box:
    if not angle:
        return box
    xtl, ytl, xbr, ybr = box
    cx, cy = (xtl + xbr) / 2, (ytl + ybr) / 2
    cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    corners = []
    for x, y in ((xtl, ytl), (xbr, ytl), (xbr, ybr), (xtl, ybr)):
        corners.append(cx + (x - cx) * cos - (y - cy) * sin)
        corners.append(cy + (x - cx) * sin + (y - cy) * cos)
    return _box_of_points(corners)


def get_bounding_box(shape: dict[str, Any]) -> Box | None:
    shape_type = str(shape["type"])
    points = shape.get("points") or []
    if shape_type == "mask":
        if len(points) < 4:
            return None
        left, top, right, bottom = points[-4:]
        return left, top, right + 1, bottom + 1
    if shape_type == "ellipse":
        # center x, center y, right x, top y
        cx, cy, right_x, top_y = points
        rx, ry = abs(right_x - cx), abs(cy - top_y)
        return _rotate_box((cx - rx, cy - ry, cx + rx, cy + ry), shape.get("rotation") or 0)
    if shape_type == "skeleton":
        elements = shape.get("elements") or []
        visible = [element for element in elements if not element.get("outside")]
        return _box_of_points(
            [value for element in visible or elements for value in element.get("points") or []]
        )
    box = _box_of_points(points)
    return box and _rotate_box(box, shape.get("rotation") or 0)


def compute_iou(first: Box, second: Box) -> float:
    width = min(first[2], second[2]) - max(first[0], second[0])
    height = min(first[3], second[3]) - max(first[1], second[1])
    if width <= 0 or height <= 0:
        return 0
    intersection = width * height
    areas = [(box[2] - box[0]) * (box[3] - box[1]) for box in (first, second)]
    return intersection / (sum(areas) - intersection)


def _is_in_region(shape: dict[str, Any], region: Sequence[float] | None) -> bool:
    if not region:
        return True
    box = get_bounding_box(shape)
    if not box:
        return False
    x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return region[0] <= x <= region[2] and region[1] <= y <= region[3]


class ReautoCollector:
    """Merges the results of every processed frame into the labels that the job has at that moment.

    Frames that were not processed (failed, cancelled) keep their labels. Tracks are never changed.
    """

    def __init__(self, job: Job, mode: str, roi: Sequence[float] | None = None) -> None:
        self._job = job
        self._mode = mode
        self._roi = roi
        self._reset()

    def _reset(self) -> None:
        self._frames: list[int] = []
        self._tags: list[dict] = []
        self._shapes: list[dict] = []

    def start_frame(self, frame: int) -> None:
        self._frames.append(frame)

    def add(self, data: dict) -> None:
        assert not data["tracks"]
        if not self._roi:  # tags of a region say nothing about the image
            self._tags += data["tags"]
        self._shapes += data["shapes"]

    def _is_replaced(self, source: str) -> bool:
        return self._mode == ExistingLabelsMode.REPLACE_ALL or (
            self._mode == ExistingLabelsMode.REPLACE_AUTO and source == SourceType.AUTO.value
        )

    def _read_shapes(self) -> Iterable[dict[str, Any]]:
        fields = ("id", "frame", "label_id", "source", "type", "points", "rotation", "outside")
        shapes = list(
            self._job.labeledshape_set.filter(frame__in=self._frames, parent=None).values(*fields)
        )
        elements = defaultdict(list)
        skeletons = [shape["id"] for shape in shapes if str(shape["type"]) == "skeleton"]
        if skeletons:
            for element in self._job.labeledshape_set.filter(parent_id__in=skeletons).values(
                "parent_id", "points", "outside"
            ):
                elements[element["parent_id"]].append(element)
        for shape in shapes:
            shape["elements"] = elements[shape["id"]]
        return shapes

    def submit(self) -> None:
        if not self._frames:
            return

        with transaction.atomic():
            removed: dict[str, list] = {"tags": [], "shapes": [], "tracks": [], "intervals": []}
            kept_tags = set()
            kept_boxes = defaultdict(list)

            tags = self._job.labeledimage_set.filter(frame__in=self._frames)
            for tag in tags.values("id", "frame", "label_id", "source"):
                if not self._roi and self._is_replaced(tag["source"]):
                    removed["tags"].append(tag)
                else:
                    kept_tags.add((tag["frame"], tag["label_id"]))

            for shape in self._read_shapes():
                if self._is_replaced(shape["source"]) and _is_in_region(shape, self._roi):
                    removed["shapes"].append(shape)
                elif box := get_bounding_box(shape):
                    kept_boxes[shape["frame"], shape["label_id"]].append(box)

            # A kept object, for example one corrected by a person, must not get a copy on top
            def is_duplicate(shape: dict) -> bool:
                box = get_bounding_box(shape)
                return box is not None and any(
                    compute_iou(box, kept) >= DUPLICATE_IOU
                    for kept in kept_boxes[shape["frame"], shape["label_id"]]
                )

            created = {
                "version": 0,
                "tags": [t for t in self._tags if (t["frame"], t["label_id"]) not in kept_tags],
                "shapes": [shape for shape in self._shapes if not is_duplicate(shape)],
                "tracks": [],
                "intervals": [],
            }

            if removed["tags"] or removed["shapes"]:
                dm.task.patch_job_data(self._job.id, removed, PatchAction.DELETE)
            if created["tags"] or created["shapes"]:
                dm.task.patch_job_data(self._job.id, created, PatchAction.CREATE)

        self._reset()
