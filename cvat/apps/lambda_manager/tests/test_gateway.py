# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import base64
import io
import json
import pickle
import threading
import urllib.parse
from types import SimpleNamespace
from unittest import mock

import requests
from django.conf import settings
from django.core.exceptions import ValidationError
from django.test import override_settings
from PIL import Image
from rest_framework import status

from cvat.apps.engine.models import Task
from cvat.apps.lambda_manager.execution import is_retryable_error
from cvat.apps.lambda_manager.gateways import (
    AIEngineAuthError,
    AIEngineGateway,
    reset_sessions,
    sanitize_error_message,
)
from cvat.apps.lambda_manager.tests.test_lambda import (
    LAMBDA_FUNCTIONS_PATH,
    _LambdaTestCaseBase,
)
from cvat.apps.lambda_manager.views import DetectionResultConverter


class _MockResponse:
    def __init__(self, status_code: int, payload=None, text: str = "") -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = text if text else (json.dumps(payload) if payload is not None else "")

    def json(self):
        if isinstance(self._payload, BaseException):
            raise self._payload
        return self._payload


class _FakeSession:
    def __init__(self, responder):
        self.responder = responder
        self.calls: list[dict] = []

    def request(self, method, url, *, headers=None, params=None, files=None, json=None, timeout=None):
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": dict(headers or {}),
                "params": dict(params or {}),
                "files": files,
                "json": json,
                "timeout": timeout,
            }
        )
        return self.responder(method, url, headers=headers, params=params, files=files, timeout=timeout)


