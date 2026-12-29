"""Comprehensive tests for Model Hub management API (uploads, isolated inspection, CRUD, versioning)."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import threading
import time
import zipfile
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import registry.manager as registry_manager
import service.app as app_module
from inference.schema import build_prediction_result
from registry.manager import get_model, list_models
from service.inspector import inspect_weights_in_subprocess
from service.management import ModelManager, PayloadTooLargeError, UploadInterruptedError
from service.runtime import ModelInUseError


def _make_pt_bytes(payload: bytes = b"fake-checkpoint-data") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("archive/data.pkl", payload)
        zf.writestr("archive/version", "3\n")
    return buf.getvalue()


def _write_fake_ultralytics(tmp_path: Path, body: str) -> Path:
    pkg_dir = tmp_path / f"fake_ultra_{abs(hash(body)) % 100000}"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / "ultralytics.py").write_text(body, encoding="utf-8")
    return pkg_dir


def _standard_fake_ultralytics(
    tmp_path: Path,
    *,
    task: str = "detect",
    names: dict[int, str] | None = None,
    imgsz: Any = 640,
) -> Path:
    names_dict = {0: "person", 1: "car"} if names is None else names
    return _write_fake_ultralytics(
        tmp_path,
        f"""
class YOLO:
    def __init__(self, weights_path, **kwargs):
        self.weights_path = weights_path
        self.task = {task!r}
        self.names = {names_dict!r}
        self.ckpt = {{"train_args": {{"imgsz": {imgsz!r}}}}}
        self.overrides = {{}}
