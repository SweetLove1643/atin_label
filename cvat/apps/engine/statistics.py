# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import hashlib
import itertools
import json
import re
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from django.conf import settings
from django.core.cache import caches
from django.db import connection
from django.db.models import (
    Avg,
    Case,
    CharField,
    Count,
    Exists,
    F,
    FloatField,
    Func,
    Max,
    OuterRef,
    Q,
    QuerySet,
    TextField,
    Value,
    When,
)
from django.db.models.functions import Abs, Cast, Concat, Length, StrIndex, Substr
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.response import Response

from cvat.apps.engine import models
from cvat.apps.engine.types import ExtendedRequest

CACHE_TTL_SECONDS = 3600
CACHE_KEY_PREFIX = "stats:v1"

BOX_AREA_SMALL_MAX = 1024
BOX_AREA_MEDIUM_MAX = 9216
SCORE_BUCKET_COUNT = 10

_MAX_INLINE_DELETED_FRAMES = 500
_MAX_INLINE_TRACK_INTERVALS = 200
_ITERATOR_CHUNK_SIZE = 2000

EMPTY_SUMMARY: dict[str, int] = {
    "total_frames": 0,
    "annotated_frames": 0,
    "jobs_completed": 0,
    "jobs_total": 0,
}

_ALL_SHAPE_TYPES: tuple[str, ...] = tuple(st.value for st in models.ShapeType)
_ALL_SOURCE_TYPES: tuple[str, ...] = tuple(st.value for st in models.SourceType)
_ALL_STAGE_CHOICES: tuple[str, ...] = tuple(sc.value for sc in models.StageChoice)
_ALL_STATE_CHOICES: tuple[str, ...] = tuple(sc.value for sc in models.StateChoice)


# ---------------------------------------------------------------------------
# Serializers (API & OpenAPI schema)
# ---------------------------------------------------------------------------


class ResourceStatisticsSummarySerializer(serializers.Serializer):
    total_frames = serializers.IntegerField(min_value=0)
    annotated_frames = serializers.IntegerField(min_value=0)
    jobs_completed = serializers.IntegerField(min_value=0)
    jobs_total = serializers.IntegerField(min_value=0)


class ResourceStatisticsQuerySerializer(serializers.Serializer):
    include_ground_truth = serializers.BooleanField(
        required=False,
        default=False,
        help_text="Include Ground Truth jobs in project/task statistics.",
    )
    include_replicas = serializers.BooleanField(
        required=False,
        default=False,
        help_text="Include consensus replica jobs in project/task statistics.",
    )


class StatisticsResolutionSerializer(serializers.Serializer):
    width = serializers.IntegerField(min_value=0)
    height = serializers.IntegerField(min_value=0)
    count = serializers.IntegerField(min_value=0)


class StatisticsDataSerializer(serializers.Serializer):
    total_frames = serializers.IntegerField(min_value=0)
    annotated_frames = serializers.IntegerField(min_value=0)
    empty_frames = serializers.IntegerField(min_value=0)
    deleted_frames = serializers.IntegerField(min_value=0)
    resolutions = StatisticsResolutionSerializer(many=True)


class StatisticsLabelCountSerializer(serializers.Serializer):
    label_id = serializers.IntegerField()
    label_name = serializers.CharField()
    color = serializers.CharField(allow_blank=True)
    shapes = serializers.IntegerField(min_value=0)
    tags = serializers.IntegerField(min_value=0)
    tracks = serializers.IntegerField(min_value=0)
    keyframes = serializers.IntegerField(min_value=0)
    total = serializers.IntegerField(min_value=0)


class StatisticsObjectsSerializer(serializers.Serializer):
    total = serializers.IntegerField(min_value=0)
    shapes = serializers.IntegerField(min_value=0)
    tags = serializers.IntegerField(min_value=0)
    tracks = serializers.IntegerField(min_value=0)
    keyframes = serializers.IntegerField(min_value=0)
    average_per_frame = serializers.FloatField(min_value=0.0)
    average_per_annotated_frame = serializers.FloatField(min_value=0.0)
    by_label = StatisticsLabelCountSerializer(many=True)
    by_type = serializers.DictField(child=serializers.IntegerField(min_value=0))


class StatisticsScoreBucketSerializer(serializers.Serializer):
    range_start = serializers.FloatField()
    range_end = serializers.FloatField()
    count = serializers.IntegerField(min_value=0)


class StatisticsAIQualitySerializer(serializers.Serializer):
    auto_count = serializers.IntegerField(min_value=0)
    semi_auto_count = serializers.IntegerField(min_value=0)
    edited_rate = serializers.FloatField(allow_null=True, min_value=0.0, max_value=1.0)
    average_score = serializers.FloatField(allow_null=True)
    score_distribution = StatisticsScoreBucketSerializer(many=True)


class StatisticsAssigneeProgressSerializer(serializers.Serializer):
    user_id = serializers.IntegerField(allow_null=True)
    username = serializers.CharField(allow_null=True)
    jobs_total = serializers.IntegerField(min_value=0)
    jobs_completed = serializers.IntegerField(min_value=0)
    by_state = serializers.DictField(child=serializers.IntegerField(min_value=0))


class StatisticsProgressSerializer(serializers.Serializer):
    jobs_total = serializers.IntegerField(min_value=0)
    jobs_completed = serializers.IntegerField(min_value=0)
    by_stage = serializers.DictField(child=serializers.IntegerField(min_value=0))
    by_state = serializers.DictField(child=serializers.IntegerField(min_value=0))
    by_assignee = StatisticsAssigneeProgressSerializer(many=True)
    open_issues = serializers.IntegerField(min_value=0)
    resolved_issues = serializers.IntegerField(min_value=0)


class StatisticsSizeThresholdsSerializer(serializers.Serializer):
    small_max = serializers.IntegerField(min_value=0)
    medium_max = serializers.IntegerField(min_value=0)


class StatisticsSizesSerializer(serializers.Serializer):
    small = serializers.IntegerField(min_value=0)
    medium = serializers.IntegerField(min_value=0)
    large = serializers.IntegerField(min_value=0)
    thresholds = StatisticsSizeThresholdsSerializer()


class ResourceStatisticsSerializer(serializers.Serializer):
    scope = serializers.ChoiceField(choices=["project", "task", "job"])
    object_id = serializers.IntegerField()
    computed_at = serializers.DateTimeField()
    included_job_types = serializers.ListField(
        child=serializers.ChoiceField(choices=models.JobType.choices())
    )
    data = StatisticsDataSerializer()
    objects = StatisticsObjectsSerializer()
    sources = serializers.DictField(child=serializers.IntegerField(min_value=0))
    ai_quality = StatisticsAIQualitySerializer()
    progress = StatisticsProgressSerializer()
    sizes = StatisticsSizesSerializer()


# ---------------------------------------------------------------------------
# Internal helpers & data structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _TaskFrameScope:
    task_id: int
    data_id: int | None
    size: int
    start_frame: int
    step: int
    deleted_frames: frozenset[int]
    video_resolution: tuple[int, int] | None


@dataclass(frozen=True)
class _StatsScope:
    scope: str
    object_id: int
    included_job_types: list[str]
    jobs_qs: QuerySet[models.Job]
    labels_qs: QuerySet[models.Label]
    total_frames: int
    deleted_frames_count: int
    task_deleted_frames: dict[int, frozenset[int]]
    any_deleted_frames: bool
    single_deleted_frames: frozenset[int] | None
    job_segment: models.Segment | None
    job_segment_rel_frames: frozenset[int] | None
    resolutions: list[dict[str, int]]


