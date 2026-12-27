#!/usr/bin/env python3
"""Migrate projects and standalone tasks from a source CVAT server to ATIN Label.

Uses plain HTTP requests via ``requests`` (no CVAT SDK). The source server is
accessed strictly read-only: only ``GET`` requests and backup export requests
are ever sent to ``--source``.
"""

from __future__ import annotations

import argparse
import base64
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from typing import Any
from urllib.parse import urljoin, urlsplit, urlunsplit
import zipfile

import requests

DEFAULT_STATE_FILE = "migrate_from_cvat_state.json"
DEFAULT_POLL_INTERVAL = 2.0
DEFAULT_TIMEOUT = 3600.0
DEFAULT_REQUEST_TIMEOUT = 60.0
DEFAULT_CHUNK_SIZE = 16 * 1024 * 1024
DEFAULT_DOWNLOAD_CHUNK_SIZE = 1024 * 1024
DEFAULT_MAX_RETRIES = 3

EXPORT_POST_PATH_RE = re.compile(r"^/api/(projects|tasks)/\d+/backup/export/?$")
CONTENT_RANGE_RE = re.compile(r"^bytes\s+(\d+)-(\d+)/(\d+|\*)$", re.IGNORECASE)
ONLY_ITEM_RE = re.compile(r"^(project|task):(\d+)$")

STATE_STATUS_PENDING = "pending"
STATE_STATUS_EXPORTING = "exporting"
STATE_STATUS_DOWNLOADED = "downloaded"
STATE_STATUS_IMPORTING = "importing"
STATE_STATUS_IMPORTED = "imported"
STATE_STATUS_VERIFIED = "verified"
STATE_STATUS_MISMATCH = "mismatch"
STATE_STATUS_FAILED = "failed"


class MigrationError(RuntimeError):
    """Base error for migration failures."""


class ReadOnlyViolationError(MigrationError):
    """Raised when an operation attempts a disallowed request against --source."""


class DownloadError(MigrationError):
    """Raised when downloading or validating a backup archive fails."""


class ExpiredDownloadError(DownloadError):
    """Raised when a previously generated backup download URL has expired (404/410)."""


class RequestFailedError(MigrationError):
    """Raised when a server reports that a background request failed or was canceled."""


class ImportRequestError(MigrationError):
    """Raised when uploading or importing a backup on --target fails."""


@dataclass(frozen=True)
class MigrationTargetSpec:
    kind: str  # "project" or "task"
    source_id: int

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.source_id}"


@dataclass(frozen=True)
class AuthConfig:
    token: str | None = None
    username: str | None = None
    password: str | None = None


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _format_auth_header(token: str) -> str:
    stripped = token.strip()
    if stripped.startswith(("Token ", "Bearer ")):
        return stripped
    return f"Token {stripped}"


def load_auth_from_env(prefix: str, *, required: bool) -> AuthConfig | None:
    """Load token or basic auth credentials from environment variables."""
    prefixes = [f"CVAT_{prefix}", f"{prefix}_CVAT"]
    for p in prefixes:
        token = os.environ.get(f"{p}_TOKEN", "").strip()
        if token:
            return AuthConfig(token=token)

    for p in prefixes:
        username = os.environ.get(f"{p}_USERNAME", "").strip()
        password = os.environ.get(f"{p}_PASSWORD", "")
        if username and password:
            return AuthConfig(username=username, password=password)

    if not required:
        return None

    label = prefix.lower()
    print(
        f"Missing {label} credentials. Set CVAT_{prefix}_TOKEN or both "
        f"CVAT_{prefix}_USERNAME and CVAT_{prefix}_PASSWORD.",
        file=sys.stderr,
    )
    raise SystemExit(2)


def parse_only_specs(values: list[str] | None) -> list[MigrationTargetSpec] | None:
    """Parse --only arguments like ['project:1,task:2'] into deduplicated specs."""
    if not values:
        return None

    specs: list[MigrationTargetSpec] = []
    seen: set[str] = set()
    for raw in values:
        for token in raw.split(","):
            item = token.strip()
            if not item:
                continue
            match = ONLY_ITEM_RE.match(item)
            if not match:
                print(
                    f"Invalid --only selector '{item}'. Expected project:<id> or task:<id>.",
                    file=sys.stderr,
                )
                raise SystemExit(2)
            kind, raw_id = match.group(1), int(match.group(2))
            if raw_id <= 0:
                print(
                    f"Invalid --only selector '{item}': ID must be positive.",
                    file=sys.stderr,
                )
                raise SystemExit(2)
            spec = MigrationTargetSpec(kind=kind, source_id=raw_id)
            if spec.key not in seen:
                seen.add(spec.key)
                specs.append(spec)

    if not specs:
        print("--only was provided without any valid selectors.", file=sys.stderr)
        raise SystemExit(2)
    return specs