""",
    )


def _create_test_app(tmp_path: Path, **overrides: Any):
    models_dir = tmp_path / "models"
    reg_file = tmp_path / "registry" / "models.json"
    kwargs: dict[str, Any] = {
        "api_key": "test-hub-key",
        "registry_file": reg_file,
        "models_dir": models_dir,
        "preload_models": [],
        "idle_unload_seconds": 0,
        "log_dir": tmp_path / "logs",
    }
    kwargs.update(overrides)
    app = app_module.create_app(**kwargs)
    return app, models_dir, reg_file


def _auth_headers() -> dict[str, str]:
    return {"X-API-Key": "test-hub-key"}


def _upload_and_register(
    client: TestClient,
    pt_bytes: bytes,
    *,
    filename: str = "best.pt",
    name: str | None = None,
    project: str | None = "atin",
    arch: str | None = "yolo26",
    purpose: str | None = "person_detection",
    allow_custom_name: bool = False,
    skip_inspect: bool = False,
    extra_fields: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    up = client.post(
        "/v1/uploads",
        headers=_auth_headers(),
        files={"file": (filename, pt_bytes, "application/octet-stream")},
    )
    assert up.status_code == 201, up.text
    up_data = up.json()

    body: dict[str, Any] = {
        "upload_id": up_data["upload_id"],
        "allow_custom_name": allow_custom_name,
        "skip_inspect": skip_inspect,
    }
    if name is not None:
        body["name"] = name
    else:
        body["project"] = project
        body["arch"] = arch
        body["purpose"] = purpose
    if extra_fields:
        body.update(extra_fields)

    reg = client.post("/v1/models", headers=_auth_headers(), json=body)
    return up_data, reg.json() if reg.status_code < 500 else {"status_code": reg.status_code, "text": reg.text}


def test_uploads_sha256_streaming_auth_limits_and_delete(tmp_path: Path):
    app, models_dir, _reg = _create_test_app(tmp_path, max_upload_mb=0.01)  # ~10 KiB limit

    with TestClient(app) as client:
        # Auth check across management endpoints
        assert client.post("/v1/uploads", files={"file": ("a.pt", b"x")}).status_code == 401
        assert client.get("/v1/system").status_code == 401
        assert client.post("/v1/models", json={"upload_id": "abc"}).status_code == 401

        # 1. Multipart upload returns SHA-256 and creates staging artifacts
        pt_bytes = _make_pt_bytes(b"v1-weights")
        expected_sha = hashlib.sha256(pt_bytes).hexdigest()
        r_mp = client.post(
            "/v1/uploads",
            headers=_auth_headers(),
            files={"file": ("detector.pt", pt_bytes, "application/octet-stream")},
        )
        assert r_mp.status_code == 201
        data_mp = r_mp.json()
        assert data_mp["filename"] == "detector.pt"
        assert data_mp["sha256"] == expected_sha
        assert data_mp["size_bytes"] == len(pt_bytes)
        uid_mp = data_mp["upload_id"]
        assert (models_dir / ".staging" / f"{uid_mp}.pt").is_file()
        assert (models_dir / ".staging" / f"{uid_mp}.json").is_file()

        # Delete staged upload cleans up both weight and json
        r_del = client.delete(f"/v1/uploads/{uid_mp}", headers=_auth_headers())
        assert r_del.status_code == 200
        assert not (models_dir / ".staging" / f"{uid_mp}.pt").exists()
        assert not (models_dir / ".staging" / f"{uid_mp}.json").exists()

        # 2. Raw binary stream upload via X-Filename
        r_raw = client.post(
            "/v1/uploads",
            headers={**_auth_headers(), "X-Filename": "raw_model.onnx", "Content-Type": "application/octet-stream"},
            content=b"onnx-content-1234",
        )
        assert r_raw.status_code == 201
        assert r_raw.json()["sha256"] == hashlib.sha256(b"onnx-content-1234").hexdigest()
        client.delete(f"/v1/uploads/{r_raw.json()['upload_id']}", headers=_auth_headers())

        # 3. Exact boundary passes (201) even with multipart header overhead; +1 byte fails (413)
        max_bytes = app.state.model_manager.max_upload_bytes
        exact_payload = b"B" * max_bytes
        r_exact = client.post(
            "/v1/uploads",
            headers=_auth_headers(),
            files={"file": ("exact.pt", exact_payload, "application/octet-stream")},
        )
        assert r_exact.status_code == 201, r_exact.text
        assert r_exact.json()["size_bytes"] == max_bytes
        assert client.delete(
            f"/v1/uploads/{r_exact.json()['upload_id']}",
            headers=_auth_headers(),
        ).status_code == 200

        too_big = b"A" * (max_bytes + 1)
        r_big = client.post(
            "/v1/uploads",
            headers=_auth_headers(),
            files={"file": ("huge.pt", too_big, "application/octet-stream")},
        )
        assert r_big.status_code == 413
        assert list((models_dir / ".staging").iterdir()) == []

        # 4. Bad extension and 0-byte upload return 400 and leave zero staging files
        r_bad_ext = client.post(
            "/v1/uploads",
            headers=_auth_headers(),
            files={"file": ("malware.exe", b"MZ...", "application/octet-stream")},
        )
        assert r_bad_ext.status_code == 400
        r_empty = client.post(
            "/v1/uploads",
            headers=_auth_headers(),
            files={"file": ("empty.pt", b"", "application/octet-stream")},
        )
        assert r_empty.status_code == 400
        assert list((models_dir / ".staging").iterdir()) == []


def test_path_traversal_rejected_everywhere(tmp_path: Path):
    app, models_dir, _reg = _create_test_app(tmp_path)

    with TestClient(app) as client:
        pt_bytes = _make_pt_bytes()
        for bad_name in ("../evil.pt", "..\\evil.pt", "sub/evil.pt", ".hidden.pt"):
            r_up = client.post(
                "/v1/uploads",
                headers=_auth_headers(),
                files={"file": (bad_name, pt_bytes, "application/octet-stream")},
            )
            assert r_up.status_code == 400, f"{bad_name} should be rejected"
            r_raw = client.post(
                "/v1/uploads",
                headers={**_auth_headers(), "X-Filename": bad_name},
                content=pt_bytes,
            )
            assert r_raw.status_code == 400

        # Valid upload for checking traversal in JSON fields
        r_valid = client.post(
            "/v1/uploads",
            headers=_auth_headers(),
            files={"file": ("best.pt", pt_bytes, "application/octet-stream")},
        )
        assert r_valid.status_code == 201
        valid_uid = r_valid.json()["upload_id"]

        for bad_id in ("..evil", "foo..bar", "..%5Csecret"):
            assert client.delete(f"/v1/uploads/{bad_id}", headers=_auth_headers()).status_code == 400
            assert client.post(f"/v1/uploads/{bad_id}/inspect", headers=_auth_headers()).status_code == 400

        for bad_id_route in ("..%2Fsecret", "a/b"):
            assert client.delete(f"/v1/uploads/{bad_id_route}", headers=_auth_headers()).status_code in (400, 404)
            assert client.post(f"/v1/uploads/{bad_id_route}/inspect", headers=_auth_headers()).status_code in (400, 404)

        for bad_model in ("..evil", "foo..bar", "..%5Csecret"):
            assert client.get(f"/v1/models/{bad_model}", headers=_auth_headers()).status_code == 400
            assert client.delete(f"/v1/models/{bad_model}", headers=_auth_headers()).status_code == 400
            assert client.patch(
                f"/v1/models/{bad_model}",
                headers=_auth_headers(),
                json={"display_name": "x"},
            ).status_code == 400

        for bad_model_route in ("..%2Fsecret", ".."):
            assert client.get(f"/v1/models/{bad_model_route}", headers=_auth_headers()).status_code in (400, 404)
            assert client.delete(f"/v1/models/{bad_model_route}", headers=_auth_headers()).status_code in (400, 404)
            assert client.patch(
                f"/v1/models/{bad_model_route}",
                headers=_auth_headers(),
                json={"display_name": "x"},
            ).status_code in (400, 404)

        # Even with allow_custom_name=True, ../ in name and upload_id must return 400
        r_reg_bad_name = client.post(
            "/v1/models",
            headers=_auth_headers(),
            json={
                "upload_id": valid_uid,
                "name": "../escape",
                "allow_custom_name": True,
                "skip_inspect": True,
            },
        )
        assert r_reg_bad_name.status_code == 400
        r_reg_bad_uid = client.post(
            "/v1/models",
            headers=_auth_headers(),
            json={
                "upload_id": "../other",
                "name": "atin_model_yolo26_person",
                "skip_inspect": True,
            },
        )
        assert r_reg_bad_uid.status_code == 400
        assert not (tmp_path / "escape.pt").exists()
        assert not (models_dir / "escape.pt").exists()


def test_interrupted_upload_and_staging_ttl_cleanup(tmp_path: Path):
    app, models_dir, _reg = _create_test_app(tmp_path, max_upload_mb=1.0, staging_ttl_seconds=86400.0)
    manager: ModelManager = app.state.model_manager
    staging_dir = models_dir / ".staging"

    # 1. Chunk iterator raising ConnectionResetError mid-stream leaves ZERO .part/.json files
    async def _broken_stream():
        yield b"partial-chunk-1"
        raise ConnectionResetError("network lost mid-upload")

    with pytest.raises(ConnectionResetError):
        asyncio.run(manager.save_upload_stream("broken.pt", _broken_stream()))
    assert not staging_dir.exists() or list(staging_dir.iterdir()) == []

    # 2. Exceeding max_upload_bytes mid-stream without expected_size leaves ZERO files
    async def _oversized_stream():
        for _ in range(4):
            yield b"X" * (400 * 1024)

    with pytest.raises(PayloadTooLargeError):
        asyncio.run(manager.save_upload_stream("oversize.pt", _oversized_stream()))
    assert list(staging_dir.iterdir()) == []

    # 3. Raw ASGI POST /v1/uploads with mismatched Content-Length or abrupt disconnect
    async def _run_truncated_asgi_upload(disconnect: bool):
        chunks = [
            {"type": "http.request", "body": b"half-data-", "more_body": True},
            {"type": "http.disconnect"} if disconnect else {"type": "http.request", "body": b"", "more_body": False},
        ]

        async def receive():
            return chunks.pop(0)

        messages: list[dict[str, Any]] = []

        async def send(msg):
            messages.append(msg)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/v1/uploads",
            "raw_path": b"/v1/uploads",
            "query_string": b"filename=truncated.pt",
            "headers": [
                (b"x-api-key", b"test-hub-key"),
                (b"content-type", b"application/octet-stream"),
                (b"content-length", b"50000"),
            ],
            "client": ("127.0.0.1", 12345),
            "server": ("testserver", 80),
        }
        await app(scope, receive, send)
        start_msg = next(m for m in messages if m["type"] == "http.response.start")
        return start_msg["status"]

    status_trunc = asyncio.run(_run_truncated_asgi_upload(disconnect=False))
    assert status_trunc == 400
    assert list(staging_dir.iterdir()) == []

    status_disc = asyncio.run(_run_truncated_asgi_upload(disconnect=True))
    assert status_disc == 400
    assert list(staging_dir.iterdir()) == []

    # 4. Staging TTL > 24h cleans stale staging files & orphan .part while keeping fresh uploads
    with TestClient(app) as client:
        r_old = client.post(
            "/v1/uploads",
            headers=_auth_headers(),
            files={"file": ("old.pt", _make_pt_bytes(b"old"), "application/octet-stream")},
        )
        r_fresh = client.post(
            "/v1/uploads",
            headers=_auth_headers(),
            files={"file": ("fresh.pt", _make_pt_bytes(b"fresh"), "application/octet-stream")},
        )
        assert r_old.status_code == 201 and r_fresh.status_code == 201
        old_id = r_old.json()["upload_id"]
        fresh_id = r_fresh.json()["upload_id"]

        old_ts = time.time() - 90000.0
        for p in (staging_dir / f"{old_id}.json", staging_dir / f"{old_id}.pt"):
            os.utime(p, (old_ts, old_ts))
        orphan_part = staging_dir / ".orphan.part"
        orphan_part.write_bytes(b"orphan")
        os.utime(orphan_part, (old_ts, old_ts))

        removed = manager.cleanup_stale_staging()
        assert old_id in removed
        assert ".orphan.part" in removed
        assert not (staging_dir / f"{old_id}.pt").exists()
        assert not orphan_part.exists()
        assert (staging_dir / f"{fresh_id}.pt").is_file()


def test_subprocess_inspection_valid_damaged_timeout_memory_and_crash(tmp_path: Path, monkeypatch):
    fake_valid_dir = _standard_fake_ultralytics(
        tmp_path,
        task="segment",
        names={0: "person", 1: "helmet"},
        imgsz=[736, 1280],
    )
    monkeypatch.setenv("PYTHONPATH", str(fake_valid_dir))

    app, models_dir, reg_file = _create_test_app(
        tmp_path,
        inspect_timeout_seconds=3.0,
        inspect_memory_mb=128,
    )

    with TestClient(app) as client:
        # 1. Valid .pt inspection extracts task, labels, and imgsz in isolated subprocess
        good_pt = _make_pt_bytes(b"valid-yolo")
        up_ok = client.post(
            "/v1/uploads",
            headers=_auth_headers(),
            files={"file": ("good.pt", good_pt, "application/octet-stream")},
        )
        assert up_ok.status_code == 201
        uid_ok = up_ok.json()["upload_id"]

        insp_ok = client.post(f"/v1/uploads/{uid_ok}/inspect", headers=_auth_headers())
        assert insp_ok.status_code == 200, insp_ok.text
        insp_data = insp_ok.json()
        assert insp_data["framework"] == "ultralytics"
        assert insp_data["task"] == "segmentation"
        assert insp_data["labels"] == {"0": "person", "1": "helmet"}
        assert insp_data["imgsz"] == [736, 1280]

        # Registering uses cached inspection metadata
        reg_ok = client.post(
            "/v1/models",
            headers=_auth_headers(),
            json={
                "upload_id": uid_ok,
                "project": "kho",
                "arch": "yolov8seg",
                "purpose": "helmet_seg",
            },
        )
        assert reg_ok.status_code == 201, reg_ok.text
        assert reg_ok.json()["task"] == "segmentation"
        assert reg_ok.json()["labels"] == {"0": "person", "1": "helmet"}
        assert reg_ok.json()["defaults"]["imgsz"] == [736, 1280]

        # 2. Damaged .pt file (garbage bytes AND truncated ZIP) -> 422, zero staging/models orphans
        for bad_name, bad_bytes in (
            ("garbage.pt", b"totally-not-a-pytorch-file"),
            ("truncated.pt", good_pt[: max(10, len(good_pt) // 2)]),
        ):
            r_bad_up = client.post(
                "/v1/uploads",
                headers=_auth_headers(),
                files={"file": (bad_name, bad_bytes, "application/octet-stream")},
            )
            assert r_bad_up.status_code == 201
            bad_uid = r_bad_up.json()["upload_id"]
            r_bad_insp = client.post(f"/v1/uploads/{bad_uid}/inspect", headers=_auth_headers())
            assert r_bad_insp.status_code == 422
            assert not (models_dir / ".staging" / f"{bad_uid}.pt").exists()
            assert not (models_dir / ".staging" / f"{bad_uid}.json").exists()

        # Direct POST /v1/models with damaged file (skipping /inspect) -> 422, zero orphans
        r_dmg_up = client.post(
            "/v1/uploads",
            headers=_auth_headers(),
            files={"file": ("direct_bad.pt", b"corrupted", "application/octet-stream")},
        )
        dmg_uid = r_dmg_up.json()["upload_id"]
        r_dmg_reg = client.post(
            "/v1/models",
            headers=_auth_headers(),
            json={
                "upload_id": dmg_uid,
                "project": "atin",
                "arch": "yolo26",
                "purpose": "damaged_test",
            },
        )
        assert r_dmg_reg.status_code == 422
        assert len(list_models(registry_file=reg_file)) == 1
        assert list((models_dir / ".staging").iterdir()) == []
        assert not (models_dir / "atin_model_yolo26_damaged_test.pt").exists()

        # 3. Timeout protection: hanging .pt loader is killed after timeout -> 504, server stays healthy
        hang_dir = _write_fake_ultralytics(
            tmp_path,
            """