def _parse_deleted_frames(raw_value: Any) -> list[int]:
    if not raw_value:
        return []
    if isinstance(raw_value, str):
        return [int(part) for part in raw_value.split(",") if part]
    return [int(item) for item in raw_value]


def _get_frame_step_from_filter(frame_filter: str) -> int:
    if not frame_filter:
        return 1
    # Matches Data.get_frame_step()

    match = re.search(r"step\s*=\s*([1-9]\d*)", frame_filter)
    return int(match.group(1)) if match else 1


def _normalize_source(value: str | None) -> str:
    if not value:
        return models.SourceType.MANUAL.value
    return value


def _exclude_deleted_frames(
    queryset: QuerySet,
    *,
    data_deleted_field: str,
    any_deleted_frames: bool,
    single_deleted_frames: frozenset[int] | None,
) -> QuerySet:
    """
    Exclude rows whose `frame` lies in the owning task's deleted_frames using SQL only.
    Uses a direct `NOT IN` when a single small set is known, and falls back to a portable
    comma-delimited substring check (`StrIndex`) for multi-task or large sets.
    """
    if not any_deleted_frames:
        return queryset

    if single_deleted_frames is not None:
        if not single_deleted_frames:
            return queryset
        if len(single_deleted_frames) <= _MAX_INLINE_DELETED_FRAMES:
            return queryset.exclude(frame__in=single_deleted_frames)

    haystack = Concat(
        Value(","),
        Cast(F(data_deleted_field), output_field=TextField()),
        Value(","),
        output_field=TextField(),
    )
    needle = Concat(
        Value(","),
        Cast(F("frame"), output_field=CharField()),
        Value(","),
        output_field=TextField(),
    )
    return queryset.annotate(_del_pos=StrIndex(haystack, needle)).filter(
        Q(**{data_deleted_field: ""}) | Q(_del_pos=0)
    )


