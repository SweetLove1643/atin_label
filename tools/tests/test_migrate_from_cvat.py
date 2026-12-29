"""Unit tests for tools/migrate_from_cvat.py using local fake CVAT servers."""

from __future__ import annotations

import base64
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import re
import socket
import tempfile
import threading
from typing import Any
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlsplit
import uuid
import zipfile

from tools import migrate_from_cvat as mig


def _make_task_zip(
    *,
    name: str,
    size: int,
    labels: list[dict[str, Any]],
    jobs: list[dict[str, Any]],
    annotations: list[dict[str, Any]],
    payload_bytes: int = 24 * 1024,
) -> bytes:
    manifest = {
        "name": name,
        "bug_tracker": "",
        "status": "annotation",
        "subset": "",
        "labels": labels,
        "version": "1.0",
        "data": {
            "chunk_size": 72,
            "image_quality": 70,
            "start_frame": 0,
            "stop_frame": max(0, size - 1),
            "storage_method": "cache",
            "sorting_method": "lexicographical",
            "chunk_type": "imageset",
            "deleted_frames": [],
            "storage": "local",
        },
        "jobs": jobs,
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("task.json", json.dumps(manifest))
        zf.writestr("annotations.json", json.dumps(annotations))
        zf.writestr("data/00.bin", b"A" * payload_bytes)
    return buf.getvalue()


def _make_project_zip(
    *,
    name: str,
    labels: list[dict[str, Any]],
    tasks: list[tuple[str, int, list[dict[str, Any]], list[dict[str, Any]]]],
    payload_bytes: int = 24 * 1024,
) -> bytes:
    project_manifest = {
        "name": name,
        "bug_tracker": "",
        "status": "annotation",
        "labels": labels,
        "version": "1.0",
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("project.json", json.dumps(project_manifest))
        for idx, (task_name, size, jobs, annotations) in enumerate(tasks):
            prefix = f"task_{idx}"
            task_manifest = {
                "name": task_name,
                "bug_tracker": "",
                "status": "annotation",
                "subset": "",
                "labels": [],
                "version": "1.0",
                "data": {
                    "chunk_size": 72,
                    "image_quality": 70,
                    "start_frame": 0,
                    "stop_frame": max(0, size - 1),
                    "storage_method": "cache",
                    "sorting_method": "lexicographical",
                    "chunk_type": "imageset",
                    "deleted_frames": [],
                    "storage": "local",
                },
                "jobs": jobs,
            }
            zf.writestr(f"{prefix}/task.json", json.dumps(task_manifest))
            zf.writestr(f"{prefix}/annotations.json", json.dumps(annotations))
            zf.writestr(f"{prefix}/data/00.bin", b"B" * payload_bytes)
    return buf.getvalue()


class _FakeCvatServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address: tuple[str, int], handler_cls: type[BaseHTTPRequestHandler]):
        super().__init__(server_address, handler_cls)
        self.lock = threading.Lock()
        self.expected_auth: str | None = None
        self.projects: dict[int, dict[str, Any]] = {}
        self.tasks: dict[int, dict[str, Any]] = {}
        self.jobs: dict[int, dict[str, Any]] = {}
        self.labels_by_id: dict[int, dict[str, Any]] = {}
        self.annotations_by_job: dict[int, dict[str, Any]] = {}
        self.requests_map: dict[str, dict[str, Any]] = {}
        self.backups: dict[tuple[str, int], bytes] = {}
        self.requests_log: list[tuple[str, str]] = []


class FakeSourceServer(_FakeCvatServer):
    def __init__(self, server_address: tuple[str, int] = ("127.0.0.1", 0)):
        super().__init__(server_address, _FakeSourceHandler)
        self.readonly_violations: list[tuple[str, str]] = []
        self.export_calls: list[tuple[str, int]] = []
        self.export_queries: list[dict[str, list[str]]] = []
        self.legacy_export_only = False
        self.legacy_polls_before_ready: dict[tuple[str, int], int] = {}
        self.download_cut_sizes: list[int | None] = []
        self.paginated_internal_host = "http://internal-cvat-proxy:9999"


class FakeTargetServer(_FakeCvatServer):
    def __init__(self, server_address: tuple[str, int] = ("127.0.0.1", 0)):
        super().__init__(server_address, _FakeTargetHandler)
        self.next_project_id = 100
        self.next_task_id = 200
        self.next_job_id = 300
        self.next_label_id = 400
        self.tus_uploads: dict[str, dict[str, Any]] = {}
        self.import_counts: dict[str, int] = {}
        self.upload_finish_calls: list[str] = []
        self.fail_on_import_names: set[str] = set()
        self.drop_one_shape_for_names: set[str] = set()
        self.drop_one_job_for_names: set[str] = set()
        self.drop_one_frame_for_names: set[str] = set()


class _BaseFakeHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_json(self, code: int, payload: Any, headers: dict[str, str] | None = None) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        if headers:
            for k, v in headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _send_empty(self, code: int, headers: dict[str, str] | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Length", "0")
        if headers:
            for k, v in headers.items():
                self.send_header(k, v)
        self.end_headers()

    def _check_auth(self) -> bool:
        expected = self.server.expected_auth
        if expected and self.headers.get("Authorization") != expected:
            self._send_json(401, {"detail": "Unauthorized"})
            return False
        return True

    def _paginated_response(
        self, items: list[dict[str, Any]], query: dict[str, list[str]], base_path: str
    ) -> dict[str, Any]:
        page = int(query.get("page", ["1"])[0])
        page_size = int(query.get("page_size", ["500"])[0])
        # Force a small page_size=1 when caller didn't restrict, or respect page_size.
        # Keep page 1 with 1 item when >1 items and force internal hostname in `next`
        # for tasks/labels/jobs only if test wants pagination; otherwise paginate by page_size.
        start = (page - 1) * page_size
        end = start + page_size
        slice_items = items[start:end]
        next_url = None
        if end < len(items):
            next_url = f"{base_path}?page={page + 1}&page_size={page_size}"
        return {"count": len(items), "next": next_url, "previous": None, "results": slice_items}

    def _handle_common_get(self, path: str, query: dict[str, list[str]]) -> bool:
        srv: _FakeCvatServer = self.server

        if path == "/api/projects":
            with srv.lock:
                items = sorted(srv.projects.values(), key=lambda p: p["id"])
                if isinstance(srv, FakeSourceServer) and len(items) > 1:
                    # Emit at most 1 per page with an internal proxy hostname to exercise
                    # pagination + _resolve_url hostname rewriting.
                    page = int(query.get("page", ["1"])[0])
                    sub = items[page - 1 : page]
                    nxt = (
                        f"{srv.paginated_internal_host}/api/projects?page={page + 1}"
                        if page < len(items)
                        else None
                    )
                    self._send_json(
                        200, {"count": len(items), "next": nxt, "previous": None, "results": sub}
                    )
                    return True
                self._send_json(200, self._paginated_response(items, query, "/api/projects"))
                return True

        m_proj = re.fullmatch(r"/api/projects/(\d+)", path)
        if m_proj:
            pid = int(m_proj.group(1))
            with srv.lock:
                proj = srv.projects.get(pid)
            if not proj:
                self._send_json(404, {"detail": "Not found"})
            else:
                self._send_json(200, proj)
            return True

        if path == "/api/tasks":
            with srv.lock:
                items = sorted(srv.tasks.values(), key=lambda t: t["id"])
                if "project_id" in query:
                    pid = int(query["project_id"][0])
                    items = [t for t in items if t.get("project_id") == pid]
                self._send_json(200, self._paginated_response(items, query, "/api/tasks"))
                return True

        m_task = re.fullmatch(r"/api/tasks/(\d+)", path)
        if m_task:
            tid = int(m_task.group(1))
            with srv.lock:
                task = srv.tasks.get(tid)
            if not task:
                self._send_json(404, {"detail": "Not found"})
            else:
                self._send_json(200, task)
            return True

        if path == "/api/labels":
            with srv.lock:
                items = list(srv.labels_by_id.values())
                if "task_id" in query:
                    tid = int(query["task_id"][0])
                    task = srv.tasks.get(tid)
                    if task and task.get("project_id"):
                        pid = task["project_id"]
                        items = [l for l in items if l.get("project_id") == pid]
                    else:
                        items = [l for l in items if l.get("task_id") == tid]
                elif "project_id" in query:
                    pid = int(query["project_id"][0])
                    items = [l for l in items if l.get("project_id") == pid]
                items.sort(key=lambda l: l["id"])
                self._send_json(200, self._paginated_response(items, query, "/api/labels"))
                return True

        if path == "/api/jobs":
            with srv.lock:
                items = list(srv.jobs.values())
                if "task_id" in query:
                    tid = int(query["task_id"][0])
                    items = [j for j in items if j.get("task_id") == tid]
                items.sort(key=lambda j: j["id"])
                self._send_json(200, self._paginated_response(items, query, "/api/jobs"))
                return True

        m_ann = re.fullmatch(r"/api/jobs/(\d+)/annotations", path)
        if m_ann:
            jid = int(m_ann.group(1))
            with srv.lock:
                ann = srv.annotations_by_job.get(jid)
            if ann is None:
                self._send_json(404, {"detail": "Not found"})
            else:
                self._send_json(200, ann)
            return True

        m_req = re.fullmatch(r"/api/requests/([^/]+)", path)
        if m_req:
            rq_id = m_req.group(1)
            with srv.lock:
                req_obj = srv.requests_map.get(rq_id)
            if req_obj is None:
                self._send_json(404, {"detail": "Request not found"})
            else:
                self._send_json(200, req_obj)
            return True

        return False


class _FakeSourceHandler(_BaseFakeHandler):
    def _record_and_guard(self, method: str, path: str) -> bool:
        srv: FakeSourceServer = self.server
        with srv.lock:
            srv.requests_log.append((method, path))
            if method != "GET" and not (
                method == "POST" and mig.EXPORT_POST_PATH_RE.match(path)
            ):
                srv.readonly_violations.append((method, path))
                self._send_json(405, {"detail": "Read-only source violation"})
                return False
        return True

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlsplit(self.path)
        if not self._record_and_guard("GET", parsed.path):
            return
        if not self._check_auth():
            return
        query = parse_qs(parsed.query)
        if self._handle_common_get(parsed.path, query):
            return

        srv: FakeSourceServer = self.server
        m_legacy = re.fullmatch(r"/api/(projects|tasks)/(\d+)/backup", parsed.path)
        if m_legacy:
            kind = "project" if m_legacy.group(1) == "projects" else "task"
            obj_id = int(m_legacy.group(2))
            if query.get("action") == ["download"]:
                self._serve_backup_download(kind, obj_id)
                return
            with srv.lock:
                remaining = srv.legacy_polls_before_ready.get((kind, obj_id), 0)
                if remaining > 0:
                    srv.legacy_polls_before_ready[(kind, obj_id)] = remaining - 1
                    self._send_empty(202)
                else:
                    self._send_empty(201)
            return

        m_dl = re.fullmatch(r"/api/(projects|tasks)/(\d+)/backup/download", parsed.path)
        if m_dl:
            kind = "project" if m_dl.group(1) == "projects" else "task"
            obj_id = int(m_dl.group(2))
            self._serve_backup_download(kind, obj_id)
            return

        self._send_json(404, {"detail": "Not found"})

    def _serve_backup_download(self, kind: str, obj_id: int) -> None:
        srv: FakeSourceServer = self.server
        with srv.lock:
            payload = srv.backups.get((kind, obj_id))
            cut_limit = srv.download_cut_sizes.pop(0) if srv.download_cut_sizes else None

        if payload is None:
            self._send_json(404, {"detail": "Backup not found"})
            return

        total = len(payload)
        range_hdr = self.headers.get("Range")
        if range_hdr and range_hdr.startswith("bytes="):
            start = int(range_hdr[len("bytes=") :].split("-")[0])
            if start >= total:
                self._send_empty(416, {"Content-Range": f"bytes */{total}"})
                return
            slice_bytes = payload[start:]
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{total - 1}/{total}")
            self.send_header("Content-Length", str(len(slice_bytes)))
            self.send_header("Content-Type", "application/zip")
            self.end_headers()
            body = slice_bytes if cut_limit is None else slice_bytes[:cut_limit]
        else:
            self.send_response(200)
            self.send_header("Content-Length", str(total))
            self.send_header("Content-Type", "application/zip")
            self.end_headers()
            body = payload if cut_limit is None else payload[:cut_limit]

        self.wfile.write(body)
        self.wfile.flush()
        if cut_limit is not None and cut_limit < (total if not range_hdr else len(slice_bytes)):
            self.close_connection = True
            try:
                self.connection.shutdown(socket.SHUT_WR)
            except OSError:
                pass

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlsplit(self.path)
        if not self._record_and_guard("POST", parsed.path):
            return
        if not self._check_auth():
            return

        srv: FakeSourceServer = self.server
        m_exp = mig.EXPORT_POST_PATH_RE.match(parsed.path)
        if m_exp:
            if srv.legacy_export_only:
                self._send_json(404, {"detail": "Legacy server has no backup/export endpoint"})
                return
            parts = parsed.path.strip("/").split("/")
            resource_plural = parts[1]
            obj_id = int(parts[2])
            kind = "project" if resource_plural == "projects" else "task"
            with srv.lock:
                if (kind, obj_id) not in srv.backups:
                    self._send_json(404, {"detail": "Resource not found"})
                    return
                srv.export_calls.append((kind, obj_id))
                srv.export_queries.append(parse_qs(parsed.query))
                rq_id = f"export:{kind}:{obj_id}:{len(srv.export_calls)}"
                srv.requests_map[rq_id] = {
                    "id": rq_id,
                    "status": "finished",
                    "result_url": (
                        f"{srv.paginated_internal_host}/api/{resource_plural}/{obj_id}"
                        f"/backup/download?rq_id={rq_id}"
                    ),
                }
            self._send_json(202, {"rq_id": rq_id})
            return

        self._send_json(404, {"detail": "Not found"})

    def do_PUT(self) -> None:  # noqa: N802
        self._record_and_guard("PUT", urlsplit(self.path).path)

    def do_PATCH(self) -> None:  # noqa: N802
        self._record_and_guard("PATCH", urlsplit(self.path).path)

    def do_DELETE(self) -> None:  # noqa: N802
        self._record_and_guard("DELETE", urlsplit(self.path).path)


class _FakeTargetHandler(_BaseFakeHandler):
    def do_GET(self) -> None:  # noqa: N802
        parsed = urlsplit(self.path)
        with self.server.lock:
            self.server.requests_log.append(("GET", parsed.path))
        if not self._check_auth():
            return
        query = parse_qs(parsed.query)
        if self._handle_common_get(parsed.path, query):
            return
        self._send_json(404, {"detail": "Not found"})

    def do_HEAD(self) -> None:  # noqa: N802
        parsed = urlsplit(self.path)
        with self.server.lock:
            self.server.requests_log.append(("HEAD", parsed.path))
        if not self._check_auth():
            return
        m_chunk = re.fullmatch(r"/api/(projects|tasks)/backup/([^/]+)", parsed.path)
        if m_chunk:
            file_id = m_chunk.group(2)
            with self.server.lock:
                up = self.server.tus_uploads.get(file_id)
            if not up:
                self._send_empty(404)
                return
            self._send_empty(
                200,
                {
                    "Upload-Offset": str(len(up["buf"])),
                    "Upload-Length": str(up["length"]),
                    "Tus-Resumable": "1.0.0",
                },
            )
            return
        self._send_empty(404)

    def do_PATCH(self) -> None:  # noqa: N802
        parsed = urlsplit(self.path)
        with self.server.lock:
            self.server.requests_log.append(("PATCH", parsed.path))
        if not self._check_auth():
            return
        m_chunk = re.fullmatch(r"/api/(projects|tasks)/backup/([^/]+)", parsed.path)
        if not m_chunk:
            self._send_empty(404)
            return
        file_id = m_chunk.group(2)
        content_len = int(self.headers.get("Content-Length", "0"))
        offset = int(self.headers.get("Upload-Offset", "0"))
        chunk = self.rfile.read(content_len)
        srv: FakeTargetServer = self.server
        with srv.lock:
            up = srv.tus_uploads.get(file_id)
            if not up:
                self._send_empty(404)
                return
            if offset != len(up["buf"]):
                self._send_empty(409, {"Upload-Offset": str(len(up["buf"]))})
                return
            up["buf"].extend(chunk)
            new_offset = len(up["buf"])
        self._send_empty(204, {"Upload-Offset": str(new_offset), "Tus-Resumable": "1.0.0"})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlsplit(self.path)
        query = parse_qs(parsed.query)
        srv: FakeTargetServer = self.server
        with srv.lock:
            srv.requests_log.append(("POST", parsed.path))
        if not self._check_auth():
            return

        m_backup = re.fullmatch(r"/api/(projects|tasks)/backup/?", parsed.path)
        if not m_backup:
            self._send_json(404, {"detail": "Not found"})
            return

        resource_plural = m_backup.group(1)
        kind = "project" if resource_plural == "projects" else "task"

        # Consume request body if any.
        content_len = int(self.headers.get("Content-Length", "0"))
        if content_len > 0:
            self.rfile.read(content_len)

        if self.headers.get("Upload-Start"):
            self._send_empty(202)
            return

        if self.headers.get("Upload-Length") is not None:
            total_len = int(self.headers["Upload-Length"])
            file_id = f"1_{uuid.uuid4()}"
            meta_raw = self.headers.get("Upload-Metadata", "")
            filename = "backup.zip"
            for kv in meta_raw.split(","):
                parts = kv.strip().split(" ")
                if len(parts) == 2 and parts[0] == "filename":
                    filename = base64.b64decode(parts[1]).decode("utf-8")
            with srv.lock:
                srv.tus_uploads[file_id] = {
                    "kind": kind,
                    "length": total_len,
                    "filename": filename,
                    "buf": bytearray(),
                }
            # Include internal hostname in Location to verify client normalizes URLs.
            location = f"http://internal-target:8088/api/{resource_plural}/backup/{file_id}"
            self._send_empty(
                201,
                {
                    "Location": location,
                    "Upload-Filename": file_id,
                    "Tus-Resumable": "1.0.0",
                },
            )
            return

        if self.headers.get("Upload-Finish"):
            file_id = query.get("filename", [""])[0]
            with srv.lock:
                srv.upload_finish_calls.append(file_id)
                up = srv.tus_uploads.get(file_id)
                if not up:
                    self._send_json(400, {"detail": "Missing uploaded file"})
                    return
                zip_bytes = bytes(up["buf"])
                rq_id = f"import:{kind}:{len(srv.upload_finish_calls)}"
                try:
                    result_id = self._ingest_backup_zip(kind, zip_bytes)
                    srv.requests_map[rq_id] = {
                        "id": rq_id,
                        "status": "finished",
                        "result_id": result_id,
                        "message": "",
                    }
                except Exception as exc:
                    srv.requests_map[rq_id] = {
                        "id": rq_id,
                        "status": "failed",
                        "result_id": None,
                        "message": str(exc),
                    }
            self._send_json(202, {"rq_id": rq_id})
            return

        self._send_json(400, {"detail": "Unsupported upload request"})

    def _create_labels(
        self, labels: list[dict[str, Any]], *, project_id: int | None, task_id: int | None
    ) -> dict[str, int]:
        srv: FakeTargetServer = self.server
        name_to_id: dict[str, int] = {}
        for lbl in labels:
            lid = srv.next_label_id
            srv.next_label_id += 1
            srv.labels_by_id[lid] = {
                "id": lid,
                "name": lbl["name"],
                "project_id": project_id,
                "task_id": task_id,
                "parent_id": None,
                "sublabels": [],
            }
            name_to_id[lbl["name"]] = lid
        return name_to_id

    def _ingest_task_manifest(
        self,
        zf: zipfile.ZipFile,
        prefix: str,
        *,
        project_id: int | None,
        label_name_to_id: dict[str, int] | None,
    ) -> int:
        srv: FakeTargetServer = self.server
        manifest = json.loads(zf.read(f"{prefix}task.json"))
        annotations_list = json.loads(zf.read(f"{prefix}annotations.json"))
        name = manifest["name"]
        if name in srv.fail_on_import_names:
            raise RuntimeError(f"Simulated import failure for {name}")

        srv.import_counts[name] = srv.import_counts.get(name, 0) + 1
        tid = srv.next_task_id
        srv.next_task_id += 1

        if label_name_to_id is None:
            label_name_to_id = self._create_labels(
                manifest.get("labels", []), project_id=None, task_id=tid
            )

        data = manifest.get("data", {})
        size = int(data.get("stop_frame", 0)) - int(data.get("start_frame", 0)) + 1
        if name in srv.drop_one_frame_for_names and size > 0:
            size -= 1

        srv.tasks[tid] = {
            "id": tid,
            "name": name,
            "project_id": project_id,
            "size": size,
            "data": tid,
        }

        jobs = list(manifest.get("jobs", []))
        if name in srv.drop_one_job_for_names and len(jobs) > 1:
            jobs = jobs[:-1]

        for idx, job in enumerate(jobs):
            jid = srv.next_job_id
            srv.next_job_id += 1
            raw_type = job.get("type", "annotation")
            job_type = "replica" if raw_type == "consensus_replica" else raw_type
            srv.jobs[jid] = {
                "id": jid,
                "task_id": tid,
                "project_id": project_id,
                "type": job_type,
                "status": job.get("status", "annotation"),
            }
            raw_ann = annotations_list[idx] if idx < len(annotations_list) else {}
            converted = self._convert_annotations(
                raw_ann,
                label_name_to_id,
                drop_one_shape=(idx == 0 and name in srv.drop_one_shape_for_names),
            )
            srv.annotations_by_job[jid] = converted

        return tid

    @staticmethod
    def _convert_annotations(
        raw_ann: dict[str, Any],
        label_name_to_id: dict[str, int],
        *,
        drop_one_shape: bool = False,
    ) -> dict[str, Any]:
        tags = [
            {"frame": t["frame"], "label_id": label_name_to_id[t["label"]]}
            for t in raw_ann.get("tags", [])
        ]
        shapes = [
            {
                "type": s["type"],
                "frame": s["frame"],
                "points": s["points"],
                "label_id": label_name_to_id[s["label"]],
            }
            for s in raw_ann.get("shapes", [])
        ]
        if drop_one_shape and shapes:
            shapes = shapes[:-1]
        tracks = [
            {
                "frame": tr["frame"],
                "label_id": label_name_to_id[tr["label"]],
                "shapes": tr.get("shapes", []),
            }
            for tr in raw_ann.get("tracks", [])
        ]
        return {"version": 0, "tags": tags, "shapes": shapes, "tracks": tracks}

    def _ingest_backup_zip(self, kind: str, zip_bytes: bytes) -> int:
        srv: FakeTargetServer = self.server
        with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
            if kind == "task":
                return self._ingest_task_manifest(
                    zf, "", project_id=None, label_name_to_id=None
                )

            proj_manifest = json.loads(zf.read("project.json"))
            pname = proj_manifest["name"]
            if pname in srv.fail_on_import_names:
                raise RuntimeError(f"Simulated import failure for {pname}")
            srv.import_counts[pname] = srv.import_counts.get(pname, 0) + 1
            pid = srv.next_project_id
            srv.next_project_id += 1
            srv.projects[pid] = {"id": pid, "name": pname}
            label_map = self._create_labels(
                proj_manifest.get("labels", []), project_id=pid, task_id=None
            )
            task_indices = sorted(
                {
                    int(m.group(1))
                    for fname in zf.namelist()
                    if (m := re.match(r"task_(\d+)/task\.json$", fname))
                }
            )
            for idx in task_indices:
                self._ingest_task_manifest(
                    zf, f"task_{idx}/", project_id=pid, label_name_to_id=label_map
                )
            return pid


def _seed_standard_source(src: FakeSourceServer) -> None:
    labels_spec = [
        {"name": "car", "color": "#ff0000", "attributes": [], "type": "any", "sublabels": []},
        {"name": "person", "color": "#00ff00", "attributes": [], "type": "any", "sublabels": []},
    ]
    src.labels_by_id = {
        1: {"id": 1, "name": "car", "project_id": 1, "task_id": None, "parent_id": None, "sublabels": []},
        2: {"id": 2, "name": "person", "project_id": 1, "task_id": None, "parent_id": None, "sublabels": []},
        3: {"id": 3, "name": "car", "project_id": None, "task_id": 2, "parent_id": None, "sublabels": []},
        4: {"id": 4, "name": "person", "project_id": None, "task_id": 2, "parent_id": None, "sublabels": []},
    }
    src.projects = {1: {"id": 1, "name": "Project Alpha"}}
    src.tasks = {
        1: {"id": 1, "name": "Project Task 1", "project_id": 1, "size": 4, "data": 1},
        2: {"id": 2, "name": "Standalone Task 2", "project_id": None, "size": 3, "data": 2},
    }
    src.jobs = {
        10: {"id": 10, "task_id": 1, "type": "annotation", "status": "annotation"},
        11: {"id": 11, "task_id": 1, "type": "consensus_replica", "status": "completed"},
        20: {"id": 20, "task_id": 2, "type": "annotation", "status": "annotation"},
    }
    src.annotations_by_job = {
        10: {
            "version": 0,
            "tags": [{"frame": 0, "label_id": 2}],
            "shapes": [
                {"type": "rectangle", "frame": 0, "points": [1, 1, 10, 10], "label_id": 1},
                {"type": "rectangle", "frame": 1, "points": [2, 2, 12, 12], "label_id": 1},
            ],
            "tracks": [{"frame": 2, "label_id": 2, "shapes": []}],
        },
        11: {
            "version": 0,
            "tags": [],
            "shapes": [{"type": "rectangle", "frame": 0, "points": [3, 3, 13, 13], "label_id": 1}],
            "tracks": [],
        },
        20: {
            "version": 0,
            "tags": [{"frame": 0, "label_id": 3}],
            "shapes": [{"type": "rectangle", "frame": 1, "points": [4, 4, 14, 14], "label_id": 4}],
            "tracks": [{"frame": 1, "label_id": 3, "shapes": []}],
        },
    }

    p_jobs = [
        {"status": "annotation", "type": "annotation", "start_frame": 0, "stop_frame": 3},
        {"status": "completed", "type": "consensus_replica", "start_frame": 0, "stop_frame": 3},
    ]
    p_ann = [
        {
            "version": 0,
            "tags": [{"frame": 0, "label": "person"}],
            "shapes": [
                {"type": "rectangle", "frame": 0, "points": [1, 1, 10, 10], "label": "car"},
                {"type": "rectangle", "frame": 1, "points": [2, 2, 12, 12], "label": "car"},
            ],
            "tracks": [{"frame": 2, "label": "person", "shapes": []}],
        },
        {
            "version": 0,
            "tags": [],
            "shapes": [{"type": "rectangle", "frame": 0, "points": [3, 3, 13, 13], "label": "car"}],
            "tracks": [],
        },
    ]
    t2_jobs = [{"status": "annotation", "type": "annotation", "start_frame": 0, "stop_frame": 2}]
    t2_ann = [
        {
            "version": 0,
            "tags": [{"frame": 0, "label": "car"}],
            "shapes": [{"type": "rectangle", "frame": 1, "points": [4, 4, 14, 14], "label": "person"}],
            "tracks": [{"frame": 1, "label": "car", "shapes": []}],
        }
    ]

    src.backups[("project", 1)] = _make_project_zip(
        name="Project Alpha",
        labels=labels_spec,
        tasks=[("Project Task 1", 4, p_jobs, p_ann)],
    )
    src.backups[("task", 2)] = _make_task_zip(
        name="Standalone Task 2",
        size=3,
        labels=labels_spec,
        jobs=t2_jobs,
        annotations=t2_ann,
    )


@contextmanager
def _running_servers():
    src = FakeSourceServer()
    dst = FakeTargetServer()
    src_thread = threading.Thread(target=src.serve_forever, daemon=True)
    dst_thread = threading.Thread(target=dst.serve_forever, daemon=True)
    src_thread.start()
    dst_thread.start()
    try:
        yield (
            src,
            f"http://127.0.0.1:{src.server_port}",
            dst,
            f"http://127.0.0.1:{dst.server_port}",
        )
    finally:
        src.shutdown()
        src.server_close()
        dst.shutdown()
        dst.server_close()


class MigrateFromCvatTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir_obj = tempfile.TemporaryDirectory()
        self.work_dir = Path(self.tmpdir_obj.name)
        self.state_path = self.work_dir / "state.json"
        self.tmp_backups = self.work_dir / "tmp_backups"

    def tearDown(self) -> None:
        self.tmpdir_obj.cleanup()

    @staticmethod
    def _env() -> dict[str, str]:
        return {
            "CVAT_SOURCE_TOKEN": "src-secret-token",
            "CVAT_TARGET_TOKEN": "dst-secret-token",
        }

    def _run_cli(self, argv: list[str], extra_env: dict[str, str] | None = None) -> tuple[int, str, str]:
        env = dict(os.environ)
        for key in list(env):
            if "CVAT_SOURCE_" in key or "CVAT_TARGET_" in key or "SOURCE_CVAT_" in key or "TARGET_CVAT_" in key:
                env.pop(key, None)
        if extra_env is None:
            env.update(self._env())
        else:
            env.update(extra_env)

        out_buf = io.StringIO()
        err_buf = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True):
            with mock.patch("sys.stdout", out_buf), mock.patch("sys.stderr", err_buf):
                try:
                    code = mig.main(argv)
                except SystemExit as exc:
                    code = exc.code if isinstance(exc.code, int) else 1
        return code, out_buf.getvalue(), err_buf.getvalue()

    def test_full_migration_project_and_standalone_task_and_disk_cleanup(self) -> None:
        with _running_servers() as (src, src_url, dst, dst_url):
            _seed_standard_source(src)
            src.expected_auth = "Token src-secret-token"
            dst.expected_auth = "Token dst-secret-token"

            code, stdout, stderr = self._run_cli([
                "--source", src_url,
                "--target", dst_url,
                "--state", str(self.state_path),
                "--tmp-dir", str(self.tmp_backups),
                "--poll-interval", "0.01",
                "--chunk-size", "4096",
            ])

            self.assertEqual(code, 0, msg=f"stdout:\n{stdout}\nstderr:\n{stderr}")
            self.assertEqual(src.readonly_violations, [])
            self.assertTrue(src.export_queries)
            for q in src.export_queries:
                self.assertEqual(q.get("location"), ["local"])
                self.assertEqual(q.get("lightweight"), ["false"])
            # Project Task 1 is imported exactly once (inside Project Alpha), not twice.
            self.assertEqual(
                dst.import_counts,
                {"Project Alpha": 1, "Project Task 1": 1, "Standalone Task 2": 1},
            )
            self.assertEqual(len(dst.upload_finish_calls), 2)
            # Temp backup ZIPs must be removed after verified import.
            remaining_files = list(self.tmp_backups.glob("*")) if self.tmp_backups.exists() else []
            self.assertEqual(remaining_files, [])
            self.assertIn("[OK] Verification for project", stdout)
            self.assertIn("[OK] Verification for task", stdout)

            saved = json.loads(self.state_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["items"]["project:1"]["status"], "verified")
            self.assertEqual(saved["items"]["task:2"]["status"], "verified")
            self.assertIsNone(saved["items"]["project:1"]["backup_path"])

    def test_resume_after_failure_never_imports_same_object_twice(self) -> None:
        with _running_servers() as (src, src_url, dst, dst_url):
            _seed_standard_source(src)
            dst.fail_on_import_names.add("Standalone Task 2")

            code1, _, _ = self._run_cli([
                "--source", src_url,
                "--target", dst_url,
                "--state", str(self.state_path),
                "--tmp-dir", str(self.tmp_backups),
                "--poll-interval", "0.01",
            ])
            self.assertEqual(code1, 1)
            self.assertEqual(dst.import_counts.get("Project Alpha"), 1)
            self.assertEqual(dst.import_counts.get("Standalone Task 2"), None)

            # Clear injected failure and resume.
            dst.fail_on_import_names.clear()
            exports_before_resume = len(src.export_calls)

            code2, stdout2, _ = self._run_cli([
                "--source", src_url,
                "--target", dst_url,
                "--state", str(self.state_path),
                "--tmp-dir", str(self.tmp_backups),
                "--poll-interval", "0.01",
            ])
            self.assertEqual(code2, 0, msg=stdout2)
            # Project Alpha must NOT be re-exported or re-imported.
            self.assertEqual(
                dst.import_counts,
                {"Project Alpha": 1, "Project Task 1": 1, "Standalone Task 2": 1},
            )
            # Backup for task:2 was already downloaded on run 1, so 0 new exports needed.
            self.assertEqual(len(src.export_calls), exports_before_resume)

            # Third run skips everything with zero exports or uploads.
            finishes_before_third = len(dst.upload_finish_calls)
            code3, stdout3, _ = self._run_cli([
                "--source", src_url,
                "--target", dst_url,
                "--state", str(self.state_path),
                "--tmp-dir", str(self.tmp_backups),
                "--poll-interval", "0.01",
            ])
            self.assertEqual(code3, 0, msg=stdout3)
            self.assertEqual(len(src.export_calls), exports_before_resume)
            self.assertEqual(len(dst.upload_finish_calls), finishes_before_third)
            self.assertEqual(
                dst.import_counts,
                {"Project Alpha": 1, "Project Task 1": 1, "Standalone Task 2": 1},
            )

    def test_errors_after_the_upload_never_import_twice(self) -> None:
        real_poll = mig._poll_rq_request

        def poll(client, rq_id, **kwargs):
            if kwargs["label"].startswith("target import"):
                raise mig.MigrationError("timed out")
            return real_poll(client, rq_id, **kwargs)

        failures = {
            "timeout while importing": mock.patch.object(mig, "_poll_rq_request", poll),
            "connection lost while verifying": mock.patch.object(
                mig, "verify_imported_resource", side_effect=mig.requests.ConnectionError("lost")
            ),
        }
        for name, failure in failures.items():
            with self.subTest(name), _running_servers() as (src, src_url, dst, dst_url):
                _seed_standard_source(src)
                state = self.work_dir / f"{name}.json"
                argv = ["--source", src_url, "--target", dst_url, "--state", str(state), "--poll-interval", "0.01"]
                with failure:
                    self.assertEqual(self._run_cli(argv)[0], 1)
                self.assertEqual(self._run_cli(argv)[0], 0)
                self.assertEqual(set(dst.import_counts.values()), {1})
                self.assertEqual(len(dst.upload_finish_calls), 2)

    def test_state_of_another_server_is_refused(self) -> None:
        with _running_servers() as (src, src_url, dst, dst_url):
            self.state_path.write_text(
                json.dumps({"version": 1, "source": src_url, "target": "http://other", "items": {}})
            )
            code, _, stderr = self._run_cli(
                ["--source", src_url, "--target", dst_url, "--state", str(self.state_path)]
            )
            self.assertEqual(code, 2)
            self.assertIn("belongs to target", stderr)
            self.assertEqual(src.export_calls, [])

    def test_resume_during_importing_polls_saved_rq_id_without_reuploading(self) -> None:
        with _running_servers() as (src, src_url, dst, dst_url):
            _seed_standard_source(src)
            # Pre-seed target as if upload finished and target RQ finished, but client crashed
            # before saving target_id / running verification.
            with zipfile.ZipFile(io.BytesIO(src.backups[("task", 2)]), "r") as zf:
                manifest = json.loads(zf.read("task.json"))
                annotations = json.loads(zf.read("annotations.json"))
            dst.labels_by_id = {
                400: {"id": 400, "name": "car", "project_id": None, "task_id": 200, "parent_id": None, "sublabels": []},
                401: {"id": 401, "name": "person", "project_id": None, "task_id": 200, "parent_id": None, "sublabels": []},
            }
            dst.tasks[200] = {"id": 200, "name": manifest["name"], "project_id": None, "size": 3, "data": 200}
            dst.jobs[300] = {"id": 300, "task_id": 200, "type": "annotation", "status": "annotation"}
            dst.annotations_by_job[300] = {
                "version": 0,
                "tags": [{"frame": 0, "label_id": 400}],
                "shapes": [{"type": "rectangle", "frame": 1, "points": [4, 4, 14, 14], "label_id": 401}],
                "tracks": [{"frame": 1, "label_id": 400, "shapes": []}],
            }
            dst.import_counts[manifest["name"]] = 1
            dst.requests_map["import:task:preexisting"] = {
                "id": "import:task:preexisting",
                "status": "finished",
                "result_id": 200,
                "message": "",
            }

            self.tmp_backups.mkdir(parents=True, exist_ok=True)
            dangling_zip = self.tmp_backups / "task_2.zip"
            dangling_zip.write_bytes(src.backups[("task", 2)])

            state_payload = {
                "version": 1,
                "source": src_url,
                "target": dst_url,
                "items": {
                    "task:2": {
                        "kind": "task",
                        "source_id": 2,
                        "name": "Standalone Task 2",
                        "status": "importing",
                        "source_rq_id": "export:task:2:1",
                        "download_url": None,
                        "backup_path": str(dangling_zip),
                        "target_rq_id": "import:task:preexisting",
                        "target_id": None,
                        "verification": None,
                        "error": None,
                    }
                },
            }
            self.state_path.write_text(json.dumps(state_payload), encoding="utf-8")

            code, stdout, stderr = self._run_cli([
                "--source", src_url,
                "--target", dst_url,
                "--state", str(self.state_path),
                "--tmp-dir", str(self.tmp_backups),
                "--only", "task:2",
                "--poll-interval", "0.01",
            ])

            self.assertEqual(code, 0, msg=f"stdout:\n{stdout}\nstderr:\n{stderr}")
            self.assertEqual(dst.upload_finish_calls, [])
            self.assertEqual(dst.import_counts["Standalone Task 2"], 1)
            self.assertFalse(dangling_zip.exists())

    def test_verification_mismatch_exits_nonzero_with_readable_report_and_no_reimport(self) -> None:
        with _running_servers() as (src, src_url, dst, dst_url):
            _seed_standard_source(src)
            dst.drop_one_shape_for_names.add("Standalone Task 2")
            dst.drop_one_frame_for_names.add("Standalone Task 2")

            code, stdout, _ = self._run_cli([
                "--source", src_url,
                "--target", dst_url,
                "--state", str(self.state_path),
                "--tmp-dir", str(self.tmp_backups),
                "--only", "task:2",
                "--poll-interval", "0.01",
            ])

            self.assertEqual(code, 1)
            self.assertIn("[MISMATCH]", stdout)
            self.assertIn("frames: source=3 != target=2", stdout)
            self.assertIn("label 'person' shapes: source=1 != target=0", stdout)

            saved = json.loads(self.state_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["items"]["task:2"]["status"], "mismatch")

            # Re-running must re-verify existing target object rather than importing a second copy.
            code2, stdout2, _ = self._run_cli([
                "--source", src_url,
                "--target", dst_url,
                "--state", str(self.state_path),
                "--tmp-dir", str(self.tmp_backups),
                "--only", "task:2",
                "--poll-interval", "0.01",
            ])
            self.assertEqual(code2, 1)
            self.assertIn("[MISMATCH]", stdout2)
            self.assertEqual(dst.import_counts["Standalone Task 2"], 1)
            self.assertEqual(len(dst.upload_finish_calls), 1)

    def test_interrupted_download_recovers_with_range_resume(self) -> None:
        with _running_servers() as (src, src_url, dst, dst_url):
            _seed_standard_source(src)
            # Cut the first download at 5000 bytes, the second (Range) at 7000 bytes, then succeed.
            src.download_cut_sizes = [5000, 7000]

            code, stdout, stderr = self._run_cli([
                "--source", src_url,
                "--target", dst_url,
                "--state", str(self.state_path),
                "--tmp-dir", str(self.tmp_backups),
                "--only", "task:2",
                "--poll-interval", "0.01",
                "--max-retries", "4",
                "--download-chunk-size", "1024",
            ])

            self.assertEqual(code, 0, msg=f"stdout:\n{stdout}\nstderr:\n{stderr}")
            self.assertEqual(dst.import_counts["Standalone Task 2"], 1)
            remaining_files = list(self.tmp_backups.glob("*")) if self.tmp_backups.exists() else []
            self.assertEqual(remaining_files, [])

    def test_interrupted_download_exhausts_retries_then_resumes_on_next_run(self) -> None:
        with _running_servers() as (src, src_url, dst, dst_url):
            _seed_standard_source(src)
            # Persist failure across all retries of run 1.
            src.download_cut_sizes = [4096, 4096]

            code1, _, err1 = self._run_cli([
                "--source", src_url,
                "--target", dst_url,
                "--state", str(self.state_path),
                "--tmp-dir", str(self.tmp_backups),
                "--only", "task:2",
                "--poll-interval", "0.01",
                "--max-retries", "2",
                "--download-chunk-size", "1024",
            ])
            self.assertEqual(code1, 1, msg=err1)
            self.assertEqual(dst.upload_finish_calls, [])
            part_file = self.tmp_backups / "task_2.zip.part"
            self.assertTrue(part_file.exists())
            self.assertEqual(part_file.stat().st_size, 8192)

            # Run 2 resumes from the saved 8192-byte .part without re-exporting.
            exports_before = len(src.export_calls)
            code2, stdout2, err2 = self._run_cli([
                "--source", src_url,
                "--target", dst_url,
                "--state", str(self.state_path),
                "--tmp-dir", str(self.tmp_backups),
                "--only", "task:2",
                "--poll-interval", "0.01",
                "--max-retries", "2",
                "--download-chunk-size", "1024",
            ])
            self.assertEqual(code2, 0, msg=f"stdout:\n{stdout2}\nstderr:\n{err2}")
            self.assertEqual(len(src.export_calls), exports_before)
            self.assertEqual(dst.import_counts["Standalone Task 2"], 1)
            self.assertFalse(part_file.exists())

    def test_dry_run_no_exports_no_target_calls_no_state_write(self) -> None:
        with _running_servers() as (src, src_url, dst, dst_url):
            _seed_standard_source(src)

            code, stdout, stderr = self._run_cli([
                "--source", src_url,
                "--target", dst_url,
                "--state", str(self.state_path),
                "--dry-run",
            ])

            self.assertEqual(code, 0, msg=f"stdout:\n{stdout}\nstderr:\n{stderr}")
            self.assertEqual(src.export_calls, [])
            self.assertTrue(all(method == "GET" for method, _ in src.requests_log))
            self.assertEqual(dst.requests_log, [])
            self.assertFalse(self.state_path.exists())
            self.assertIn("[PLAN] project:1", stdout)
            self.assertIn("[PLAN] task:2", stdout)

    def test_only_filter_and_invalid_only_spec(self) -> None:
        with _running_servers() as (src, src_url, dst, dst_url):
            _seed_standard_source(src)
            # Passing both project:1 and its child task:1 must skip task:1 as duplicate.
            code, stdout, _ = self._run_cli([
                "--source", src_url,
                "--target", dst_url,
                "--state", str(self.state_path),
                "--tmp-dir", str(self.tmp_backups),
                "--only", "project:1,task:1",
                "--poll-interval", "0.01",
            ])
            self.assertEqual(code, 0, msg=stdout)
            self.assertEqual(
                dst.import_counts, {"Project Alpha": 1, "Project Task 1": 1}
            )
            self.assertEqual(len(dst.upload_finish_calls), 1)
            self.assertIn("[SKIP] task:1", stdout)

            bad_code, _, bad_err = self._run_cli([
                "--source", src_url,
                "--target", dst_url,
                "--only", "job:5",
            ])
            self.assertEqual(bad_code, 2)
            self.assertIn("Invalid --only selector", bad_err)

    def test_readonly_client_blocks_disallowed_requests(self) -> None:
        client = mig.CvatApiClient(
            "http://127.0.0.1:1",
            mig.AuthConfig(token="tok"),
            read_only=True,
        )
        for method, path in (
            ("POST", "/api/auth/login"),
            ("POST", "/api/tasks"),
            ("POST", "/api/projects/1/backup"),
            ("PUT", "/api/tasks/1"),
            ("PATCH", "/api/tasks/1"),
            ("DELETE", "/api/tasks/1"),
            ("HEAD", "/api/tasks/1"),
        ):
            with self.subTest(method=method, path=path):
                with self.assertRaises(mig.ReadOnlyViolationError):
                    client.request(method, path)

    def test_legacy_get_backup_export_fallback(self) -> None:
        with _running_servers() as (src, src_url, dst, dst_url):
            _seed_standard_source(src)
            src.legacy_export_only = True
            src.legacy_polls_before_ready[("task", 2)] = 1

            code, stdout, stderr = self._run_cli([
                "--source", src_url,
                "--target", dst_url,
                "--state", str(self.state_path),
                "--tmp-dir", str(self.tmp_backups),
                "--only", "task:2",
                "--poll-interval", "0.01",
            ])
            self.assertEqual(code, 0, msg=f"stdout:\n{stdout}\nstderr:\n{stderr}")
            self.assertEqual(src.readonly_violations, [])
            self.assertEqual(dst.import_counts["Standalone Task 2"], 1)

    def test_missing_credentials_exits_nonzero(self) -> None:
        code, _, stderr = self._run_cli(
            ["--source", "http://127.0.0.1:1", "--target", "http://127.0.0.1:2"],
            extra_env={},
        )
        self.assertEqual(code, 2)
        self.assertIn("CVAT_SOURCE_TOKEN", stderr)


if __name__ == "__main__":
    unittest.main()