import time
class YOLO:
    def __init__(self, *args, **kwargs):
        time.sleep(30)
""",
        )
        monkeypatch.setenv("PYTHONPATH", str(hang_dir))
        r_hang_up = client.post(
            "/v1/uploads",
            headers=_auth_headers(),
            files={"file": ("hang.pt", good_pt, "application/octet-stream")},
        )
        hang_uid = r_hang_up.json()["upload_id"]
        t0 = time.monotonic()
        r_hang_insp = client.post(f"/v1/uploads/{hang_uid}/inspect", headers=_auth_headers())
        elapsed = time.monotonic() - t0
        assert r_hang_insp.status_code == 504
        assert elapsed < 5.0
        assert list((models_dir / ".staging").iterdir()) == []
        assert client.get("/health").status_code == 200

        # 4. Memory limit protection (128 MB resident) rejects 300MB allocation -> 422, server stays healthy
        mem_dir = _write_fake_ultralytics(
            tmp_path,
            """
import time
class YOLO:
    def __init__(self, *args, **kwargs):
        self._hog = b"x" * (300 * 1024 * 1024)
        time.sleep(0.4)
""",
        )
        monkeypatch.setenv("PYTHONPATH", str(mem_dir))
        r_mem_up = client.post(
            "/v1/uploads",
            headers=_auth_headers(),
            files={"file": ("memhog.pt", good_pt, "application/octet-stream")},
        )
        mem_uid = r_mem_up.json()["upload_id"]
        r_mem_insp = client.post(f"/v1/uploads/{mem_uid}/inspect", headers=_auth_headers())
        assert r_mem_insp.status_code == 422
        assert "memory limit" in r_mem_insp.text
        assert list((models_dir / ".staging").iterdir()) == []
        assert client.get("/health").status_code == 200

        # 5. Subprocess crash (e.g. segfault / os._exit(139)) -> 422, main server unaffected
        crash_dir = _write_fake_ultralytics(
            tmp_path,
            """