def _merge_intervals(intervals: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    sorted_ivs = sorted(intervals)
    if not sorted_ivs:
        return []
    merged: list[tuple[int, int]] = [sorted_ivs[0]]
    for lo, hi in sorted_ivs[1:]:
        prev_lo, prev_hi = merged[-1]
        if lo <= prev_hi + 1:
            if hi > prev_hi:
                merged[-1] = (prev_lo, hi)
        else:
            merged.append((lo, hi))
    return merged


def _frame_in_merged_intervals(frame: int, intervals: list[tuple[int, int]]) -> bool:
    if not intervals:
        return False
    # bisect_right on (frame, +inf) finds the first interval with lo > frame
    idx = bisect_right(intervals, (frame, float("inf"))) - 1
    if idx < 0:
        return False
    lo, hi = intervals[idx]
    return lo <= frame <= hi


def _count_frames_in_intervals(
    intervals: list[tuple[int, int]],
    deleted_frames: frozenset[int],
    specific_frames: frozenset[int] | None = None,
) -> int:
    if not intervals:
        return 0
    if specific_frames is not None:
        return sum(
            1
            for f in specific_frames
            if f not in deleted_frames and _frame_in_merged_intervals(f, intervals)
        )
    count = 0
    for lo, hi in intervals:
        width = hi - lo + 1
        if deleted_frames:
            deleted_inside = sum(1 for df in deleted_frames if lo <= df <= hi)
            width -= deleted_inside
        count += max(0, width)
    return count


# ---------------------------------------------------------------------------
# List page summary (single SQL query per page)
# ---------------------------------------------------------------------------


def _build_list_summary_cte_sql(
    *,
    filter_col: str,
    placeholders: str,
    group_by_project: bool,
) -> str:
    quote = connection.ops.quote_name
    task_tbl = quote(models.Task._meta.db_table)
    data_tbl = quote(models.Data._meta.db_table)
    segment_tbl = quote(models.Segment._meta.db_table)
    job_tbl = quote(models.Job._meta.db_table)
    shape_tbl = quote(models.LabeledShape._meta.db_table)
    image_tbl = quote(models.LabeledImage._meta.db_table)
    track_tbl = quote(models.LabeledTrack._meta.db_table)
    trackedshape_tbl = quote(models.TrackedShape._meta.db_table)

    pos_fn = "STRPOS" if connection.vendor == "postgresql" else "INSTR"
    outer_select = (
        """
        SELECT
            pt.project_id,
            SUM(pt.frame_size) AS total_frames,
            SUM(COALESCE(trc.cnt, 0) - COALESCE(tdc.cnt, 0) + COALESCE(estc.cnt, 0)) AS annotated_frames,
            SUM(COALESCE(jc.jobs_completed, 0)) AS jobs_completed,
            SUM(COALESCE(jc.jobs_total, 0)) AS jobs_total
        FROM page_tasks pt
        LEFT JOIN track_raw_counts trc ON trc.task_id = pt.task_id
        LEFT JOIN track_deleted_counts tdc ON tdc.task_id = pt.task_id
        LEFT JOIN extra_shape_tag_counts estc ON estc.task_id = pt.task_id
        LEFT JOIN job_counts jc ON jc.task_id = pt.task_id
        GROUP BY pt.project_id
        """
        if group_by_project
        else """
        SELECT
            pt.task_id,
            pt.frame_size AS total_frames,
            COALESCE(trc.cnt, 0) - COALESCE(tdc.cnt, 0) + COALESCE(estc.cnt, 0) AS annotated_frames,
            COALESCE(jc.jobs_completed, 0) AS jobs_completed,
            COALESCE(jc.jobs_total, 0) AS jobs_total
        FROM page_tasks pt
        LEFT JOIN track_raw_counts trc ON trc.task_id = pt.task_id
        LEFT JOIN track_deleted_counts tdc ON tdc.task_id = pt.task_id
        LEFT JOIN extra_shape_tag_counts estc ON estc.task_id = pt.task_id
        LEFT JOIN job_counts jc ON jc.task_id = pt.task_id
        """
    )

    return f"""
        WITH RECURSIVE
        page_tasks AS (
            SELECT
                t.id AS task_id,
                t.project_id AS project_id,
                COALESCE(d.size, 0) AS frame_size,
                COALESCE(d.deleted_frames, '') AS deleted_frames
            FROM {task_tbl} t
            LEFT JOIN {data_tbl} d ON d.id = t.data_id
            WHERE t.{quote(filter_col)} IN ({placeholders})
        ),
        job_counts AS (
            SELECT
                pt.task_id,
                COUNT(j.id) AS jobs_total,
                SUM(
                    CASE
                        WHEN j.stage = %s AND j.state = %s THEN 1
                        ELSE 0
                    END
                ) AS jobs_completed
            FROM page_tasks pt
            JOIN {segment_tbl} seg ON seg.task_id = pt.task_id
            JOIN {job_tbl} j ON j.segment_id = seg.id AND j.type = %s
            GROUP BY pt.task_id
        ),
        shape_tag_frames AS (
            SELECT pt.task_id, ls.frame
            FROM page_tasks pt
            JOIN {segment_tbl} seg ON seg.task_id = pt.task_id
            JOIN {job_tbl} j ON j.segment_id = seg.id AND j.type = %s
            JOIN {shape_tbl} ls ON ls.job_id = j.id
            WHERE ls.parent_id IS NULL
              AND ls.outside = FALSE
              AND ls.frame < pt.frame_size
              AND (
                  pt.deleted_frames = ''
                  OR {pos_fn}(',' || pt.deleted_frames || ',', ',' || CAST(ls.frame AS TEXT) || ',') = 0
              )
            UNION
            SELECT pt.task_id, li.frame
            FROM page_tasks pt
            JOIN {segment_tbl} seg ON seg.task_id = pt.task_id
            JOIN {job_tbl} j ON j.segment_id = seg.id AND j.type = %s
            JOIN {image_tbl} li ON li.job_id = j.id
            WHERE li.frame < pt.frame_size
              AND (
                  pt.deleted_frames = ''
                  OR {pos_fn}(',' || pt.deleted_frames || ',', ',' || CAST(li.frame AS TEXT) || ',') = 0
              )
        ),
        track_kf AS (
            SELECT
                pt.task_id,
                lt.id AS track_id,
                CASE WHEN seg.start_frame > 0 THEN seg.start_frame ELSE 0 END AS seg_start,
                CASE
                    WHEN seg.stop_frame < pt.frame_size - 1 THEN seg.stop_frame
                    ELSE pt.frame_size - 1
                END AS seg_stop,
                ts.frame,
                ts.outside,
                LEAD(ts.frame) OVER (PARTITION BY lt.id ORDER BY ts.frame) AS next_frame
            FROM page_tasks pt
            JOIN {segment_tbl} seg ON seg.task_id = pt.task_id
            JOIN {job_tbl} j ON j.segment_id = seg.id AND j.type = %s
            JOIN {track_tbl} lt ON lt.job_id = j.id
            JOIN {trackedshape_tbl} ts ON ts.track_id = lt.id
            WHERE pt.frame_size > 0
              AND (
                  (lt.parent_id IS NULL AND ts.type <> %s)
                  OR lt.parent_id IS NOT NULL
                  OR (
                      lt.parent_id IS NULL
                      AND ts.type = %s
                      AND NOT EXISTS (
                          SELECT 1 FROM {track_tbl} child WHERE child.parent_id = lt.id
                      )
                  )
              )
              AND (
                  pt.deleted_frames = ''
                  OR {pos_fn}(',' || pt.deleted_frames || ',', ',' || CAST(ts.frame AS TEXT) || ',') = 0
              )
        ),
        track_intervals_raw AS (
            SELECT
                task_id,
                CASE WHEN frame > seg_start THEN frame ELSE seg_start END AS lo,
                CASE
                    WHEN next_frame IS NOT NULL THEN
                        CASE WHEN next_frame - 1 < seg_stop THEN next_frame - 1 ELSE seg_stop END
                    ELSE seg_stop
                END AS hi
            FROM track_kf
            WHERE outside = FALSE
        ),
        track_intervals_dedup AS (
            SELECT task_id, lo, MAX(hi) AS hi
            FROM track_intervals_raw
            WHERE lo <= hi
            GROUP BY task_id, lo
        ),
        ti_ordered AS (
            SELECT
                task_id,
                lo,
                hi,
                MAX(hi) OVER (
                    PARTITION BY task_id
                    ORDER BY lo
                    ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
                ) AS prev_max_hi
            FROM track_intervals_dedup
        ),
        ti_grouped AS (
            SELECT
                task_id,
                lo,
                hi,
                SUM(CASE WHEN prev_max_hi IS NULL OR lo > prev_max_hi + 1 THEN 1 ELSE 0 END)
                    OVER (PARTITION BY task_id ORDER BY lo ROWS UNBOUNDED PRECEDING) AS grp
            FROM ti_ordered
        ),
        merged_track_intervals AS (
            SELECT
                task_id,
                MIN(lo) AS lo,
                MAX(hi) AS hi
            FROM ti_grouped
            GROUP BY task_id, grp
        ),
        deleted_split(task_id, val, rest) AS (
            SELECT
                pt.task_id,
                CASE
                    WHEN {pos_fn}(pt.deleted_frames, ',') > 0
                    THEN CAST(SUBSTR(pt.deleted_frames, 1, {pos_fn}(pt.deleted_frames, ',') - 1) AS INTEGER)
                    ELSE CAST(pt.deleted_frames AS INTEGER)
                END,
                CASE
                    WHEN {pos_fn}(pt.deleted_frames, ',') > 0
                    THEN SUBSTR(pt.deleted_frames, {pos_fn}(pt.deleted_frames, ',') + 1)
                    ELSE ''
                END
            FROM page_tasks pt
            WHERE pt.deleted_frames <> ''
              AND EXISTS (SELECT 1 FROM merged_track_intervals mti WHERE mti.task_id = pt.task_id)
            UNION ALL
            SELECT
                task_id,
                CASE
                    WHEN {pos_fn}(rest, ',') > 0
                    THEN CAST(SUBSTR(rest, 1, {pos_fn}(rest, ',') - 1) AS INTEGER)
                    ELSE CAST(rest AS INTEGER)
                END,
                CASE
                    WHEN {pos_fn}(rest, ',') > 0
                    THEN SUBSTR(rest, {pos_fn}(rest, ',') + 1)
                    ELSE ''
                END
            FROM deleted_split
            WHERE rest <> ''
        ),
        deleted_unique AS (
            SELECT DISTINCT task_id, val AS frame
            FROM deleted_split
        ),
        track_raw_counts AS (
            SELECT task_id, SUM(hi - lo + 1) AS cnt
            FROM merged_track_intervals
            GROUP BY task_id
        ),
        track_deleted_counts AS (
            SELECT du.task_id, COUNT(*) AS cnt
            FROM deleted_unique du
            JOIN merged_track_intervals mti
              ON mti.task_id = du.task_id
             AND du.frame BETWEEN mti.lo AND mti.hi
            GROUP BY du.task_id
        ),
        extra_shape_tag_counts AS (
            SELECT stf.task_id, COUNT(*) AS cnt
            FROM shape_tag_frames stf
            WHERE NOT EXISTS (
                SELECT 1
                FROM merged_track_intervals mti
                WHERE mti.task_id = stf.task_id
                  AND stf.frame BETWEEN mti.lo AND mti.hi
            )
            GROUP BY stf.task_id
        )
        {outer_select}
    """


def _execute_summary_query(
    ids: Sequence[int],
    *,
    group_by_project: bool,
) -> dict[int, dict[str, int]]:
    unique_ids = list(dict.fromkeys(int(item_id) for item_id in ids if item_id is not None))
    if not unique_ids:
        return {}

    result = {item_id: dict(EMPTY_SUMMARY) for item_id in unique_ids}
    placeholders = ", ".join(["%s"] * len(unique_ids))
    sql = _build_list_summary_cte_sql(
        filter_col="project_id" if group_by_project else "id",
        placeholders=placeholders,
        group_by_project=group_by_project,
    )

    annotation_type = models.JobType.ANNOTATION.value
    skeleton_type = models.ShapeType.SKELETON.value
    params: list[Any] = [
        *unique_ids,
        models.StageChoice.ACCEPTANCE.value,
        models.StateChoice.COMPLETED.value,
        annotation_type,
        annotation_type,
        annotation_type,
        annotation_type,
        skeleton_type,
        skeleton_type,
    ]

    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        for target_id, total_frames, annotated_frames, jobs_completed, jobs_total in cursor.fetchall():
            if target_id is None:
                continue
            result[int(target_id)] = {
                "total_frames": int(total_frames or 0),
                "annotated_frames": int(annotated_frames or 0),
                "jobs_completed": int(jobs_completed or 0),
                "jobs_total": int(jobs_total or 0),
            }

    return result


def get_tasks_statistics_summary(task_ids: Sequence[int]) -> dict[int, dict[str, int]]:
    """Compute `{total_frames, annotated_frames, jobs_completed, jobs_total}` for a page of tasks in 1 query."""
    return _execute_summary_query(task_ids, group_by_project=False)


def get_projects_statistics_summary(project_ids: Sequence[int]) -> dict[int, dict[str, int]]:
    """Compute `{total_frames, annotated_frames, jobs_completed, jobs_total}` for a page of projects in 1 query."""
    return _execute_summary_query(project_ids, group_by_project=True)


# ---------------------------------------------------------------------------
# Detailed statistics computation
# ---------------------------------------------------------------------------


def _resolve_included_job_types(
    *,
    include_ground_truth: bool,
    include_replicas: bool,
) -> list[str]:
    types = [models.JobType.ANNOTATION.value]
    if include_ground_truth:
        types.append(models.JobType.GROUND_TRUTH.value)
    if include_replicas:
        types.append(models.JobType.REPLICA.value)
    return types


def _get_cache_version_token(
    *,
    scope: str,
    object_obj: models.Project | models.Task | models.Job,
    included_job_types: list[str],
) -> tuple[Any, ...]:
    """Return a cache-busting version tuple in at most 1 DB query."""
    if scope == "job":
        job: models.Job = object_obj  # type: ignore[assignment]
        task = job.segment.task
        project = task.project
        issue_agg = models.Issue.objects.filter(job_id=job.id).aggregate(
            max_issue=Max("updated_date"),
            issue_count=Count("id"),
        )
        return (
            job.updated_date.isoformat(),
            task.updated_date.isoformat(),
            project.updated_date.isoformat() if project else None,
            issue_agg["max_issue"].isoformat() if issue_agg["max_issue"] else None,
            issue_agg["issue_count"],
        )

    if scope == "task":
        task = object_obj  # type: ignore[assignment]
        project = task.project
        agg = models.Job.objects.filter(
            segment__task_id=task.id,
            type__in=included_job_types,
        ).aggregate(
            max_job=Max("updated_date"),
            job_count=Count("id", distinct=True),
            max_issue=Max("issue__updated_date"),
            issue_count=Count("issue", distinct=True),
        )
        return (
            task.updated_date.isoformat(),
            project.updated_date.isoformat() if project else None,
            agg["max_job"].isoformat() if agg["max_job"] else None,
            agg["job_count"],
            agg["max_issue"].isoformat() if agg["max_issue"] else None,
            agg["issue_count"],
        )

    project = object_obj  # type: ignore[assignment]
    agg = models.Task.objects.filter(project_id=project.id).aggregate(
        max_task=Max("updated_date"),
        task_count=Count("id", distinct=True),
        max_job=Max(
            "segment__job__updated_date",
            filter=Q(segment__job__type__in=included_job_types),
        ),
        job_count=Count(
            "segment__job",
            filter=Q(segment__job__type__in=included_job_types),
            distinct=True,
        ),
        max_issue=Max(
            "segment__job__issue__updated_date",
            filter=Q(segment__job__type__in=included_job_types),
        ),
        issue_count=Count(
            "segment__job__issue",
            filter=Q(segment__job__type__in=included_job_types),
            distinct=True,
        ),
    )
    return (
        project.updated_date.isoformat(),
        agg["max_task"].isoformat() if agg["max_task"] else None,
        agg["task_count"],
        agg["max_job"].isoformat() if agg["max_job"] else None,
        agg["job_count"],
        agg["max_issue"].isoformat() if agg["max_issue"] else None,
        agg["issue_count"],
    )


def _make_cache_key(
    *,
    scope: str,
    object_id: int,
    included_job_types: list[str],
    version_token: tuple[Any, ...],
) -> str:
    payload = json.dumps(
        {
            "job_types": included_job_types,
            "version": version_token,
        },
        separators=(",", ":"),
        sort_keys=True,
    )
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]
    return f"{CACHE_KEY_PREFIX}:{scope}:{object_id}:{digest}"


