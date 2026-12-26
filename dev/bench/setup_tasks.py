#!/usr/bin/env python3
"""Create or reuse CVAT benchmark tasks (T1-T4) via the REST API.

What this script measures and creates:
    Creates (or reuses by exact name) the four benchmark tasks specified in
    ``docs/01-nen-tang.md`` section 0.4 from synthetic media generated in
    ``dev/bench/data/``, uploads media via CVAT's upload/TUS endpoints, waits
    for background task initialization, populates T3 with deterministic
    bounding boxes (default 300 boxes per image), and reports task/job IDs plus
    per-task setup wall-clock duration (``elapsed_ms``) as JSON.

    Tasks:
      - T1: ``{prefix}-T1-images-1080p``   (JPEG images from ``data/T1``)
      - T2: ``{prefix}-T2-video-1080p``    (MP4 video from ``data/T2``)
      - T3: ``{prefix}-T3-canvas-300boxes``(JPEG images from ``data/T3`` + boxes)
      - T4: ``{prefix}-T4-multijob-1000``  (JPEG images from ``data/T4``, 4 jobs)

    Credentials are read from environment variables:
      - ``CVAT_TOKEN`` (DRF API token), or
      - ``CVAT_USERNAME`` and ``CVAT_PASSWORD`` (exchanged via ``/api/auth/login``).
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import math
import mimetypes
import os
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Any

import requests

DEFAULT_URL = "http://localhost:8080"
DEFAULT_PREFIX = "bench"
DEFAULT_SEED = 20260401
DEFAULT_IMAGE_QUALITY = 70
DEFAULT_T3_BOXES = 300
DEFAULT_T4_JOBS = 4
DEFAULT_TIMEOUT = 300.0

MAX_BULK_BYTES = 25 * 1024 * 1024
MAX_BULK_FILES = 50
TUS_CHUNK_SIZE = 10 * 1024 * 1024

DEFAULT_LABELS = [
    {"name": "person", "color": "#ff3838", "type": "rectangle"},
    {"name": "vehicle", "color": "#3898ff", "type": "rectangle"},
    {"name": "object", "color": "#38d996", "type": "rectangle"},
]

TASK_SUFFIXES = {
    "T1": "T1-images-1080p",
    "T2": "T2-video-1080p",
    "T3": "T3-canvas-300boxes",
    "T4": "T4-multijob-1000",
}


def _log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def _expect_status(resp: requests.Response, expected: set[int], context: str) -> None:
    if resp.status_code not in expected:
        body = resp.text.strip()
        if len(body) > 500:
            body = body[:500] + "..."
        raise RuntimeError(f"{context}: HTTP {resp.status_code} (expected {sorted(expected)}): {body}")


def build_authenticated_session(base_url: str, timeout: float) -> requests.Session:
    """Create a requests.Session authenticated via TokenAuthentication."""
    session = requests.Session()
    token = os.environ.get("CVAT_TOKEN", "").strip()
    if token:
        if token.startswith(("Token ", "Bearer ")):
            session.headers["Authorization"] = token
        else:
            session.headers["Authorization"] = f"Token {token}"
        return session

    username = os.environ.get("CVAT_USERNAME", "").strip()
    password = os.environ.get("CVAT_PASSWORD", "")
    if not username or not password:
        raise RuntimeError(
            "Missing CVAT credentials. Set CVAT_TOKEN or both CVAT_USERNAME and CVAT_PASSWORD."
        )

    login_url = f"{base_url}/api/auth/login"
    resp = session.post(
        login_url,
        json={"username": username, "password": password},
        timeout=timeout,
    )
    _expect_status(resp, {200}, f"POST {login_url}")
    payload = resp.json()
    key = payload.get("key")
    if not key:
        raise RuntimeError(f"Login response did not include an auth token 'key': {payload}")

    # Use pure Token auth and discard session cookies so CSRF middleware is not triggered.
    session.cookies.clear()
    session.headers["Authorization"] = f"Token {key}"
    return session


def _get_paginated(
    session: requests.Session, url: str, params: dict[str, Any] | None, timeout: float
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    next_url: str | None = url
    next_params = params
    while next_url:
        resp = session.get(next_url, params=next_params, timeout=timeout)
        _expect_status(resp, {200}, f"GET {next_url}")
        data = resp.json()
        results.extend(data.get("results", []))
        next_url = data.get("next")
        next_params = None
    return results


def find_task_by_name(
    session: requests.Session, base_url: str, name: str, timeout: float
) -> dict[str, Any] | None:
    tasks = _get_paginated(
        session,
        f"{base_url}/api/tasks",
        params={"name": name, "page_size": 500},
        timeout=timeout,
    )
    for task in tasks:
        if task.get("name") == name:
            return task
    return None


def create_task(
    session: requests.Session,
    base_url: str,
    name: str,
    *,
    segment_size: int | None,
    timeout: float,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": name,
        "labels": DEFAULT_LABELS,
    }
    if segment_size is not None:
        payload["segment_size"] = segment_size

    resp = session.post(f"{base_url}/api/tasks", json=payload, timeout=timeout)
    _expect_status(resp, {201}, f"POST {base_url}/api/tasks ({name})")
    return resp.json()


def _upload_file_tus(
    session: requests.Session,
    base_url: str,
    data_url: str,
    path: Path,
    timeout: float,
) -> None:
    file_size = path.stat().st_size
    encoded_name = base64.b64encode(path.name.encode("utf-8")).decode("ascii")
    common_headers = {"Tus-Resumable": "1.0.0"}

    create_resp = session.post(
        data_url,
        headers={
            **common_headers,
            "Upload-Length": str(file_size),
            "Upload-Metadata": f"filename {encoded_name}",
        },
        timeout=timeout,
    )
    _expect_status(create_resp, {201}, f"TUS create {path.name}")
    location = create_resp.headers.get("Location")
    if not location:
        raise RuntimeError(f"TUS upload creation for {path.name} returned no Location header")
    patch_url = urllib.parse.urljoin(base_url + "/", location)

    offset = 0
    with path.open("rb") as fh:
        while offset < file_size or file_size == 0:
            chunk = fh.read(TUS_CHUNK_SIZE)
            patch_resp = session.patch(
                patch_url,
                headers={
                    **common_headers,
                    "Content-Type": "application/offset+octet-stream",
                    "Upload-Offset": str(offset),
                },
                data=chunk,
                timeout=timeout,
            )
            _expect_status(patch_resp, {204}, f"TUS patch {path.name} offset={offset}")
            new_offset = int(patch_resp.headers.get("Upload-Offset", offset + len(chunk)))
            if new_offset <= offset and file_size > 0:
                raise RuntimeError(
                    f"TUS offset did not advance for {path.name}: {offset} -> {new_offset}"
                )
            offset = new_offset
            if file_size == 0:
                break


def _wait_for_request(
    session: requests.Session, base_url: str, rq_id: str, timeout: float
) -> dict[str, Any]:
    encoded_id = urllib.parse.quote(rq_id, safe="")
    req_url = f"{base_url}/api/requests/{encoded_id}"
    deadline = time.monotonic() + timeout
    while True:
        resp = session.get(req_url, timeout=min(30.0, timeout))
        _expect_status(resp, {200}, f"GET {req_url}")
        info = resp.json()
        status_val = info.get("status")
        if status_val == "finished":
            return info
        if status_val == "failed":
            raise RuntimeError(f"Background request {rq_id} failed: {info.get('message')}")
        if time.monotonic() >= deadline:
            raise TimeoutError(
                f"Timed out waiting for request {rq_id} (last status={status_val!r})"
            )
        time.sleep(0.5)


def upload_task_data(
    session: requests.Session,
    base_url: str,
    task_id: int,
    files: list[Path],
    *,
    image_quality: int,
    use_cache: bool,
    timeout: float,
) -> None:
    data_url = f"{base_url}/api/tasks/{task_id}/data"

    start_resp = session.post(data_url, headers={"Upload-Start": ""}, timeout=timeout)
    _expect_status(start_resp, {202}, f"Upload-Start task {task_id}")

    bulk_files: list[Path] = []
    tus_files: list[Path] = []
    for path in files:
        if path.stat().st_size > MAX_BULK_BYTES:
            tus_files.append(path)
        else:
            bulk_files.append(path)

    # Send small files in bounded Upload-Multiple batches
    batch: list[Path] = []
    batch_bytes = 0

    def _flush_batch(items: list[Path]) -> None:
        if not items:
            return
        multipart: list[tuple[str, tuple[str, bytes, str]]] = []
        for idx, file_path in enumerate(items):
            mime = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
            multipart.append((f"client_files[{idx}]", (file_path.name, file_path.read_bytes(), mime)))
        resp = session.post(
            data_url,
            headers={"Upload-Multiple": ""},
            data={"image_quality": str(image_quality)},
            files=multipart,
            timeout=timeout,
        )
        _expect_status(resp, {200}, f"Upload-Multiple task {task_id} ({len(items)} files)")

    for path in bulk_files:
        size = path.stat().st_size
        if batch and (len(batch) >= MAX_BULK_FILES or batch_bytes + size > MAX_BULK_BYTES):
            _flush_batch(batch)
            batch = []
            batch_bytes = 0
        batch.append(path)
        batch_bytes += size
    _flush_batch(batch)

    for path in tus_files:
        _upload_file_tus(session, base_url, data_url, path, timeout=timeout)

    finish_payload = {
        "image_quality": image_quality,
        "use_zip_chunks": False,
        "use_cache": use_cache,
        "sorting_method": "natural",
    }
    finish_resp = session.post(
        data_url,
        headers={"Upload-Finish": ""},
        json=finish_payload,
        timeout=timeout,
    )
    _expect_status(finish_resp, {202}, f"Upload-Finish task {task_id}")
    rq_id = finish_resp.json().get("rq_id")
    if not rq_id:
        raise RuntimeError(f"Upload-Finish for task {task_id} did not return rq_id: {finish_resp.text}")

    _wait_for_request(session, base_url, rq_id, timeout=timeout)


def get_task_jobs(
    session: requests.Session, base_url: str, task_id: int, timeout: float
) -> list[int]:
    jobs = _get_paginated(
        session,
        f"{base_url}/api/jobs",
        params={"task_id": task_id, "page_size": 500},
        timeout=timeout,
    )
    return sorted(int(job["id"]) for job in jobs)


def _deterministic_seed(seed: int, frame_idx: int) -> int:
    digest = hashlib.blake2b(f"{seed}:T3:{frame_idx}".encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, "little")


def _build_boxes_for_frame(
    frame_idx: int,
    width: int,
    height: int,
    label_ids: list[int],
    boxes_per_frame: int,
    seed: int,
) -> list[dict[str, Any]]:
    import random

    rng = random.Random(_deterministic_seed(seed, frame_idx))
    shapes: list[dict[str, Any]] = []
    max_w = max(24.0, width * 0.14)
    max_h = max(24.0, height * 0.16)
    min_w = min(18.0, width * 0.05)
    min_h = min(18.0, height * 0.05)

    for idx in range(boxes_per_frame):
        bw = rng.uniform(min_w, max_w)
        bh = rng.uniform(min_h, max_h)
        xtl = rng.uniform(4.0, max(5.0, float(width) - bw - 4.0))
        ytl = rng.uniform(4.0, max(5.0, float(height) - bh - 4.0))
        xbr = min(float(width) - 1.0, xtl + bw)
        ybr = min(float(height) - 1.0, ytl + bh)
        shapes.append(
            {
                "type": "rectangle",
                "frame": frame_idx,
                "label_id": label_ids[idx % len(label_ids)],
                "points": [round(xtl, 2), round(ytl, 2), round(xbr, 2), round(ybr, 2)],
                "occluded": False,
                "outside": False,
                "z_order": idx % 10,
                "rotation": 0.0,
                "source": "manual",
                "group": 0,
                "attributes": [],
            }
        )
    return shapes


def ensure_t3_annotations(
    session: requests.Session,
    base_url: str,
    task_id: int,
    *,
    boxes_per_frame: int,
    seed: int,
    timeout: float,
) -> dict[str, Any]:
    anno_url = f"{base_url}/api/tasks/{task_id}/annotations"
    meta_resp = session.get(f"{base_url}/api/tasks/{task_id}/data/meta", timeout=timeout)
    _expect_status(meta_resp, {200}, f"GET task {task_id} data/meta")
    meta = meta_resp.json()
    frames_meta = meta.get("frames") or []
    frame_count = int(meta.get("size") or len(frames_meta))
    expected_total = frame_count * boxes_per_frame

    existing_resp = session.get(anno_url, timeout=timeout)
    _expect_status(existing_resp, {200}, f"GET task {task_id} annotations")
    existing = existing_resp.json()
    existing_shapes = existing.get("shapes") or []
    if len(existing_shapes) == expected_total and expected_total > 0:
        return {
            "boxes_per_frame": boxes_per_frame,
            "total_boxes": len(existing_shapes),
            "annotations_reused": True,
        }

    labels = _get_paginated(
        session,
        f"{base_url}/api/labels",
        params={"task_id": task_id, "page_size": 500},
        timeout=timeout,
    )
    label_ids = [int(lbl["id"]) for lbl in labels]
    if not label_ids:
        raise RuntimeError(f"Task {task_id} has no labels to attach annotations to")

    if existing_shapes or existing.get("tags") or existing.get("tracks"):
        del_resp = session.delete(anno_url, timeout=timeout)
        _expect_status(del_resp, {204}, f"DELETE task {task_id} annotations")

    batch_shapes: list[dict[str, Any]] = []
    frames_per_batch = 10
    total_created = 0

    for frame_idx in range(frame_count):
        frame_info = frames_meta[frame_idx] if frame_idx < len(frames_meta) else {}
        width = int(frame_info.get("width") or 1920)
        height = int(frame_info.get("height") or 1080)
        batch_shapes.extend(
            _build_boxes_for_frame(
                frame_idx=frame_idx,
                width=width,
                height=height,
                label_ids=label_ids,
                boxes_per_frame=boxes_per_frame,
                seed=seed,
            )
        )
        if (frame_idx + 1) % frames_per_batch == 0 or frame_idx == frame_count - 1:
            patch_resp = session.patch(
                anno_url,
                params={"action": "create"},
                json={"version": 0, "tags": [], "tracks": [], "shapes": batch_shapes},
                timeout=timeout,
            )
            _expect_status(
                patch_resp, {200}, f"PATCH task {task_id} annotations (frame<= {frame_idx})"
            )
            total_created += len(batch_shapes)
            batch_shapes = []

    return {
        "boxes_per_frame": boxes_per_frame,
        "total_boxes": total_created,
        "annotations_reused": False,
    }


def collect_task_files(data_dir: Path, task_key: str) -> list[Path]:
    task_dir = data_dir / task_key
    if not task_dir.is_dir():
        raise FileNotFoundError(
            f"Missing data directory for {task_key}: {task_dir}. Run make_data.py first."
        )
    if task_key == "T2":
        videos = sorted(task_dir.glob("*.mp4"))
        if not videos:
            raise FileNotFoundError(f"No .mp4 file found in {task_dir}. Run make_data.py first.")
        return [videos[0]]

    images = sorted(task_dir.glob("*.jpg"))
    if not images:
        images = sorted(task_dir.glob("*.jpeg")) + sorted(task_dir.glob("*.png"))
    if not images:
        raise FileNotFoundError(f"No image files found in {task_dir}. Run make_data.py first.")
    return images


def setup_benchmark_tasks(args: argparse.Namespace) -> dict[str, Any]:
    base_url = args.url.rstrip("/")
    data_dir = args.data_dir.resolve()

    t_all = time.perf_counter()
    session = build_authenticated_session(base_url, timeout=args.timeout)
    results: dict[str, Any] = {}

    for task_key in args.tasks:
        t0 = time.perf_counter()
        task_name = f"{args.prefix}-{TASK_SUFFIXES[task_key]}"
        files = collect_task_files(data_dir, task_key)

        segment_size: int | None = None
        if task_key == "T4":
            segment_size = max(1, math.ceil(len(files) / args.t4_jobs))

        existing = find_task_by_name(session, base_url, task_name, timeout=args.timeout)
        reused = False
        uploaded = False

        if existing is not None:
            task_id = int(existing["id"])
            reused = True
            task_size = int(existing.get("size") or 0)
            if task_size == 0:
                _log(f"[{task_key}] Reusing empty task #{task_id} ({task_name}); uploading data...")
                upload_task_data(
                    session,
                    base_url,
                    task_id,
                    files,
                    image_quality=args.image_quality,
                    use_cache=args.use_cache,
                    timeout=args.timeout,
                )
                uploaded = True
            else:
                _log(f"[{task_key}] Reusing existing task #{task_id} ({task_name}, size={task_size}).")
        else:
            _log(f"[{task_key}] Creating task {task_name}...")
            created = create_task(
                session,
                base_url,
                task_name,
                segment_size=segment_size,
                timeout=args.timeout,
            )
            task_id = int(created["id"])
            _log(f"[{task_key}] Uploading {len(files)} file(s) to task #{task_id}...")
            upload_task_data(
                session,
                base_url,
                task_id,
                files,
                image_quality=args.image_quality,
                use_cache=args.use_cache,
                timeout=args.timeout,
            )
            uploaded = True

        task_resp = session.get(f"{base_url}/api/tasks/{task_id}", timeout=args.timeout)
        _expect_status(task_resp, {200}, f"GET {base_url}/api/tasks/{task_id}")
        task_info = task_resp.json()
        job_ids = get_task_jobs(session, base_url, task_id, timeout=args.timeout)

        entry: dict[str, Any] = {
            "id": task_id,
            "name": task_name,
            "reused": reused,
            "uploaded": uploaded,
            "size": int(task_info.get("size") or 0),
            "mode": task_info.get("mode"),
            "job_ids": job_ids,
        }

        if task_key == "T3":
            _log(f"[{task_key}] Ensuring {args.t3_boxes} boxes/image on task #{task_id}...")
            entry.update(
                ensure_t3_annotations(
                    session,
                    base_url,
                    task_id,
                    boxes_per_frame=args.t3_boxes,
                    seed=args.seed,
                    timeout=args.timeout,
                )
            )

        entry["elapsed_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
        results[task_key] = entry

    return {
        "url": base_url,
        "prefix": args.prefix,
        "elapsed_ms": round((time.perf_counter() - t_all) * 1000.0, 2),
        "tasks": results,
    }


def build_parser() -> argparse.ArgumentParser:
    default_data = Path(__file__).resolve().parent / "data"
    parser = argparse.ArgumentParser(
        description="Create or reuse T1-T4 CVAT benchmark tasks via the REST API and print JSON IDs."
    )
    parser.add_argument(
        "--url",
        default=os.environ.get("CVAT_URL", DEFAULT_URL),
        help=f"CVAT public base URL (default: $CVAT_URL or {DEFAULT_URL}).",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=default_data,
        help=f"Directory containing T1..T4 outputs from make_data.py (default: {default_data}).",
    )
    parser.add_argument(
        "--prefix",
        default=DEFAULT_PREFIX,
        help=f"Task name prefix for idempotent reuse (default: {DEFAULT_PREFIX}).",
    )
    parser.add_argument(
        "--tasks",
        nargs="+",
        choices=["T1", "T2", "T3", "T4"],
        default=["T1", "T2", "T3", "T4"],
        help="Subset of benchmark tasks to ensure (default: T1 T2 T3 T4).",
    )
    parser.add_argument(
        "--image-quality",
        type=int,
        default=DEFAULT_IMAGE_QUALITY,
        help=f"CVAT compressed chunk image quality 1-100 (default: {DEFAULT_IMAGE_QUALITY}).",
    )
    parser.add_argument(
        "--use-cache",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Enable CVAT media chunk cache on created tasks (default: True).",
    )
    parser.add_argument(
        "--t3-boxes",
        type=int,
        default=DEFAULT_T3_BOXES,
        help=f"Bounding boxes per image for T3 (default: {DEFAULT_T3_BOXES}).",
    )
    parser.add_argument(
        "--t4-jobs",
        type=int,
        default=DEFAULT_T4_JOBS,
        help=f"Target job count for T4 via segment_size (default: {DEFAULT_T4_JOBS}).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help=f"Deterministic seed for T3 bounding boxes (default: {DEFAULT_SEED}).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        help=f"HTTP / background request timeout in seconds (default: {DEFAULT_TIMEOUT}).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output JSON (stdout is always JSON; logs go to stderr).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    report = setup_benchmark_tasks(args)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
