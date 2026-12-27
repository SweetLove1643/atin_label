# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

import gzip
import json
import zipfile
from io import BytesIO

from django.conf import settings
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase
from PIL import Image
from rest_framework import status

from cvat.apps.engine.middleware import SelectiveGZipMiddleware
from cvat.apps.engine.models import FrameQuality, Job, StorageMethodChoice, Task
from cvat.apps.engine.tests.utils import ApiTestBase, ForceLogin, generate_image_file
from cvat.apps.iam.models import User
from cvat.apps.redis_handler.serializers import RequestStatus


class SelectiveGZipMiddlewareTestCase(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.payload = b"0123456789abcdef" * 64  # 1024 bytes (>= GZipMiddleware 200-byte minimum)

    def _run_middleware(
        self,
        *,
        content: bytes | None = None,
        content_type: str | None = None,
        status_code: int = 200,
        response_headers: dict[str, str] | None = None,
        accept_encoding: str | None = "gzip, deflate",
    ) -> HttpResponse:
        body = self.payload if content is None else content

        def get_response(_request):
            return HttpResponse(
                body,
                status=status_code,
                content_type=content_type,
                headers=response_headers,
            )

        middleware = SelectiveGZipMiddleware(get_response)
        request_headers = {"Accept-Encoding": accept_encoding} if accept_encoding else {}
        request = self.factory.get("/api/test", headers=request_headers)
        return middleware(request)

    def test_skips_compressed_binary_content_types(self):
        for content_type in (
            "application/zip",
            "application/zip; charset=utf-8",
            "video/mp4",
            "audio/mpeg",
            "image/jpeg",
            "image/png",
            "image/webp",
            "image/gif",
            "application/pdf",
            "application/gzip",
            "application/x-tar",
        ):
            with self.subTest(content_type=content_type):
                response = self._run_middleware(content_type=content_type)
                self.assertNotIn("Content-Encoding", response.headers)
                self.assertEqual(response.content, self.payload)

    def test_skips_range_and_partial_content_responses(self):
        for content_type in ("text/plain", "application/octet-stream", "application/zip"):
            with self.subTest(content_type=content_type):
                partial = self.payload[:128]
                response = self._run_middleware(
                    content=partial,
                    content_type=content_type,
                    status_code=206,
                    response_headers={
                        "Content-Range": f"bytes 0-127/{len(self.payload)}",
                        "Content-Length": str(len(partial)),
                    },
                )
                self.assertEqual(response.status_code, 206)
                self.assertNotIn("Content-Encoding", response.headers)
                self.assertEqual(response.headers.get("Content-Length"), str(len(partial)))
                self.assertEqual(response.content, partial)

    def test_gzips_json_and_compressible_types(self):
        json_bytes = json.dumps({"items": [{"id": i, "label": "car"} for i in range(40)]}).encode()
        for content_type, body in (
            ("application/json", json_bytes),
            ("application/vnd.cvat+json", json_bytes),
            ("application/json; charset=utf-8", json_bytes),
            ("text/plain", self.payload),
            ("image/svg+xml", b"<svg>" + b"<rect width='10' height='10'/>" * 30 + b"</svg>"),
        ):
            with self.subTest(content_type=content_type):
                response = self._run_middleware(content=body, content_type=content_type)
                self.assertEqual(response.headers.get("Content-Encoding"), "gzip")
                self.assertIn("Accept-Encoding", response.headers.get("Vary", ""))
                self.assertEqual(gzip.decompress(response.content), body)

    def test_does_not_gzip_without_accept_encoding(self):
        json_bytes = json.dumps({"items": list(range(100))}).encode()
        response = self._run_middleware(
            content=json_bytes,
            content_type="application/json",
            accept_encoding=None,
        )
        self.assertNotIn("Content-Encoding", response.headers)
        self.assertEqual(response.content, json_bytes)


class ResponseCompressionAPITestCase(ApiTestBase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser(username="admin", email="", password="admin")

    def _create_image_task(self, *, use_cache: bool | None = None) -> tuple[Task, Job]:
        with ForceLogin(self.admin, self.client):
            task_response = self.client.post(
                "/api/tasks",
                data={
                    "name": "compression-and-cache-task",
                    "labels": [{"name": "car"}],
                },
                format="json",
            )
            self.assertEqual(task_response.status_code, status.HTTP_201_CREATED)
            task_id = task_response.data["id"]

            data_payload = {
                "client_files[0]": generate_image_file("img_0.jpg", size=(64, 64)),
                "client_files[1]": generate_image_file("img_1.jpg", size=(64, 64)),
                "client_files[2]": generate_image_file("img_2.jpg", size=(64, 64)),
                "image_quality": 75,
            }
            if use_cache is not None:
                data_payload["use_cache"] = use_cache

            data_response = self.client.post(f"/api/tasks/{task_id}/data", data=data_payload)
            self.assertEqual(data_response.status_code, status.HTTP_202_ACCEPTED)
            rq_id = data_response.data["rq_id"]

            status_response = self.client.get(f"/api/requests/{rq_id}")
            self.assertEqual(status_response.status_code, status.HTTP_200_OK)
            self.assertEqual(status_response.data["status"], RequestStatus.FINISHED)

        db_task = Task.objects.get(pk=task_id)
        db_job = Job.objects.get(segment__task=db_task)
        return db_task, db_job

    def test_media_responses_not_gzipped_while_json_is_gzipped(self):
        db_task, db_job = self._create_image_task()
        label = db_task.label_set.first()

        annotations_payload = {
            "version": 0,
            "tags": [],
            "tracks": [],
            "shapes": [
                {
                    "frame": i % 3,
                    "label_id": label.id,
                    "group": 0,
                    "source": "manual",
                    "score": 1.0,
                    "attributes": [],
                    "points": [1.0 + i, 2.0 + i, 20.0 + i, 30.0 + i],
                    "type": "rectangle",
                    "occluded": False,
                }
                for i in range(6)
            ],
        }

        with ForceLogin(self.admin, self.client):
            put_resp = self.client.put(
                f"/api/jobs/{db_job.id}/annotations",
                data=annotations_payload,
                format="json",
            )
            self.assertEqual(put_resp.status_code, status.HTTP_200_OK)

            # 1. Compressed chunk response: not gzipped, valid ZIP, matches X-Chunk-Size
            chunk_resp = self.client.get(
                f"/api/jobs/{db_job.id}/data",
                query_params={"type": "chunk", "quality": "compressed", "index": 0},
                headers={"Accept-Encoding": "gzip, deflate"},
            )
            self.assertEqual(chunk_resp.status_code, status.HTTP_200_OK)
            self.assertEqual(chunk_resp.headers.get("Content-Type"), "application/zip")
            self.assertNotIn("Content-Encoding", chunk_resp.headers)
            self.assertEqual(
                len(chunk_resp.content),
                int(chunk_resp.headers["X-Chunk-Size"]),
            )
            with zipfile.ZipFile(BytesIO(chunk_resp.content), mode="r") as archive:
                self.assertEqual(len(archive.namelist()), 3)

            # 2. Range request on chunk: 206 Partial Content, not gzipped, exact slice
            range_resp = self.client.get(
                f"/api/jobs/{db_job.id}/data",
                query_params={"type": "chunk", "quality": "compressed", "index": 0},
                headers={"Accept-Encoding": "gzip, deflate", "Range": "bytes=0-127"},
            )
            self.assertEqual(range_resp.status_code, status.HTTP_206_PARTIAL_CONTENT)
            self.assertNotIn("Content-Encoding", range_resp.headers)
            self.assertTrue(range_resp.headers["Content-Range"].startswith("bytes 0-127/"))
            self.assertEqual(range_resp.headers.get("Content-Length"), "128")
            self.assertEqual(range_resp.content, chunk_resp.content[:128])

            # 3. Single frame response: not gzipped, valid image
            frame_resp = self.client.get(
                f"/api/jobs/{db_job.id}/data",
                query_params={"type": "frame", "quality": "compressed", "number": 0},
                headers={"Accept-Encoding": "gzip, deflate"},
            )
            self.assertEqual(frame_resp.status_code, status.HTTP_200_OK)
            self.assertTrue(frame_resp.headers.get("Content-Type", "").startswith("image/"))
            self.assertNotIn("Content-Encoding", frame_resp.headers)
            with Image.open(BytesIO(frame_resp.content)) as frame_img:
                self.assertEqual(frame_img.size, (64, 64))

            # 4. Task & job previews: not gzipped
            for preview_url in (f"/api/tasks/{db_task.id}/preview", f"/api/jobs/{db_job.id}/preview"):
                with self.subTest(preview_url=preview_url):
                    preview_resp = self.client.get(
                        preview_url,
                        headers={"Accept-Encoding": "gzip, deflate"},
                    )
                    self.assertEqual(preview_resp.status_code, status.HTTP_200_OK)
                    self.assertTrue(
                        preview_resp.headers.get("Content-Type", "").startswith("image/")
                    )
                    self.assertNotIn("Content-Encoding", preview_resp.headers)

            # 5. Annotations JSON: gzipped and decodable
            anno_resp = self.client.get(
                f"/api/jobs/{db_job.id}/annotations",
                headers={"Accept-Encoding": "gzip, deflate"},
            )
            self.assertEqual(anno_resp.status_code, status.HTTP_200_OK)
            self.assertEqual(anno_resp.headers.get("Content-Encoding"), "gzip")
            decoded_anno = json.loads(gzip.decompress(anno_resp.content).decode("utf-8"))
            self.assertEqual(len(decoded_anno["shapes"]), 6)

            # 6. Task metadata JSON: gzipped and decodable
            task_resp = self.client.get(
                f"/api/tasks/{db_task.id}",
                headers={"Accept-Encoding": "gzip, deflate"},
            )
            self.assertEqual(task_resp.status_code, status.HTTP_200_OK)
            self.assertEqual(task_resp.headers.get("Content-Encoding"), "gzip")
            decoded_task = json.loads(gzip.decompress(task_resp.content).decode("utf-8"))
            self.assertEqual(decoded_task["id"], db_task.id)

    def test_static_cache_enabled_by_default(self):
        self.assertTrue(settings.MEDIA_CACHE_ALLOW_STATIC_CACHE)

        db_task_default, db_job_default = self._create_image_task()
        db_data_default = db_task_default.require_data()
        self.assertEqual(db_data_default.storage_method, StorageMethodChoice.FILE_SYSTEM)
        static_chunk = db_data_default.get_static_segment_chunk_path(
            0, db_job_default.segment.id, FrameQuality.COMPRESSED
        )
        self.assertTrue(static_chunk.is_file())

        db_task_cached, _ = self._create_image_task(use_cache=True)
        self.assertEqual(db_task_cached.require_data().storage_method, StorageMethodChoice.CACHE)