def _build_resolutions_for_project(
    project_id: int, task_scopes: list[_TaskFrameScope]
) -> list[dict[str, int]]:
    resolution_counts: dict[tuple[int, int], int] = defaultdict(int)
    has_image_tasks = False

    for ts in task_scopes:
        if ts.data_id is None or ts.size <= 0:
            continue
        if ts.video_resolution is not None:
            resolution_counts[ts.video_resolution] += ts.size
        else:
            has_image_tasks = True

    if has_image_tasks:
        for row in (
            models.Task.objects.filter(
                project_id=project_id,
                data__video__isnull=True,
                data__image__isnull=False,
            )
            .values("data__image__width", "data__image__height")
            .annotate(count=Count("data__image"))
        ):
            resolution_counts[
                (int(row["data__image__width"]), int(row["data__image__height"]))
            ] += int(row["count"])

    return [
        {"width": w, "height": h, "count": c}
        for (w, h), c in sorted(
            resolution_counts.items(),
            key=lambda item: (-item[1], item[0][0], item[0][1]),
        )
    ]


def _build_resolutions_for_task(task_scope: _TaskFrameScope) -> list[dict[str, int]]:
    if task_scope.data_id is None or task_scope.size <= 0:
        return []
    if task_scope.video_resolution is not None:
        w, h = task_scope.video_resolution
        return [{"width": w, "height": h, "count": task_scope.size}]

    rows = list(
        models.Image.objects.filter(data_id=task_scope.data_id)
        .values("width", "height")
        .annotate(count=Count("id"))
        .order_by("-count", "width", "height")
    )
    return [
        {"width": int(r["width"]), "height": int(r["height"]), "count": int(r["count"])}
        for r in rows
    ]


def _build_resolutions_for_job(db_job: models.Job, total_frames: int) -> list[dict[str, int]]:
    db_task = db_job.segment.task
    db_data = db_task.data
    if db_data is None or total_frames <= 0:
        return []

    if db_task.mode == models.TaskMode.INTERPOLATION and hasattr(db_data, "video"):
        video = db_data.video
        return [{"width": int(video.width), "height": int(video.height), "count": total_frames}]

    seg = db_job.segment
    if seg.type == models.SegmentType.SPECIFIC_FRAMES:
        images_qs = models.Image.objects.filter(data_id=db_data.id, frame__in=seg.frame_set)
    else:
        step = db_data.get_frame_step()
        abs_start = db_data.start_frame + seg.start_frame * step
        abs_stop = min(db_data.stop_frame, db_data.start_frame + seg.stop_frame * step)
        images_qs = models.Image.objects.filter(
            data_id=db_data.id,
            frame__gte=abs_start,
            frame__lte=abs_stop,
        )

    rows = list(
        images_qs.values("width", "height")
        .annotate(count=Count("id"))
        .order_by("-count", "width", "height")
    )
    return [
        {"width": int(r["width"]), "height": int(r["height"]), "count": int(r["count"])}
        for r in rows
    ]


