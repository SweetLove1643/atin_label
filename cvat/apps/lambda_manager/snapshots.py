# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import tempfile
from collections.abc import Sequence
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from rest_framework import status

import cvat.apps.dataset_manager as dm
from cvat.apps.engine.log import ServerLogManager
from cvat.apps.engine.serializers import LabeledDataSerializer

slogger = ServerLogManager(__name__)

BACKUP_DIR_NAME = "autolabel_backups"
MAX_SNAPSHOTS_PER_TARGET = 5
_SNAPSHOT_FILENAME_RE = re.compile(
    r"^(?:all|[0-9]+)-([0-9]{8}T[0-9]{6}[0-9]{6}Z)(?:-([0-9]+))?\.json\.gz$"
)
_SNAPSHOT_ID_RE = re.compile(r"^(?:all|[0-9]+)-[0-9]{8}T[0-9]{6}[0-9]{6}Z(?:-[0-9]+)?$")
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


def snapshot_id_from_path(path: Path) -> str:
    """Return the external snapshot identifier corresponding to a snapshot file."""
    return path.name.removesuffix(".json.gz")


def validate_snapshot_id(snapshot_id: Any) -> str:
    """Validate that a snapshot identifier matches the strict <target>-<timestamp> format."""
    if not isinstance(snapshot_id, str) or not _SNAPSHOT_ID_RE.fullmatch(snapshot_id):
        raise ValidationError("Invalid snapshot id", code=status.HTTP_400_BAD_REQUEST)
    return snapshot_id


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


def _write_snapshot_payload(target_path: Path, payload: dict[str, Any], *, tmp_prefix: str) -> None:
    encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=target_path.parent,
            prefix=tmp_prefix,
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


def _prune_snapshots(
    task_dir: Path,
    prefix: str,
    *,
    keep: int = MAX_SNAPSHOTS_PER_TARGET,
    protect_paths: Sequence[Path] = (),
) -> None:
    keep = _validate_non_negative_int(keep, "keep")
    if not task_dir.exists():
        return
    protected = {Path(path).resolve() for path in protect_paths}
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
        if stale_path.resolve() in protected:
            continue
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


def _fetch_annotations(task_id: int, job_id: int | None) -> dict[str, Any]:
    valid_task_id = _validate_non_negative_int(task_id, "task_id")
    if job_id is not None:
        valid_job_id = _validate_non_negative_int(job_id, "job_id")
        return dm.task.get_job_data(valid_job_id)
    return dm.task.get_task_data(valid_task_id)


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _canonicalize_scalar_or_seq(value: Any) -> Any:
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        num = float(value)
        return 0.0 if num == 0.0 else num
    if isinstance(value, (list, tuple)):
        return [_canonicalize_scalar_or_seq(item) for item in value]
    if isinstance(value, dict):
        return {str(k): _canonicalize_scalar_or_seq(v) for k, v in value.items()}
    return value


def _canonicalize_attributes(attributes: Sequence[dict[str, Any]] | None) -> list[dict[str, Any]]:
    normalized = [
        {
            "spec_id": int(attr["spec_id"]),
            "value": str(attr["value"]),
        }
        for attr in (attributes or ())
    ]
    normalized.sort(key=lambda item: (item["spec_id"], item["value"]))
    return normalized


def _canonicalize_shape(shape: dict[str, Any]) -> dict[str, Any]:
    result = {
        k: _canonicalize_scalar_or_seq(v)
        for k, v in shape.items()
        if k not in ("id", "attributes", "elements", "group")
    }
    result["group"] = int(shape.get("group") or 0)
    result["attributes"] = _canonicalize_attributes(shape.get("attributes"))
    elements = [_canonicalize_shape(element) for element in (shape.get("elements") or ())]
    elements.sort(key=_canonical_json)
    result["elements"] = elements
    return result


def _canonicalize_tracked_shape(tracked_shape: dict[str, Any]) -> dict[str, Any]:
    result = {
        k: _canonicalize_scalar_or_seq(v)
        for k, v in tracked_shape.items()
        if k not in ("id", "attributes")
    }
    result["attributes"] = _canonicalize_attributes(tracked_shape.get("attributes"))
    return result


