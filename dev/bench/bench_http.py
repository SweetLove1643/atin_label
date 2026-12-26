#!/usr/bin/env python3
"""Benchmark HTTP chunk download latency, wire body size, and Content-Encoding.

What this script measures:
    Downloads media chunks for a single CVAT job through the public HTTP URL
    (``GET /api/jobs/{job_id}/data?type=chunk&quality=...&index=...``) using raw
    wire transfer reads (``decode_content=False``) and measures:
      - Total request+body download latency per chunk (``p50_ms`` / ``p95_ms``,
        plus ``mean_ms``, ``min_ms``, ``max_ms``).
      - Time to response headers / first byte (``ttfb_p50_ms`` / ``ttfb_p95_ms``).
      - Exact HTTP wire ``body_bytes`` (compressed on the wire when gzipped) and
        ``decoded_bytes`` (from ``X-Chunk-Size`` or gzip decompression).
      - Observed ``Content-Encoding`` and ``Content-Type`` headers.

    Intended to measure editor chunk transfer overhead and verify issue D1
    (``GZipMiddleware`` compressing already-compressed JPEG/MP4 chunks) from
    ``docs/00-review.md``.

    Credentials are read from environment variables:
      - ``CVAT_TOKEN``, or
      - ``CVAT_USERNAME`` and ``CVAT_PASSWORD``.
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import os
import time
from collections import Counter, defaultdict
from typing import Any

import requests

DEFAULT_URL = "http://localhost:8080"
DEFAULT_QUALITY = "compressed"
DEFAULT_CHUNKS = 8
DEFAULT_REPEATS = 3
DEFAULT_WARMUP = 1
DEFAULT_ACCEPT_ENCODING = "gzip, deflate"
DEFAULT_TIMEOUT = 60.0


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

    session.cookies.clear()
    session.headers["Authorization"] = f"Token {key}"
    return session


def percentile(values: list[float], pct: float) -> float:
    """Compute linear-interpolated percentile in [0, 100]."""
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    pos = (pct / 100.0) * (len(ordered) - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return float(ordered[lo])
    frac = pos - lo
    return float(ordered[lo] * (1.0 - frac) + ordered[hi] * frac)


def _download_one_chunk(
    session: requests.Session,
    base_url: str,
    job_id: int,
    chunk_idx: int,
    *,
    quality: str,
    accept_encoding: str,
    timeout: float,
) -> dict[str, Any]:
    url = f"{base_url}/api/jobs/{job_id}/data"
    params = {
        "type": "chunk",
        "quality": quality,
        "index": chunk_idx,
    }
    headers = {"Accept-Encoding": accept_encoding}

    t0 = time.perf_counter()
    resp = session.get(url, params=params, headers=headers, stream=True, timeout=timeout)
    try:
        t_headers = time.perf_counter()
        _expect_status(resp, {200}, f"GET job {job_id} chunk {chunk_idx}")
        raw_body = resp.raw.read(decode_content=False)
        t1 = time.perf_counter()

        content_encoding = resp.headers.get("Content-Encoding") or "identity"
        content_type = resp.headers.get("Content-Type") or ""
        content_length_hdr = resp.headers.get("Content-Length")
        x_chunk_size_hdr = resp.headers.get("X-Chunk-Size")
    finally:
        resp.close()

    wire_bytes = len(raw_body)
    if x_chunk_size_hdr and x_chunk_size_hdr.isdigit():
        decoded_bytes = int(x_chunk_size_hdr)
    elif "gzip" in content_encoding.lower():
        decoded_bytes = len(gzip.decompress(raw_body))
    else:
        decoded_bytes = wire_bytes

    return {
        "chunk_index": chunk_idx,
        "elapsed_ms": (t1 - t0) * 1000.0,
        "ttfb_ms": (t_headers - t0) * 1000.0,
        "body_bytes": wire_bytes,
        "decoded_bytes": decoded_bytes,
        "content_encoding": content_encoding,
        "content_type": content_type,
        "content_length_header": int(content_length_hdr)
        if content_length_hdr and content_length_hdr.isdigit()
        else None,
    }


def run_benchmark(args: argparse.Namespace) -> dict[str, Any]:
    base_url = args.url.rstrip("/")
    session = build_authenticated_session(base_url, timeout=args.timeout)

    job_url = f"{base_url}/api/jobs/{args.job_id}"
    job_resp = session.get(job_url, timeout=args.timeout)
    _expect_status(job_resp, {200}, f"GET {job_url}")
    job = job_resp.json()

    frame_count = int(job.get("frame_count") or 0)
    chunk_size = int(job.get("data_chunk_size") or 0)
    if frame_count <= 0 or chunk_size <= 0:
        raise RuntimeError(
            f"Job #{args.job_id} has invalid frame_count={frame_count} or chunk_size={chunk_size}"
        )

    total_chunks = math.ceil(frame_count / chunk_size)
    chunk_indices = list(range(min(total_chunks, max(1, args.chunks))))

    # Unmeasured warmup passes to populate media cache / keep-alive pool unless warmup=0
    for _ in range(max(0, args.warmup)):
        for idx in chunk_indices:
            _download_one_chunk(
                session,
                base_url,
                args.job_id,
                idx,
                quality=args.quality,
                accept_encoding=args.accept_encoding,
                timeout=args.timeout,
            )

    samples: list[dict[str, Any]] = []
    t_all = time.perf_counter()
    for _ in range(max(1, args.repeats)):
        for idx in chunk_indices:
            samples.append(
                _download_one_chunk(
                    session,
                    base_url,
                    args.job_id,
                    idx,
                    quality=args.quality,
                    accept_encoding=args.accept_encoding,
                    timeout=args.timeout,
                )
            )
    total_elapsed_ms = round((time.perf_counter() - t_all) * 1000.0, 2)

    elapsed_list = [s["elapsed_ms"] for s in samples]
    ttfb_list = [s["ttfb_ms"] for s in samples]
    wire_sizes = [float(s["body_bytes"]) for s in samples]
    decoded_sizes = [float(s["decoded_bytes"]) for s in samples]
    encoding_counts = dict(Counter(s["content_encoding"] for s in samples))
    content_type_counts = dict(Counter(s["content_type"] for s in samples))

    by_chunk: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for sample in samples:
        by_chunk[sample["chunk_index"]].append(sample)

    per_chunk = []
    for idx in chunk_indices:
        chunk_samples = by_chunk[idx]
        c_elapsed = [s["elapsed_ms"] for s in chunk_samples]
        c_wire = [float(s["body_bytes"]) for s in chunk_samples]
        c_dec = [float(s["decoded_bytes"]) for s in chunk_samples]
        per_chunk.append(
            {
                "chunk_index": idx,
                "n": len(chunk_samples),
                "p50_ms": round(percentile(c_elapsed, 50.0), 3),
                "p95_ms": round(percentile(c_elapsed, 95.0), 3),
                "body_bytes": int(round(percentile(c_wire, 50.0))),
                "decoded_bytes": int(round(percentile(c_dec, 50.0))),
                "content_encodings": dict(Counter(s["content_encoding"] for s in chunk_samples)),
                "content_types": dict(Counter(s["content_type"] for s in chunk_samples)),
            }
        )

    return {
        "url": base_url,
        "job": {
            "id": int(job["id"]),
            "task_id": int(job["task_id"]),
            "frame_count": frame_count,
            "start_frame": int(job["start_frame"]),
            "stop_frame": int(job["stop_frame"]),
            "data_chunk_size": chunk_size,
            "total_chunks": total_chunks,
            "compressed_chunk_type": job.get("data_compressed_chunk_type"),
            "original_chunk_type": job.get("data_original_chunk_type"),
        },
        "quality": args.quality,
        "accept_encoding_sent": args.accept_encoding,
        "chunks_tested": chunk_indices,
        "warmup_repeats": args.warmup,
        "measured_repeats": args.repeats,
        "elapsed_ms": total_elapsed_ms,
        "summary": {
            "n": len(samples),
            "p50_ms": round(percentile(elapsed_list, 50.0), 3),
            "p95_ms": round(percentile(elapsed_list, 95.0), 3),
            "mean_ms": round(sum(elapsed_list) / len(elapsed_list), 3),
            "min_ms": round(min(elapsed_list), 3),
            "max_ms": round(max(elapsed_list), 3),
            "ttfb_p50_ms": round(percentile(ttfb_list, 50.0), 3),
            "ttfb_p95_ms": round(percentile(ttfb_list, 95.0), 3),
            "body_bytes": {
                "min": int(min(wire_sizes)),
                "median": int(round(percentile(wire_sizes, 50.0))),
                "max": int(max(wire_sizes)),
                "mean": round(sum(wire_sizes) / len(wire_sizes), 1),
                "total": int(sum(wire_sizes)),
            },
            "decoded_bytes": {
                "min": int(min(decoded_sizes)),
                "median": int(round(percentile(decoded_sizes, 50.0))),
                "max": int(max(decoded_sizes)),
                "total": int(sum(decoded_sizes)),
            },
            "content_encodings": encoding_counts,
            "content_types": content_type_counts,
        },
        "per_chunk": per_chunk,
    }


def _format_human(report: dict[str, Any]) -> str:
    job = report["job"]
    s = report["summary"]
    b = s["body_bytes"]
    d = s["decoded_bytes"]
    lines = [
        f"Job #{job['id']} (task #{job['task_id']}) | frames={job['frame_count']} "
        f"chunk_size={job['data_chunk_size']} total_chunks={job['total_chunks']} "
        f"chunk_types=({job['compressed_chunk_type']}/{job['original_chunk_type']})",
        f"Tested chunks={report['chunks_tested']} quality={report['quality']} "
        f"accept-encoding={report['accept_encoding_sent']!r} "
        f"warmup={report['warmup_repeats']} repeats={report['measured_repeats']} "
        f"n={s['n']} total_time={report['elapsed_ms']:.1f} ms",
        "",
        f"Download latency : p50={s['p50_ms']:.3f} ms  p95={s['p95_ms']:.3f} ms  "
        f"mean={s['mean_ms']:.3f} ms  min={s['min_ms']:.3f} ms  max={s['max_ms']:.3f} ms",
        f"TTFB (headers)   : p50={s['ttfb_p50_ms']:.3f} ms  p95={s['ttfb_p95_ms']:.3f} ms",
        f"Wire body size   : median={b['median']} B  min={b['min']} B  max={b['max']} B  "
        f"total={b['total'] / (1024.0 * 1024.0):.2f} MB",
        f"Decoded size     : median={d['median']} B  min={d['min']} B  max={d['max']} B",
        f"Content-Encoding : {s['content_encodings']}",
        f"Content-Type     : {s['content_types']}",
        "",
        f"{'Chunk':>5} {'n':>4} {'p50(ms)':>10} {'p95(ms)':>10} {'wire(B)':>11} {'decoded(B)':>12}  Encoding",
        "-" * 74,
    ]
    for item in report["per_chunk"]:
        enc_str = ",".join(f"{k}:{v}" for k, v in item["content_encodings"].items())
        lines.append(
            f"{item['chunk_index']:>5} {item['n']:>4} {item['p50_ms']:>10.3f} {item['p95_ms']:>10.3f} "
            f"{item['body_bytes']:>11} {item['decoded_bytes']:>12}  {enc_str}"
        )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Benchmark HTTP chunk download latency, wire body size, and Content-Encoding."
    )
    parser.add_argument(
        "--url",
        default=os.environ.get("CVAT_URL", DEFAULT_URL),
        help=f"CVAT public base URL (default: $CVAT_URL or {DEFAULT_URL}).",
    )
    parser.add_argument(
        "--job-id",
        type=int,
        required=True,
        help="CVAT Job ID to benchmark.",
    )
    parser.add_argument(
        "--quality",
        choices=["compressed", "original"],
        default=DEFAULT_QUALITY,
        help=f"Chunk quality parameter (default: {DEFAULT_QUALITY}, matching editor).",
    )
    parser.add_argument(
        "--chunks",
        type=int,
        default=DEFAULT_CHUNKS,
        help=f"Number of chunks from index 0 to sample (default: {DEFAULT_CHUNKS}).",
    )
    parser.add_argument(
        "--repeats",
        type=int,
        default=DEFAULT_REPEATS,
        help=f"Measured download repeats per chunk (default: {DEFAULT_REPEATS}).",
    )
    parser.add_argument(
        "--warmup",
        type=int,
        default=DEFAULT_WARMUP,
        help=f"Warmup passes before timing (default: {DEFAULT_WARMUP}; use 0 for cold).",
    )
    parser.add_argument(
        "--accept-encoding",
        default=DEFAULT_ACCEPT_ENCODING,
        help=f"Accept-Encoding header to send (default: {DEFAULT_ACCEPT_ENCODING!r}; use 'identity' to bypass gzip).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        help=f"HTTP request timeout in seconds (default: {DEFAULT_TIMEOUT}).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print structured JSON output.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    report = run_benchmark(args)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(_format_human(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