def _build_project_scope(
    project: models.Project,
    included_job_types: list[str],
) -> _StatsScope:
    task_rows = list(
        models.Task.objects.filter(project_id=project.id).values(
            "id",
            "data_id",
            "data__size",
            "data__start_frame",
            "data__frame_filter",
            "data__deleted_frames",
            "data__video__width",
            "data__video__height",
        )
    )

    task_scopes: list[_TaskFrameScope] = []
    task_deleted_frames: dict[int, frozenset[int]] = {}
    total_frames = 0
    deleted_frames_count = 0

    for row in task_rows:
        size = int(row["data__size"] or 0)
        deleted_set = frozenset(
            f for f in _parse_deleted_frames(row["data__deleted_frames"]) if 0 <= f < size
        )
        video_res = (
            (int(row["data__video__width"]), int(row["data__video__height"]))
            if row["data__video__width"] is not None
            else None
        )
        ts = _TaskFrameScope(
            task_id=row["id"],
            data_id=row["data_id"],
            size=size,
            start_frame=int(row["data__start_frame"] or 0),
            step=_get_frame_step_from_filter(row["data__frame_filter"] or ""),
            deleted_frames=deleted_set,
            video_resolution=video_res,
        )
        task_scopes.append(ts)
        task_deleted_frames[ts.task_id] = deleted_set
        total_frames += size
        deleted_frames_count += len(deleted_set)

    any_deleted = any(bool(s) for s in task_deleted_frames.values())
    single_deleted = next(iter(task_deleted_frames.values())) if len(task_deleted_frames) == 1 else None

    return _StatsScope(
        scope="project",
        object_id=project.id,
        included_job_types=included_job_types,
        jobs_qs=models.Job.objects.filter(
            segment__task__project_id=project.id,
            type__in=included_job_types,
        ),
        labels_qs=models.Label.objects.filter(project_id=project.id, parent__isnull=True),
        total_frames=total_frames,
        deleted_frames_count=deleted_frames_count,
        task_deleted_frames=task_deleted_frames,
        any_deleted_frames=any_deleted,
        single_deleted_frames=single_deleted,
        job_segment=None,
        job_segment_rel_frames=None,
        resolutions=_build_resolutions_for_project(project.id, task_scopes),
    )


def _build_task_scope(
    task: models.Task,
    included_job_types: list[str],
) -> _StatsScope:
    db_data = task.data
    size = int(db_data.size) if db_data is not None else 0
    deleted_set = (
        frozenset(f for f in _parse_deleted_frames(db_data.deleted_frames) if 0 <= f < size)
        if db_data is not None
        else frozenset()
    )
    video_res = None
    if db_data is not None and task.mode == models.TaskMode.INTERPOLATION and hasattr(db_data, "video"):
        video_res = (int(db_data.video.width), int(db_data.video.height))

    task_scope = _TaskFrameScope(
        task_id=task.id,
        data_id=db_data.id if db_data is not None else None,
        size=size,
        start_frame=int(db_data.start_frame) if db_data is not None else 0,
        step=db_data.get_frame_step() if db_data is not None else 1,
        deleted_frames=deleted_set,
        video_resolution=video_res,
    )

    labels_qs = (
        models.Label.objects.filter(project_id=task.project_id, parent__isnull=True)
        if task.project_id
        else models.Label.objects.filter(task_id=task.id, parent__isnull=True)
    )

    return _StatsScope(
        scope="task",
        object_id=task.id,
        included_job_types=included_job_types,
        jobs_qs=models.Job.objects.filter(
            segment__task_id=task.id,
            type__in=included_job_types,
        ),
        labels_qs=labels_qs,
        total_frames=size,
        deleted_frames_count=len(deleted_set),
        task_deleted_frames={task.id: deleted_set},
        any_deleted_frames=bool(deleted_set),
        single_deleted_frames=deleted_set,
        job_segment=None,
        job_segment_rel_frames=None,
        resolutions=_build_resolutions_for_task(task_scope),
    )


def _build_job_scope(job: models.Job) -> _StatsScope:
    seg = job.segment
    task = seg.task
    db_data = task.data

    if db_data is None:
        total_frames = 0
        deleted_set: frozenset[int] = frozenset()
        seg_rel_frames: frozenset[int] | None = None
    else:
        total_frames = seg.frame_count
        step = db_data.get_frame_step()
        raw_deleted = set(_parse_deleted_frames(db_data.deleted_frames))
        if job.type == models.JobType.GROUND_TRUTH:
            vl = getattr(db_data, "validation_layout", None)
            if vl is not None:
                raw_deleted.update(_parse_deleted_frames(vl.disabled_frames))

        if seg.type == models.SegmentType.SPECIFIC_FRAMES:
            seg_rel_frames = frozenset(
                (abs_f - db_data.start_frame) // step for abs_f in seg.frame_set
            )
            deleted_set = frozenset(raw_deleted.intersection(seg_rel_frames))
        else:
            seg_rel_frames = None
            seg_end = min(seg.stop_frame, max(0, db_data.size - 1)) if db_data.size > 0 else -1
            deleted_set = frozenset(f for f in raw_deleted if seg.start_frame <= f <= seg_end)

    labels_qs = (
        models.Label.objects.filter(project_id=task.project_id, parent__isnull=True)
        if task.project_id
        else models.Label.objects.filter(task_id=task.id, parent__isnull=True)
    )

    return _StatsScope(
        scope="job",
        object_id=job.id,
        included_job_types=[job.type],
        jobs_qs=models.Job.objects.filter(pk=job.id),
        labels_qs=labels_qs,
        total_frames=total_frames,
        deleted_frames_count=len(deleted_set),
        task_deleted_frames={task.id: deleted_set},
        any_deleted_frames=bool(deleted_set),
        single_deleted_frames=deleted_set,
        job_segment=seg,
        job_segment_rel_frames=seg_rel_frames,
        resolutions=_build_resolutions_for_job(job, total_frames),
    )


