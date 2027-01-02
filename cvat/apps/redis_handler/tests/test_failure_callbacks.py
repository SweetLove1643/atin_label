# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

import shutil
import unittest
import zipfile
from unittest import mock

from django.conf import settings
from django.db import OperationalError as DjangoOperationalError
from fakeredis import FakeRedis
from rest_framework.exceptions import NotFound, ValidationError
from rq import Queue, Retry, SimpleWorker
from rq.job import Job

from cvat.apps.dataset_manager.bindings import CvatImportError
from cvat.apps.dataset_manager.util import LockNotAvailableError

from cvat.apps.engine.cache import (
    Callback,
    ChunkCreationError,
    enqueue_create_chunk_job,
    wait_for_rq_job,
)
from cvat.apps.engine.rq import BaseRQMeta, save_job_failure_metadata
from cvat.apps.engine.views import rq_exception_handler
from cvat.apps.redis_handler.serializers import RequestSerializer
from cvat.apps.redis_handler.utils import send_request_failed_signal


def missing_cloud_image():
    raise NotFound("Cloud image is missing")


class TestChunkFailureMetadata(unittest.TestCase):
    def test_failure_is_available_before_global_exception_handler(self):
        connection = FakeRedis()
        self.addCleanup(connection.close)
        queue = Queue(settings.CVAT_QUEUES.CHUNKS.value, connection=connection)
        job = enqueue_create_chunk_job(queue, "test-chunk", Callback(callable=missing_cloud_image))
        worker = SimpleWorker([queue], connection=connection, prepare_for_work=False)

        def read_failed_job(*args, **kwargs):
            # RQ has published FAILED, but has not run the global exception handlers yet.
            reader_job = Job.fetch(job.id, connection=connection)
            self.assertTrue(reader_job.is_failed)
            with self.assertRaises(NotFound) as caught:
                wait_for_rq_job(reader_job)
            self.assertEqual(str(caught.exception.detail), "Cloud image is missing")

        with mock.patch.object(worker, "handle_exception", side_effect=read_failed_job) as handler:
            self.assertFalse(worker.perform_job(job, queue))
        handler.assert_called_once()

    def test_failure_without_metadata_uses_fallback(self):
        job = mock.Mock(meta={})
        job.get_status.return_value = "failed"
        with self.assertRaisesRegex(ChunkCreationError, "Cannot create chunk"):
            wait_for_rq_job(job)


def failing_request():
    try:
        raise RuntimeError("Internal cause")
    except RuntimeError as cause:
        raise ValueError("Request failed") from cause


def raise_by_kind(kind: str):
    if kind == "bad_zip":
        raise zipfile.BadZipFile("File is not a zip file")
    if kind == "read_error":
        raise shutil.ReadError("Archive is not a zip file")
    if kind == "cvat_import":
        raise CvatImportError("Invalid ZIP archive")
    if kind == "validation":
        raise ValidationError("Invalid backup archive")
    if kind == "lock":
        raise LockNotAvailableError("Lock busy")
    if kind == "connection":
        raise ConnectionError("Connection lost")
    if kind == "db_operational":
        raise DjangoOperationalError("Database temporarily unavailable")
    if kind == "wrapped_connection":
        try:
            raise ConnectionError("Network reset")
        except ConnectionError as cause:
            raise ValidationError("Download failed") from cause
    raise AssertionError(f"Unknown kind: {kind}")


