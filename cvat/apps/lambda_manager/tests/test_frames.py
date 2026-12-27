# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import base64
import gc
import io
import math
import threading
import time
import weakref
from unittest import mock

import av
import numpy as np
import requests
from django.conf import settings
from django.db.backends.utils import CursorWrapper
from django.http import HttpResponseBadRequest, HttpResponseServerError
from django.test import override_settings
from PIL import Image, ImageDraw
from rest_framework import status

from cvat.apps.engine.media_io.frame_provider import (
    FrameOutputType,
    IFrameProvider,
    SegmentFrameProvider,
    TaskFrameProvider,
)
from cvat.apps.engine.media_io.media_chunks import BufferChunkLoader, FileChunkLoader
from cvat.apps.engine.models import DataChoice, Task
from cvat.apps.engine.tests.utils import ForceLogin, get_paginated_collection
from cvat.apps.lambda_manager.execution import get_autolabel_concurrency, run_detector
from cvat.apps.lambda_manager.gateways import AIEngineGateway
from cvat.apps.lambda_manager.tests.test_lambda import (
    LAMBDA_FUNCTIONS_PATH,
    LAMBDA_REQUESTS_PATH,
    _LambdaTestCaseBase,
    id_function_detector,
    id_function_interactor,
    id_function_tracker,
)
from cvat.apps.lambda_manager.tests.test_safety import _strip_ids
from cvat.apps.lambda_manager.views import (
    DetectionResultCollector,
    DetectionResultConverter,
    LambdaFunction,
    PreparedInvocation,
)


