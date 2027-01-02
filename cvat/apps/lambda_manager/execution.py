# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from functools import partial
from pathlib import Path
from typing import Any, TypeVar

import requests
from django.conf import settings

import cvat.apps.dataset_manager as dm
from cvat.apps.engine.log import ServerLogManager
from cvat.apps.engine.media_io.frame_provider import TaskFrameProvider
from cvat.apps.engine.models import Job, JobType, Task
from cvat.apps.lambda_manager.snapshots import create_snapshot, record_snapshot_post_run

slogger = ServerLogManager(__name__)

MAX_FRAME_RETRIES = 2
MAX_CONSECUTIVE_FAILURES = 10
SUBMIT_BATCH_SIZE = 100
RETRY_BACKOFF_SECONDS = (0.5, 1.0)
DEFAULT_AUTOLABEL_CONCURRENCY = 3
SPEED_WINDOW_SIZE = 20

_T = TypeVar("_T")


def get_autolabel_concurrency(concurrency: int | None = None) -> int:
    """Return validated autolabel HTTP inference window size (>= 1)."""
    value = (
        getattr(settings, "AUTOLABEL_CONCURRENCY", DEFAULT_AUTOLABEL_CONCURRENCY)
        if concurrency is None
        else concurrency
    )
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"Autolabel concurrency must be an integer >= 1, got {value!r}")
    return value


class AutoAnnotationAbortedError(RuntimeError):
    """Raised when auto-annotation stops after consecutive frame failures."""

    def __init__(self, message: str, *, failed_frames: Sequence[int] = ()) -> None:
        super().__init__(message)
        self.failed_frames = list(failed_frames)


def is_retryable_error(exc: BaseException) -> bool:
    """Return True for transient network, timeout, and 5xx HTTP errors."""
    if isinstance(
        exc,
        (
            requests.ConnectionError,
            requests.Timeout,
            requests.exceptions.ChunkedEncodingError,
            TimeoutError,
            ConnectionError,
        ),
    ):
        return True

    if isinstance(exc, requests.RequestException):
        response = getattr(exc, "response", None)
        status_code = getattr(response, "status_code", None)
        return status_code is not None and 500 <= status_code < 600

    return False


def invoke_with_retry(
    fn: Callable[[], _T],
    *,
    max_retries: int = MAX_FRAME_RETRIES,
    backoff_seconds: Sequence[float] = RETRY_BACKOFF_SECONDS,
) -> _T:
    """Invoke a callable and retry transient errors up to max_retries times."""
    for attempt in range(max_retries + 1):
        try:
            return fn()
        except Exception as exc:
            if attempt >= max_retries or not is_retryable_error(exc):
                raise
            if backoff_seconds:
                time.sleep(backoff_seconds[min(attempt, len(backoff_seconds) - 1)])

    raise AssertionError("Unreachable")


def get_valid_frames(
    frame_set: Sequence[int] | Iterable[int],
    deleted_frames: Iterable[int],
) -> list[int]:
    """Return frames from frame_set excluding deleted frames while preserving order."""
    deleted = set(deleted_frames)
    return [frame for frame in frame_set if frame not in deleted]


def _add_track_frames(track: dict[str, Any], stop_frame: int, frames: set[int]) -> None:
    keyframes = sorted(track.get("shapes") or (), key=lambda shape: shape["frame"])
    for idx, shape in enumerate(keyframes):
        if shape.get("outside"):
            continue
        end = keyframes[idx + 1]["frame"] if idx + 1 < len(keyframes) else stop_frame + 1
        frames.update(range(shape["frame"], end))

    for element in track.get("elements") or ():
        _add_track_frames(element, stop_frame, frames)


def get_annotated_frames(db_task: Task, db_job: Job | None = None) -> set[int]:
    """Return frames with a tag, a shape or a visible tracked shape in the job or the whole task."""
    if db_job is not None:
        db_jobs = [db_job]
    else:
        # Jobs are read one by one: a track without an "outside" shape ends with its segment
        db_jobs = Job.objects.filter(
            segment__task_id=db_task.id, type=JobType.ANNOTATION
        ).select_related("segment")

    frames: set[int] = set()
    for item in db_jobs:
        data = dm.task.get_job_data(item.id)
        for annotation in (*(data.get("tags") or ()), *(data.get("shapes") or ())):
            frames.add(annotation["frame"])
        for track in data.get("tracks") or ():
            _add_track_frames(track, item.segment.stop_frame, frames)
    return frames