import os
class YOLO:
    def __init__(self, *args, **kwargs):
        os._exit(139)
""",
        )
        monkeypatch.setenv("PYTHONPATH", str(crash_dir))
        r_crash_up = client.post(
            "/v1/uploads",
            headers=_auth_headers(),
            files={"file": ("crash.pt", good_pt, "application/octet-stream")},
        )
        crash_uid = r_crash_up.json()["upload_id"]
        r_crash_insp = client.post(f"/v1/uploads/{crash_uid}/inspect", headers=_auth_headers())
        assert r_crash_insp.status_code == 422
        assert list((models_dir / ".staging").iterdir()) == []
        assert client.get("/health").status_code == 200


def test_duplicate_name_mid_failure_rollback_and_simultaneous_registrations(tmp_path: Path, monkeypatch):
    fake_dir = _standard_fake_ultralytics(tmp_path)
    monkeypatch.setenv("PYTHONPATH", str(fake_dir))
    app, models_dir, reg_file = _create_test_app(tmp_path)
    pt_v1 = _make_pt_bytes(b"weights-v1")
    pt_v2 = _make_pt_bytes(b"weights-v2")

    with TestClient(app) as client:
        # 1. Duplicate name rejection keeps existing model untouched
        _, first = _upload_and_register(client, pt_v1, project="atin", arch="yolo26", purpose="dup_test")
        assert first["name"] == "atin_model_yolo26_dup_test"

        up2 = client.post(
            "/v1/uploads",
            headers=_auth_headers(),
            files={"file": ("dup.pt", pt_v2, "application/octet-stream")},
        ).json()
        r_dup = client.post(
            "/v1/models",
            headers=_auth_headers(),
            json={
                "upload_id": up2["upload_id"],
                "name": "atin_model_yolo26_dup_test",
            },
        )
        assert r_dup.status_code == 409
        assert (models_dir / "atin_model_yolo26_dup_test.pt").read_bytes() == pt_v1
        assert len(list_models(registry_file=reg_file)) == 1
        client.delete(f"/v1/uploads/{up2['upload_id']}", headers=_auth_headers())

        # 2. Failure mid-registration (write_registry raises) leaves ZERO orphan weight/record
        up_fail = client.post(
            "/v1/uploads",
            headers=_auth_headers(),
            files={"file": ("fail.pt", pt_v2, "application/octet-stream")},
        ).json()

        orig_write = registry_manager.write_registry

        def _failing_write(*args, **kwargs):
            raise OSError("simulated disk full")

        monkeypatch.setattr(registry_manager, "write_registry", _failing_write)
        r_mid_fail = client.post(
            "/v1/models",
            headers=_auth_headers(),
            json={
                "upload_id": up_fail["upload_id"],
                "project": "atin",
                "arch": "yolo26",
                "purpose": "orphan_check",
            },
        )
        assert r_mid_fail.status_code == 500
        monkeypatch.setattr(registry_manager, "write_registry", orig_write)

        assert not (models_dir / "atin_model_yolo26_orphan_check.pt").exists()
        assert len(list_models(registry_file=reg_file)) == 1
        # Weight was rolled back cleanly to staging so cleanup removes it cleanly
        assert (models_dir / ".staging" / f"{up_fail['upload_id']}.pt").is_file()
        client.delete(f"/v1/uploads/{up_fail['upload_id']}", headers=_auth_headers())

        # 3. Two simultaneous registrations with the SAME name -> one 201, one 409
        up_a = client.post(
            "/v1/uploads",
            headers=_auth_headers(),
            files={"file": ("a.pt", _make_pt_bytes(b"race-a"), "application/octet-stream")},
        ).json()
        up_b = client.post(
            "/v1/uploads",
            headers=_auth_headers(),
            files={"file": ("b.pt", _make_pt_bytes(b"race-b"), "application/octet-stream")},
        ).json()

        barrier = threading.Barrier(2)
        results: list[tuple[int, dict[str, Any]]] = []
        res_lock = threading.Lock()

        def _race_register(upload_info: dict[str, Any]) -> None:
            barrier.wait(timeout=5.0)
            resp = client.post(
                "/v1/models",
                headers=_auth_headers(),
                json={
                    "upload_id": upload_info["upload_id"],
                    "project": "atin",
                    "arch": "yolo26",
                    "purpose": "race_same",
                },
            )
            with res_lock:
                results.append((resp.status_code, resp.json()))

        t1 = threading.Thread(target=_race_register, args=(up_a,))
        t2 = threading.Thread(target=_race_register, args=(up_b,))
        t1.start()
        t2.start()
        t1.join(timeout=10.0)
        t2.join(timeout=10.0)

        statuses = sorted(r[0] for r in results)
        assert statuses == [201, 409]
        winner = next(r[1] for r in results if r[0] == 201)
        loser_uid = up_b["upload_id"] if winner["sha256"] == up_a["sha256"] else up_a["upload_id"]
        # Winner's staged file promoted; loser's staged file still safe in staging until removed
        saved_rec = get_model("atin_model_yolo26_race_same", registry_file=reg_file)
        assert saved_rec["sha256"] == winner["sha256"]
        client.delete(f"/v1/uploads/{loser_uid}", headers=_auth_headers())

        # 4. Concurrent distinct registrations -> all 6 survive in registry
        uploads_distinct = [
            client.post(
                "/v1/uploads",
                headers=_auth_headers(),
                files={"file": (f"m{i}.pt", _make_pt_bytes(f"m-{i}".encode()), "application/octet-stream")},
            ).json()
            for i in range(6)
        ]
        barrier_6 = threading.Barrier(6)
        statuses_6: list[int] = []

        def _reg_distinct(idx: int) -> None:
            barrier_6.wait(timeout=5.0)
            resp = client.post(
                "/v1/models",
                headers=_auth_headers(),
                json={
                    "upload_id": uploads_distinct[idx]["upload_id"],
                    "project": "atin",
                    "arch": "yolo26",
                    "purpose": f"concurrent_{idx}",
                },
            )
            with res_lock:
                statuses_6.append(resp.status_code)

        ts = [threading.Thread(target=_reg_distinct, args=(i,)) for i in range(6)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(timeout=15.0)
        assert statuses_6 == [201] * 6
        names = {m["name"] for m in list_models(registry_file=reg_file)}
        for i in range(6):
            assert f"atin_model_yolo26_concurrent_{i}" in names


def test_patch_load_unload_and_system_endpoint(tmp_path: Path):
    fake_gpu = {
        "available": True,
        "device_count": 1,
        "devices": [
            {
                "index": 0,
                "name": "NVIDIA RTX A4000",
                "vram_total_mb": 16384.0,
                "vram_used_mb": 2048.0,
                "vram_free_mb": 14336.0,
                "vram_allocated_mb": 512.0,
                "vram_reserved_mb": 768.0,
            }
        ],
        "vram_total_mb": 16384.0,
        "vram_used_mb": 2048.0,
        "vram_free_mb": 14336.0,
    }
    app, _models_dir, _reg = _create_test_app(
        tmp_path,
        gpu_info_provider=lambda: fake_gpu,
    )

    class _SimpleEngine:
        def __init__(self, name: str, **kwargs):
            self.name = name

        def close(self):
            pass

    app.state.model_cache._engine_factory = _SimpleEngine

    with TestClient(app) as client:
        _, created = _upload_and_register(
            client,
            _make_pt_bytes(),
            project="atin",
            arch="yolo26",
            purpose="person_det",
            skip_inspect=True,
            extra_fields={"labels": {"0": "person"}},
        )
        name = created["name"]

        # Load & check GET /v1/models and GET /v1/system
        r_load = client.post(f"/v1/models/{name}/load", headers=_auth_headers())
        assert r_load.status_code == 200
        assert r_load.json()["loaded"] is True

        r_get = client.get(f"/v1/models/{name}", headers=_auth_headers())
        assert r_get.status_code == 200
        assert r_get.json()["loaded"] is True
        assert r_get.json()["enabled"] is True

        r_sys = client.get("/v1/system", headers=_auth_headers())
        assert r_sys.status_code == 200
        sys_data = r_sys.json()
        assert sys_data["gpu"]["devices"][0]["name"] == "NVIDIA RTX A4000"
        assert sys_data["models"]["loaded_names"] == [name]
        assert sys_data["disk"]["models_bytes"] > 0
        assert sys_data["limits"]["max_upload_mb"] > 0

        # PATCH metadata & disable model -> hides from /v1/functions and unloads cache
        r_patch = client.patch(
            f"/v1/models/{name}",
            headers=_auth_headers(),
            json={
                "display_name": "Person Detector",
                "conf": 0.42,
                "iou": 0.55,
                "imgsz": "736x1280",
                "enabled": False,
            },
        )
        assert r_patch.status_code == 200
        p_data = r_patch.json()
        assert p_data["display_name"] == "Person Detector"
        assert p_data["defaults"]["conf"] == 0.42
        assert p_data["defaults"]["iou"] == 0.55
        assert p_data["defaults"]["imgsz"] == [736, 1280]
        assert p_data["enabled"] is False
        assert p_data["loaded"] is False
        assert client.get("/v1/functions", headers=_auth_headers()).json()["count"] == 0

        # Re-enable, load, then explicit unload
        assert client.patch(f"/v1/models/{name}", headers=_auth_headers(), json={"enabled": True}).status_code == 200
        assert client.get("/v1/functions", headers=_auth_headers()).json()["count"] == 1
        assert client.post(f"/v1/models/{name}/load", headers=_auth_headers()).status_code == 200
        r_unload = client.post(f"/v1/models/{name}/unload", headers=_auth_headers())
        assert r_unload.status_code == 200
        assert r_unload.json()["unloaded"] is True
        assert client.get(f"/v1/models/{name}", headers=_auth_headers()).json()["loaded"] is False


def test_delete_model_in_use_blocked_and_trash_handling(tmp_path: Path):
    app, models_dir, reg_file = _create_test_app(tmp_path, max_cached_models=1)

    entered_m1 = threading.Event()
    release_m1 = threading.Event()

    class _BlockingInferenceEngine:
        def __init__(self, model_name: str, **kwargs):
            self.model_name = model_name

        def predict_image(self, pil_img, *, filename=None, **kwargs):
            if self.model_name == "atin_model_yolo26_busy":
                entered_m1.set()
                assert release_m1.wait(timeout=5.0)
            return build_prediction_result(
                model_name=self.model_name,
                task="detection",
                filename=filename or "f.jpg",
                width=pil_img.size[0],
                height=pil_img.size[1],
                detections=[],
            )

        def close(self):
            pass

    app.state.model_cache._engine_factory = _BlockingInferenceEngine

    with TestClient(app) as client:
        _, m_busy = _upload_and_register(
            client,
            _make_pt_bytes(b"busy"),
            project="atin",
            arch="yolo26",
            purpose="busy",
            skip_inspect=True,
            extra_fields={"labels": {"0": "person"}},
        )
        _, m_other = _upload_and_register(
            client,
            _make_pt_bytes(b"other"),
            project="atin",
            arch="yolo26",
            purpose="other",
            skip_inspect=True,
            extra_fields={"labels": {"0": "car"}},
        )
        _, m_keep = _upload_and_register(
            client,
            _make_pt_bytes(b"keep"),
            project="atin",
            arch="yolo26",
            purpose="keep_w",
            skip_inspect=True,
            extra_fields={"labels": {"0": "bike"}},
        )

        # Default delete keeps weight file
        r_del_keep = client.delete(f"/v1/models/{m_keep['name']}", headers=_auth_headers())
        assert r_del_keep.status_code == 200
        assert r_del_keep.json()["trashed_weights"] == []
        assert (models_dir / f"{m_keep['name']}.pt").is_file()

        # Start an active request on m_busy
        import base64
        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (32, 32)).save(buf, format="PNG")
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")

        pred_statuses: list[int] = []

        def _run_busy_predict():
            r = client.post(
                f"/v1/models/{m_busy['name']}/predict",
                headers=_auth_headers(),
                json={"image": b64},
            )
            pred_statuses.append(r.status_code)

        t_pred = threading.Thread(target=_run_busy_predict)
        t_pred.start()
        assert entered_m1.wait(timeout=5.0)

        try:
            # 1. Deleting while cached and in use -> 409
            r_conflict_1 = client.delete(
                f"/v1/models/{m_busy['name']}?delete_weights=true",
                headers=_auth_headers(),
            )
            assert r_conflict_1.status_code == 409
            assert "in use" in r_conflict_1.json()["detail"].lower()
            assert get_model(m_busy["name"], registry_file=reg_file)["name"] == m_busy["name"]
            assert (models_dir / f"{m_busy['name']}.pt").is_file()

            # 2. Load m_other (max_cached_models=1 evicts m_busy from _cache), STILL 409 because active!
            assert client.post(f"/v1/models/{m_other['name']}/load", headers=_auth_headers()).status_code == 200
            assert m_busy["name"] not in app.state.model_cache.loaded_models()
            r_conflict_2 = client.delete(
                f"/v1/models/{m_busy['name']}?delete_weights=true",
                headers=_auth_headers(),
            )
            assert r_conflict_2.status_code == 409
            assert (models_dir / f"{m_busy['name']}.pt").is_file()
        finally:
            release_m1.set()
            t_pred.join(timeout=5.0)

        assert pred_statuses == [200]

        # 3. Once request completes, delete with ?delete_weights=true moves weight to models/.trash/
        r_del_ok = client.delete(
            f"/v1/models/{m_busy['name']}?delete_weights=true",
            headers=_auth_headers(),
        )
        assert r_del_ok.status_code == 200
        trashed = r_del_ok.json()["trashed_weights"]
        assert len(trashed) == 1
        assert trashed[0].startswith(".trash/")
        assert not (models_dir / f"{m_busy['name']}.pt").exists()
        assert (models_dir / trashed[0]).is_file()


def test_weight_replacement_versioning_label_guard_rollback_and_inflight(tmp_path: Path):
    inspection_queue: list[dict[str, Any]] = []

    def _custom_inspector(weights_path: Path, *, framework: str = "auto", task: str = "auto"):
        return dict(inspection_queue.pop(0))

    app, models_dir, reg_file = _create_test_app(
        tmp_path,
        inspector=_custom_inspector,
    )

    with TestClient(app) as client:
        # Register v1
        inspection_queue.append(
            {"framework": "ultralytics", "task": "detection", "labels": {"0": "person"}, "imgsz": 640}
        )
        _, v1_rec = _upload_and_register(
            client,
            _make_pt_bytes(b"v1"),
            project="atin",
            arch="yolo26",
            purpose="versioned",
        )
        name = v1_rec["name"]
        assert v1_rec["version"] == 1
        assert len(v1_rec["versions"]) == 1

        # Replace weights v1 -> v2 (same labels -> succeeds cleanly)
        up_v2 = client.post(
            "/v1/uploads",
            headers=_auth_headers(),
            files={"file": ("v2.pt", _make_pt_bytes(b"v2"), "application/octet-stream")},
        ).json()
        inspection_queue.append(
            {"framework": "ultralytics", "task": "detection", "labels": {"0": "person"}, "imgsz": 1280}
        )
        r_v2 = client.post(
            f"/v1/models/{name}/weights",
            headers=_auth_headers(),
            json={"upload_id": up_v2["upload_id"]},
        )
        assert r_v2.status_code == 200, r_v2.text
        assert r_v2.json()["version"] == 2
        assert r_v2.json()["defaults"]["imgsz"] == 1280
        assert r_v2.json()["labels_changed"] is False

        # Replace weights v2 -> v3 with changed labels without confirmation -> 409 warning
        up_v3 = client.post(
            "/v1/uploads",
            headers=_auth_headers(),
            files={"file": ("v3.pt", _make_pt_bytes(b"v3"), "application/octet-stream")},
        ).json()
        inspection_queue.append(
            {
                "framework": "ultralytics",
                "task": "detection",
                "labels": {"0": "person", "1": "helmet"},
                "imgsz": 640,
            }
        )
        # Pre-inspect so cached inspection is reused across retry
        assert client.post(f"/v1/uploads/{up_v3['upload_id']}/inspect", headers=_auth_headers()).status_code == 200
        r_v3_warn = client.post(
            f"/v1/models/{name}/weights",
            headers=_auth_headers(),
            json={"upload_id": up_v3["upload_id"]},
        )
        assert r_v3_warn.status_code == 409
        detail = r_v3_warn.json()["detail"]
        assert detail["code"] == "label_change_confirmation_required"
        assert detail["added"] == {"1": "helmet"}
        assert get_model(name, registry_file=reg_file)["version"] == 2

        # Confirm label change -> v3 succeeds
        r_v3_ok = client.post(
            f"/v1/models/{name}/weights",
            headers=_auth_headers(),
            json={"upload_id": up_v3["upload_id"], "confirm_label_change": True},
        )
        assert r_v3_ok.status_code == 200
        assert r_v3_ok.json()["version"] == 3
        assert r_v3_ok.json()["labels"] == {"0": "person", "1": "helmet"}

        # Push v4 -> keeps only 3 most recent versions [2, 3, 4], prunes v1 weight from disk
        up_v4 = client.post(
            "/v1/uploads",
            headers=_auth_headers(),
            files={"file": ("v4.pt", _make_pt_bytes(b"v4"), "application/octet-stream")},
        ).json()
        inspection_queue.append(
            {
                "framework": "ultralytics",
                "task": "detection",
                "labels": {"0": "person", "1": "helmet"},
                "imgsz": 640,
            }
        )
        r_v4 = client.post(
            f"/v1/models/{name}/weights",
            headers=_auth_headers(),
            json={"upload_id": up_v4["upload_id"]},
        )
        assert r_v4.status_code == 200
        assert r_v4.json()["version"] == 4

        vers = client.get(f"/v1/models/{name}/versions", headers=_auth_headers()).json()
        assert vers["current_version"] == 4
        assert [v["version"] for v in vers["versions"]] == [2, 3, 4]
        assert not (models_dir / f"{name}.pt").exists()
        assert (models_dir / ".versions" / name / "v2.pt").is_file()
        assert (models_dir / ".versions" / name / "v3.pt").is_file()
        assert (models_dir / ".versions" / name / "v4.pt").is_file()

        # Default rollback v4 -> v3 (same labels)
        r_rb3 = client.post(f"/v1/models/{name}/rollback", headers=_auth_headers())
        assert r_rb3.status_code == 200
        assert r_rb3.json()["rolled_back_from"] == 4
        assert r_rb3.json()["rolled_back_to"] == 3
        assert r_rb3.json()["version"] == 3

        # Explicit rollback to v2 changes labels -> requires confirmation
        r_rb2_warn = client.post(
            f"/v1/models/{name}/rollback",
            headers=_auth_headers(),
            json={"version": 2},
        )
        assert r_rb2_warn.status_code == 409
        r_rb2_ok = client.post(
            f"/v1/models/{name}/rollback",
            headers=_auth_headers(),
            json={"version": 2, "confirm_label_change": True},
        )
        assert r_rb2_ok.status_code == 200
        assert r_rb2_ok.json()["version"] == 2
        assert r_rb2_ok.json()["labels"] == {"0": "person"}

        # In-flight request finishes on v2 engine while weight swap to v5 happens
        v2_started = threading.Event()
        v2_release = threading.Event()
        engines_created: list[Any] = []

        class _VersionTrackingEngine:
            def __init__(self, model_name: str, *, registry_file=None, models_dir=None):
                info = get_model(model_name, registry_file=registry_file)
                self.version = info["version"]
                self.closed = False
                engines_created.append(self)

            def predict_image(self, pil_img, *, filename=None, **kwargs):
                if self.version == 2:
                    v2_started.set()
                    assert v2_release.wait(timeout=5.0)
                return build_prediction_result(
                    model_name=f"v{self.version}",
                    task="detection",
                    filename=filename or "f.jpg",
                    width=pil_img.size[0],
                    height=pil_img.size[1],
                    detections=[],
                )

            def close(self):
                self.closed = True

        app.state.model_cache._engine_factory = _VersionTrackingEngine

        import base64
        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (32, 32)).save(buf, format="PNG")
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")

        inflight_results: list[dict[str, Any]] = []

        def _run_inflight():
            r = client.post(
                f"/v1/models/{name}/predict",
                headers=_auth_headers(),
                json={"image": b64},
            )
            assert r.status_code == 200
            inflight_results.append(r.json())

        t_inf = threading.Thread(target=_run_inflight)
        t_inf.start()
        assert v2_started.wait(timeout=5.0)
        v2_engine = engines_created[0]
        assert v2_engine.version == 2

        try:
            # Swap to v5 while v2 inference is running
            up_v5 = client.post(
                "/v1/uploads",
                headers=_auth_headers(),
                files={"file": ("v5.pt", _make_pt_bytes(b"v5"), "application/octet-stream")},
            ).json()
            inspection_queue.append(
                {"framework": "ultralytics", "task": "detection", "labels": {"0": "person"}, "imgsz": 640}
            )
            r_v5 = client.post(
                f"/v1/models/{name}/weights",
                headers=_auth_headers(),
                json={"upload_id": up_v5["upload_id"]},
            )
            assert r_v5.status_code == 200
            assert r_v5.json()["version"] == 5
            # Old engine must stay open while in-flight request is still using it
            assert v2_engine.closed is False

            # New request loads and runs v5 without waiting for v2? Note serialize_inference=True,
            # so test releasing v2 first, verifying v2 finished on v2 and then closed!
        finally:
            v2_release.set()
            t_inf.join(timeout=5.0)

        assert inflight_results[0]["model"] == "v2"
        assert v2_engine.closed is True

        r_new = client.post(
            f"/v1/models/{name}/predict",
            headers=_auth_headers(),
            json={"image": b64},
        )
        assert r_new.status_code == 200
        assert r_new.json()["model"] == "v5"

        # Single-version model cannot roll back
        inspection_queue.append(
            {"framework": "ultralytics", "task": "detection", "labels": {"0": "person"}, "imgsz": 640}
        )
        _, single_rec = _upload_and_register(
            client,
            _make_pt_bytes(b"single"),
            project="atin",
            arch="yolo26",
            purpose="single_ver",
        )
        r_rb_single = client.post(f"/v1/models/{single_rec['name']}/rollback", headers=_auth_headers())
        assert r_rb_single.status_code == 400


def test_inspection_subprocess_does_not_receive_secrets(tmp_path: Path, monkeypatch):
    fake_dir = _write_fake_ultralytics(
        tmp_path,
        """
import os
class YOLO:
    task = "detect"
    names = {0: ",".join(sorted(k for k in os.environ if "KEY" in k or "TOKEN" in k)) or "none"}
    def __init__(self, *args, **kwargs):
        pass
""",
    )
    monkeypatch.setenv("PYTHONPATH", str(fake_dir))
    monkeypatch.setenv("MODEL_HUB_API_KEY", "secret")
    monkeypatch.setenv("SOME_TOKEN", "secret")
    weights = tmp_path / "model.pt"
    weights.write_bytes(_make_pt_bytes(b"secrets"))

    result = inspect_weights_in_subprocess(weights)

    assert result["labels"] == {"0": "none"}