class AIEngineGatewayUnitTests(_LambdaTestCaseBase):
    patch_gateway = False

    def setUp(self):
        super().setUp()
        reset_sessions()
        self.addCleanup(reset_sessions)

    def test_settings_default_uses_ai_engine_hostname_and_removes_nuclio(self):
        self.assertFalse(hasattr(settings, "NUCLIO"))
        self.assertEqual(settings.AI_ENGINE_URL, "http://ai-engine:8081")
        self.assertIn("ai-engine", settings.AI_ENGINE_URL)
        self.assertNotIn("ai_engine", settings.AI_ENGINE_URL)
        self.assertGreater(settings.AI_ENGINE_CONNECT_TIMEOUT, 0)
        self.assertGreater(settings.AI_ENGINE_READ_TIMEOUT, 0)
        self.assertGreater(settings.AI_ENGINE_LIST_TIMEOUT, 0)

    def test_list_get_and_invoke_multipart_file_with_real_engine_metadata(self):
        secret = "super-secret-engine-key-123"
        engine_func = {
            "id": "atin_model_yolo26_person_detection",
            "name": "Person Detector",
            "kind": "detector",
            "version": 2,
            "framework": "ultralytics",
            "task": "detection",
            "output_type": "rectangle",
            "description": "Detects people",
            "help_message": "Detects people",
            "labels": [
                {"id": 0, "name": "person", "type": "rectangle", "attributes": []},
            ],
            "defaults": {"conf": 0.35, "iou": 0.45, "imgsz": 640, "device": "0"},
        }

        def responder(method, url, **kwargs):
            if method == "GET" and url == "http://ai-engine:8081/v1/functions":
                return _MockResponse(200, {"functions": [engine_func], "count": 1})
            if (
                method == "GET"
                and url == "http://ai-engine:8081/v1/functions/atin_model_yolo26_person_detection"
            ):
                return _MockResponse(200, engine_func)
            if (
                method == "POST"
                and url
                == "http://ai-engine:8081/v1/models/atin_model_yolo26_person_detection/predict-file"
            ):
                return _MockResponse(
                    200,
                    [
                        {
                            "confidence": "0.95",
                            "label": "person",
                            "points": [1.0, 2.0, 20.0, 30.0],
                            "type": "rectangle",
                        }
                    ],
                )
            raise AssertionError(f"Unexpected call: {method} {url}")

        session = _FakeSession(responder)
        with override_settings(
            AI_ENGINE_URL="http://ai-engine:8081/",
            AI_ENGINE_API_KEY=secret,
            AI_ENGINE_CONNECT_TIMEOUT=3.0,
            AI_ENGINE_READ_TIMEOUT=45.0,
            AI_ENGINE_LIST_TIMEOUT=7.0,
        ):
            gateway = AIEngineGateway(session=session)
            funcs = list(gateway.list())
            self.assertEqual(len(funcs), 1)
            self.assertEqual(funcs[0].to_dict(), {
                "id": "atin_model_yolo26_person_detection",
                "kind": "detector",
                "labels_v2": [{"name": "person", "type": "rectangle", "attributes": []}],
                "description": "Detects people",
                "name": "Person Detector",
                "version": 2,
            })

            func = gateway.get("atin_model_yolo26_person_detection")

            # Invoke with JPEG bytes and threshold=0.0 (must preserve 0.0 -> conf=0.0)
            jpeg_buf = io.BytesIO()
            Image.new("RGB", (32, 32), color=(10, 20, 30)).save(jpeg_buf, format="JPEG")
            jpeg_bytes = jpeg_buf.getvalue()

            res_jpeg = gateway.invoke(func, {"image": jpeg_bytes, "threshold": 0.0})
            self.assertEqual(len(res_jpeg), 1)
            self.assertEqual(res_jpeg[0]["label"], "person")

            # Invoke with base64 PNG fallback
            png_buf = io.BytesIO()
            Image.new("RGB", (16, 16), color=(40, 50, 60)).save(png_buf, format="PNG")
            png_b64 = base64.b64encode(png_buf.getvalue()).decode("ascii")
            gateway.invoke(func, {"image": png_b64, "threshold": 0.4})

        self.assertEqual(len(session.calls), 4)
        self.assertEqual(session.calls[0]["timeout"], (2.0, 7.0))
        self.assertEqual(session.calls[0]["headers"], {"X-API-Key": secret})

        jpeg_call = session.calls[2]
        self.assertEqual(jpeg_call["timeout"], (3.0, 45.0))
        self.assertEqual(jpeg_call["headers"], {"X-API-Key": secret})
        self.assertEqual(
            jpeg_call["params"],
            {"format": "cvat", "conf": 0.0, "output_type": "rectangle"},
        )
        fname, sent_bytes, ctype = jpeg_call["files"]["file"]
        self.assertEqual(fname, "frame.jpg")
        self.assertEqual(ctype, "image/jpeg")
        self.assertEqual(sent_bytes, jpeg_bytes)

        png_call = session.calls[3]
        self.assertEqual(
            png_call["params"],
            {"format": "cvat", "conf": 0.4, "output_type": "rectangle"},
        )
        fname_png, sent_png, ctype_png = png_call["files"]["file"]
        self.assertEqual(fname_png, "frame.png")
        self.assertEqual(ctype_png, "image/png")
        self.assertEqual(sent_png, png_buf.getvalue())

    def test_url_encodes_func_id_and_rejects_non_detector_invoke(self):
        session = _FakeSession(
            lambda *args, **kwargs: _MockResponse(
                200,
                {"id": "a/b?c=1", "name": "Test", "kind": "detector", "labels": []},
            )
        )
        gateway = AIEngineGateway(base_url="http://ai-engine:8081", session=session)
        gateway.get("a/b?c=1")
        self.assertTrue(session.calls[0]["url"].endswith("/v1/functions/a%2Fb%3Fc%3D1"))

        interactor_func = SimpleNamespace(id="sam", kind="interactor", output_type="auto")
        with self.assertRaises(ValidationError):
            gateway.invoke(interactor_func, {"image": b"123"})

    def test_thread_local_session_reuse_across_calls_and_isolation_between_threads(self):
        created_sessions: list[requests.Session] = []

        def make_fake_session():
            s = requests.Session()
            created_sessions.append(s)
            return s

        with mock.patch(
            "cvat.apps.lambda_manager.gateways.make_requests_session",
            side_effect=make_fake_session,
        ):
            gateway = AIEngineGateway(base_url="http://ai-engine:8081")
            s1 = gateway._get_session()
            s2 = gateway._get_session()
            self.assertIs(s1, s2)
            self.assertEqual(len(created_sessions), 1)

            worker_sessions: list[requests.Session] = []

            def worker():
                try:
                    worker_sessions.append(gateway._get_session())
                    worker_sessions.append(gateway._get_session())
                finally:
                    reset_sessions()

            t = threading.Thread(target=worker)
            t.start()
            t.join(timeout=5.0)

        self.assertEqual(len(worker_sessions), 2)
        self.assertIs(worker_sessions[0], worker_sessions[1])
        self.assertIsNot(worker_sessions[0], s1)
        self.assertEqual(len(created_sessions), 2)

    def test_pickling_and_repr_never_include_api_key(self):
        secret = "top-secret-key-xyz-987"
        with override_settings(AI_ENGINE_URL="http://ai-engine:8081", AI_ENGINE_API_KEY=secret):
            gateway = AIEngineGateway(api_key=secret, session=_FakeSession(lambda *a, **k: None))
            self.assertNotIn(secret, repr(gateway))

            pickled = pickle.dumps(gateway)
            self.assertNotIn(secret.encode("utf-8"), pickled)

            unpickled = pickle.loads(pickled)
            self.assertEqual(unpickled.base_url, "http://ai-engine:8081")
            self.assertIsNone(unpickled._session)
            self.assertEqual(unpickled._get_api_key(), secret)

    def test_api_key_never_leaks_in_errors_logs_or_api_responses(self):
        secret = "my+secret/key=42!"
        encoded_secret = urllib.parse.quote(secret, safe="")
        self.assertIn("[REDACTED]", sanitize_error_message(f"bad {secret} {encoded_secret}", secret))

        task = self._create_task(
            {"name": "secret_leak_check", "labels": [{"name": "person"}]},
            self._generate_task_images(1),
            owner=self.owner,
        )

        # Case 1: upstream 401/403 -> AIEngineAuthError -> API returns 502 without leaking key
        auth_session = _FakeSession(
            lambda *a, **k: _MockResponse(
                401,
                {"detail": f"Invalid key {secret}"},
                text=f"Invalid key {secret}",
            )
        )
        with (
            override_settings(AI_ENGINE_URL="http://ai-engine:8081", AI_ENGINE_API_KEY=secret),
            mock.patch(
                "cvat.apps.lambda_manager.gateways._get_thread_session",
                return_value=auth_session,
            ),
            self.assertLogs("cvat.apps.lambda_manager.gateways", level="WARNING") as cm,
        ):
            resp_auth = self._get_request(LAMBDA_FUNCTIONS_PATH, self.admin)

        self.assertEqual(resp_auth.status_code, status.HTTP_502_BAD_GATEWAY)
        self.assertNotIn(secret, resp_auth.content.decode("utf-8"))
        self.assertNotIn(secret, "\n".join(cm.output))
        with self.assertRaises(AIEngineAuthError) as exc_ctx:
            AIEngineGateway(
                base_url="http://ai-engine:8081", api_key=secret, session=auth_session
            )._request("GET", "/v1/functions", timeout=(1, 1))
        self.assertNotIn(secret, str(exc_ctx.exception))
        self.assertFalse(is_retryable_error(exc_ctx.exception))

        # Case 2: upstream 500 echoes key -> sanitized in exception and HTTP response
        err500_session = _FakeSession(
            lambda *a, **k: _MockResponse(500, {"detail": f"Error for {secret} ({encoded_secret})"})
        )
        with (
            override_settings(AI_ENGINE_URL="http://ai-engine:8081", AI_ENGINE_API_KEY=secret),
            mock.patch(
                "cvat.apps.lambda_manager.gateways._get_thread_session",
                return_value=err500_session,
            ),
        ):
            resp_500 = self._get_request(LAMBDA_FUNCTIONS_PATH, self.admin)

        self.assertEqual(resp_500.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        body_500 = resp_500.content.decode("utf-8")
        self.assertNotIn(secret, body_500)
        self.assertNotIn(encoded_secret, body_500)
        self.assertIn("[REDACTED]", body_500)

        # Case 3: connection error / timeout mentioning secret -> sanitized + app remains usable
        def fail_conn(*args, **kwargs):
            raise requests.ConnectionError(f"failed with header X-API-Key={secret}")

        def fail_timeout(*args, **kwargs):
            raise requests.Timeout(f"timeout with {secret}")

        with (
            override_settings(AI_ENGINE_URL="http://ai-engine:8081", AI_ENGINE_API_KEY=secret),
            mock.patch(
                "cvat.apps.lambda_manager.gateways._get_thread_session",
                return_value=_FakeSession(fail_conn),
            ),
        ):
            resp_down = self._get_request(LAMBDA_FUNCTIONS_PATH, self.admin)
            resp_tasks = self._get_request("/api/tasks", self.admin)

        self.assertEqual(resp_down.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertNotIn(secret, resp_down.content.decode("utf-8"))
        self.assertEqual(resp_tasks.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(resp_tasks.json()["count"], 1)

        with (
            override_settings(AI_ENGINE_URL="http://ai-engine:8081", AI_ENGINE_API_KEY=secret),
            mock.patch(
                "cvat.apps.lambda_manager.gateways._get_thread_session",
                return_value=_FakeSession(fail_timeout),
            ),
        ):
            resp_to = self._get_request(LAMBDA_FUNCTIONS_PATH, self.admin)

        self.assertEqual(resp_to.status_code, status.HTTP_504_GATEWAY_TIMEOUT)
        self.assertNotIn(secret, resp_to.content.decode("utf-8"))

        # Case 4: ChunkedEncodingError preserves retryability and redacts key
        def fail_chunked(*args, **kwargs):
            raise requests.exceptions.ChunkedEncodingError(f"stream reset {secret}")

        with self.assertRaises(requests.exceptions.ChunkedEncodingError) as chunked_ctx:
            AIEngineGateway(
                base_url="http://ai-engine:8081",
                api_key=secret,
                session=_FakeSession(fail_chunked),
            )._request("GET", "/v1/functions", timeout=(1, 1))
        self.assertNotIn(secret, str(chunked_ctx.exception))
        self.assertIn("[REDACTED]", str(chunked_ctx.exception))
        self.assertTrue(is_retryable_error(chunked_ctx.exception))

        self.assertIsNotNone(task["id"])

    def test_online_call_preserves_roi_mapping_and_attributes_with_real_engine_format(self):
        task_spec = {
            "name": "engine_e2e_format",
            "labels": [
                {
                    "name": "vehicle",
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
        task = self._create_task(task_spec, self._generate_task_images(1), owner=self.owner)
        db_task = Task.objects.get(pk=task["id"])

        engine_func = {
            "id": "atin_model_yolo26_vehicle_det",
            "name": "Vehicle Detector",
            "kind": "detector",
            "version": 1,
            "output_type": "rectangle",
            "description": "Detects vehicles",
            "labels": [
                {
                    "id": 0,
                    "name": "car",
                    "type": "rectangle",
                    "attributes": [
                        {"name": "paint", "input_type": "select", "values": ["red", "blue"]}
                    ],
                }
            ],
        }

        def responder(method, url, **kwargs):
            if method == "GET" and url.endswith("/v1/functions/atin_model_yolo26_vehicle_det"):
                return _MockResponse(200, engine_func)
            if method == "POST" and url.endswith("/v1/models/atin_model_yolo26_vehicle_det/predict-file"):
                return _MockResponse(
                    200,
                    [
                        {
                            "confidence": "0.91",
                            "label": "car",
                            "points": [2.0, 3.0, 12.0, 14.0],
                            "type": "rectangle",
                            "attributes": [{"name": "paint", "value": "blue"}],
                        }
                    ],
                )
            raise AssertionError(f"Unexpected call: {method} {url}")

        session = _FakeSession(responder)
        with (
            override_settings(AI_ENGINE_URL="http://ai-engine:8081", AI_ENGINE_API_KEY="k"),
            mock.patch(
                "cvat.apps.lambda_manager.gateways._get_thread_session",
                return_value=session,
            ),
        ):
            func = AIEngineGateway().get("atin_model_yolo26_vehicle_det")
            result = func.invoke(
                db_task,
                {
                    "frame": 0,
                    "threshold": 0.35,
                    "roi": [10, 20, 40, 60],
                    "mapping": {
                        "car": {
                            "name": "vehicle",
                            "attributes": {"paint": "color"},
                        }
                    },
                },
                converter=DetectionResultConverter(db_task),
            )

        self.assertEqual(len(result["shapes"]), 1)
        shape = result["shapes"][0]
        self.assertEqual(shape["points"], [12.0, 23.0, 22.0, 34.0])
        self.assertEqual(shape["attributes"][0]["value"], "blue")
