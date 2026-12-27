# Copyright (C) CVAT.ai Corporation
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import hashlib
import io
import json
import urllib.parse
from typing import Any
from unittest import mock

import requests
from django.conf import settings
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import HttpRequest
from django.middleware.csrf import _get_new_csrf_string
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APIClient

from cvat.apps.iam.models import User
from cvat.apps.lambda_manager.gateways import (
    _RequestChunkStream,
    _SizedRequestChunkStream,
    make_request_stream,
    reset_sessions,
)
from cvat.apps.lambda_manager.tests.test_lambda import LAMBDA_ROOT_PATH, _LambdaTestCaseBase

HUB_ROOT_PATH = f"{LAMBDA_ROOT_PATH}/hub"


class _HubMockResponse:
    def __init__(self, status_code: int, payload: Any = None, text: str = "") -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = text if text else (json.dumps(payload) if payload is not None else "")
        self.content = self.text.encode("utf-8")

    def json(self):
        if isinstance(self._payload, BaseException):
            raise self._payload
        return self._payload


class _RecordingHubSession:
    def __init__(self, responder):
        self.responder = responder
        self.calls: list[dict[str, Any]] = []

    def request(
        self,
        method: str,
        url: str,
        *,
        headers=None,
        params=None,
        files=None,
        data=None,
        json=None,
        timeout=None,
    ):
        recorded_data = data
        stream_chunks: list[bytes] | None = None
        if isinstance(data, (_RequestChunkStream, _SizedRequestChunkStream)):
            stream_chunks = list(data)
            recorded_data = b"".join(stream_chunks)

        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": dict(headers or {}),
                "params": dict(params or {}),
                "files": files,
                "raw_data_obj": data,
                "stream_chunks": stream_chunks,
                "data": recorded_data,
                "json": json,
                "timeout": timeout,
            }
        )
        return self.responder(
            method,
            url,
            headers=headers,
            params=params,
            files=files,
            data=recorded_data,
            json=json,
            timeout=timeout,
        )