def _aggregate_objects_and_sources(scope_ctx: _StatsScope) -> tuple[dict[str, Any], dict[str, int]]:
    labels_by_id: dict[int, dict[str, Any]] = {}
    for label in scope_ctx.labels_qs.values("id", "name", "color"):
        labels_by_id[label["id"]] = {
            "label_id": label["id"],
            "label_name": label["name"],
            "color": label["color"] or "",
            "shapes": 0,
            "tags": 0,
            "tracks": 0,
            "keyframes": 0,
            "total": 0,
        }

    def _ensure_label(label_id: int, name: str | None, color: str | None) -> dict[str, Any]:
        if label_id not in labels_by_id:
            labels_by_id[label_id] = {
                "label_id": label_id,
                "label_name": name or f"label_{label_id}",
                "color": color or "",
                "shapes": 0,
                "tags": 0,
                "tracks": 0,
                "keyframes": 0,
                "total": 0,
            }
        return labels_by_id[label_id]

    by_type: dict[str, int] = {st: 0 for st in _ALL_SHAPE_TYPES}
    by_type["tag"] = 0

    sources: dict[str, int] = {st: 0 for st in _ALL_SOURCE_TYPES}

    shapes_total = 0
    tags_total = 0
    tracks_total = 0
    keyframes_total = 0

    shapes_qs = _exclude_deleted_frames(
        models.LabeledShape.objects.filter(
            job__in=scope_ctx.jobs_qs,
            parent__isnull=True,
            outside=False,
        ),
        data_deleted_field="job__segment__task__data__deleted_frames",
        any_deleted_frames=scope_ctx.any_deleted_frames,
        single_deleted_frames=scope_ctx.single_deleted_frames,
    )
    for row in shapes_qs.values("label_id", "label__name", "label__color", "type", "source").annotate(
        count=Count("id")
    ):
        cnt = int(row["count"])
        shapes_total += cnt
        src = _normalize_source(row["source"])
        sources[src] = sources.get(src, 0) + cnt
        shape_type = row["type"]
        by_type[shape_type] = by_type.get(shape_type, 0) + cnt
        lbl = _ensure_label(row["label_id"], row["label__name"], row["label__color"])
        lbl["shapes"] += cnt
        lbl["total"] += cnt

    tags_qs = _exclude_deleted_frames(
        models.LabeledImage.objects.filter(job__in=scope_ctx.jobs_qs),
        data_deleted_field="job__segment__task__data__deleted_frames",
        any_deleted_frames=scope_ctx.any_deleted_frames,
        single_deleted_frames=scope_ctx.single_deleted_frames,
    )
    for row in tags_qs.values("label_id", "label__name", "label__color", "source").annotate(
        count=Count("id")
    ):
        cnt = int(row["count"])
        tags_total += cnt
        src = _normalize_source(row["source"])
        sources[src] = sources.get(src, 0) + cnt
        by_type["tag"] += cnt
        lbl = _ensure_label(row["label_id"], row["label__name"], row["label__color"])
        lbl["tags"] += cnt
        lbl["total"] += cnt

    tracked_qs = _exclude_deleted_frames(
        models.TrackedShape.objects.filter(
            track__job__in=scope_ctx.jobs_qs,
            track__parent__isnull=True,
        ),
        data_deleted_field="track__job__segment__task__data__deleted_frames",
        any_deleted_frames=scope_ctx.any_deleted_frames,
        single_deleted_frames=scope_ctx.single_deleted_frames,
    )
    for row in tracked_qs.values(
        "track__label_id",
        "track__label__name",
        "track__label__color",
        "track__source",
        "type",
    ).annotate(
        track_count=Count("track_id", distinct=True),
        keyframe_count=Count("id"),
    ):
        t_cnt = int(row["track_count"])
        kf_cnt = int(row["keyframe_count"])
        tracks_total += t_cnt
        keyframes_total += kf_cnt
        src = _normalize_source(row["track__source"])
        sources[src] = sources.get(src, 0) + t_cnt
        shape_type = row["type"]
        by_type[shape_type] = by_type.get(shape_type, 0) + t_cnt
        lbl = _ensure_label(
            row["track__label_id"],
            row["track__label__name"],
            row["track__label__color"],
        )
        lbl["tracks"] += t_cnt
        lbl["keyframes"] += kf_cnt
        lbl["total"] += t_cnt

    by_label = sorted(
        labels_by_id.values(),
        key=lambda item: (-item["total"], item["label_name"]),
    )

    total_objects = shapes_total + tags_total + tracks_total
    objects_data = {
        "total": total_objects,
        "shapes": shapes_total,
        "tags": tags_total,
        "tracks": tracks_total,
        "keyframes": keyframes_total,
        "by_label": by_label,
        "by_type": by_type,
    }
    return objects_data, sources


def _compute_track_intervals_by_task(scope_ctx: _StatsScope) -> dict[int, list[tuple[int, int]]]:
    """
    Stream TrackedShape keyframes ordered by `(task_id, track_id, frame)` in 1 query and
    collapse each track's non-deleted keyframes with `outside` gaps into merged intervals per task.
    """
    tracked_qs = models.TrackedShape.objects.filter(
        track__job__in=scope_ctx.jobs_qs
    ).filter(
        (Q(track__parent__isnull=True) & ~Q(type=models.ShapeType.SKELETON))
        | Q(track__parent__isnull=False)
        | (
            Q(track__parent__isnull=True, type=models.ShapeType.SKELETON)
            & ~Exists(models.LabeledTrack.objects.filter(parent_id=OuterRef("track_id")))
        )
    )
    tracked_qs = _exclude_deleted_frames(
        tracked_qs,
        data_deleted_field="track__job__segment__task__data__deleted_frames",
        any_deleted_frames=scope_ctx.any_deleted_frames,
        single_deleted_frames=scope_ctx.single_deleted_frames,
    )

    rows = (
        tracked_qs.values_list(
            "track__job__segment__task_id",
            "track_id",
            "track__job__segment__start_frame",
            "track__job__segment__stop_frame",
            "track__job__segment__task__data__size",
            "frame",
            "outside",
        )
        .order_by("track__job__segment__task_id", "track_id", "frame")
        .iterator(chunk_size=_ITERATOR_CHUNK_SIZE)
    )

    intervals_by_task: dict[int, list[tuple[int, int]]] = {}
    for task_id, task_rows in itertools.groupby(rows, key=lambda r: r[0]):
        task_raw_intervals: list[tuple[int, int]] = []
        for _track_id, track_rows in itertools.groupby(task_rows, key=lambda r: r[1]):
            keyframes = list(track_rows)
            seg_start = max(0, int(keyframes[0][2]))
            data_size = int(keyframes[0][4] or 0)
            if data_size <= 0:
                continue
            seg_stop = min(int(keyframes[0][3]), data_size - 1)
            if seg_start > seg_stop:
                continue

            for idx, kf in enumerate(keyframes):
                frame = int(kf[5])
                outside = bool(kf[6])
                if outside:
                    continue
                hi = int(keyframes[idx + 1][5]) - 1 if idx + 1 < len(keyframes) else seg_stop
                lo = max(frame, seg_start)
                hi = min(hi, seg_stop)
                if lo <= hi:
                    task_raw_intervals.append((lo, hi))
        if task_raw_intervals:
            intervals_by_task[task_id] = _merge_intervals(task_raw_intervals)

    return intervals_by_task