def _canonicalize_track(track: dict[str, Any]) -> dict[str, Any]:
    result = {
        k: _canonicalize_scalar_or_seq(v)
        for k, v in track.items()
        if k not in ("id", "attributes", "shapes", "elements", "group")
    }
    result["group"] = int(track.get("group") or 0)
    result["attributes"] = _canonicalize_attributes(track.get("attributes"))

    shapes = [_canonicalize_tracked_shape(s) for s in (track.get("shapes") or ())]
    shapes.sort(key=lambda s: (int(s["frame"]), _canonical_json(s)))
    result["shapes"] = shapes

    elements = [_canonicalize_track(element) for element in (track.get("elements") or ())]
    elements.sort(key=_canonical_json)
    result["elements"] = elements
    return result


def _canonicalize_tag_or_interval(item: dict[str, Any]) -> dict[str, Any]:
    result = {
        k: _canonicalize_scalar_or_seq(v)
        for k, v in item.items()
        if k not in ("id", "attributes", "group")
    }
    result["group"] = int(item.get("group") or 0)
    result["attributes"] = _canonicalize_attributes(item.get("attributes"))
    return result


def compute_annotations_digest(data: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 digest of annotations ignoring DB IDs and row order."""
    stripped = _strip_annotation_ids(data)
    tags = [_canonicalize_tag_or_interval(t) for t in (stripped.get("tags") or ())]
    shapes = [_canonicalize_shape(s) for s in (stripped.get("shapes") or ())]
    tracks = [_canonicalize_track(tr) for tr in (stripped.get("tracks") or ())]
    intervals = [_canonicalize_tag_or_interval(iv) for iv in (stripped.get("intervals") or ())]

    tags.sort(key=_canonical_json)
    shapes.sort(key=_canonical_json)
    tracks.sort(key=_canonical_json)
    intervals.sort(key=_canonical_json)

    canonical = {
        "tags": tags,
        "shapes": shapes,
        "tracks": tracks,
        "intervals": intervals,
    }
    return hashlib.sha256(_canonical_json(canonical).encode("utf-8")).hexdigest()


def count_annotations(data: dict[str, Any]) -> dict[str, int]:
    """Return top-level annotation counts for summary responses."""
    return {
        "shapes": len(data.get("shapes") or ()),
        "tags": len(data.get("tags") or ()),
        "tracks": len(data.get("tracks") or ()),
        "intervals": len(data.get("intervals") or ()),
    }


def has_annotations_changed_since_snapshot(
    payload: dict[str, Any], current_annotations: dict[str, Any]
) -> bool:
    """Return True if current annotations differ from the post-run state (or pre-run fallback)."""
    current_digest = compute_annotations_digest(current_annotations)
    post_run_digest = payload.get("post_run_digest")
    if isinstance(post_run_digest, str):
        return current_digest != post_run_digest
    return current_digest != compute_annotations_digest(payload["annotations"])


def create_snapshot(
    task_id: int,
    job_id: int | None = None,
    *,
    keep: int = MAX_SNAPSHOTS_PER_TARGET,
    function_id: str | None = None,
    reason: str = "autolabel",
    protect_paths: Sequence[Path] = (),
) -> Path:
    """Capture current task or job annotations into a gzipped JSON file under DATA_ROOT."""
    valid_task_id = _validate_non_negative_int(task_id, "task_id")
    valid_job_id = _validate_non_negative_int(job_id, "job_id") if job_id is not None else None
    annotations = _fetch_annotations(valid_task_id, valid_job_id)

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
        "function_id": function_id,
        "reason": reason,
        "annotations": annotations,
    }
    _write_snapshot_payload(target_path, payload, tmp_prefix=f".{prefix}-")
    _prune_snapshots(task_dir, prefix, keep=keep, protect_paths=protect_paths)
    return target_path


def record_snapshot_post_run(
    snapshot_path: Path | str,
    *,
    task_id: int,
    job_id: int | None = None,
    annotations: dict[str, Any] | None = None,
) -> str:
    """Record the post-run annotation digest and completion time on an existing snapshot."""
    resolved = _ensure_under_backups_root(snapshot_path)
    payload = load_snapshot(resolved)
    current_annotations = (
        annotations if annotations is not None else _fetch_annotations(task_id, job_id)
    )
    digest = compute_annotations_digest(current_annotations)
    payload["post_run_digest"] = digest
    payload["run_finished_at"] = datetime.now(timezone.utc).isoformat()
    prefix = _get_target_prefix(job_id)
    _write_snapshot_payload(resolved, payload, tmp_prefix=f".{prefix}-")
    return digest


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


def find_snapshot(task_id: int, snapshot_id: str, job_id: int | None = None) -> Path | None:
    """Look up a validated snapshot id strictly within the listed snapshots for task/job."""
    valid_id = validate_snapshot_id(snapshot_id)
    for path in list_snapshots(task_id, job_id):
        if snapshot_id_from_path(path) == valid_id:
            return path
    return None


def list_snapshot_summaries(task_id: int, job_id: int | None = None) -> list[dict[str, Any]]:
    """Return metadata summaries for all valid snapshots of a task or job, newest first."""
    paths = list_snapshots(task_id, job_id)
    if not paths:
        return []

    current_annotations = _fetch_annotations(task_id, job_id)
    summaries: list[dict[str, Any]] = []
    for path in paths:
        try:
            payload = load_snapshot(path)
        except (OSError, ValueError, json.JSONDecodeError):
            slogger.glob.warning("Skipping unreadable autolabel snapshot %s", path, exc_info=True)
            continue

        summaries.append(
            {
                "id": snapshot_id_from_path(path),
                "task_id": payload.get("task_id", task_id),
                "job_id": payload.get("job_id", job_id),
                "created_at": payload.get("created_at"),
                "run_finished_at": payload.get("run_finished_at"),
                "function_id": payload.get("function_id"),
                "reason": payload.get("reason") or "autolabel",
                "annotations_changed": has_annotations_changed_since_snapshot(
                    payload, current_annotations
                ),
                "counts": count_annotations(payload["annotations"]),
            }
        )
    return summaries


def load_snapshot(snapshot_path: Path | str) -> dict[str, Any]:
    """Load and validate an auto-annotation snapshot file."""
    resolved = _ensure_under_backups_root(snapshot_path)
    with gzip.open(resolved, "rt", encoding="utf-8") as gz_file:
        payload = json.load(gz_file)

    if not isinstance(payload, dict) or not isinstance(payload.get("annotations"), dict):
        raise ValueError(f"Invalid autolabel snapshot format: {resolved}")

    return payload


def _restore_payload(
    payload: dict[str, Any],
    *,
    task_id: int | None = None,
    job_id: int | None | object = _UNSET,
) -> dict[str, Any]:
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

    with transaction.atomic():
        if target_job_id is not None:
            return dm.task.put_job_data(target_job_id, serializer.validated_data)

        return dm.task.put_task_data(target_task_id, serializer.validated_data)


def restore_snapshot(
    snapshot_path: Path | str,
    *,
    task_id: int | None = None,
    job_id: int | None | object = _UNSET,
) -> dict[str, Any]:
    """Restore annotations from a snapshot back into its task or job."""
    payload = load_snapshot(snapshot_path)
    return _restore_payload(payload, task_id=task_id, job_id=job_id)


def safe_restore_snapshot(
    snapshot_path: Path,
    *,
    task_id: int,
    job_id: int | None = None,
) -> dict[str, Any]:
    """Backup current annotations, atomically restore target snapshot, and report changes."""
    resolved_target = _ensure_under_backups_root(snapshot_path)
    backup_path = create_snapshot(
        task_id,
        job_id,
        reason="pre_restore",
        protect_paths=(resolved_target,),
    )
    target_payload = load_snapshot(resolved_target)
    backup_payload = load_snapshot(backup_path)
    annotations_changed = has_annotations_changed_since_snapshot(
        target_payload, backup_payload["annotations"]
    )

    restored_data = _restore_payload(target_payload, task_id=task_id, job_id=job_id)

    try:
        record_snapshot_post_run(backup_path, task_id=task_id, job_id=job_id)
    except Exception:
        slogger.glob.warning(
            "Failed to record post-restore digest on backup snapshot %s",
            backup_path,
            exc_info=True,
        )

    _prune_snapshots(
        _get_target_dir(task_id),
        _get_target_prefix(job_id),
        keep=MAX_SNAPSHOTS_PER_TARGET,
    )

    return {
        "restored_snapshot_id": snapshot_id_from_path(resolved_target),
        "backup_snapshot_id": snapshot_id_from_path(backup_path),
        "task_id": task_id,
        "job_id": job_id,
        "annotations_changed": annotations_changed,
        "counts": count_annotations(restored_data),
    }