class CvatApiClient:
    """Thin requests-based CVAT REST client with optional strict read-only guard."""

    def __init__(
        self,
        base_url: str,
        auth: AuthConfig | None,
        *,
        org: str | None = None,
        read_only: bool = False,
        timeout: float = DEFAULT_REQUEST_TIMEOUT,
        verify_tls: bool = True,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        parsed = urlsplit(self.base_url)
        if not parsed.scheme or not parsed.netloc:
            raise ValueError(f"Invalid server URL: {base_url!r}")
        self._scheme = parsed.scheme
        self._netloc = parsed.netloc
        self._base_path = parsed.path.rstrip("/")
        self.org = org
        self.read_only = read_only
        self.timeout = timeout
        self.verify_tls = verify_tls

        self.session = requests.Session()
        self.session.verify = verify_tls
        if auth is not None:
            if auth.token:
                self.session.headers["Authorization"] = _format_auth_header(auth.token)
            elif auth.username is not None and auth.password is not None:
                self.session.auth = (auth.username, auth.password)

    def _resolve_url(self, path_or_url: str) -> str:
        if "://" in path_or_url:
            parts = urlsplit(path_or_url)
            api_prefix = f"{self._base_path}/api/"
            if parts.path.startswith("/api/") or parts.path.startswith(api_prefix):
                return urlunsplit(
                    (self._scheme, self._netloc, parts.path, parts.query, parts.fragment)
                )
            return path_or_url

        if path_or_url.startswith("/"):
            return f"{self.base_url}{path_or_url}"
        return urljoin(f"{self.base_url}/", path_or_url)

    def _normalize_api_path(self, url: str) -> str:
        path = urlsplit(url).path
        if self._base_path and path.startswith(self._base_path):
            path = path[len(self._base_path) :] or "/"
        return path

    def _assert_allowed(self, method: str, url: str) -> None:
        if not self.read_only:
            return
        upper = method.upper()
        if upper == "GET":
            return
        api_path = self._normalize_api_path(url)
        if upper == "POST" and EXPORT_POST_PATH_RE.match(api_path):
            return
        raise ReadOnlyViolationError(
            f"Blocked non-read-only request to source server: {upper} {api_path}"
        )

    def request(
        self,
        method: str,
        path_or_url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        data: Any = None,
        stream: bool = False,
        timeout: float | None = None,
    ) -> requests.Response:
        upper = method.upper()
        url = self._resolve_url(path_or_url)
        self._assert_allowed(upper, url)

        merged_params: dict[str, Any] | None = dict(params) if params is not None else None
        if self.org and "org=" not in urlsplit(url).query:
            if merged_params is None:
                merged_params = {}
            merged_params.setdefault("org", self.org)

        return self.session.request(
            upper,
            url,
            params=merged_params,
            headers=headers,
            data=data,
            stream=stream,
            timeout=timeout if timeout is not None else self.timeout,
        )

    def get_json(self, path_or_url: str, *, params: dict[str, Any] | None = None) -> Any:
        resp = self.request("GET", path_or_url, params=params)
        resp.raise_for_status()
        return resp.json()

    def get_paginated(
        self, path: str, *, params: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        query = dict(params) if params else {}
        query.setdefault("page_size", 500)
        results: list[dict[str, Any]] = []
        next_url: str | None = path
        current_params: dict[str, Any] | None = query

        while next_url:
            payload = self.get_json(next_url, params=current_params)
            if isinstance(payload, list):
                results.extend(payload)
                break
            page_items = payload.get("results")
            if isinstance(page_items, list):
                results.extend(page_items)
            next_url = payload.get("next") or None
            current_params = None

        return results


class MigrationState:
    """Persistent migration state file with atomic writes."""

    def __init__(self, path: Path, source_url: str, target_url: str | None) -> None:
        self.path = path
        self.data: dict[str, Any] = {
            "version": 1,
            "source": source_url,
            "target": target_url,
            "items": {},
        }

    @classmethod
    def load(
        cls,
        path: Path,
        source_url: str,
        target_url: str | None,
    ) -> MigrationState:
        state = cls(path, source_url, target_url)
        if not path.exists():
            return state

        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise MigrationError(f"Failed to read state file '{path}': {exc}") from exc

        if not isinstance(raw, dict) or not isinstance(raw.get("items"), dict):
            raise MigrationError(f"Invalid state file format in '{path}'.")

        prev_source = raw.get("source")
        prev_target = raw.get("target")
        if prev_source and prev_source != source_url:
            raise MigrationError(
                f"State file '{path}' belongs to source '{prev_source}', not '{source_url}'. "
                "Use another --state file."
            )
        if target_url and prev_target and prev_target != target_url:
            raise MigrationError(
                f"State file '{path}' belongs to target '{prev_target}', not '{target_url}'. "
                "Use another --state file."
            )

        state.data = raw
        if target_url and not raw.get("target"):
            raw["target"] = target_url
        return state

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self.data, indent=2, sort_keys=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{self.path.name}.",
            suffix=".tmp",
            dir=str(self.path.parent),
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self.path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def get_item(self, spec: MigrationTargetSpec) -> dict[str, Any]:
        items: dict[str, Any] = self.data.setdefault("items", {})
        if spec.key not in items:
            items[spec.key] = {
                "kind": spec.kind,
                "source_id": spec.source_id,
                "name": None,
                "status": STATE_STATUS_PENDING,
                "source_rq_id": None,
                "download_url": None,
                "backup_path": None,
                "target_rq_id": None,
                "target_id": None,
                "verification": None,
                "error": None,
                "updated_at": _utc_now_iso(),
            }
        return items[spec.key]

    def update_item(self, spec: MigrationTargetSpec, **fields: Any) -> dict[str, Any]:
        entry = self.get_item(spec)
        entry.update(fields)
        entry["updated_at"] = _utc_now_iso()
        self.save()
        return entry


def _poll_rq_request(
    client: CvatApiClient,
    rq_id: str,
    *,
    poll_interval: float,
    timeout: float,
    label: str,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        resp = client.request("GET", f"/api/requests/{rq_id}")
        if resp.status_code == 404:
            raise MigrationError(f"{label}: request '{rq_id}' not found (404).")
        resp.raise_for_status()
        payload = resp.json()
        req_status = str(payload.get("status", "")).lower()
        if req_status == "finished":
            return payload
        if req_status in ("failed", "canceled", "cancelled"):
            msg = payload.get("message") or f"request {rq_id} ended with status {req_status}"
            raise RequestFailedError(f"{label}: {msg}")

        if time.monotonic() >= deadline:
            raise MigrationError(
                f"{label}: timed out after {timeout}s waiting for request '{rq_id}' "
                f"(last status: {req_status})."
            )
        time.sleep(poll_interval)


def _export_backup_on_source(
    source_client: CvatApiClient,
    spec: MigrationTargetSpec,
    entry: dict[str, Any],
    state: MigrationState,
    *,
    poll_interval: float,
    timeout: float,
) -> str:
    """Trigger or resume backup export on source and return download URL."""
    resource_plural = "projects" if spec.kind == "project" else "tasks"
    existing_download_url = entry.get("download_url")
    if existing_download_url and entry.get("status") in (
        STATE_STATUS_EXPORTING,
        STATE_STATUS_FAILED,
    ):
        return existing_download_url

    rq_id = entry.get("source_rq_id")
    if rq_id:
        try:
            req_data = _poll_rq_request(
                source_client,
                rq_id,
                poll_interval=poll_interval,
                timeout=timeout,
                label=f"source export {spec.key}",
            )
            result_url = req_data.get("result_url")
            if result_url:
                state.update_item(
                    spec,
                    status=STATE_STATUS_EXPORTING,
                    download_url=result_url,
                    error=None,
                )
                return result_url
        except MigrationError:
            # Export request expired or failed previously; trigger a fresh export below.
            state.update_item(spec, source_rq_id=None, download_url=None)

    export_path = f"/api/{resource_plural}/{spec.source_id}/backup/export"
    resp = source_client.request(
        "POST",
        export_path,
        params={"location": "local", "lightweight": "false"},
    )

    if resp.status_code in (404, 405):
        # Legacy CVAT backup endpoint uses GET /api/<resource>/<id>/backup
        # returning 202 until ready (201), then ?action=download.
        legacy_path = f"/api/{resource_plural}/{spec.source_id}/backup"
        deadline = time.monotonic() + timeout
        while True:
            poll_resp = source_client.request("GET", legacy_path, params={"location": "local"})
            if poll_resp.status_code in (200, 201):
                download_url = f"{legacy_path}?action=download&location=local"
                state.update_item(
                    spec,
                    status=STATE_STATUS_EXPORTING,
                    source_rq_id=None,
                    download_url=download_url,
                    error=None,
                )
                return download_url
            if poll_resp.status_code != 202:
                poll_resp.raise_for_status()
            if time.monotonic() >= deadline:
                raise MigrationError(f"Timed out waiting for legacy backup of {spec.key}")
            time.sleep(poll_interval)

    if resp.status_code not in (202, 409):
        resp.raise_for_status()

    rq_id = resp.json().get("rq_id")
    if not rq_id:
        raise MigrationError(f"Source export for {spec.key} returned no rq_id.")

    state.update_item(
        spec,
        status=STATE_STATUS_EXPORTING,
        source_rq_id=rq_id,
        download_url=None,
        error=None,
    )
    req_data = _poll_rq_request(
        source_client,
        rq_id,
        poll_interval=poll_interval,
        timeout=timeout,
        label=f"source export {spec.key}",
    )
    result_url = req_data.get("result_url")
    if not result_url:
        raise MigrationError(
            f"Source export for {spec.key} finished without result_url."
        )
    state.update_item(spec, download_url=result_url)
    return result_url


def _validate_backup_zip(path: Path, expected_kind: str) -> None:
    expected_manifest = "project.json" if expected_kind == "project" else "task.json"
    try:
        with zipfile.ZipFile(path, "r") as zf:
            bad_member = zf.testzip()
            if bad_member is not None:
                raise DownloadError(f"Corrupt ZIP member '{bad_member}' in '{path}'.")
            names = set(zf.namelist())
            if expected_manifest not in names:
                raise DownloadError(
                    f"Backup archive '{path}' is missing '{expected_manifest}'."
                )
    except (zipfile.BadZipFile, OSError) as exc:
        raise DownloadError(f"Invalid backup archive '{path}': {exc}") from exc


def _parse_content_range(header_value: str | None) -> tuple[int, int, int | None] | None:
    if not header_value:
        return None
    match = CONTENT_RANGE_RE.match(header_value.strip())
    if not match:
        return None
    start = int(match.group(1))
    end = int(match.group(2))
    raw_total = match.group(3)
    total = int(raw_total) if raw_total != "*" else None
    return start, end, total


def _download_once(
    source_client: CvatApiClient,
    download_url: str,
    part_path: Path,
    *,
    expected_kind: str,
    download_chunk_size: int,
) -> None:
    offset = part_path.stat().st_size if part_path.exists() else 0
    headers = {"Range": f"bytes={offset}-"} if offset > 0 else {}

    with source_client.request(
        "GET",
        download_url,
        headers=headers,
        stream=True,
    ) as resp:
        if resp.status_code == 416:
            part_path.unlink(missing_ok=True)
            raise DownloadError("Server returned 416 Range Not Satisfiable; restarting download.")
        if resp.status_code in (404, 410):
            part_path.unlink(missing_ok=True)
            raise ExpiredDownloadError(
                f"Backup download URL expired or not found (HTTP {resp.status_code})."
            )

        resp.raise_for_status()

        if resp.status_code == 206:
            parsed_range = _parse_content_range(resp.headers.get("Content-Range"))
            if parsed_range is None or parsed_range[0] != offset:
                part_path.unlink(missing_ok=True)
                raise DownloadError(
                    f"Unexpected Content-Range header: {resp.headers.get('Content-Range')!r}"
                )
            _, _, total_size = parsed_range
            mode = "ab"
            expected_total = total_size
        elif resp.status_code == 200:
            offset = 0
            mode = "wb"
            raw_len = resp.headers.get("Content-Length")
            expected_total = int(raw_len) if raw_len and raw_len.isdigit() else None
        else:
            raise DownloadError(f"Unexpected HTTP status {resp.status_code} downloading backup.")

        raw_content_len = resp.headers.get("Content-Length")
        expected_chunk_total = (
            int(raw_content_len) if raw_content_len and raw_content_len.isdigit() else None
        )
        received_this_request = 0

        with open(part_path, mode) as out:
            for chunk in resp.iter_content(chunk_size=download_chunk_size):
                if chunk:
                    out.write(chunk)
                    received_this_request += len(chunk)

        if expected_chunk_total is not None and received_this_request != expected_chunk_total:
            raise DownloadError(
                f"Interrupted download: received {received_this_request} of "
                f"{expected_chunk_total} bytes (offset={offset})."
            )

        final_size = part_path.stat().st_size
        if expected_total is not None and final_size != expected_total:
            raise DownloadError(
                f"Incomplete download: file size is {final_size} bytes, expected {expected_total}."
            )

    try:
        _validate_backup_zip(part_path, expected_kind)
    except DownloadError:
        part_path.unlink(missing_ok=True)
        raise


def download_backup(
    source_client: CvatApiClient,
    spec: MigrationTargetSpec,
    download_url: str,
    tmp_dir: Path,
    *,
    max_retries: int,
    retry_delay: float,
    download_chunk_size: int,
) -> Path:
    """Download a backup ZIP into tmp_dir with Range-resume and ZIP validation."""
    tmp_dir.mkdir(parents=True, exist_ok=True)
    final_path = tmp_dir / f"{spec.kind}_{spec.source_id}.zip"
    part_path = tmp_dir / f"{spec.kind}_{spec.source_id}.zip.part"

    # A backup that may be reused is recorded in the state file; any other file here is of unknown origin
    final_path.unlink(missing_ok=True)

    attempts = max(1, max_retries)
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            _download_once(
                source_client,
                download_url,
                part_path,
                expected_kind=spec.kind,
                download_chunk_size=download_chunk_size,
            )
            os.replace(part_path, final_path)
            return final_path
        except ExpiredDownloadError:
            raise
        except (requests.RequestException, OSError, DownloadError) as exc:
            last_error = exc
            if attempt < attempts:
                time.sleep(retry_delay)

    raise DownloadError(
        f"Failed to download backup for {spec.key} after {attempts} attempt(s): {last_error}"
    )


def upload_backup_tus(
    target_client: CvatApiClient,
    kind: str,
    zip_path: Path,
    *,
    chunk_size: int,
    max_retries: int,
    retry_delay: float,
) -> str:
    """Upload a backup ZIP to target via CVAT's TUS protocol and return rq_id."""
    base_endpoint = "/api/projects/backup" if kind == "project" else "/api/tasks/backup"
    file_size = zip_path.stat().st_size
    if file_size <= 0:
        raise ImportRequestError(f"Backup archive '{zip_path}' is empty.")

    start_resp = target_client.request(
        "POST",
        base_endpoint,
        headers={"Upload-Start": "true"},
    )
    if start_resp.status_code not in (200, 202):
        start_resp.raise_for_status()

    encoded_name = base64.b64encode(zip_path.name.encode("utf-8")).decode("ascii")
    create_resp = target_client.request(
        "POST",
        f"{base_endpoint}/",
        headers={
            "Tus-Resumable": "1.0.0",
            "Upload-Length": str(file_size),
            "Upload-Metadata": f"filename {encoded_name}",
        },
    )
    if create_resp.status_code != 201:
        create_resp.raise_for_status()

    upload_location = create_resp.headers.get("Location")
    upload_filename = create_resp.headers.get("Upload-Filename")
    if not upload_location or not upload_filename:
        raise ImportRequestError(
            "Target server did not return Location and Upload-Filename headers for TUS upload."
        )

    offset = 0
    attempts = max(1, max_retries)
    with open(zip_path, "rb") as handle:
        while offset < file_size:
            handle.seek(offset)
            chunk = handle.read(chunk_size)
            if not chunk:
                break

            last_exc: Exception | None = None
            for attempt in range(1, attempts + 1):
                try:
                    patch_resp = target_client.request(
                        "PATCH",
                        upload_location,
                        data=chunk,
                        headers={
                            "Tus-Resumable": "1.0.0",
                            "Upload-Offset": str(offset),
                            "Content-Type": "application/offset+octet-stream",
                        },
                    )
                    if patch_resp.status_code == 204:
                        next_offset_hdr = patch_resp.headers.get("Upload-Offset")
                        offset = (
                            int(next_offset_hdr)
                            if next_offset_hdr is not None
                            else offset + len(chunk)
                        )
                        last_exc = None
                        break
                    if patch_resp.status_code == 409:
                        head_resp = target_client.request(
                            "HEAD",
                            upload_location,
                            headers={"Tus-Resumable": "1.0.0"},
                        )
                        head_resp.raise_for_status()
                        srv_offset = head_resp.headers.get("Upload-Offset")
                        if srv_offset is not None:
                            offset = int(srv_offset)
                        last_exc = ImportRequestError("TUS upload offset mismatch (409).")
                    else:
                        patch_resp.raise_for_status()
                except (requests.RequestException, ImportRequestError) as exc:
                    last_exc = exc
                    try:
                        head_resp = target_client.request(
                            "HEAD",
                            upload_location,
                            headers={"Tus-Resumable": "1.0.0"},
                        )
                        if head_resp.ok and head_resp.headers.get("Upload-Offset") is not None:
                            offset = int(head_resp.headers["Upload-Offset"])
                    except requests.RequestException:
                        pass
                if attempt < attempts:
                    time.sleep(retry_delay)

            if last_exc is not None:
                raise ImportRequestError(
                    f"Failed uploading TUS chunk at offset {offset}: {last_exc}"
                ) from last_exc

    finish_resp = target_client.request(
        "POST",
        base_endpoint,
        params={"filename": upload_filename},
        headers={"Upload-Finish": "true"},
    )
    if finish_resp.status_code != 202:
        finish_resp.raise_for_status()

    rq_id = finish_resp.json().get("rq_id")
    if not rq_id:
        raise ImportRequestError("Target upload finish response did not include rq_id.")
    return rq_id


def _normalize_job_type(raw_type: str | None) -> str:
    if not raw_type:
        return "annotation"
    if raw_type == "consensus_replica":
        return "replica"
    return raw_type


def _task_has_data(task: dict[str, Any]) -> bool:
    if "data" in task and task["data"] is None and not task.get("size"):
        return False
    if "size" in task and task["size"] is None and not task.get("data"):
        return False
    return True


def _build_label_map(labels: list[dict[str, Any]]) -> dict[int, str]:
    by_id: dict[int, dict[str, Any]] = {}
    for lbl in labels:
        if "id" in lbl:
            by_id[int(lbl["id"])] = lbl
        for sub in lbl.get("sublabels") or []:
            if "id" in sub:
                sub_copy = dict(sub)
                sub_copy.setdefault("parent_id", lbl.get("id"))
                by_id[int(sub["id"])] = sub_copy

    names: dict[int, str] = {}
    for lbl_id, lbl in by_id.items():
        name = str(lbl.get("name") or f"label#{lbl_id}")
        parent_id = lbl.get("parent_id")
        if parent_id is not None and int(parent_id) in by_id:
            parent_name = str(by_id[int(parent_id)].get("name") or f"label#{parent_id}")
            names[lbl_id] = f"{parent_name}/{name}"
        else:
            names[lbl_id] = name
    return names


def _resolve_label_name(obj: dict[str, Any], label_map: dict[int, str]) -> str:
    label_id = obj.get("label_id")
    if label_id is not None:
        return label_map.get(int(label_id), f"label#{label_id}")
    if obj.get("label"):
        return str(obj["label"])
    return "<unknown>"


def collect_task_stats(client: CvatApiClient, task_id: int) -> dict[str, Any]:
    """Collect frames, jobs, and per-label tags/shapes/tracks for a task."""
    task = client.get_json(f"/api/tasks/{task_id}")
    labels = client.get_paginated("/api/labels", params={"task_id": task_id})
    label_map = _build_label_map(labels)
    jobs = client.get_paginated("/api/jobs", params={"task_id": task_id})
    jobs.sort(key=lambda j: int(j["id"]))

    jobs_by_type: dict[str, int] = {}
    per_label: dict[str, dict[str, int]] = {}
    total_tags = 0
    total_shapes = 0
    total_tracks = 0

    def bump(label_name: str, field: str) -> None:
        bucket = per_label.setdefault(label_name, {"tags": 0, "shapes": 0, "tracks": 0})
        bucket[field] += 1

    for job in jobs:
        job_type = _normalize_job_type(job.get("type"))
        jobs_by_type[job_type] = jobs_by_type.get(job_type, 0) + 1

        ann = client.get_json(f"/api/jobs/{job['id']}/annotations")
        for tag in ann.get("tags") or []:
            total_tags += 1
            bump(_resolve_label_name(tag, label_map), "tags")
        for shape in ann.get("shapes") or []:
            total_shapes += 1
            bump(_resolve_label_name(shape, label_map), "shapes")
        for track in ann.get("tracks") or []:
            total_tracks += 1
            bump(_resolve_label_name(track, label_map), "tracks")

    return {
        "id": task_id,
        "name": task.get("name") or f"Task #{task_id}",
        "frames": int(task.get("size") or 0),
        "jobs": len(jobs),
        "jobs_by_type": dict(sorted(jobs_by_type.items())),
        "tags": total_tags,
        "shapes": total_shapes,
        "tracks": total_tracks,
        "per_label": {k: per_label[k] for k in sorted(per_label)},
    }


def collect_project_stats(client: CvatApiClient, project_id: int) -> dict[str, Any]:
    """Collect aggregated and per-task verification stats for a project."""
    project = client.get_json(f"/api/projects/{project_id}")
    raw_tasks = client.get_paginated("/api/tasks", params={"project_id": project_id})
    raw_tasks.sort(key=lambda t: int(t["id"]))

    skipped_dataless: list[dict[str, Any]] = []
    task_stats_list: list[dict[str, Any]] = []
    jobs_by_type: dict[str, int] = {}
    per_label: dict[str, dict[str, int]] = {}
    total_frames = 0
    total_jobs = 0
    total_tags = 0
    total_shapes = 0
    total_tracks = 0

    for task in raw_tasks:
        if not _task_has_data(task):
            skipped_dataless.append({"id": task["id"], "name": task.get("name")})
            continue
        t_stats = collect_task_stats(client, int(task["id"]))
        task_stats_list.append(t_stats)
        total_frames += t_stats["frames"]
        total_jobs += t_stats["jobs"]
        total_tags += t_stats["tags"]
        total_shapes += t_stats["shapes"]
        total_tracks += t_stats["tracks"]
        for job_type, count in t_stats["jobs_by_type"].items():
            jobs_by_type[job_type] = jobs_by_type.get(job_type, 0) + count
        for label_name, counts in t_stats["per_label"].items():
            bucket = per_label.setdefault(
                label_name, {"tags": 0, "shapes": 0, "tracks": 0}
            )
            bucket["tags"] += counts["tags"]
            bucket["shapes"] += counts["shapes"]
            bucket["tracks"] += counts["tracks"]

    return {
        "id": project_id,
        "name": project.get("name") or f"Project #{project_id}",
        "tasks_count": len(task_stats_list),
        "skipped_dataless_tasks": skipped_dataless,
        "frames": total_frames,
        "jobs": total_jobs,
        "jobs_by_type": dict(sorted(jobs_by_type.items())),
        "tags": total_tags,
        "shapes": total_shapes,
        "tracks": total_tracks,
        "per_label": {k: per_label[k] for k in sorted(per_label)},
        "tasks": task_stats_list,
    }


def _compare_scalar_and_labels(
    src: dict[str, Any],
    dst: dict[str, Any],
    *,
    prefix: str = "",
) -> list[str]:
    diffs: list[str] = []
    if src["frames"] != dst["frames"]:
        diffs.append(f"{prefix}frames: source={src['frames']} != target={dst['frames']}")
    if src["jobs"] != dst["jobs"]:
        diffs.append(f"{prefix}jobs: source={src['jobs']} != target={dst['jobs']}")

    all_job_types = sorted(set(src["jobs_by_type"]) | set(dst["jobs_by_type"]))
    for jtype in all_job_types:
        sc = src["jobs_by_type"].get(jtype, 0)
        dc = dst["jobs_by_type"].get(jtype, 0)
        if sc != dc:
            diffs.append(f"{prefix}jobs[{jtype}]: source={sc} != target={dc}")

    all_labels = sorted(set(src["per_label"]) | set(dst["per_label"]))
    for label_name in all_labels:
        s_counts = src["per_label"].get(label_name, {"tags": 0, "shapes": 0, "tracks": 0})
        d_counts = dst["per_label"].get(label_name, {"tags": 0, "shapes": 0, "tracks": 0})
        for field in ("tags", "shapes", "tracks"):
            if s_counts[field] != d_counts[field]:
                diffs.append(
                    f"{prefix}label '{label_name}' {field}: "
                    f"source={s_counts[field]} != target={d_counts[field]}"
                )
    return diffs


def _format_jobs_by_type(jobs_by_type: dict[str, int]) -> str:
    if not jobs_by_type:
        return "none"
    return ", ".join(f"{k}={v}" for k, v in sorted(jobs_by_type.items()))


def _format_comparison_report(
    kind: str,
    src: dict[str, Any],
    dst: dict[str, Any],
    diffs: list[str],
) -> str:
    status_label = "OK" if not diffs else "MISMATCH"
    lines = [
        f"[{status_label}] Verification for {kind} "
        f"source #{src['id']} ({src['name']}) -> target #{dst['id']} ({dst['name']})"
    ]
    if kind == "project":
        lines.append(
            f"  tasks : source={src['tasks_count']} | target={dst['tasks_count']}"
        )
        if src.get("skipped_dataless_tasks"):
            skipped_str = ", ".join(
                f"#{t['id']} ({t.get('name') or 'unnamed'})"
                for t in src["skipped_dataless_tasks"]
            )
            lines.append(f"  note  : skipped dataless source tasks not in backup: {skipped_str}")
    lines.append(f"  frames: source={src['frames']} | target={dst['frames']}")
    lines.append(
        f"  jobs  : source={src['jobs']} ({_format_jobs_by_type(src['jobs_by_type'])}) | "
        f"target={dst['jobs']} ({_format_jobs_by_type(dst['jobs_by_type'])})"
    )

    all_labels = sorted(set(src["per_label"]) | set(dst["per_label"]))
    lines.append("  annotations per label (tags / shapes / tracks):")
    if not all_labels:
        lines.append("    (none)")
    else:
        for label_name in all_labels:
            s_c = src["per_label"].get(label_name, {"tags": 0, "shapes": 0, "tracks": 0})
            d_c = dst["per_label"].get(label_name, {"tags": 0, "shapes": 0, "tracks": 0})
            marker = "OK" if s_c == d_c else "DIFF"
            lines.append(
                f"    [{marker}] {label_name}: "
                f"source=({s_c['tags']}, {s_c['shapes']}, {s_c['tracks']}) | "
                f"target=({d_c['tags']}, {d_c['shapes']}, {d_c['tracks']})"
            )

    if diffs:
        lines.append("  differences:")
        for diff in diffs:
            lines.append(f"    - {diff}")
    return "\n".join(lines)


def compare_task_stats(src: dict[str, Any], dst: dict[str, Any]) -> dict[str, Any]:
    diffs = _compare_scalar_and_labels(src, dst)
    report = _format_comparison_report("task", src, dst, diffs)
    return {
        "ok": not diffs,
        "diffs": diffs,
        "source": src,
        "target": dst,
        "report": report,
    }


def compare_project_stats(src: dict[str, Any], dst: dict[str, Any]) -> dict[str, Any]:
    diffs: list[str] = []
    if src["tasks_count"] != dst["tasks_count"]:
        diffs.append(f"tasks: source={src['tasks_count']} != target={dst['tasks_count']}")

    diffs.extend(_compare_scalar_and_labels(src, dst))

    src_tasks = src.get("tasks") or []
    dst_tasks = dst.get("tasks") or []
    for idx, (s_task, d_task) in enumerate(zip(src_tasks, dst_tasks)):
        task_prefix = f"task[{idx}] (#{s_task['id']} '{s_task['name']}' -> #{d_task['id']}): "
        diffs.extend(_compare_scalar_and_labels(s_task, d_task, prefix=task_prefix))

    report = _format_comparison_report("project", src, dst, diffs)
    return {
        "ok": not diffs,
        "diffs": diffs,
        "source": src,
        "target": dst,
        "report": report,
    }


def verify_imported_resource(
    source_client: CvatApiClient,
    target_client: CvatApiClient,
    spec: MigrationTargetSpec,
    target_id: int,
) -> dict[str, Any]:
    if spec.kind == "project":
        src_stats = collect_project_stats(source_client, spec.source_id)
        dst_stats = collect_project_stats(target_client, target_id)
        return compare_project_stats(src_stats, dst_stats)

    src_stats = collect_task_stats(source_client, spec.source_id)
    dst_stats = collect_task_stats(target_client, target_id)
    return compare_task_stats(src_stats, dst_stats)


def _delete_managed_backup(backup_path: str | None, tmp_dir: Path) -> None:
    """Delete a temporary backup file only if it lives inside tmp_dir."""
    if not backup_path:
        return
    resolved_tmp = tmp_dir.resolve()
    candidate = Path(backup_path).resolve()
    if resolved_tmp not in candidate.parents:
        return
    candidate.unlink(missing_ok=True)
    part_candidate = Path(f"{backup_path}.part").resolve()
    if resolved_tmp in part_candidate.parents:
        part_candidate.unlink(missing_ok=True)


def discover_migration_items(
    source_client: CvatApiClient,
    only_specs: list[MigrationTargetSpec] | None,
    state: MigrationState,
) -> list[tuple[MigrationTargetSpec, str, str | None]]:
    """Return list of (spec, name, skip_reason) in deterministic order."""
    items_to_process: list[tuple[MigrationTargetSpec, str, str | None]] = []

    if only_specs is None:
        projects = source_client.get_paginated("/api/projects")
        projects.sort(key=lambda p: int(p["id"]))
        for project in projects:
            spec = MigrationTargetSpec("project", int(project["id"]))
            name = str(project.get("name") or spec.key)
            items_to_process.append((spec, name, None))

        tasks = source_client.get_paginated("/api/tasks")
        tasks.sort(key=lambda t: int(t["id"]))
        for task in tasks:
            if task.get("project_id") is not None:
                continue
            spec = MigrationTargetSpec("task", int(task["id"]))
            name = str(task.get("name") or spec.key)
            items_to_process.append((spec, name, None))
        return items_to_process

    requested_project_ids = {s.source_id for s in only_specs if s.kind == "project"}
    for spec in only_specs:
        endpoint = (
            f"/api/projects/{spec.source_id}"
            if spec.kind == "project"
            else f"/api/tasks/{spec.source_id}"
        )
        obj = source_client.get_json(endpoint)
        name = str(obj.get("name") or spec.key)
        skip_reason: str | None = None

        if spec.kind == "task" and obj.get("project_id") is not None:
            parent_proj_id = int(obj["project_id"])
            parent_key = f"project:{parent_proj_id}"
            parent_state = state.data.get("items", {}).get(parent_key, {})
            if parent_proj_id in requested_project_ids or parent_state.get("status") in (
                STATE_STATUS_IMPORTED,
                STATE_STATUS_VERIFIED,
                STATE_STATUS_MISMATCH,
            ):
                skip_reason = (
                    f"belongs to {parent_key}, which is already part of this migration"
                )
        items_to_process.append((spec, name, skip_reason))

    return items_to_process


def _verify_and_finalize(
    source_client: CvatApiClient,
    target_client: CvatApiClient,
    spec: MigrationTargetSpec,
    target_id: int,
    state: MigrationState,
    tmp_dir: Path,
) -> bool:
    entry = state.get_item(spec)
    verification = verify_imported_resource(source_client, target_client, spec, target_id)
    print(verification["report"], flush=True)

    summary_payload = {
        "ok": verification["ok"],
        "diffs": verification["diffs"],
        "source_frames": verification["source"]["frames"],
        "target_frames": verification["target"]["frames"],
        "source_jobs": verification["source"]["jobs"],
        "target_jobs": verification["target"]["jobs"],
        "source_per_label": verification["source"]["per_label"],
        "target_per_label": verification["target"]["per_label"],
    }

    if verification["ok"]:
        _delete_managed_backup(entry.get("backup_path"), tmp_dir)
        state.update_item(
            spec,
            status=STATE_STATUS_VERIFIED,
            target_id=target_id,
            backup_path=None,
            verification=summary_payload,
            error=None,
        )
        return True

    state.update_item(
        spec,
        status=STATE_STATUS_MISMATCH,
        target_id=target_id,
        verification=summary_payload,
        error="; ".join(verification["diffs"]),
    )
    return False


def _migrate_single_item(
    spec: MigrationTargetSpec,
    name: str,
    source_client: CvatApiClient,
    target_client: CvatApiClient,
    state: MigrationState,
    *,
    tmp_dir: Path,
    poll_interval: float,
    timeout: float,
    chunk_size: int,
    download_chunk_size: int,
    max_retries: int,
) -> bool:
    entry = state.get_item(spec)
    status = entry.get("status")

    if status == STATE_STATUS_VERIFIED:
        print(f"[SKIP] {spec.key} ({name}): already verified (target #{entry.get('target_id')}).")
        return True

    state.update_item(spec, name=name)

    # Rule 2: Already imported, whatever failed afterwards -> re-verify without re-importing.
    if entry.get("target_id"):
        target_id = int(entry["target_id"])
        print(
            f"[RESUME] {spec.key} ({name}): already imported as target #{target_id}; "
            "re-running verification."
        )
        return _verify_and_finalize(
            source_client, target_client, spec, target_id, state, tmp_dir
        )

    # Rule 3: Upload already started -> poll target_rq_id before falling back to upload.
    if entry.get("target_rq_id"):
        target_rq_id = str(entry["target_rq_id"])
        print(
            f"[RESUME] {spec.key} ({name}): checking existing target import request "
            f"'{target_rq_id}'."
        )
        try:
            req_data = _poll_rq_request(
                target_client,
                target_rq_id,
                poll_interval=poll_interval,
                timeout=timeout,
                label=f"target import {spec.key}",
            )
            result_id = req_data.get("result_id")
            if result_id is None:
                raise ImportRequestError(
                    f"Target import '{target_rq_id}' finished without result_id."
                )
            target_id = int(result_id)
            state.update_item(
                spec,
                status=STATE_STATUS_IMPORTED,
                target_id=target_id,
                error=None,
            )
            return _verify_and_finalize(
                source_client, target_client, spec, target_id, state, tmp_dir
            )
        except RequestFailedError as exc:
            print(
                f"Warning: previous target import '{target_rq_id}' did not succeed ({exc}); "
                "will re-upload backup.",
                file=sys.stderr,
            )
            state.update_item(spec, target_rq_id=None, error=str(exc))
        except MigrationError as exc:
            # The import may still be running, or have finished long ago: uploading again could create a copy
            raise MigrationError(
                f"{exc} Check {spec.key} ({name}) on the target server. If it is not there, clear "
                f"\"target_rq_id\" of \"{spec.key}\" in the state file and run again."
            ) from exc

    # Rule 4: Reuse existing valid local backup if present.
    zip_path: Path | None = None
    existing_backup = entry.get("backup_path")
    if existing_backup and Path(existing_backup).is_file():
        try:
            candidate = Path(existing_backup)
            _validate_backup_zip(candidate, spec.kind)
            zip_path = candidate
            print(f"[RESUME] {spec.key} ({name}): reusing downloaded backup '{zip_path}'.")
        except DownloadError:
            zip_path = None

    if zip_path is None:
        had_cached_url = bool(state.get_item(spec).get("download_url"))
        print(f"[EXPORT] {spec.key} ({name}): requesting backup on source...")
        download_url = _export_backup_on_source(
            source_client,
            spec,
            state.get_item(spec),
            state,
            poll_interval=poll_interval,
            timeout=timeout,
        )
        print(f"[DOWNLOAD] {spec.key} ({name}): downloading backup to '{tmp_dir}'...")
        try:
            zip_path = download_backup(
                source_client,
                spec,
                download_url,
                tmp_dir,
                max_retries=max_retries,
                retry_delay=min(poll_interval, 1.0),
                download_chunk_size=download_chunk_size,
            )
        except ExpiredDownloadError:
            if not had_cached_url:
                raise
            state.update_item(spec, source_rq_id=None, download_url=None)
            download_url = _export_backup_on_source(
                source_client,
                spec,
                state.get_item(spec),
                state,
                poll_interval=poll_interval,
                timeout=timeout,
            )
            zip_path = download_backup(
                source_client,
                spec,
                download_url,
                tmp_dir,
                max_retries=max_retries,
                retry_delay=min(poll_interval, 1.0),
                download_chunk_size=download_chunk_size,
            )
        state.update_item(
            spec,
            status=STATE_STATUS_DOWNLOADED,
            backup_path=str(zip_path),
            error=None,
        )

    print(f"[UPLOAD] {spec.key} ({name}): uploading '{zip_path.name}' to target...")
    target_rq_id = upload_backup_tus(
        target_client,
        spec.kind,
        zip_path,
        chunk_size=chunk_size,
        max_retries=max_retries,
        retry_delay=min(poll_interval, 1.0),
    )
    state.update_item(
        spec,
        status=STATE_STATUS_IMPORTING,
        target_rq_id=target_rq_id,
        error=None,
    )

    req_data = _poll_rq_request(
        target_client,
        target_rq_id,
        poll_interval=poll_interval,
        timeout=timeout,
        label=f"target import {spec.key}",
    )
    result_id = req_data.get("result_id")
    if result_id is None:
        raise ImportRequestError(
            f"Target import '{target_rq_id}' finished without result_id."
        )
    target_id = int(result_id)
    state.update_item(
        spec,
        status=STATE_STATUS_IMPORTED,
        target_id=target_id,
        error=None,
    )

    return _verify_and_finalize(
        source_client, target_client, spec, target_id, state, tmp_dir
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Copy projects and standalone tasks from a source CVAT server (read-only) "
            "to this app with resume support and post-import verification."
        )
    )
    parser.add_argument(
        "--source",
        required=True,
        help="Source CVAT base URL (e.g. http://cvat.example.com:8080)",
    )
    parser.add_argument(
        "--target",
        default=None,
        help="Target ATIN Label base URL (required unless --dry-run)",
    )
    parser.add_argument(
        "--state",
        type=Path,
        default=Path(DEFAULT_STATE_FILE),
        help=f"Path to JSON resume state file (default: {DEFAULT_STATE_FILE})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Inspect source with GET requests only and print plan without exporting or importing.",
    )
    parser.add_argument(
        "--only",
        action="append",
        default=None,
        help="Comma-separated list of objects to migrate, e.g. project:1,task:2",
    )
    parser.add_argument(
        "--tmp-dir",
        type=Path,
        default=None,
        help="Directory for temporary backup ZIP files, removed after a verified import "
        "(default: next to the state file).",
    )
    parser.add_argument("--source-org", default=None, help="Optional source organization slug.")
    parser.add_argument("--target-org", default=None, help="Optional target organization slug.")
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=DEFAULT_POLL_INTERVAL,
        help=f"Seconds between status polls (default: {DEFAULT_POLL_INTERVAL})",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        help=f"Max seconds to wait per background export/import job (default: {DEFAULT_TIMEOUT})",
    )
    parser.add_argument(
        "--request-timeout",
        type=float,
        default=DEFAULT_REQUEST_TIMEOUT,
        help=f"Per-HTTP-request timeout in seconds (default: {DEFAULT_REQUEST_TIMEOUT})",
    )
    parser.add_argument(
        "--chunk-size",
        type=int,
        default=DEFAULT_CHUNK_SIZE,
        help=f"TUS upload chunk size in bytes (default: {DEFAULT_CHUNK_SIZE})",
    )
    parser.add_argument(
        "--download-chunk-size",
        type=int,
        default=DEFAULT_DOWNLOAD_CHUNK_SIZE,
        help=f"Streaming download chunk size in bytes (default: {DEFAULT_DOWNLOAD_CHUNK_SIZE})",
    )
    parser.add_argument(
        "--max-retries",
        type=int,
        default=DEFAULT_MAX_RETRIES,
        help=f"Max retries for interrupted downloads/uploads (default: {DEFAULT_MAX_RETRIES})",
    )
    parser.add_argument(
        "--insecure",
        action="store_true",
        help="Disable TLS certificate verification.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.dry_run and not args.target:
        parser.error("--target is required unless --dry-run is set.")

    only_specs = parse_only_specs(args.only)
    source_auth = load_auth_from_env("SOURCE", required=True)
    target_auth = load_auth_from_env("TARGET", required=not args.dry_run)

    source_url = args.source.rstrip("/")
    target_url = args.target.rstrip("/") if args.target else None
    if args.tmp_dir is None:
        args.tmp_dir = args.state.with_name(args.state.name + ".backups")

    try:
        state = MigrationState.load(args.state, source_url, target_url)
    except MigrationError as exc:
        print(exc, file=sys.stderr)
        return 2

    source_client = CvatApiClient(
        source_url,
        source_auth,
        org=args.source_org,
        read_only=True,
        timeout=args.request_timeout,
        verify_tls=not args.insecure,
    )

    items = discover_migration_items(source_client, only_specs, state)

    if args.dry_run:
        print(f"Dry run for source: {source_url}")
        if not items:
            print("No projects or standalone tasks found.")
            return 0
        for spec, name, skip_reason in items:
            entry = state.data.get("items", {}).get(spec.key, {})
            if skip_reason:
                print(f"  [SKIP] {spec.key} ({name}) - {skip_reason}")
            elif entry.get("status") == STATE_STATUS_VERIFIED:
                print(
                    f"  [SKIP] {spec.key} ({name}) - already verified "
                    f"(target #{entry.get('target_id')})"
                )
            elif entry.get("status") in (STATE_STATUS_IMPORTED, STATE_STATUS_MISMATCH):
                print(
                    f"  [VERIFY] {spec.key} ({name}) - already imported as "
                    f"target #{entry.get('target_id')} (status={entry.get('status')})"
                )
            else:
                print(
                    f"  [PLAN] {spec.key} ({name}) - would export, import, and verify "
                    f"(state={entry.get('status', STATE_STATUS_PENDING)})"
                )
        return 0

    assert target_url is not None
    target_client = CvatApiClient(
        target_url,
        target_auth,
        org=args.target_org,
        read_only=False,
        timeout=args.request_timeout,
        verify_tls=not args.insecure,
    )

    verified_count = 0
    skipped_count = 0
    mismatch_count = 0
    failed_count = 0

    for spec, name, skip_reason in items:
        if skip_reason:
            print(f"[SKIP] {spec.key} ({name}): {skip_reason}.")
            skipped_count += 1
            continue

        prev_status = state.get_item(spec).get("status")
        try:
            ok = _migrate_single_item(
                spec,
                name,
                source_client,
                target_client,
                state,
                tmp_dir=args.tmp_dir,
                poll_interval=args.poll_interval,
                timeout=args.timeout,
                chunk_size=args.chunk_size,
                download_chunk_size=args.download_chunk_size,
                max_retries=args.max_retries,
            )
            if ok:
                if prev_status == STATE_STATUS_VERIFIED:
                    skipped_count += 1
                else:
                    verified_count += 1
            else:
                mismatch_count += 1
        except Exception as exc:
            failed_count += 1
            state.update_item(
                spec,
                name=name,
                status=STATE_STATUS_FAILED,
                error=str(exc),
            )
            print(f"[FAIL] {spec.key} ({name}): {exc}", file=sys.stderr)

    print(
        f"\nMigration summary: verified={verified_count}, skipped={skipped_count}, "
        f"mismatch={mismatch_count}, failed={failed_count}"
    )
    if mismatch_count or failed_count:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