def _compute_annotated_frames(scope_ctx: _StatsScope, tracks_count: int) -> int:
    shapes_frames_qs = (
        _exclude_deleted_frames(
            models.LabeledShape.objects.filter(
                job__in=scope_ctx.jobs_qs,
                parent__isnull=True,
                outside=False,
            ),
            data_deleted_field="job__segment__task__data__deleted_frames",
            any_deleted_frames=scope_ctx.any_deleted_frames,
            single_deleted_frames=scope_ctx.single_deleted_frames,
        )
        .annotate(_task_id=F("job__segment__task_id"))
        .values("_task_id", "frame")
    )
    tags_frames_qs = (
        _exclude_deleted_frames(
            models.LabeledImage.objects.filter(job__in=scope_ctx.jobs_qs),
            data_deleted_field="job__segment__task__data__deleted_frames",
            any_deleted_frames=scope_ctx.any_deleted_frames,
            single_deleted_frames=scope_ctx.single_deleted_frames,
        )
        .annotate(_task_id=F("job__segment__task_id"))
        .values("_task_id", "frame")
    )

    if scope_ctx.job_segment_rel_frames is not None:
        shapes_frames_qs = shapes_frames_qs.filter(frame__in=scope_ctx.job_segment_rel_frames)
        tags_frames_qs = tags_frames_qs.filter(frame__in=scope_ctx.job_segment_rel_frames)

    shapes_tags_union = shapes_frames_qs.union(tags_frames_qs)
    shapes_tags_count = shapes_tags_union.count()

    if tracks_count == 0:
        # Verify whether any child element track exists for skeleton tracks when parent was deleted
        if not models.LabeledTrack.objects.filter(job__in=scope_ctx.jobs_qs).exists():
            return shapes_tags_count

    intervals_by_task = _compute_track_intervals_by_task(scope_ctx)
    if not intervals_by_task:
        return shapes_tags_count

    track_frames_count = sum(
        _count_frames_in_intervals(
            ivs,
            scope_ctx.task_deleted_frames.get(task_id, frozenset()),
            specific_frames=scope_ctx.job_segment_rel_frames,
        )
        for task_id, ivs in intervals_by_task.items()
    )

    if shapes_tags_count == 0:
        return track_frames_count

    total_interval_count = sum(len(ivs) for ivs in intervals_by_task.values())
    if total_interval_count <= _MAX_INLINE_TRACK_INTERVALS:
        overlap_q = Q()
        for task_id, ivs in intervals_by_task.items():
            for lo, hi in ivs:
                overlap_q |= Q(job__segment__task_id=task_id, frame__gte=lo, frame__lte=hi)
        overlap_count = (
            shapes_frames_qs.filter(overlap_q)
            .union(tags_frames_qs.filter(overlap_q))
            .count()
        )
    else:
        tasks_with_tracks = models.LabeledTrack.objects.filter(
            job__in=scope_ctx.jobs_qs,
            job__segment__task_id=OuterRef("job__segment__task_id"),
        )
        candidate_frames = (
            shapes_frames_qs.filter(Exists(tasks_with_tracks))
            .union(tags_frames_qs.filter(Exists(tasks_with_tracks)))
            .iterator(chunk_size=_ITERATOR_CHUNK_SIZE)
        )
        overlap_count = 0
        for row in candidate_frames:
            tid = row["_task_id"]
            frame = int(row["frame"])
            ivs = intervals_by_task.get(tid)
            if ivs and _frame_in_merged_intervals(frame, ivs):
                overlap_count += 1

    return shapes_tags_count + track_frames_count - overlap_count


def _compute_ai_quality(scope_ctx: _StatsScope, sources: dict[str, int]) -> dict[str, Any]:
    auto_shapes_qs = _exclude_deleted_frames(
        models.LabeledShape.objects.filter(
            job__in=scope_ctx.jobs_qs,
            parent__isnull=True,
            outside=False,
            source=models.SourceType.AUTO.value,
        ),
        data_deleted_field="job__segment__task__data__deleted_frames",
        any_deleted_frames=scope_ctx.any_deleted_frames,
        single_deleted_frames=scope_ctx.single_deleted_frames,
    )

    agg_kwargs: dict[str, Any] = {"avg_score": Avg("score")}
    for i in range(SCORE_BUCKET_COUNT):
        lo = i / SCORE_BUCKET_COUNT
        hi = (i + 1) / SCORE_BUCKET_COUNT
        if i == 0:
            cond = Q(score__lt=hi)
        elif i == SCORE_BUCKET_COUNT - 1:
            cond = Q(score__gte=lo)
        else:
            cond = Q(score__gte=lo, score__lt=hi)
        agg_kwargs[f"b{i}"] = Count("id", filter=cond)

    agg_result = auto_shapes_qs.aggregate(**agg_kwargs)

    score_distribution = [
        {
            "range_start": round(i / SCORE_BUCKET_COUNT, 1),
            "range_end": round((i + 1) / SCORE_BUCKET_COUNT, 1),
            "count": int(agg_result[f"b{i}"] or 0),
        }
        for i in range(SCORE_BUCKET_COUNT)
    ]

    auto_count = sources.get(models.SourceType.AUTO.value, 0)
    semi_auto_count = sources.get(models.SourceType.SEMI_AUTO.value, 0)
    ai_total = auto_count + semi_auto_count
    edited_rate = round(semi_auto_count / ai_total, 4) if ai_total > 0 else None
    avg_score = (
        round(float(agg_result["avg_score"]), 4)
        if agg_result["avg_score"] is not None
        else None
    )

    return {
        "auto_count": auto_count,
        "semi_auto_count": semi_auto_count,
        "edited_rate": edited_rate,
        "average_score": avg_score,
        "score_distribution": score_distribution,
    }


def _annotate_box_area_portable(rects_qs: QuerySet, pts: Any) -> QuerySet:
    c1 = StrIndex(pts, Value(","))
    rem1 = Substr(pts, c1 + 1)
    c2 = StrIndex(rem1, Value(","))
    rem2 = Substr(rem1, c2 + 1)
    c3 = StrIndex(rem2, Value(","))
    rem3 = Substr(rem2, c3 + 1)
    c4 = StrIndex(rem3, Value(","))

    x0 = Cast(Substr(pts, 1, c1 - 1), output_field=FloatField())
    y0 = Cast(Substr(rem1, 1, c2 - 1), output_field=FloatField())
    x1 = Cast(Substr(rem2, 1, c3 - 1), output_field=FloatField())
    y1 = Cast(rem3, output_field=FloatField())
    area_expr = Abs(x1 - x0) * Abs(y1 - y0)

    return (
        rects_qs.annotate(
            _c1=c1,
            _c2=c2,
            _c3=c3,
            _rem2_len=Length(rem2),
            _c4=c4,
        )
        .annotate(
            _box_area=Case(
                When(
                    _c1__gt=1,
                    _c2__gt=1,
                    _c3__gt=1,
                    _rem2_len__gt=F("_c3"),
                    _c4=0,
                    then=area_expr,
                ),
                default=Value(None),
                output_field=FloatField(),
            )
        )
    )


def _compute_sizes(scope_ctx: _StatsScope) -> dict[str, Any]:
    rects_qs = _exclude_deleted_frames(
        models.LabeledShape.objects.filter(
            job__in=scope_ctx.jobs_qs,
            parent__isnull=True,
            outside=False,
            type=models.ShapeType.RECTANGLE.value,
        ),
        data_deleted_field="job__segment__task__data__deleted_frames",
        any_deleted_frames=scope_ctx.any_deleted_frames,
        single_deleted_frames=scope_ctx.single_deleted_frames,
    )

    pts = Cast(F("points"), output_field=TextField())
    if connection.vendor == "postgresql":
        # Native splitting: the portable expression below repeats nested substrings for every box.
        parts = [
            Func(pts, Value(","), Value(i), function="SPLIT_PART", output_field=TextField())
            for i in range(1, 6)
        ]
        x0, y0, x1, y1 = (Cast(part, output_field=FloatField()) for part in parts[:4])
        sized_qs = rects_qs.annotate(_p4=parts[3], _p5=parts[4]).annotate(
            _box_area=Case(
                When(~Q(_p4="") & Q(_p5=""), then=Abs(x1 - x0) * Abs(y1 - y0)),
                default=Value(None),
                output_field=FloatField(),
            )
        )
    else:
        sized_qs = _annotate_box_area_portable(rects_qs, pts)

    # Grouped into one class per box instead of one filtered count per class, which repeats the area.
    size_class = Case(
        When(_box_area__lt=BOX_AREA_SMALL_MAX, then=Value("small")),
        When(_box_area__lt=BOX_AREA_MEDIUM_MAX, then=Value("medium")),
        When(_box_area__gte=BOX_AREA_MEDIUM_MAX, then=Value("large")),
        default=Value(None),
        output_field=CharField(),
    )
    size_agg = {
        row["_size"]: row["count"]
        for row in sized_qs.values(_size=size_class).annotate(count=Count("id")).order_by()
    }

    return {
        "small": int(size_agg.get("small", 0)),
        "medium": int(size_agg.get("medium", 0)),
        "large": int(size_agg.get("large", 0)),
        "thresholds": {
            "small_max": BOX_AREA_SMALL_MAX,
            "medium_max": BOX_AREA_MEDIUM_MAX,
        },
    }