class TestRequestFailureMetadata(unittest.TestCase):
    def setUp(self):
        self.connection = FakeRedis()
        self.addCleanup(self.connection.close)
        self.queue = Queue(settings.CVAT_QUEUES.IMPORT_DATA.value, connection=self.connection)
        self.worker = SimpleWorker([self.queue], connection=self.connection, prepare_for_work=False)

    def test_message_is_available_before_global_exception_handler(self):
        job = self.queue.enqueue(failing_request, on_failure=send_request_failed_signal)

        def read_failed_job(*args, **kwargs):
            reader_job = Job.fetch(job.id, connection=self.connection)
            self.assertTrue(reader_job.is_failed)
            serializer = RequestSerializer()
            serializer._base_rq_job_meta = BaseRQMeta.for_job(reader_job)
            self.assertEqual(serializer.get_message(reader_job), "ValueError: Request failed\n")

        with mock.patch.object(
            self.worker, "handle_exception", side_effect=read_failed_job
        ) as handler:
            self.assertFalse(self.worker.perform_job(job, self.queue))
        handler.assert_called_once()

    def test_retry_does_not_save_terminal_failure_or_send_signal(self):
        job = self.queue.enqueue(
            raise_by_kind,
            args=("connection",),
            on_failure=send_request_failed_signal,
            retry=Retry(max=1),
        )
        with (
            mock.patch(
                "cvat.apps.redis_handler.utils.signals.request_failed.send_robust"
            ) as signal,
            mock.patch.object(self.worker, "handle_exception"),
        ):
            self.assertFalse(self.worker.perform_job(job, self.queue))
        reader_job = Job.fetch(job.id, connection=self.connection)
        self.assertTrue(reader_job.is_queued)
        self.assertIsNone(BaseRQMeta.for_job(reader_job).formatted_exception)
        signal.assert_not_called()

    def test_global_handler_preserves_existing_metadata_and_fills_missing_metadata(self):
        for already_saved in (False, True):
            with self.subTest(already_saved=already_saved):
                job = self.queue.enqueue(failing_request)
                job.set_status("failed")
                error = ValueError("Request failed")
                if already_saved:
                    save_job_failure_metadata(job, type(error), error)
                with mock.patch(
                    "cvat.apps.engine.views.save_job_failure_metadata",
                    wraps=save_job_failure_metadata,
                ) as save:
                    rq_exception_handler(job, type(error), error, None)
                self.assertEqual(save.call_count, 0 if already_saved else 1)
                reader_job = Job.fetch(job.id, connection=self.connection)
                self.assertEqual(
                    BaseRQMeta.for_job(reader_job).formatted_exception,
                    "ValueError: Request failed\n",
                )

    def test_non_retryable_exceptions_fail_immediately_without_retry(self):
        for kind in ("bad_zip", "read_error", "cvat_import", "validation"):
            with self.subTest(kind=kind):
                job = self.queue.enqueue(
                    raise_by_kind,
                    args=(kind,),
                    on_failure=send_request_failed_signal,
                    retry=Retry(max=3, interval=[10, 20, 30]),
                )
                with (
                    mock.patch(
                        "cvat.apps.redis_handler.utils.signals.request_failed.send_robust"
                    ) as signal,
                    mock.patch.object(self.worker, "handle_exception"),
                ):
                    self.assertFalse(self.worker.perform_job(job, self.queue))

                reader_job = Job.fetch(job.id, connection=self.connection)
                self.assertTrue(reader_job.is_failed)
                self.assertEqual(reader_job.retries_left, 0)
                self.assertNotIn(job.id, self.queue.scheduled_job_registry.get_job_ids())
                self.assertIsNotNone(BaseRQMeta.for_job(reader_job).formatted_exception)
                signal.assert_called_once()

                if kind == "validation":
                    serializer = RequestSerializer()
                    serializer._base_rq_job_meta = BaseRQMeta.for_job(reader_job)
                    self.assertEqual(
                        serializer.get_message(reader_job),
                        "Invalid backup archive",
                    )

    def test_temporary_errors_keep_retries(self):
        for kind in ("lock", "connection", "db_operational", "wrapped_connection"):
            with self.subTest(kind=kind):
                job = self.queue.enqueue(
                    raise_by_kind,
                    args=(kind,),
                    on_failure=send_request_failed_signal,
                    retry=Retry(max=3, interval=[10, 20, 30]),
                )
                with (
                    mock.patch(
                        "cvat.apps.redis_handler.utils.signals.request_failed.send_robust"
                    ) as signal,
                    mock.patch.object(self.worker, "handle_exception"),
                ):
                    self.assertFalse(self.worker.perform_job(job, self.queue))

                reader_job = Job.fetch(job.id, connection=self.connection)
                self.assertEqual(reader_job.get_status(refresh=False), "scheduled")
                self.assertEqual(reader_job.retries_left, 2)
                self.assertIn(job.id, self.queue.scheduled_job_registry.get_job_ids())
                self.assertIsNone(BaseRQMeta.for_job(reader_job).formatted_exception)
                signal.assert_not_called()
