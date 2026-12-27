# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import gzip
import json
import os
import re
import tempfile
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from django.conf import settings

import cvat.apps.dataset_manager as dm
from cvat.apps.engine.serializers import LabeledDataSerializer

BACKUP_DIR_NAME = "autolabel_backups"
MAX_SNAPSHOTS_PER_TARGET = 5
_SNAPSHOT_FILENAME_RE = re.compile(
    r"^(?:all|[0-9]+)-([0-9]{8}T[0-9]{6}[0-9]{6}Z)(?:-([0-9]+))?\.json\.gz$"
)
_UNSET = object()


def _validate_non_negative_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a non-negative integer, got {value!r}")
    return value


def get_backups_root() -> Path:
    """Return the root directory for auto-annotation snapshots under DATA_ROOT."""
    return Path(settings.DATA_ROOT) / BACKUP_DIR_NAME


def _get_target_dir(task_id: int) -> Path:
    valid_task_id = _validate_non_negative_int(task_id, "task_id")
    return get_backups_root() / str(valid_task_id)


def _get_target_prefix(job_id: int | None) -> str:
    if job_id is None:
        return "all"
    return str(_validate_non_negative_int(job_id, "job_id"))


def _ensure_under_backups_root(path: Path | str) -> Path:
    root = get_backups_root().resolve()
    resolved = Path(path).resolve()
    if not resolved.is_relative_to(root):
        raise ValueError("Snapshot path is outside autolabel backups directory")
    return resolved


def _parse_snapshot_sort_key(path: Path) -> tuple[str, int] | None:
    match = _SNAPSHOT_FILENAME_RE.fullmatch(path.name)
    if match is None:
        return None
    return (match.group(1), int(match.group(2) or 0))


def _build_snapshot_path(task_dir: Path, prefix: str, now: datetime) -> Path:
    ts = now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    candidate = task_dir / f"{prefix}-{ts}.json.gz"
    counter = 1
    while candidate.exists():
        candidate = task_dir / f"{prefix}-{ts}-{counter}.json.gz"
        counter += 1
    return candidate


def _prune_snapshots(task_dir: Path, prefix: str, *, keep: int = MAX_SNAPSHOTS_PER_TARGET) -> None:
    keep = _validate_non_negative_int(keep, "keep")
    matching: list[tuple[tuple[str, int], Path]] = []
    prefix_head = f"{prefix}-"

    for entry in task_dir.iterdir():
        if not entry.is_file() or not entry.name.startswith(prefix_head):
            continue
        sort_key = _parse_snapshot_sort_key(entry)
        if sort_key is not None:
            matching.append((sort_key, entry))

    matching.sort(key=lambda item: item[0], reverse=True)
    for _, stale_path in matching[keep:]:
        stale_path.unlink(missing_ok=True)


def _strip_annotation_ids(data: dict[str, Any]) -> dict[str, Any]:
    """Recursively remove database primary keys so annotations can be recreated."""
    cleaned = deepcopy(data)

    def strip_shape(shape: dict[str, Any]) -> None:
        shape.pop("id", None)
        for element in shape.get("elements") or ():
            strip_shape(element)

    def strip_track(track: dict[str, Any]) -> None:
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


def create_snapshot(
    task_id: int,
    job_id: int | None = None,
    *,
    keep: int = MAX_SNAPSHOTS_PER_TARGET,
) -> Path:
    """Capture current task or job annotations into a gzipped JSON file under DATA_ROOT."""
    valid_task_id = _validate_non_negative_int(task_id, "task_id")
    if job_id is not None:
        valid_job_id = _validate_non_negative_int(job_id, "job_id")
        annotations = dm.task.get_job_data(valid_job_id)
    else:
        valid_job_id = None
        annotations = dm.task.get_task_data(valid_task_id)

    task_dir = _get_target_dir(valid_task_id)
    task_dir.mkdir(parents=True, exist_ok=True)
    prefix = _get_target_prefix(valid_job_id)
    now = datetime.now(timezone.utc)
    target_path = _build_snapshot_path(task_dir, prefix, now)

    payload = {
        "schema_version": 1,
        "task_id": valid_task_id,
        "job_id": valid_job_id,
        "created_at": now.isoformat(),
        "annotations": annotations,
    }
    encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=task_dir,
            prefix=f".{prefix}-",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            with gzip.GzipFile(fileobj=tmp_file, mode="wb") as gz_file:
                gz_file.write(encoded)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.replace(tmp_path, target_path)
    except Exception:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise

    _prune_snapshots(task_dir, prefix, keep=keep)
    return target_path


def list_snapshots(task_id: int, job_id: int | None = None) -> list[Path]:
    """Return existing snapshot paths for a task or job, sorted newest first."""
    task_dir = _get_target_dir(task_id)
    if not task_dir.exists():
        return []

    prefix_head = f"{_get_target_prefix(job_id)}-"
    matching: list[tuple[tuple[str, int], Path]] = []
    for entry in task_dir.iterdir():
        if not entry.is_file() or not entry.name.startswith(prefix_head):
            continue
        sort_key = _parse_snapshot_sort_key(entry)
        if sort_key is not None:
            matching.append((sort_key, entry))

    matching.sort(key=lambda item: item[0], reverse=True)
    return [entry for _, entry in matching]


def load_snapshot(snapshot_path: Path | str) -> dict[str, Any]:
    """Load and validate an auto-annotation snapshot file."""
    resolved = _ensure_under_backups_root(snapshot_path)
    with gzip.open(resolved, "rt", encoding="utf-8") as gz_file:
        payload = json.load(gz_file)

    if not isinstance(payload, dict) or not isinstance(payload.get("annotations"), dict):
        raise ValueError(f"Invalid autolabel snapshot format: {resolved}")

    return payload


def restore_snapshot(
    snapshot_path: Path | str,
    *,
    task_id: int | None = None,
    job_id: int | None | object = _UNSET,
) -> dict[str, Any]:
    """Restore annotations from a snapshot back into its task or job."""
    payload = load_snapshot(snapshot_path)
    snap_task_id = payload.get("task_id")
    snap_job_id = payload.get("job_id")

    if snap_task_id is not None:
        _validate_non_negative_int(snap_task_id, "snapshot task_id")
    if snap_job_id is not None:
        _validate_non_negative_int(snap_job_id, "snapshot job_id")

    if task_id is not None:
        valid_task_id = _validate_non_negative_int(task_id, "task_id")
        if snap_task_id is not None and snap_task_id != valid_task_id:
            raise ValueError(
                f"Snapshot belongs to task #{snap_task_id}, cannot restore to task #{valid_task_id}"
            )
        target_task_id = valid_task_id
    else:
        if snap_task_id is None:
            raise ValueError("Snapshot does not contain a task_id")
        target_task_id = snap_task_id

    if job_id is _UNSET:
        target_job_id = snap_job_id
    else:
        if job_id is not None:
            _validate_non_negative_int(job_id, "job_id")
        if snap_job_id != job_id:
            raise ValueError(
                f"Snapshot belongs to job #{snap_job_id}, cannot restore to job #{job_id}"
            )
        target_job_id = job_id

    cleaned = _strip_annotation_ids(payload["annotations"])
    serializer = LabeledDataSerializer(
        data=cleaned,
        context={"annotation_action": dm.task.PatchAction.CREATE},
    )
    serializer.is_valid(raise_exception=True)

    if target_job_id is not None:
        return dm.task.put_job_data(target_job_id, serializer.validated_data)

    return dm.task.put_task_data(target_task_id, serializer.validated_data)