def _generate_textured_image_file(
    filename: str, *, fmt: str = "JPEG", size: tuple[int, int] = (64, 64), seed: int = 0
) -> io.BytesIO:
    rng = np.random.default_rng(seed)
    arr = rng.integers(20, 235, size=(size[1], size[0], 3), dtype=np.uint8)
    image = Image.fromarray(arr, mode="RGB")
    draw = ImageDraw.Draw(image)
    draw.rectangle([8, 8, size[0] // 2, size[1] // 2], fill=(200, 40, 40), outline=(255, 255, 255))
    buf = io.BytesIO()
    if fmt.upper() == "JPEG":
        image.save(buf, format="JPEG", quality=92)
    else:
        image.save(buf, format=fmt)
    buf.name = filename
    buf.seek(0)
    return buf


def _generate_video_bytes(
    filename: str, *, width: int = 192, height: int = 144, frame_count: int = 10, fps: int = 24
) -> io.BytesIO:
    buf = io.BytesIO()
    ext = filename.rsplit(".", 1)[-1]
    with av.open(buf, mode="w", format=ext) as container:
        stream = container.add_stream("mpeg4", rate=fps)
        stream.width = width
        stream.height = height
        stream.pix_fmt = "yuv420p"

        yy, xx = np.mgrid[0:height, 0:width]
        for idx in range(frame_count):
            img = np.empty((height, width, 3), dtype=np.uint8)
            img[:, :, 0] = np.clip(
                128.0 + 95.0 * np.sin(2.0 * math.pi * (xx / width + idx / frame_count)),
                0,
                255,
            ).astype(np.uint8)
            img[:, :, 1] = np.clip(
                128.0 + 95.0 * np.sin(2.0 * math.pi * (yy / height + idx / frame_count + 0.33)),
                0,
                255,
            ).astype(np.uint8)
            img[:, :, 2] = np.clip(
                128.0 + 95.0 * np.cos(2.0 * math.pi * ((xx + yy) / (width + height) + idx / frame_count)),
                0,
                255,
            ).astype(np.uint8)
            frame = av.VideoFrame.from_ndarray(img, format="rgb24")
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)

    buf.name = filename
    buf.seek(0)
    return buf


def _make_http_error(status_code: int) -> requests.HTTPError:
    response = (
        HttpResponseBadRequest() if 400 <= status_code < 500 else HttpResponseServerError()
    )
    response.status_code = status_code
    err = requests.HTTPError(f"HTTP {status_code}")
    err.response = response
    return err


class FrameProviderReuseTests(_LambdaTestCaseBase):
    def setUp(self):
        super().setUp()
        sleep_patcher = mock.patch("cvat.apps.lambda_manager.execution.time.sleep")
        sleep_patcher.start()
        self.addCleanup(sleep_patcher.stop)

    def _create_72_frame_image_task(self) -> dict:
        files = {
            f"client_files[{i}]": _generate_textured_image_file(
                f"frame_{i:03d}.jpg", fmt="JPEG", size=(64, 64), seed=i
            )
            for i in range(72)
        }
        files["image_quality"] = 75
        files["chunk_size"] = 36
        files["use_cache"] = True
        return self._create_task(
            {"name": "images_72", "labels": [{"name": "car"}]},
            files,
            owner=self.owner,
        )

    def _create_72_frame_video_task(self) -> dict:
        video = _generate_video_bytes("video_72.mp4", width=160, height=120, frame_count=72, fps=24)
        data = {
            "client_files[0]": video,
            "image_quality": 75,
            "use_zip_chunks": False,
            "use_cache": True,
        }
        return self._create_task(
            {"name": "video_72", "labels": [{"name": "car"}]},
            data,
            owner=self.owner,
        )

    def test_72_consecutive_frames_chunk_36_reads_chunks_exactly_twice(self):
        for kind, factory in (
            ("images", self._create_72_frame_image_task),
            ("video", self._create_72_frame_video_task),
        ):
            with self.subTest(kind=kind):
                task = factory()
                db_task = Task.objects.select_related("data").get(pk=task["id"])
                self.assertEqual(db_task.data.size, 72)
                self.assertEqual(db_task.data.chunk_size, 36)
                if kind == "video":
                    self.assertEqual(db_task.data.original_chunk_type, DataChoice.VIDEO)

                read_chunk_calls: list[tuple[type, int]] = []
                orig_buf_read = BufferChunkLoader.read_chunk
                orig_file_read = FileChunkLoader.read_chunk

                def spy_buf_read(loader_self, chunk_id):
                    read_chunk_calls.append((BufferChunkLoader, chunk_id))
                    return orig_buf_read(loader_self, chunk_id)

                def spy_file_read(loader_self, chunk_id):
                    read_chunk_calls.append((FileChunkLoader, chunk_id))
                    return orig_file_read(loader_self, chunk_id)

                orig_task_unload = TaskFrameProvider.unload
                orig_seg_unload = SegmentFrameProvider.unload
                task_unloads = 0
                seg_unloads = 0

                def spy_task_unload(provider_self):
                    nonlocal task_unloads
                    task_unloads += 1
                    return orig_task_unload(provider_self)

                def spy_seg_unload(provider_self):
                    nonlocal seg_unloads
                    seg_unloads += 1
                    return orig_seg_unload(provider_self)

                with (
                    mock.patch.object(
                        BufferChunkLoader, "read_chunk", autospec=True, side_effect=spy_buf_read
                    ),
                    mock.patch.object(
                        FileChunkLoader, "read_chunk", autospec=True, side_effect=spy_file_read
                    ),
                    mock.patch.object(
                        TaskFrameProvider, "unload", autospec=True, side_effect=spy_task_unload
                    ),
                    mock.patch.object(
                        SegmentFrameProvider, "unload", autospec=True, side_effect=spy_seg_unload
                    ),
                ):
                    resp = self._post_request(
                        LAMBDA_REQUESTS_PATH,
                        self.admin,
                        data={
                            "function": id_function_detector,
                            "task": task["id"],
                            "cleanup": True,
                            "mapping": {"car": {"name": "car"}},
                        },
                    )
                    self.assertEqual(resp.status_code, status.HTTP_200_OK)
                    req_id = resp.data["id"]
                    self.assertEqual(self._wait_lambda_request(req_id), "finished")
                    self._delete_lambda_request(req_id)

                self.assertEqual(len(read_chunk_calls), 2)
                self.assertEqual([chunk_id for _, chunk_id in read_chunk_calls], [0, 1])
                self.assertGreaterEqual(task_unloads, 1)
                self.assertGreaterEqual(seg_unloads, 1)

    def test_frame_provider_unloaded_on_probe_and_mid_run_errors(self):
        task = self._create_task(
            {"name": "unload_on_error", "labels": [{"name": "car"}]},
            {
                **{
                    f"client_files[{i}]": _generate_textured_image_file(f"img_{i}.jpg", seed=i)
                    for i in range(4)
                },
                "image_quality": 75,
            },
            owner=self.owner,
        )

        for case_name, cleanup, fail_frame in (
            ("probe_failure", True, 0),
            ("mid_run_4xx", False, 2),
        ):
            with self.subTest(case=case_name):
                task_unloads = 0
                seg_unloads = 0
                orig_task_unload = TaskFrameProvider.unload
                orig_seg_unload = SegmentFrameProvider.unload

                def spy_task_unload(provider_self):
                    nonlocal task_unloads
                    task_unloads += 1
                    return orig_task_unload(provider_self)

                def spy_seg_unload(provider_self):
                    nonlocal seg_unloads
                    seg_unloads += 1
                    return orig_seg_unload(provider_self)

                orig_prepare = LambdaFunction.prepare
                payload_frames: dict[int, int] = {}
                lock = threading.Lock()

                def track_prepare(fn_self, db_task_arg, data, **kwargs):
                    prepared = orig_prepare(fn_self, db_task_arg, data, **kwargs)
                    with lock:
                        payload_frames[id(prepared.payload)] = data["frame"]
                    return prepared

                def fail_at_frame(func, payload):
                    with lock:
                        frame = payload_frames[id(payload)]
                    if frame == fail_frame:
                        raise _make_http_error(400)
                    return [
                        {
                            "confidence": "0.9",
                            "label": "car",
                            "points": [1, 1, 10, 10],
                            "type": "rectangle",
                        }
                    ]

                with (
                    mock.patch.object(
                        TaskFrameProvider, "unload", autospec=True, side_effect=spy_task_unload
                    ),
                    mock.patch.object(
                        SegmentFrameProvider, "unload", autospec=True, side_effect=spy_seg_unload
                    ),
                    mock.patch.object(
                        LambdaFunction, "prepare", autospec=True, side_effect=track_prepare
                    ),
                    mock.patch(
                        "cvat.apps.lambda_manager.gateways.AIEngineGateway.invoke",
                        side_effect=fail_at_frame,
                    ),
                ):
                    resp = self._post_request(
                        LAMBDA_REQUESTS_PATH,
                        self.admin,
                        data={
                            "function": id_function_detector,
                            "task": task["id"],
                            "cleanup": cleanup,
                            "mapping": {"car": {"name": "car"}},
                        },
                    )
                    self.assertEqual(resp.status_code, status.HTTP_200_OK)
                    req_id = resp.data["id"]
                    self.assertEqual(self._wait_lambda_request(req_id), "failed")
                    self._delete_lambda_request(req_id)

                self.assertEqual(task_unloads, 1)
                self.assertGreaterEqual(seg_unloads, 1)

    def test_optional_frame_provider_none_preserves_legacy_behavior(self):
        task = self._create_task(
            {"name": "legacy_no_provider", "labels": [{"name": "car"}]},
            {
                "client_files[0]": _generate_textured_image_file("img_0.jpg", seed=1),
                "image_quality": 75,
            },
            owner=self.owner,
        )
        db_task = Task.objects.select_related("data").get(pk=task["id"])
        lambda_func = AIEngineGateway().get(id_function_detector)
        converter = DetectionResultConverter(db_task)

        b64_direct = lambda_func._get_image(db_task, 0)
        b64_unbound = LambdaFunction._get_image(None, db_task, 0)
        self.assertEqual(b64_direct, b64_unbound)

        roi_b64, parsed_roi = lambda_func._get_roi(db_task, 0, [5, 5, 25, 30])
        self.assertEqual(parsed_roi, {"xtl": 5, "ytl": 5, "xbr": 25, "ybr": 30, "image_width": 64, "image_height": 64})
        with Image.open(io.BytesIO(base64.b64decode(roi_b64))) as crop:
            self.assertEqual(crop.size, (20, 25))

        res = lambda_func.invoke(db_task, {"frame": 0}, converter=converter)
        self.assertEqual(len(res["shapes"]), 4)

    def test_run_detector_iterates_frames_in_ascending_order(self):
        task = self._create_task(
            {"name": "ascending_order", "labels": [{"name": "car"}]},
            {
                **{
                    f"client_files[{i}]": _generate_textured_image_file(f"img_{i}.jpg", seed=i)
                    for i in range(6)
                },
                "image_quality": 75,
            },
            owner=self.owner,
        )
        db_task = Task.objects.select_related("data").get(pk=task["id"])
        lambda_func = AIEngineGateway().get(id_function_detector)
        converter = DetectionResultConverter(db_task)
        collector = DetectionResultCollector(db_task, None)

        requested_frames: list[int] = []
        orig_get_frame = TaskFrameProvider.get_frame

        def spy_get_frame(provider_self, frame_number, **kwargs):
            requested_frames.append(frame_number)
            return orig_get_frame(provider_self, frame_number, **kwargs)

        with mock.patch.object(
            TaskFrameProvider, "get_frame", autospec=True, side_effect=spy_get_frame
        ):
            run_detector(
                lambda_func,
                db_task,
                threshold=0.5,
                mapping={"car": {"name": "car"}},
                conv_mask_to_poly=False,
                cleanup=False,
                frame_set=[5, 1, 4, 0, 3, 2],
                collector=collector,
                converter=converter,
                update_progress=lambda p, f, **kwargs: True,
                delete_existing=lambda: None,
                concurrency=1,
            )

        self.assertEqual(requested_frames, [0, 1, 2, 3, 4, 5])


class VideoFrameJpegEncodingTests(_LambdaTestCaseBase):
    def _create_video_task(self) -> dict:
        video = _generate_video_bytes("clip.mp4", width=192, height=144, frame_count=10, fps=24)
        return self._create_task(
            {"name": "video_jpeg_test", "labels": [{"name": "car"}]},
            {
                "client_files[0]": video,
                "image_quality": 75,
                "use_zip_chunks": False,
                "use_cache": True,
            },
            owner=self.owner,
        )

    def test_detector_receives_lossless_bmp_video_frames_full_and_roi(self):
        task = self._create_video_task()
        db_task = Task.objects.select_related("data").get(pk=task["id"])
        self.assertEqual(db_task.data.original_chunk_type, DataChoice.VIDEO)

        provider = TaskFrameProvider(db_task)
        try:
            png_bytes = provider.get_frame(0).data.getvalue()
        finally:
            provider.unload()
        self.assertTrue(png_bytes.startswith(b"\x89PNG\r\n\x1a\n"))

        with Image.open(io.BytesIO(png_bytes)) as png_img:
            png_rgb = np.asarray(png_img.convert("RGB"), dtype=np.float64)

        captured_payloads: list[dict] = []

        def capture_invoke(func, payload):
            captured_payloads.append(dict(payload))
            return [
                {
                    "confidence": "0.95",
                    "label": "car",
                    "points": [2, 2, 20, 20],
                    "type": "rectangle",
                }
            ]

        with mock.patch(
            "cvat.apps.lambda_manager.gateways.AIEngineGateway.invoke",
            side_effect=capture_invoke,
        ):
            full_resp = self._post_request(
                f"{LAMBDA_FUNCTIONS_PATH}/{id_function_detector}",
                self.admin,
                data={"task": task["id"], "frame": 0},
            )
            self.assertEqual(full_resp.status_code, status.HTTP_200_OK)

            roi_resp = self._post_request(
                f"{LAMBDA_FUNCTIONS_PATH}/{id_function_detector}",
                self.admin,
                data={"task": task["id"], "frame": 0, "roi": [10, 12, 110, 92]},
            )
            self.assertEqual(roi_resp.status_code, status.HTTP_200_OK)

        full_bytes = captured_payloads[0]["image"]
        self.assertIsInstance(full_bytes, bytes)
        self.assertTrue(full_bytes.startswith(b"BM"))
        with Image.open(io.BytesIO(full_bytes)) as bmp_img:
            self.assertEqual(bmp_img.format, "BMP")
            self.assertEqual(bmp_img.size, (192, 144))
            bmp_rgb = np.asarray(bmp_img.convert("RGB"), dtype=np.float64)

        np.testing.assert_array_equal(png_rgb, bmp_rgb)

        roi_bytes = captured_payloads[1]["image"]
        self.assertIsInstance(roi_bytes, bytes)
        self.assertTrue(roi_bytes.startswith(b"BM"))
        with Image.open(io.BytesIO(roi_bytes)) as roi_img:
            self.assertEqual(roi_img.format, "BMP")
            self.assertEqual(roi_img.size, (100, 80))
            np.testing.assert_array_equal(
                png_rgb[12:92, 10:110], np.asarray(roi_img.convert("RGB"), dtype=np.float64)
            )

    def test_export_api_and_non_detector_lambda_still_receive_png_on_video_task(self):
        task = self._create_video_task()
        db_task = Task.objects.select_related("data").get(pk=task["id"])

        provider = TaskFrameProvider(db_task)
        try:
            default_frame = provider.get_frame(0)
            self.assertEqual(default_frame.mime, "image/png")
            self.assertTrue(default_frame.data.getvalue().startswith(b"\x89PNG\r\n\x1a\n"))

            av_frame, _ = provider._get_segment_frame_provider(0)._get_raw_frame(0)
            self.assertTrue(
                IFrameProvider._av_frame_to_png_bytes(av_frame)
                .getvalue()
                .startswith(b"\x89PNG\r\n\x1a\n")
            )
        finally:
            provider.unload()

        captured_payloads: list[dict] = []

        def capture_non_detector(func, payload):
            captured_payloads.append(dict(payload))
            if func.id == id_function_interactor:
                return [[5, 5], [15, 5], [15, 15]]
            return {"shapes": [[5.0, 5.0, 20.0, 20.0]], "states": [{"ok": True}]}

        with mock.patch(
            "cvat.apps.lambda_manager.gateways.AIEngineGateway.invoke",
            side_effect=capture_non_detector,
        ):
            interactor_resp = self._post_request(
                f"{LAMBDA_FUNCTIONS_PATH}/{id_function_interactor}",
                self.admin,
                data={
                    "task": task["id"],
                    "frame": 0,
                    "pos_points": [[10, 10]],
                    "neg_points": [],
                },
            )
            self.assertEqual(interactor_resp.status_code, status.HTTP_200_OK)

            interactor_roi_resp = self._post_request(
                f"{LAMBDA_FUNCTIONS_PATH}/{id_function_interactor}",
                self.admin,
                data={
                    "task": task["id"],
                    "frame": 0,
                    "pos_points": [[15, 15]],
                    "neg_points": [],
                    "roi": [10, 10, 90, 70],
                },
            )
            self.assertEqual(interactor_roi_resp.status_code, status.HTTP_200_OK)

            tracker_resp = self._post_request(
                f"{LAMBDA_FUNCTIONS_PATH}/{id_function_tracker}",
                self.admin,
                data={
                    "task": task["id"],
                    "frame": 0,
                    "shapes": [{"type": "rectangle", "points": [5.0, 5.0, 20.0, 20.0]}],
                },
            )
            self.assertEqual(tracker_resp.status_code, status.HTTP_200_OK)

        for payload in captured_payloads:
            if "image_loader" in payload:
                img_bytes, img_mime = payload["image_loader"]()
                self.assertEqual(img_mime, "image/png")
            else:
                img_bytes = base64.b64decode(payload["image"])
            self.assertTrue(img_bytes.startswith(b"\x89PNG\r\n\x1a\n"))
            with Image.open(io.BytesIO(img_bytes)) as img:
                self.assertEqual(img.format, "PNG")

    def test_detector_preserves_original_image_bytes_without_reencoding(self):
        png_file = _generate_textured_image_file("frame_0.png", fmt="PNG", size=(80, 60), seed=10)
        jpg_file = _generate_textured_image_file("frame_1.jpg", fmt="JPEG", size=(80, 60), seed=20)
        task = self._create_task(
            {"name": "mixed_image_bytes", "labels": [{"name": "car"}]},
            {
                "client_files[0]": png_file,
                "client_files[1]": jpg_file,
                "image_quality": 75,
            },
            owner=self.owner,
        )
        db_task = Task.objects.select_related("data").get(pk=task["id"])

        provider = TaskFrameProvider(db_task)
        try:
            expected_bytes = [
                provider.get_frame(0).data.getvalue(),
                provider.get_frame(1).data.getvalue(),
            ]
        finally:
            provider.unload()

        self.assertTrue(expected_bytes[0].startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertTrue(expected_bytes[1].startswith(b"\xff\xd8\xff"))

        captured_images: list[bytes] = []

        def capture_invoke(func, payload):
            self.assertIsInstance(payload["image"], bytes)
            captured_images.append(payload["image"])
            return []

        with mock.patch(
            "cvat.apps.lambda_manager.gateways.AIEngineGateway.invoke",
            side_effect=capture_invoke,
        ):
            for frame_idx in (0, 1):
                resp = self._post_request(
                    f"{LAMBDA_FUNCTIONS_PATH}/{id_function_detector}",
                    self.admin,
                    data={"task": task["id"], "frame": frame_idx},
                )
                self.assertEqual(resp.status_code, status.HTTP_200_OK)

        self.assertEqual(captured_images[0], expected_bytes[0])
        self.assertEqual(captured_images[1], expected_bytes[1])


class PipelinedExecutionTests(_LambdaTestCaseBase):
    def setUp(self):
        super().setUp()
        backoff_patcher = mock.patch(
            "cvat.apps.lambda_manager.execution.RETRY_BACKOFF_SECONDS", (0.0, 0.0)
        )
        backoff_patcher.start()
        self.addCleanup(backoff_patcher.stop)

    def test_default_autolabel_concurrency_and_validation(self):
        self.assertEqual(settings.AUTOLABEL_CONCURRENCY, 3)
        self.assertEqual(get_autolabel_concurrency(), 3)
        for bad_value in (0, -1, True, False, "3"):
            with self.subTest(bad_value=bad_value):
                with self.assertRaises(ValueError):
                    get_autolabel_concurrency(bad_value)  # type: ignore[arg-type]

    def test_worker_threads_only_do_http_no_orm_or_frame_provider(self):
        task = self._create_task(
            {"name": "thread_isolation", "labels": [{"name": "car"}]},
            {
                **{
                    f"client_files[{i}]": _generate_textured_image_file(f"img_{i}.jpg", seed=i)
                    for i in range(8)
                },
                "image_quality": 75,
            },
            owner=self.owner,
        )

        main_thread_id = threading.get_ident()
        db_threads: set[int] = set()
        get_frame_threads: set[int] = set()
        prepare_threads: set[int] = set()
        postprocess_threads: set[int] = set()
        collector_threads: set[int] = set()
        gateway_threads: set[int] = set()

        lock = threading.Lock()
        active_http = 0
        max_active_http = 0

        orig_execute = CursorWrapper.execute
        orig_get_frame = TaskFrameProvider.get_frame
        orig_prepare = LambdaFunction.prepare
        orig_postprocess = LambdaFunction.postprocess
        orig_add = DetectionResultCollector.add
        orig_submit = DetectionResultCollector.submit

        def spy_execute(cursor_self, sql, params=None):
            with lock:
                db_threads.add(threading.get_ident())
            return orig_execute(cursor_self, sql, params)

        def spy_get_frame(provider_self, frame_number, **kwargs):
            with lock:
                get_frame_threads.add(threading.get_ident())
            return orig_get_frame(provider_self, frame_number, **kwargs)

        def spy_prepare(fn_self, db_task_arg, data, **kwargs):
            with lock:
                prepare_threads.add(threading.get_ident())
            return orig_prepare(fn_self, db_task_arg, data, **kwargs)

        def spy_postprocess(fn_self, prepared, response):
            with lock:
                postprocess_threads.add(threading.get_ident())
            return orig_postprocess(fn_self, prepared, response)

        def spy_add(coll_self, data):
            with lock:
                collector_threads.add(threading.get_ident())
            return orig_add(coll_self, data)

        def spy_submit(coll_self):
            with lock:
                collector_threads.add(threading.get_ident())
            return orig_submit(coll_self)

        def slow_gateway_invoke(func, payload):
            nonlocal active_http, max_active_http
            tid = threading.get_ident()
            with lock:
                gateway_threads.add(tid)
                active_http += 1
                max_active_http = max(max_active_http, active_http)
            try:
                time.sleep(0.04)
                return [
                    {
                        "confidence": "0.9",
                        "label": "car",
                        "points": [2, 2, 12, 12],
                        "type": "rectangle",
                    }
                ]
            finally:
                with lock:
                    active_http -= 1

        with (
            override_settings(AUTOLABEL_CONCURRENCY=3),
            mock.patch.object(CursorWrapper, "execute", autospec=True, side_effect=spy_execute),
            mock.patch.object(
                TaskFrameProvider, "get_frame", autospec=True, side_effect=spy_get_frame
            ),
            mock.patch.object(
                LambdaFunction, "prepare", autospec=True, side_effect=spy_prepare
            ),
            mock.patch.object(
                LambdaFunction, "postprocess", autospec=True, side_effect=spy_postprocess
            ),
            mock.patch.object(
                DetectionResultCollector, "add", autospec=True, side_effect=spy_add
            ),
            mock.patch.object(
                DetectionResultCollector, "submit", autospec=True, side_effect=spy_submit
            ),
            mock.patch(
                "cvat.apps.lambda_manager.gateways.AIEngineGateway.invoke",
                side_effect=slow_gateway_invoke,
            ),
        ):
            resp = self._post_request(
                LAMBDA_REQUESTS_PATH,
                self.admin,
                data={
                    "function": id_function_detector,
                    "task": task["id"],
                    "cleanup": True,
                    "mapping": {"car": {"name": "car"}},
                },
            )
            self.assertEqual(resp.status_code, status.HTTP_200_OK)
            req_id = resp.data["id"]
            self.assertEqual(self._wait_lambda_request(req_id), "finished")
            self._delete_lambda_request(req_id)

        self.assertEqual(db_threads, {main_thread_id})
        self.assertEqual(get_frame_threads, {main_thread_id})
        self.assertEqual(prepare_threads, {main_thread_id})
        self.assertEqual(postprocess_threads, {main_thread_id})
        self.assertEqual(collector_threads, {main_thread_id})
        self.assertGreaterEqual(max_active_http, 2)
        self.assertLessEqual(max_active_http, 3)
        self.assertTrue(gateway_threads - {main_thread_id})

    def test_concurrency_1_and_3_produce_identical_saved_annotations_and_order(self):
        task_spec = {
            "name": "parity_1_vs_3",
            "labels": [
                {
                    "name": "car",
                    "type": "any",
                    "attributes": [
                        {
                            "name": "color",
                            "mutable": False,
                            "input_type": "select",
                            "default_value": "red",
                            "values": ["red", "blue"],
                        }
                    ],
                }
            ],
        }
        task = self._create_task(
            task_spec,
            {
                **{
                    f"client_files[{i}]": _generate_textured_image_file(f"img_{i}.jpg", seed=100 + i)
                    for i in range(12)
                },
                "image_quality": 75,
            },
            owner=self.owner,
        )

        # Extend detector metadata with the color attribute for this test.
        custom_func_meta = {
            "id": id_function_detector,
            "name": "YOLO test",
            "kind": "detector",
            "version": 1,
            "description": "Detector with attribute",
            "labels": [
                {
                    "id": 0,
                    "name": "car",
                    "type": "any",
                    "attributes": [
                        {"name": "color", "input_type": "select", "values": ["red", "blue"]}
                    ],
                }
            ],
        }

        def run_with_concurrency(concurrency: int, *, fail_frame: int | None):
            orig_prepare = LambdaFunction.prepare
            payload_frames: dict[int, int] = {}
            lock = threading.Lock()

            def track_prepare(fn_self, db_task_arg, data, **kwargs):
                prepared = orig_prepare(fn_self, db_task_arg, data, **kwargs)
                with lock:
                    payload_frames[id(prepared.payload)] = data["frame"]
                return prepared

            def out_of_order_gateway(func, payload):
                with lock:
                    frame = payload_frames[id(payload)]
                # Invert delay so higher frame numbers finish before lower ones.
                time.sleep((12 - frame) * 0.005)
                if fail_frame is not None and frame == fail_frame:
                    raise _make_http_error(503)

                color = "blue" if frame % 2 == 0 else "red"
                return [
                    {
                        "confidence": "0.9",
                        "label": "car",
                        "points": [float(frame + 1), 2.0, float(frame + 20), 22.0],
                        "type": "rectangle",
                        "attributes": [{"name": "color", "value": color}],
                    },
                    {
                        "confidence": "0.8",
                        "label": "car",
                        "points": [1.0, float(frame + 1), 10.0, 10.0, 5.0, 15.0],
                        "type": "polygon",
                    },
                ]

            with (
                override_settings(AUTOLABEL_CONCURRENCY=concurrency),
                mock.patch(
                    "cvat.apps.lambda_manager.gateways.AIEngineGateway._request",
                    return_value=custom_func_meta,
                ),
                mock.patch.object(
                    LambdaFunction, "prepare", autospec=True, side_effect=track_prepare
                ),
                mock.patch(
                    "cvat.apps.lambda_manager.gateways.AIEngineGateway.invoke",
                    side_effect=out_of_order_gateway,
                ),
            ):
                resp = self._post_request(
                    LAMBDA_REQUESTS_PATH,
                    self.admin,
                    data={
                        "function": id_function_detector,
                        "task": task["id"],
                        "cleanup": True,
                        "mapping": {"car": {"name": "car", "attributes": {"color": "color"}}},
                    },
                )
                self.assertEqual(resp.status_code, status.HTTP_200_OK)
                req_id = resp.data["id"]
                self.assertEqual(self._wait_lambda_request(req_id), "finished")
                status_data = self._get_request(
                    f"{LAMBDA_REQUESTS_PATH}/{req_id}", self.admin
                ).json()
                self._delete_lambda_request(req_id)

            annotations = self._get_request(
                f"/api/tasks/{task['id']}/annotations", self.admin
            ).json()
            return _strip_ids(annotations), status_data["failed_frames"]

        for fail_frame in (None, 4):
            with self.subTest(fail_frame=fail_frame):
                ann_c1, failed_c1 = run_with_concurrency(1, fail_frame=fail_frame)
                ann_c3, failed_c3 = run_with_concurrency(3, fail_frame=fail_frame)
                self.assertEqual(ann_c1, ann_c3)
                self.assertEqual(failed_c1, failed_c3)
                expected_frames = [
                    f for f in range(12) if f != fail_frame for _ in range(2)
                ]
                self.assertEqual([s["frame"] for s in ann_c3["shapes"]], expected_frames)

    def test_inflight_window_and_prepared_payloads_stay_bounded(self):
        task = self._create_task(
            {"name": "bounded_window", "labels": [{"name": "car"}]},
            {
                **{
                    f"client_files[{i}]": _generate_textured_image_file(
                        f"img_{i:02d}.jpg", size=(32, 32), seed=200 + i
                    )
                    for i in range(30)
                },
                "image_quality": 75,
            },
            owner=self.owner,
        )

        lock = threading.Lock()
        active_inflight = 0
        max_inflight = 0
        max_live_prepared = 0
        live_refs: list[weakref.ref[PreparedInvocation]] = []
        orig_prepare = LambdaFunction.prepare

        def spy_prepare(fn_self, db_task_arg, data, **kwargs):
            prepared = orig_prepare(fn_self, db_task_arg, data, **kwargs)
            with lock:
                live_refs.append(weakref.ref(prepared))
            return prepared

        def slow_invoke(func, payload):
            nonlocal active_inflight, max_inflight, max_live_prepared
            with lock:
                active_inflight += 1
                max_inflight = max(max_inflight, active_inflight)
                live_count = sum(1 for ref in live_refs if ref() is not None)
                max_live_prepared = max(max_live_prepared, live_count)
            try:
                time.sleep(0.015)
                return []
            finally:
                with lock:
                    active_inflight -= 1

        with (
            override_settings(AUTOLABEL_CONCURRENCY=3),
            mock.patch.object(LambdaFunction, "prepare", autospec=True, side_effect=spy_prepare),
            mock.patch(
                "cvat.apps.lambda_manager.gateways.AIEngineGateway.invoke",
                side_effect=slow_invoke,
            ),
        ):
            resp = self._post_request(
                LAMBDA_REQUESTS_PATH,
                self.admin,
                data={
                    "function": id_function_detector,
                    "task": task["id"],
                    "cleanup": True,
                    "mapping": {"car": {"name": "car"}},
                },
            )
            self.assertEqual(resp.status_code, status.HTTP_200_OK)
            req_id = resp.data["id"]
            req_status = self._wait_lambda_request(req_id)
            req_data = self._get_request(f"{LAMBDA_REQUESTS_PATH}/{req_id}", self.admin).json()
            self._delete_lambda_request(req_id)
            self.assertEqual(req_status, "finished", req_data.get("exc_info"))

        gc.collect()
        self.assertGreaterEqual(max_inflight, 2)
        self.assertLessEqual(max_inflight, 3)
        self.assertLessEqual(max_live_prepared, 3)
        self.assertEqual(sum(1 for ref in live_refs if ref() is not None), 0)