def _compute_progress(scope_ctx: _StatsScope) -> dict[str, Any]:
    by_stage: dict[str, int] = {sc: 0 for sc in _ALL_STAGE_CHOICES}
    by_state: dict[str, int] = {st: 0 for st in _ALL_STATE_CHOICES}
    assignees: dict[int | None, dict[str, Any]] = {}

    jobs_total = 0
    jobs_completed = 0

    for row in scope_ctx.jobs_qs.values(
        "stage",
        "state",
        "assignee_id",
        "assignee__username",
    ).annotate(count=Count("id")):
        cnt = int(row["count"])
        stage = row["stage"]
        state = row["state"]
        assignee_id = row["assignee_id"]
        username = row["assignee__username"]

        jobs_total += cnt
        by_stage[stage] = by_stage.get(stage, 0) + cnt
        by_state[state] = by_state.get(state, 0) + cnt

        is_completed = (
            stage == models.StageChoice.ACCEPTANCE.value
            and state == models.StateChoice.COMPLETED.value
        )
        if is_completed:
            jobs_completed += cnt

        entry = assignees.get(assignee_id)
        if entry is None:
            entry = {
                "user_id": assignee_id,
                "username": username,
                "jobs_total": 0,
                "jobs_completed": 0,
                "by_state": {st: 0 for st in _ALL_STATE_CHOICES},
            }
            assignees[assignee_id] = entry

        entry["jobs_total"] += cnt
        if is_completed:
            entry["jobs_completed"] += cnt
        entry["by_state"][state] = entry["by_state"].get(state, 0) + cnt

    by_assignee = sorted(
        assignees.values(),
        key=lambda item: (-item["jobs_total"], item["username"] or "", item["user_id"] or 0),
    )

    issue_agg = models.Issue.objects.filter(job__in=scope_ctx.jobs_qs).aggregate(
        open_issues=Count("id", filter=Q(resolved=False)),
        resolved_issues=Count("id", filter=Q(resolved=True)),
    )

    return {
        "jobs_total": jobs_total,
        "jobs_completed": jobs_completed,
        "by_stage": by_stage,
        "by_state": by_state,
        "by_assignee": by_assignee,
        "open_issues": int(issue_agg["open_issues"] or 0),
        "resolved_issues": int(issue_agg["resolved_issues"] or 0),
    }


def _compute_statistics_payload(scope_ctx: _StatsScope) -> dict[str, Any]:
    objects_data, sources = _aggregate_objects_and_sources(scope_ctx)
    annotated_frames = _compute_annotated_frames(scope_ctx, objects_data["tracks"])

    active_frames = max(0, scope_ctx.total_frames - scope_ctx.deleted_frames_count)
    empty_frames = max(0, active_frames - annotated_frames)

    total_objects = objects_data["total"]
    objects_data["average_per_frame"] = (
        round(total_objects / active_frames, 4) if active_frames > 0 else 0.0
    )
    objects_data["average_per_annotated_frame"] = (
        round(total_objects / annotated_frames, 4) if annotated_frames > 0 else 0.0
    )

    return {
        "scope": scope_ctx.scope,
        "object_id": scope_ctx.object_id,
        "computed_at": timezone.now().isoformat(),
        "included_job_types": scope_ctx.included_job_types,
        "data": {
            "total_frames": scope_ctx.total_frames,
            "annotated_frames": annotated_frames,
            "empty_frames": empty_frames,
            "deleted_frames": scope_ctx.deleted_frames_count,
            "resolutions": scope_ctx.resolutions,
        },
        "objects": objects_data,
        "sources": sources,
        "ai_quality": _compute_ai_quality(scope_ctx, sources),
        "progress": _compute_progress(scope_ctx),
        "sizes": _compute_sizes(scope_ctx),
    }


def _get_or_compute_statistics(
    *,
    scope: str,
    object_obj: models.Project | models.Task | models.Job,
    included_job_types: list[str],
    build_scope_fn: Any,
) -> dict[str, Any]:
    use_cache = getattr(settings, "USE_CACHE", True)
    cache_key: str | None = None
    if use_cache:
        version_token = _get_cache_version_token(
            scope=scope,
            object_obj=object_obj,
            included_job_types=included_job_types,
        )
        cache_key = _make_cache_key(
            scope=scope,
            object_id=object_obj.id,
            included_job_types=included_job_types,
            version_token=version_token,
        )
        cached = caches["default"].get(cache_key)
        if cached is not None:
            return cached

    scope_ctx = build_scope_fn()
    payload = _compute_statistics_payload(scope_ctx)

    if use_cache and cache_key is not None:
        caches["default"].set(cache_key, payload, timeout=CACHE_TTL_SECONDS)

    return payload


def get_project_statistics(
    project: models.Project,
    *,
    include_ground_truth: bool = False,
    include_replicas: bool = False,
) -> dict[str, Any]:
    included_job_types = _resolve_included_job_types(
        include_ground_truth=include_ground_truth,
        include_replicas=include_replicas,
    )
    return _get_or_compute_statistics(
        scope="project",
        object_obj=project,
        included_job_types=included_job_types,
        build_scope_fn=lambda: _build_project_scope(project, included_job_types),
    )


def get_task_statistics(
    task: models.Task,
    *,
    include_ground_truth: bool = False,
    include_replicas: bool = False,
) -> dict[str, Any]:
    included_job_types = _resolve_included_job_types(
        include_ground_truth=include_ground_truth,
        include_replicas=include_replicas,
    )
    return _get_or_compute_statistics(
        scope="task",
        object_obj=task,
        included_job_types=included_job_types,
        build_scope_fn=lambda: _build_task_scope(task, included_job_types),
    )


def get_job_statistics(job: models.Job) -> dict[str, Any]:
    return _get_or_compute_statistics(
        scope="job",
        object_obj=job,
        included_job_types=[job.type],
        build_scope_fn=lambda: _build_job_scope(job),
    )


# ---------------------------------------------------------------------------
# View action handlers
# ---------------------------------------------------------------------------


def _parse_statistics_query_params(request: ExtendedRequest) -> dict[str, bool]:
    query_serializer = ResourceStatisticsQuerySerializer(data=request.query_params)
    query_serializer.is_valid(raise_exception=True)
    return query_serializer.validated_data


def project_statistics_view(request: ExtendedRequest, project: models.Project) -> Response:
    params = _parse_statistics_query_params(request)
    data = get_project_statistics(
        project,
        include_ground_truth=params["include_ground_truth"],
        include_replicas=params["include_replicas"],
    )
    return Response(data, status=status.HTTP_200_OK)


def task_statistics_view(request: ExtendedRequest, task: models.Task) -> Response:
    params = _parse_statistics_query_params(request)
    data = get_task_statistics(
        task,
        include_ground_truth=params["include_ground_truth"],
        include_replicas=params["include_replicas"],
    )
    return Response(data, status=status.HTTP_200_OK)


def job_statistics_view(request: ExtendedRequest, job: models.Job) -> Response:
    data = get_job_statistics(job)
    return Response(data, status=status.HTTP_200_OK)
