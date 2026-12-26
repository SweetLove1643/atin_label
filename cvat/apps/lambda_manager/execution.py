# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import time
from collections.abc import Callable, Iterable, Sequence
from typing import Any, TypeVar

import requests

from cvat.apps.engine.log import ServerLogManager
from cvat.apps.lambda_manager.snapshots import create_snapshot

slogger = ServerLogManager(__name__)

MAX_FRAME_RETRIES = 2
MAX_CONSECUTIVE_FAILURES = 10
SUBMIT_BATCH_SIZE = 100
RETRY_BACKOFF_SECONDS = (0.5, 1.0)

_T = TypeVar("_T")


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
    update_progress: Callable[[float, list[int]], Any],
    delete_existing: Callable[[], None],
) -> int:
    """Execute batch detector auto-annotation with first-frame probe, snapshots, and retries."""
    valid_frames = get_valid_frames(frame_set, db_task.data.deleted_frames)

    def invoke_frame(frame: int) -> dict[str, Any]:
        return invoke_with_retry(
            lambda: function.invoke(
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
            )
        )

    probed_first: tuple[int, dict[str, Any]] | None = None
    if cleanup and valid_frames:
        first_frame = valid_frames[0]
        first_annotations = invoke_frame(first_frame)
        probed_first = (first_frame, first_annotations)

    create_snapshot(db_task.id, db_job.id if db_job else None)

    if cleanup:
        delete_existing()

    if not valid_frames:
        update_progress(1.0, [])
        return 0

    total_frames = len(valid_frames)
    processed_frames = 0
    invocation_count = 0
    failed_frames: list[int] = []
    consecutive_failures = 0

    if not update_progress(0.0, failed_frames):
        return 0

    for frame in valid_frames:
        if probed_first is not None and frame == probed_first[0]:
            annotations = probed_first[1]
            probed_first = None
        else:
            try:
                annotations = invoke_frame(frame)
            except Exception as exc:
                if not is_retryable_error(exc):
                    collector.submit()
                    raise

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

                keep_going = update_progress(processed_frames / total_frames, failed_frames)
                if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                    collector.submit()
                    raise AutoAnnotationAbortedError(
                        f"Auto-annotation stopped after {consecutive_failures} consecutive failed "
                        f"frames (last frame: {frame}): {exc}",
                        failed_frames=failed_frames,
                    ) from exc

                if not keep_going:
                    break

                if processed_frames % SUBMIT_BATCH_SIZE == 0:
                    collector.submit()
                continue

        invocation_count += 1
        consecutive_failures = 0
        collector.add(annotations)
        processed_frames += 1

        if not update_progress(processed_frames / total_frames, failed_frames):
            break

        if processed_frames % SUBMIT_BATCH_SIZE == 0:
            collector.submit()

    collector.submit()
    return invocation_count
