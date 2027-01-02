# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

import importlib
from copy import copy
from pathlib import Path
from typing import Any, Self

import rq
from rq import Retry
from rq.job import Job as RQJob
from rq.job import JobStatus

from cvat.apps.redis_handler import signals


class DetachedJob(RQJob):
    """
    A read-only in-memory RQ job copy detached from Redis.

    It is intended for serialization paths that need a stable in-memory job view
    without refreshing the status from Redis and without mutating the real job.
    """

    @classmethod
    def create_from_job(cls, rq_job: RQJob) -> Self:
        detached_job = copy(rq_job)
        detached_job.connection = None
        detached_job.meta = rq_job.meta.copy()
        detached_job.__class__ = cls
        return detached_job

    def get_status(self, refresh: bool = False) -> JobStatus:
        return self._status

    def return_value(self, refresh: bool = False) -> Any:
        return self._result

    def set_status(self, *args: Any, **kwargs: Any) -> None:
        raise ValueError("Detached RQ job status cannot be changed")

    def save(self, *args: Any, **kwargs: Any) -> None:
        raise ValueError("Detached RQ job cannot be saved")

    @property
    def exc_info(self) -> str | None:
        return self._exc_info


def get_class_from_module(module_path: str | Path, class_name: str) -> type | None:
    module = importlib.import_module(module_path)
    klass = getattr(module, class_name, None)
    return klass


def get_class_from_full_path(full_path: str) -> type | None:
    module_path, class_name = full_path.rsplit(".", 1)
    return get_class_from_module(module_path, class_name)


def _iter_exception_chain(exc: BaseException | None):
    seen: set[int] = set()
    current = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield current
        current = current.__cause__ or (None if current.__suppress_context__ else current.__context__)


def is_retryable_exception(exc: BaseException | None) -> bool:
    if exc is None:
        return True

    import shutil
    import zipfile
    from xml.etree import ElementTree as ET

    from azure.core.exceptions import ServiceRequestError
    from botocore.exceptions import ConnectTimeoutError, EndpointConnectionError, ReadTimeoutError
    from datumaro.components.errors import DatasetError, DatasetImportError, DatasetNotFoundError
    from defusedxml import DefusedXmlException
    from django.core.exceptions import ValidationError as DjangoValidationError
    from django.db import InterfaceError, OperationalError
    from google.api_core.exceptions import RetryError
    from pottery.exceptions import PotteryError
    from psycopg2 import OperationalError as Psycopg2OperationalError
    from psycopg2.errors import LockNotAvailable
    from redis.exceptions import ConnectionError as RedisConnectionError
    from redis.exceptions import LockError as RedisLockError
    from redis.exceptions import TimeoutError as RedisTimeoutError
    from rest_framework.exceptions import ParseError, ValidationError

    from cvat.apps.dataset_manager.bindings import CvatImportError
    from cvat.apps.dataset_manager.util import LockNotAvailableError

    transient_exceptions = (
        ConnectionError,
        TimeoutError,
        LockNotAvailableError,
        InterfaceError,
        OperationalError,
        LockNotAvailable,
        Psycopg2OperationalError,
        PotteryError,
        RedisConnectionError,
        RedisTimeoutError,
        RedisLockError,
        ConnectTimeoutError,
        EndpointConnectionError,
        ReadTimeoutError,
        ServiceRequestError,
        RetryError,
    )
    non_retryable_exceptions = (
        zipfile.BadZipFile,
        zipfile.LargeZipFile,
        shutil.ReadError,
        CvatImportError,
        DatasetError,
        DatasetImportError,
        DatasetNotFoundError,
        ValidationError,
        ParseError,
        DjangoValidationError,
        ET.ParseError,
        DefusedXmlException,
        ValueError,  # wrong data, for example a label that the task does not have
    )

    for current in _iter_exception_chain(exc):
        if isinstance(current, transient_exceptions):
            return True

    return not isinstance(exc, non_retryable_exceptions)


def rq_job_will_be_retried(rq_job: RQJob, exc_value: BaseException | None = None) -> bool:
    return bool(rq_job.retries_left and rq_job.retries_left > 0) and is_retryable_exception(
        exc_value
    )


def build_job_retry(intervals: list[int]) -> Retry | None:
    if not intervals:
        return None

    return Retry(max=len(intervals), interval=list(intervals))


def send_request_succeeded_signal(
    rq_job: RQJob,
    connection: Any,
    result: Any,
) -> None:
    from cvat.apps.engine.rq import BaseRQMeta

    request_manager_cls_path = BaseRQMeta.for_job(rq_job).request_manager_cls
    sender = (
        get_class_from_full_path(full_path=request_manager_cls_path)
        if request_manager_cls_path
        else None
    )

    _ = signals.request_succeeded.send_robust(
        sender=sender,
        rq_job=rq_job,
        result=result,
        status=JobStatus.FINISHED,
        exc_type=None,
        exc_value=None,
        exc_traceback=None,
    )


def send_request_failed_signal(
    rq_job: RQJob,
    connection: Any,
    exc_type: type[BaseException],
    exc_value: BaseException,
    exc_traceback: Any,
) -> None:
    from cvat.apps.engine.rq import BaseRQMeta, save_job_failure_metadata

    meta = BaseRQMeta.for_job(rq_job)

    if rq_job_will_be_retried(rq_job=rq_job, exc_value=exc_value):
        meta.reset_on_retry()
        return

    if rq_job.retries_left and rq_job.retries_left > 0:
        rq_job.retries_left = 0
        if rq_job.connection is not None:
            rq_job.connection.hset(rq_job.key, "retries_left", 0)

    save_job_failure_metadata(rq_job, exc_type, exc_value)

    request_manager_cls_path = meta.request_manager_cls
    sender = (
        get_class_from_full_path(full_path=request_manager_cls_path)
        if request_manager_cls_path
        else None
    )

    _ = signals.request_failed.send_robust(
        sender=sender,
        rq_job=rq_job,
        result=None,
        status=JobStatus.FAILED,
        exc_type=exc_type,
        exc_value=exc_value,
        exc_traceback=exc_traceback,
    )


def get_current_job_attempt() -> int:
    job = rq.get_current_job()

    if job is None:
        raise ValueError("Cannot determine current job outside of an RQ job context")

    if job.retry_intervals is None or job.retries_left is None:
        return 1

    max_retry_attempts = len(job.retry_intervals)
    retries_left = job.retries_left
    # NOTE @sosov: first ever attempt is not scored as a "retry" attempt,
    # so on it max_retry_attempts == retries_left; the "+ 1" makes the
    # current overall attempt 1-based.
    return max_retry_attempts - retries_left + 1