class HubProxyApiTests(_LambdaTestCaseBase):
    patch_gateway = False

    HUB_URL = "http://secret-hub.internal:8081"
    HUB_KEY = "hub+secret/key=42!"

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        worker_group, _ = Group.objects.get_or_create(name="worker")
        cls.worker = User.objects.create_user(
            username="hub_worker", password="hub_worker", email="hub_worker@example.com"
        )
        cls.worker.groups.set([worker_group])

        cls.no_priv_user = User.objects.create_user(
            username="hub_nopriv", password="hub_nopriv", email="hub_nopriv@example.com"
        )
        cls.no_priv_user.groups.clear()

    def setUp(self):
        super().setUp()
        reset_sessions()
        self.addCleanup(reset_sessions)

    def _default_responder(self, method: str, url: str, **kwargs) -> _HubMockResponse:
        path = urllib.parse.urlsplit(url).path
        if method == "POST" and path == "/v1/uploads":
            return _HubMockResponse(
                201,
                {
                    "upload_id": "up123abc",
                    "filename": "best.pt",
                    "sha256": hashlib.sha256(kwargs.get("data") or b"").hexdigest(),
                    "size_bytes": len(kwargs.get("data") or b""),
                },
            )
        if method == "POST" and path == "/v1/models":
            return _HubMockResponse(201, {"name": "atin_model_yolo26_det", "version": 1})
        if method == "GET" and path == "/v1/system":
            return _HubMockResponse(200, {"status": "ok", "gpu": {"available": False}})
        if method == "GET" and path == "/v1/models":
            return _HubMockResponse(200, {"models": [], "count": 0})
        return _HubMockResponse(200, {"ok": True, "method": method, "path": path})

    def _call_endpoint(self, method: str, path: str, user: User | None, **kwargs):
        with self._login_context(user):
            fn = getattr(self.client, method.lower())
            return fn(path, **kwargs)

    def _login_context(self, user: User | None):
        from cvat.apps.engine.tests.utils import ForceLogin

        return ForceLogin(user, self.client)

    def test_permissions_on_every_hub_endpoint_admin_user_worker_and_anonymous(self):
        model_name = "atin_model_yolo26_person_det"
        upload_id = "upload123abc"

        management_endpoints = [
            (
                "POST",
                f"{HUB_ROOT_PATH}/uploads",
                status.HTTP_201_CREATED,
                {
                    "data": b"weights-bytes",
                    "content_type": "application/octet-stream",
                    "headers": {"X-Filename": "best.pt"},
                },
            ),
            ("DELETE", f"{HUB_ROOT_PATH}/uploads/{upload_id}", status.HTTP_200_OK, {}),
            (
                "POST",
                f"{HUB_ROOT_PATH}/uploads/{upload_id}/inspect",
                status.HTTP_200_OK,
                {"data": {"framework": "ultralytics"}, "format": "json"},
            ),
            (
                "POST",
                f"{HUB_ROOT_PATH}/models",
                status.HTTP_201_CREATED,
                {
                    "data": {
                        "upload_id": upload_id,
                        "project": "atin",
                        "arch": "yolo26",
                        "purpose": "person_det",
                    },
                    "format": "json",
                },
            ),
            (
                "POST",
                f"{HUB_ROOT_PATH}/models/reload",
                status.HTTP_200_OK,
                {"data": {"model": model_name}, "format": "json"},
            ),
            (
                "PATCH",
                f"{HUB_ROOT_PATH}/models/{model_name}",
                status.HTTP_200_OK,
                {"data": {"display_name": "Updated"}, "format": "json"},
            ),
            (
                "DELETE",
                f"{HUB_ROOT_PATH}/models/{model_name}",
                status.HTTP_200_OK,
                {"query_params": {"delete_weights": "true"}},
            ),
            ("POST", f"{HUB_ROOT_PATH}/models/{model_name}/load", status.HTTP_200_OK, {}),
            ("POST", f"{HUB_ROOT_PATH}/models/{model_name}/unload", status.HTTP_200_OK, {}),
            (
                "POST",
                f"{HUB_ROOT_PATH}/models/{model_name}/weights",
                status.HTTP_200_OK,
                {"data": {"upload_id": upload_id, "confirm_label_change": True}, "format": "json"},
            ),
            (
                "POST",
                f"{HUB_ROOT_PATH}/models/{model_name}/rollback",
                status.HTTP_200_OK,
                {"data": {"version": 1}, "format": "json"},
            ),
        ]

        read_endpoints = [
            ("GET", f"{HUB_ROOT_PATH}/system", status.HTTP_200_OK, {}),
            ("GET", f"{HUB_ROOT_PATH}/models", status.HTTP_200_OK, {}),
            ("GET", f"{HUB_ROOT_PATH}/models/{model_name}", status.HTTP_200_OK, {}),
            ("GET", f"{HUB_ROOT_PATH}/models/{model_name}/versions", status.HTTP_200_OK, {}),
        ]

        use_endpoints = [
            (
                "POST",
                f"{HUB_ROOT_PATH}/models/{model_name}/predict",
                status.HTTP_200_OK,
                {"data": {"image": "ZmFrZQ==", "conf": 0.25}, "format": "json"},
            ),
            (
                "POST",
                f"{HUB_ROOT_PATH}/models/{model_name}/predict-file",
                status.HTTP_200_OK,
                {
                    "data": {"file": SimpleUploadedFile("frame.jpg", b"imgdata", content_type="image/jpeg")},
                    "format": "multipart",
                    "query_params": {"conf": "0.2", "format": "cvat", "ignored": "secret"},
                },
            ),
        ]

        all_endpoints = management_endpoints + read_endpoints + use_endpoints

        session = _RecordingHubSession(self._default_responder)
        with (
            override_settings(AI_ENGINE_URL=self.HUB_URL, AI_ENGINE_API_KEY=self.HUB_KEY),
            mock.patch(
                "cvat.apps.lambda_manager.gateways._get_thread_session",
                return_value=session,
            ),
        ):
            # 1. Anonymous user gets 401 on ALL 17 endpoints and makes 0 upstream calls
            for method, path, _, req_kwargs in all_endpoints:
                with self.subTest(role="anon", method=method, path=path):
                    resp = self._call_endpoint(method, path, None, **req_kwargs)
                    self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)
            self.assertEqual(len(session.calls), 0)

            # 2. Normal user gets 403 on ALL 11 management endpoints (0 upstream calls)
            for method, path, _, req_kwargs in management_endpoints:
                with self.subTest(role="user", method=method, path=path):
                    resp = self._call_endpoint(method, path, self.user, **req_kwargs)
                    self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
            self.assertEqual(len(session.calls), 0)

            # 3. Worker gets 403 on ALL 11 management endpoints (0 upstream calls)
            for method, path, _, req_kwargs in management_endpoints:
                with self.subTest(role="worker", method=method, path=path):
                    resp = self._call_endpoint(method, path, self.worker, **req_kwargs)
                    self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
            self.assertEqual(len(session.calls), 0)

            # 4. No-privilege user can read/list, but gets 403 on predict/predict-file
            for method, path, expected_status, req_kwargs in read_endpoints:
                with self.subTest(role="nopriv_read", method=method, path=path):
                    resp = self._call_endpoint(method, path, self.no_priv_user, **req_kwargs)
                    self.assertEqual(resp.status_code, expected_status)
            for method, path, _, req_kwargs in use_endpoints:
                with self.subTest(role="nopriv_use", method=method, path=path):
                    resp = self._call_endpoint(method, path, self.no_priv_user, **req_kwargs)
                    self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

            # 5. Normal user & worker succeed on read + use endpoints
            session.calls.clear()
            for role_name, actor in (("user", self.user), ("worker", self.worker)):
                for method, path, expected_status, req_kwargs in read_endpoints + use_endpoints:
                    with self.subTest(role=role_name, method=method, path=path):
                        resp = self._call_endpoint(method, path, actor, **req_kwargs)
                        self.assertEqual(resp.status_code, expected_status)
            self.assertEqual(len(session.calls), 2 * (len(read_endpoints) + len(use_endpoints)))

            # Verify query param allowlist on predict-file
            predict_file_call = session.calls[-1]
            self.assertEqual(predict_file_call["params"], {"conf": "0.2", "format": "cvat"})

            # 6. Admin succeeds on ALL 17 endpoints and X-API-Key is injected server-side only
            session.calls.clear()
            for method, path, expected_status, req_kwargs in all_endpoints:
                with self.subTest(role="admin", method=method, path=path):
                    resp = self._call_endpoint(method, path, self.admin, **req_kwargs)
                    self.assertEqual(resp.status_code, expected_status)

            self.assertEqual(len(session.calls), len(all_endpoints))
            for call in session.calls:
                self.assertEqual(call["headers"].get("X-API-Key"), self.HUB_KEY)
                self.assertNotIn("Cookie", call["headers"])
                self.assertNotIn("Authorization", call["headers"])

            delete_call = next(
                c for c in session.calls if c["method"] == "DELETE" and "/v1/models/" in c["url"]
            )
            self.assertEqual(delete_call["params"], {"delete_weights": "true"})

    def test_streaming_upload_multipart_raw_and_predict_file_never_read_request_body(self):
        session = _RecordingHubSession(self._default_responder)
        raw_payload = b"PT_WEIGHT_CHUNK_" * 4000  # 64 KiB

        def forbid_body_access(_self):
            raise AssertionError("HttpRequest.body must not be accessed when streaming uploads")

        with (
            override_settings(AI_ENGINE_URL=self.HUB_URL, AI_ENGINE_API_KEY=self.HUB_KEY),
            mock.patch(
                "cvat.apps.lambda_manager.gateways._get_thread_session",
                return_value=session,
            ),
            mock.patch(
                "cvat.apps.lambda_manager.views.make_request_stream",
                wraps=lambda req: make_request_stream(req, chunk_size=16384),
            ),
            mock.patch.object(HttpRequest, "body", property(forbid_body_access)),
        ):
            # 1. Raw binary upload with query filename + expected_sha256
            expected_sha = hashlib.sha256(raw_payload).hexdigest()
            r_raw = self._call_endpoint(
                "POST",
                f"{HUB_ROOT_PATH}/uploads",
                self.admin,
                data=raw_payload,
                content_type="application/octet-stream",
                query_params={"filename": "best.pt", "expected_sha256": expected_sha.upper()},
            )
            self.assertEqual(r_raw.status_code, status.HTTP_201_CREATED)
            raw_call = session.calls[-1]
            self.assertIsInstance(raw_call["raw_data_obj"], _SizedRequestChunkStream)
            self.assertEqual(len(raw_call["raw_data_obj"]), len(raw_payload))
            self.assertEqual(len(raw_call["stream_chunks"]), 4)
            self.assertEqual(raw_call["data"], raw_payload)
            self.assertEqual(
                raw_call["params"],
                {"filename": "best.pt", "expected_sha256": expected_sha},
            )

            # 2. Multipart upload without filename query/header preserves boundary
            upload_file = SimpleUploadedFile("detector.pt", raw_payload, content_type="application/octet-stream")
            r_mp = self._call_endpoint(
                "POST",
                f"{HUB_ROOT_PATH}/uploads",
                self.admin,
                data={"file": upload_file},
                format="multipart",
            )
            self.assertEqual(r_mp.status_code, status.HTTP_201_CREATED)
            mp_call = session.calls[-1]
            self.assertIsInstance(mp_call["raw_data_obj"], _SizedRequestChunkStream)
            self.assertIn("multipart/form-data; boundary=", mp_call["headers"]["Content-Type"])
            self.assertIn(b'filename="detector.pt"', mp_call["data"])
            self.assertIn(raw_payload, mp_call["data"])

            # 3. predict-file also streams without touching HttpRequest.body
            img_file = SimpleUploadedFile("frame.jpg", raw_payload[:20000], content_type="image/jpeg")
            r_pf = self._call_endpoint(
                "POST",
                f"{HUB_ROOT_PATH}/models/atin_model_yolo26_det/predict-file",
                self.user,
                data={"file": img_file},
                format="multipart",
                query_params={"conf": "0.3"},
            )
            self.assertEqual(r_pf.status_code, status.HTTP_200_OK)
            pf_call = session.calls[-1]
            self.assertIsInstance(pf_call["raw_data_obj"], _SizedRequestChunkStream)
            self.assertGreaterEqual(len(pf_call["stream_chunks"]), 2)

        # 4. Chunked stream when Content-Length is omitted
        fake_req = mock.MagicMock()
        fake_req.META = {}
        stream_buf = io.BytesIO(b"chunk-a-chunk-b-chunk-c")
        fake_req.read = stream_buf.read
        chunked_stream = make_request_stream(fake_req, chunk_size=7)
        self.assertIsInstance(chunked_stream, _RequestChunkStream)
        self.assertFalse(hasattr(chunked_stream, "__len__"))
        self.assertEqual(list(chunked_stream), [b"chunk-a", b"-chunk-", b"b-chunk", b"-c"])

        empty_req = mock.MagicMock()
        empty_req.META = {}
        empty_req.read = io.BytesIO(b"").read
        self.assertEqual(make_request_stream(empty_req, chunk_size=7), b"")

        # 5. Empty upload & missing filename on raw upload fail locally with 400
        session.calls.clear()
        with (
            override_settings(AI_ENGINE_URL=self.HUB_URL, AI_ENGINE_API_KEY=self.HUB_KEY),
            mock.patch(
                "cvat.apps.lambda_manager.gateways._get_thread_session",
                return_value=session,
            ),
        ):
            r_missing_name = self._call_endpoint(
                "POST",
                f"{HUB_ROOT_PATH}/uploads",
                self.admin,
                data=b"abc",
                content_type="application/octet-stream",
            )
            self.assertEqual(r_missing_name.status_code, status.HTTP_400_BAD_REQUEST)

            r_empty = self._call_endpoint(
                "POST",
                f"{HUB_ROOT_PATH}/uploads",
                self.admin,
                data=b"",
                content_type="application/octet-stream",
                query_params={"filename": "empty.pt"},
            )
            self.assertEqual(r_empty.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(len(session.calls), 0)

    def test_uploads_work_with_browser_session_and_csrf(self):
        # ForceLogin in other tests skips the CSRF check, which reads the body in a browser session.
        session = _RecordingHubSession(self._default_responder)
        client = APIClient(enforce_csrf_checks=True)
        client.force_login(self.admin, backend="django.contrib.auth.backends.ModelBackend")
        token = _get_new_csrf_string()
        client.cookies[settings.CSRF_COOKIE_NAME] = token
        payload = b"PT_WEIGHT_CHUNK_" * 100
        upload_url = f"{HUB_ROOT_PATH}/uploads"

        with (
            override_settings(AI_ENGINE_URL=self.HUB_URL, AI_ENGINE_API_KEY=self.HUB_KEY),
            mock.patch(
                "cvat.apps.lambda_manager.gateways._get_thread_session",
                return_value=session,
            ),
        ):
            raw = {"data": payload, "content_type": "application/octet-stream"}
            response = client.post(upload_url + "?filename=best.pt", **raw)
            self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
            self.assertEqual(session.calls, [])

            response = client.post(
                upload_url + "?filename=best.pt", **raw, headers={"X-CSRFToken": token}
            )
            self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
            self.assertEqual(session.calls[-1]["data"], payload)

            for url in (upload_url, f"{HUB_ROOT_PATH}/models/some_model/predict-file"):
                with self.subTest(url=url):
                    response = client.post(
                        url,
                        data={"file": SimpleUploadedFile("best.pt", payload)},
                        format="multipart",
                        headers={"X-CSRFToken": token},
                    )
                    self.assertLess(response.status_code, 300, response.data)
                    self.assertIn(payload, session.calls[-1]["data"])

    def test_path_parameters_and_body_ids_reject_traversal_with_zero_upstream_calls(self):
        session = _RecordingHubSession(self._default_responder)
        bad_model_names = [
            "..",
            "..evil",
            "foo..bar",
            ".hidden",
            "bad name",
            "a" * 129,
            "foo%5Cbar",
        ]
        bad_upload_ids = [
            "..",
            "..evil",
            "foo.bar",
            "a" * 65,
            "bad id",
        ]

        with (
            override_settings(AI_ENGINE_URL=self.HUB_URL, AI_ENGINE_API_KEY=self.HUB_KEY),
            mock.patch(
                "cvat.apps.lambda_manager.gateways._get_thread_session",
                return_value=session,
            ),
        ):
            for bad_name in bad_model_names:
                model_routes = [
                    ("GET", f"{HUB_ROOT_PATH}/models/{bad_name}", self.user, {}),
                    ("GET", f"{HUB_ROOT_PATH}/models/{bad_name}/versions", self.user, {}),
                    (
                        "POST",
                        f"{HUB_ROOT_PATH}/models/{bad_name}/predict",
                        self.user,
                        {"data": {"image": "ZmFrZQ=="}, "format": "json"},
                    ),
                    (
                        "POST",
                        f"{HUB_ROOT_PATH}/models/{bad_name}/predict-file",
                        self.user,
                        {
                            "data": {"file": SimpleUploadedFile("f.jpg", b"x")},
                            "format": "multipart",
                        },
                    ),
                    (
                        "PATCH",
                        f"{HUB_ROOT_PATH}/models/{bad_name}",
                        self.admin,
                        {"data": {"display_name": "x"}, "format": "json"},
                    ),
                    ("DELETE", f"{HUB_ROOT_PATH}/models/{bad_name}", self.admin, {}),
                    ("POST", f"{HUB_ROOT_PATH}/models/{bad_name}/load", self.admin, {}),
                    ("POST", f"{HUB_ROOT_PATH}/models/{bad_name}/unload", self.admin, {}),
                    (
                        "POST",
                        f"{HUB_ROOT_PATH}/models/{bad_name}/weights",
                        self.admin,
                        {"data": {"upload_id": "up123"}, "format": "json"},
                    ),
                    ("POST", f"{HUB_ROOT_PATH}/models/{bad_name}/rollback", self.admin, {}),
                ]
                for method, path, actor, req_kwargs in model_routes:
                    with self.subTest(bad_name=bad_name, method=method, path=path):
                        resp = self._call_endpoint(method, path, actor, **req_kwargs)
                        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

            # FunctionViewSet and RequestViewSet validate model/function names too
            for bad_func in ("foo..bar", "a" * 129):
                r_fn_get = self._get_request(f"{LAMBDA_ROOT_PATH}/functions/{bad_func}", self.user)
                self.assertEqual(r_fn_get.status_code, status.HTTP_400_BAD_REQUEST)
                r_fn_call = self._post_request(
                    f"{LAMBDA_ROOT_PATH}/functions/{bad_func}",
                    self.user,
                    data={"task": 1, "frame": 0},
                )
                self.assertEqual(r_fn_call.status_code, status.HTTP_400_BAD_REQUEST)

            r_req_bad = self._post_request(
                f"{LAMBDA_ROOT_PATH}/requests",
                self.admin,
                data={"function": "../evil", "task": 1},
            )
            self.assertEqual(r_req_bad.status_code, status.HTTP_400_BAD_REQUEST)

            # Upload ID routes
            for bad_uid in bad_upload_ids:
                r_del = self._delete_request(f"{HUB_ROOT_PATH}/uploads/{bad_uid}", self.admin)
                self.assertEqual(r_del.status_code, status.HTTP_400_BAD_REQUEST)
                r_insp = self._post_request(
                    f"{HUB_ROOT_PATH}/uploads/{bad_uid}/inspect", self.admin, data={}
                )
                self.assertEqual(r_insp.status_code, status.HTTP_400_BAD_REQUEST)

            # Filenames & SHA-256 on upload
            for bad_fname in ("../evil.pt", "..\\evil.pt", "sub/evil.pt", ".hidden.pt"):
                r_q = self._call_endpoint(
                    "POST",
                    f"{HUB_ROOT_PATH}/uploads",
                    self.admin,
                    data=b"abc",
                    content_type="application/octet-stream",
                    query_params={"filename": bad_fname},
                )
                self.assertEqual(r_q.status_code, status.HTTP_400_BAD_REQUEST)
                r_h = self._call_endpoint(
                    "POST",
                    f"{HUB_ROOT_PATH}/uploads",
                    self.admin,
                    data=b"abc",
                    content_type="application/octet-stream",
                    headers={"X-Filename": bad_fname},
                )
                self.assertEqual(r_h.status_code, status.HTTP_400_BAD_REQUEST)

            r_bad_sha = self._call_endpoint(
                "POST",
                f"{HUB_ROOT_PATH}/uploads",
                self.admin,
                data=b"abc",
                content_type="application/octet-stream",
                query_params={"filename": "best.pt", "expected_sha256": "not-a-sha"},
            )
            self.assertEqual(r_bad_sha.status_code, status.HTTP_400_BAD_REQUEST)

            # JSON body IDs and query flags
            self.assertEqual(
                self._post_request(
                    f"{HUB_ROOT_PATH}/models",
                    self.admin,
                    data={"upload_id": "../bad", "name": "atin_model_yolo26_det"},
                ).status_code,
                status.HTTP_400_BAD_REQUEST,
            )
            self.assertEqual(
                self._post_request(
                    f"{HUB_ROOT_PATH}/models",
                    self.admin,
                    data={"upload_id": "up123", "name": "../bad"},
                ).status_code,
                status.HTTP_400_BAD_REQUEST,
            )
            self.assertEqual(
                self._post_request(
                    f"{HUB_ROOT_PATH}/models/reload",
                    self.admin,
                    data={"model": "../bad"},
                ).status_code,
                status.HTTP_400_BAD_REQUEST,
            )
            self.assertEqual(
                self._post_request(
                    f"{HUB_ROOT_PATH}/models/atin_model_yolo26_det/weights",
                    self.admin,
                    data={"upload_id": "../bad"},
                ).status_code,
                status.HTTP_400_BAD_REQUEST,
            )
            self.assertEqual(
                self._call_endpoint(
                    "DELETE",
                    f"{HUB_ROOT_PATH}/models/atin_model_yolo26_det",
                    self.admin,
                    query_params={"delete_weights": "maybe"},
                ).status_code,
                status.HTTP_400_BAD_REQUEST,
            )
            self.assertEqual(
                self._post_request(
                    f"{HUB_ROOT_PATH}/models",
                    self.admin,
                    data=["not", "a", "dict"],
                ).status_code,
                status.HTTP_400_BAD_REQUEST,
            )

        self.assertEqual(len(session.calls), 0)

    def test_secret_and_hub_url_redaction_and_error_status_preservation(self):
        encoded_key = urllib.parse.quote(self.HUB_KEY, safe="")
        encoded_url = urllib.parse.quote(self.HUB_URL, safe="")

        def _assert_no_secrets(resp) -> str:
            text = resp.content.decode("utf-8")
            self.assertNotIn(self.HUB_KEY, text)
            self.assertNotIn(encoded_key, text)
            self.assertNotIn(self.HUB_URL, text)
            self.assertNotIn(encoded_url, text)
            self.assertNotIn("secret-hub.internal:8081", text)
            return text

        with override_settings(AI_ENGINE_URL=self.HUB_URL, AI_ENGINE_API_KEY=self.HUB_KEY):
            # 1. Upstream 401 -> 502 Bad Gateway
            auth_session = _RecordingHubSession(
                lambda *a, **k: _HubMockResponse(401, {"detail": f"bad {self.HUB_KEY} at {self.HUB_URL}"})
            )
            with mock.patch(
                "cvat.apps.lambda_manager.gateways._get_thread_session",
                return_value=auth_session,
            ):
                resp_401 = self._get_request(f"{HUB_ROOT_PATH}/system", self.admin)
            self.assertEqual(resp_401.status_code, status.HTTP_502_BAD_GATEWAY)
            _assert_no_secrets(resp_401)

            # 2. Upstream 409 label change diff preserved intact
            diff_payload = {
                "detail": {
                    "code": "label_change_confirmation_required",
                    "message": "Labels changed",
                    "labels_changed": True,
                    "added": {"1": "helmet"},
                    "removed": {},
                    "changed": {},
                }
            }
            conflict_session = _RecordingHubSession(lambda *a, **k: _HubMockResponse(409, diff_payload))
            with mock.patch(
                "cvat.apps.lambda_manager.gateways._get_thread_session",
                return_value=conflict_session,
            ):
                resp_409 = self._post_request(
                    f"{HUB_ROOT_PATH}/models/atin_model_yolo26_det/weights",
                    self.admin,
                    data={"upload_id": "up123"},
                )
            self.assertEqual(resp_409.status_code, status.HTTP_409_CONFLICT)
            self.assertEqual(resp_409.json(), diff_payload)

            # 3. Upstream 413, 422, 500 preserve status and redact secret & URL
            for err_status in (413, 422, 500):
                err_session = _RecordingHubSession(
                    lambda *a, s=err_status, **k: _HubMockResponse(
                        s,
                        {
                            "detail": f"err {self.HUB_KEY} ({encoded_key}) on {self.HUB_URL} ({encoded_url})"
                        },
                    )
                )
                with mock.patch(
                    "cvat.apps.lambda_manager.gateways._get_thread_session",
                    return_value=err_session,
                ):
                    resp_err = self._get_request(f"{HUB_ROOT_PATH}/models", self.admin)
                self.assertEqual(resp_err.status_code, err_status)
                body = _assert_no_secrets(resp_err)
                self.assertIn("[REDACTED]", body)

            # 4. ConnectionError -> 503, Timeout -> 504, invalid JSON 200 -> 502
            def raise_conn(*a, **k):
                raise requests.ConnectionError(f"cannot reach {self.HUB_URL} with {self.HUB_KEY}")

            def raise_timeout(*a, **k):
                raise requests.Timeout(f"timeout {self.HUB_URL} {self.HUB_KEY}")

            with mock.patch(
                "cvat.apps.lambda_manager.gateways._get_thread_session",
                return_value=_RecordingHubSession(raise_conn),
            ):
                resp_503 = self._get_request(f"{HUB_ROOT_PATH}/system", self.admin)
            self.assertEqual(resp_503.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
            _assert_no_secrets(resp_503)

            with mock.patch(
                "cvat.apps.lambda_manager.gateways._get_thread_session",
                return_value=_RecordingHubSession(raise_timeout),
            ):
                resp_504 = self._get_request(f"{HUB_ROOT_PATH}/system", self.admin)
            self.assertEqual(resp_504.status_code, status.HTTP_504_GATEWAY_TIMEOUT)
            _assert_no_secrets(resp_504)

            bad_json_session = _RecordingHubSession(
                lambda *a, **k: _HubMockResponse(200, ValueError("bad json"), text="not json")
            )
            with mock.patch(
                "cvat.apps.lambda_manager.gateways._get_thread_session",
                return_value=bad_json_session,
            ):
                resp_502 = self._get_request(f"{HUB_ROOT_PATH}/system", self.admin)
            self.assertEqual(resp_502.status_code, status.HTTP_502_BAD_GATEWAY)
            _assert_no_secrets(resp_502)
