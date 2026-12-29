# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import rq
from django.core.exceptions import ValidationError
from rest_framework import status

from cvat.apps.engine.models import Job, RequestAction, RequestTarget
from cvat.apps.engine.rq import RequestId
from cvat.apps.engine.utils import take_by

ACTIVE_JOB_STATUSES = frozenset(
    {
        rq.job.JobStatus.QUEUED,
        rq.job.JobStatus.STARTED,
        rq.job.JobStatus.DEFERRED,
        rq.job.JobStatus.SCHEDULED,
    }
)


def build_request_id(task_id: int, job_id: int | None = None) -> str:
    """Build the RQ request ID targeting either a job or a full task."""
    if job_id is not None:
        return RequestId(
            action=RequestAction.AUTOANNOTATE,
            target=RequestTarget.JOB,
            target_id=job_id,
        ).render()
    return RequestId(
        action=RequestAction.AUTOANNOTATE,
        target=RequestTarget.TASK,
        target_id=task_id,
    ).render()


def is_rq_job_active(rq_job: rq.job.Job | None) -> bool:
    """Return True if an RQ job exists and has not reached a terminal state."""
    return rq_job is not None and rq_job.get_status(refresh=False) in ACTIVE_JOB_STATUSES


def _check_active_conflicts(
    queue,
    *,
    task_id: int,
    job_id: int | None,
    same_target_message: str,
    parent_task_message: str,
    child_job_message_template: str,
) -> tuple[str, rq.job.Job | None]:
    task_rq_id = build_request_id(task_id)
    rq_id = build_request_id(task_id, job_id)

    if job_id is not None:
        task_rq_job = queue.fetch_job(task_rq_id)
        if is_rq_job_active(task_rq_job):
            raise ValidationError(parent_task_message, code=status.HTTP_409_CONFLICT)

        target_rq_job = queue.fetch_job(rq_id)
        if is_rq_job_active(target_rq_job):
            raise ValidationError(same_target_message, code=status.HTTP_409_CONFLICT)
    else:
        target_rq_job = queue.fetch_job(task_rq_id)
        if is_rq_job_active(target_rq_job):
            raise ValidationError(same_target_message, code=status.HTTP_409_CONFLICT)

        child_job_ids = list(
            Job.objects.filter(segment__task_id=task_id).values_list("id", flat=True)
        )
        for id_chunk in take_by(child_job_ids, 1000):
            child_rq_ids = [build_request_id(task_id, child_id) for child_id in id_chunk]
            child_rq_jobs = queue.job_class.fetch_many(child_rq_ids, queue.connection)
            for child_id, child_rq_job in zip(id_chunk, child_rq_jobs):
                if is_rq_job_active(child_rq_job):
                    raise ValidationError(
                        child_job_message_template.format(child_id=child_id),
                        code=status.HTTP_409_CONFLICT,
                    )

    return rq_id, target_rq_job


def check_and_clear_conflicts(queue, *, task_id: int, job_id: int | None) -> str:
    """Validate task/job concurrency conflicts, clear terminal target job, and return rq_id."""
    rq_id, target_rq_job = _check_active_conflicts(
        queue,
        task_id=task_id,
        job_id=job_id,
        same_target_message=(
            f"Only one running request is allowed for the same job #{job_id}"
            if job_id is not None
            else f"Only one running request is allowed for the same task #{task_id}"
        ),
        parent_task_message=(
            f"Cannot run auto-annotation on job #{job_id} while task #{task_id} is running"
        ),
        child_job_message_template=(
            f"Cannot run auto-annotation on task #{task_id} while job #{{child_id}} is running"
        ),
    )

    if target_rq_job is not None:
        target_rq_job.delete()

    return rq_id


def ensure_run_is_unchanged(queue, *, rq_id: str, enqueued_at) -> None:
    """Raise HTTP 409 if a finished run was replaced or removed since it was read."""
    rq_job = queue.fetch_job(rq_id)
    if rq_job is None or rq_job.enqueued_at != enqueued_at or is_rq_job_active(rq_job):
        raise ValidationError(
            "The run was started again or removed, reload the list of requests",
            code=status.HTTP_409_CONFLICT,
        )


def ensure_no_active_runs(queue, *, task_id: int, job_id: int | None) -> None:
    """Raise HTTP 409 ValidationError if an auto-annotation run is active on the target."""
    _check_active_conflicts(
        queue,
        task_id=task_id,
        job_id=job_id,
        same_target_message=(
            f"Cannot restore snapshot while auto-annotation is active on job #{job_id}"
            if job_id is not None
            else f"Cannot restore snapshot while auto-annotation is active on task #{task_id}"
        ),
        parent_task_message=(
            f"Cannot restore snapshot on job #{job_id} while auto-annotation is active on task #{task_id}"
        ),
        child_job_message_template=(
            f"Cannot restore snapshot on task #{task_id} while auto-annotation is active on job #{{child_id}}"
        ),
    )