def _cancel_pending(in_flight: deque[tuple[int, Any, Future[Any]]]) -> None:
    """Cancel queued futures and release in-flight prepared payloads."""
    while in_flight:
        _, _, future = in_flight.popleft()
        future.cancel()


def run_detector(
    function: Any,
    db_task: Any,
    *,
    threshold: float | None,
    mapping: dict[str, Any] | None,
    conv_mask_to_poly: bool,
    cleanup: bool,
    db_job: Any | None = None,
    roi: list | None = None,
    frame_set: Sequence[int] | Iterable[int],
    collector: Any,
    converter: Any,
    update_progress: Callable[..., Any],
    delete_existing: Callable[[], None],
    on_frame: Callable[[int], None] = lambda frame: None,
    concurrency: int | None = None,
) -> int:
    """Execute batch detector auto-annotation with pipelined HTTP inference and retries."""
    valid_frames = sorted(get_valid_frames(frame_set, db_task.data.deleted_frames))
    window_size = get_autolabel_concurrency(concurrency)
    frame_provider = TaskFrameProvider(db_task)

    def prepare_frame(frame: int) -> Any:
        return function.prepare(
            db_task,
            db_job=db_job,
            data={
                "frame": frame,
                "mapping": mapping,
                "threshold": threshold,
                "conv_mask_to_poly": conv_mask_to_poly,
                "roi": roi,
            },
            converter=converter,
            frame_provider=frame_provider,
        )

    def infer_prepared(prepared: Any) -> Any:
        return invoke_with_retry(partial(function.infer, prepared))

    snapshot_path: Path | None = None
    try:
        probed_first: tuple[int, dict[str, Any]] | None = None
        probe_elapsed = 0.0
        if cleanup and valid_frames:
            probe_start = time.monotonic()
            first_frame = valid_frames[0]
            prepared_first = prepare_frame(first_frame)
            raw_first = infer_prepared(prepared_first)
            first_annotations = function.postprocess(prepared_first, raw_first)
            del prepared_first, raw_first
            probe_elapsed = max(0.0, time.monotonic() - probe_start)
            probed_first = (first_frame, first_annotations)

        snapshot_path = create_snapshot(
            db_task.id,
            db_job.id if db_job else None,
            function_id=getattr(function, "id", None),
        )

        if cleanup:
            delete_existing()

        if not valid_frames:
            update_progress(1.0, [], processed_frames=0, total_frames=0, speed=None)
            return 0

        total_frames = len(valid_frames)
        processed_frames = 0
        invocation_count = 0
        failed_frames: list[int] = []
        consecutive_failures = 0
        speed_samples: deque[tuple[float, int]] = deque([(0.0, 0)], maxlen=SPEED_WINDOW_SIZE + 1)
        loop_start: float | None = None

        def current_elapsed() -> float:
            if loop_start is None:
                return probe_elapsed
            return probe_elapsed + max(0.0, time.monotonic() - loop_start)

        def record_speed(elapsed_seconds: float, completed_count: int) -> float | None:
            speed_samples.append((elapsed_seconds, completed_count))
            oldest_elapsed, oldest_count = speed_samples[0]
            dt = elapsed_seconds - oldest_elapsed
            df = completed_count - oldest_count
            if dt <= 0.0 or df <= 0:
                return None
            return df / dt

        if not update_progress(
            0.0,
            failed_frames,
            processed_frames=0,
            total_frames=total_frames,
            speed=None,
        ):
            return 0

        def record_success(frame: int, prepared: Any, raw_response: Any) -> bool:
            nonlocal invocation_count, consecutive_failures, processed_frames
            annotations = function.postprocess(prepared, raw_response)
            invocation_count += 1
            consecutive_failures = 0
            on_frame(frame)
            collector.add(annotations)
            processed_frames += 1

            speed = record_speed(current_elapsed(), processed_frames)
            if not update_progress(
                processed_frames / total_frames,
                failed_frames,
                processed_frames=processed_frames,
                total_frames=total_frames,
                speed=speed,
            ):
                return False

            if processed_frames % SUBMIT_BATCH_SIZE == 0:
                collector.submit()
            return True

        def record_failure(frame: int, exc: Exception) -> bool:
            nonlocal consecutive_failures, processed_frames
            if not is_retryable_error(exc):
                collector.submit()
                raise exc

            failed_frames.append(frame)
            consecutive_failures += 1
            processed_frames += 1
            slogger.glob.warning(
                "Auto-annotation failed on task %s%s frame %s after %s retries: %s",
                db_task.id,
                f" job {db_job.id}" if db_job else "",
                frame,
                MAX_FRAME_RETRIES,
                exc,
            )

            speed = record_speed(current_elapsed(), processed_frames)
            keep_going = update_progress(
                processed_frames / total_frames,
                failed_frames,
                processed_frames=processed_frames,
                total_frames=total_frames,
                speed=speed,
            )
            if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                collector.submit()
                raise AutoAnnotationAbortedError(
                    f"Auto-annotation stopped after {consecutive_failures} consecutive failed "
                    f"frames (last frame: {frame}): {exc}",
                    failed_frames=failed_frames,
                ) from exc

            if not keep_going:
                return False

            if processed_frames % SUBMIT_BATCH_SIZE == 0:
                collector.submit()
            return True

        if probed_first is not None:
            invocation_count += 1
            collector.add(probed_first[1])
            processed_frames += 1
            probed_first = None

            speed = record_speed(current_elapsed(), processed_frames)
            if not update_progress(
                processed_frames / total_frames,
                failed_frames,
                processed_frames=processed_frames,
                total_frames=total_frames,
                speed=speed,
            ):
                collector.submit()
                return invocation_count

            if processed_frames % SUBMIT_BATCH_SIZE == 0:
                collector.submit()

            remaining_frames = valid_frames[1:]
        else:
            remaining_frames = valid_frames

        loop_start = time.monotonic()

        if window_size == 1 or not remaining_frames:
            for frame in remaining_frames:
                prepared = None
                try:
                    prepared = prepare_frame(frame)
                    raw_response = infer_prepared(prepared)
                except Exception as exc:
                    del prepared
                    if not record_failure(frame, exc):
                        break
                    continue

                keep_going = record_success(frame, prepared, raw_response)
                del prepared, raw_response
                if not keep_going:
                    break
        else:
            frame_iter = iter(remaining_frames)
            in_flight: deque[tuple[int, Any, Future[Any]]] = deque()
            pool = ThreadPoolExecutor(max_workers=min(window_size, len(remaining_frames)))

            def submit_next() -> bool:
                next_frame = next(frame_iter, None)
                if next_frame is None:
                    return False
                prepared = prepare_frame(next_frame)
                future = pool.submit(infer_prepared, prepared)
                in_flight.append((next_frame, prepared, future))
                return True

            try:
                while len(in_flight) < window_size and submit_next():
                    pass

                while in_flight:
                    frame, prepared, future = in_flight.popleft()
                    try:
                        raw_response = future.result()
                    except Exception as exc:
                        del prepared, future
                        if not record_failure(frame, exc):
                            _cancel_pending(in_flight)
                            break
                        submit_next()
                        continue

                    keep_going = record_success(frame, prepared, raw_response)
                    del prepared, raw_response, future
                    if not keep_going:
                        _cancel_pending(in_flight)
                        break

                    submit_next()
            except BaseException:
                _cancel_pending(in_flight)
                collector.submit()
                raise
            finally:
                pool.shutdown(wait=True, cancel_futures=True)

        collector.submit()
        return invocation_count
    finally:
        if snapshot_path is not None:
            try:
                record_snapshot_post_run(
                    snapshot_path,
                    task_id=db_task.id,
                    job_id=db_job.id if db_job else None,
                )
            except Exception:
                slogger.glob.warning(
                    "Failed to record post-run snapshot digest for task %s%s",
                    db_task.id,
                    f" job {db_job.id}" if db_job else "",
                    exc_info=True,
                )
        frame_provider.unload()
