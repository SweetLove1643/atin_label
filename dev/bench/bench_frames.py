#!/usr/bin/env python3
"""Benchmark server-side frame extraction, encoding, and base64 stages.

What this script measures:
    Runs inside the CVAT server environment (standalone Django setup or via
    ``python3 manage.py shell``) for a single ``task_id`` over ``N`` frames
    (default 40), timing each stage independently per frame and reporting
    ``n``, ``median_ms`` (p50), ``p95_ms``, ``mean_ms``, ``min_ms``, ``max_ms``:

      1. ``current_get_image``: Current auto-annotation path in
         ``cvat/apps/lambda_manager/views.py`` (``LambdaFunction._get_image``),
         which constructs a fresh ``TaskFrameProvider`` on every frame, losing
         chunk cache and returning base64-encoded image bytes (PNG for video
         chunks, original bytes for image chunks).
      2. ``reused_provider_buffer``: Calling ``TaskFrameProvider.get_frame(...,
         out_type=FrameOutputType.BUFFER)`` on a single reused provider instance
         across all sampled frames.
      3. ``base64_buffer``: Base64-encoding the buffer returned by step 2.
      4. ``reused_provider_numpy``: Calling ``TaskFrameProvider.get_frame(...,
         out_type=FrameOutputType.NUMPY_ARRAY)`` on a single reused provider
         instance (isolates chunk decode from PNG re-encoding on video tasks).
      5. ``encode_png``: Encoding the BGR numpy array with ``cv2.imencode('.PNG')``
         (matching ``IFrameProvider._av_frame_to_png_bytes``).
      6. ``encode_jpeg_q95``: Encoding the BGR numpy array with
         ``cv2.imencode('.jpg', ..., [IMWRITE_JPEG_QUALITY, 95])``.
      7. ``base64_png``: Base64-encoding the PNG bytes from step 5.
      8. ``base64_jpeg_q95``: Base64-encoding the JPEG q95 bytes from step 6.

    Intended to quantify hypotheses A1 (per-frame ``TaskFrameProvider`` loss of
    chunk reader state), A2 (PNG vs JPEG q95 encoding), and A3 (base64 overhead)
    from ``docs/00-review.md``.
"""

from __future__ import annotations

import argparse
import base64
import json
import math
import os
import sys
import time
from pathlib import Path
from typing import Any

DEFAULT_FRAMES = 40
DEFAULT_START_FRAME = 0
DEFAULT_QUALITY = "original"


def _find_repo_root() -> Path:
    file_path = globals().get("__file__")
    if file_path:
        resolved = Path(file_path).resolve()
        # Expected at <repo>/dev/bench/bench_frames.py
        if resolved.parent.name == "bench" and resolved.parent.parent.name == "dev":
            return resolved.parents[2]
        return resolved.parent

    cwd = Path.cwd().resolve()
    for candidate in (cwd, *cwd.parents):
        if (candidate / "manage.py").is_file() and (candidate / "cvat").is_dir():
            return candidate
    return cwd


def setup_django() -> None:
    """Configure Django once when run as a standalone script."""
    repo_root = _find_repo_root()
    repo_str = str(repo_root)
    if repo_str not in sys.path:
        sys.path.insert(0, repo_str)

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "cvat.settings.production")

    import django
    from django.conf import settings

    if not settings.configured:
        django.setup()
    else:
        # Ensure apps are populated if settings were configured without django.setup()
        from django.apps import apps

        if not apps.ready:
            django.setup()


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


def summarize_timings(
    samples_ms: list[float], byte_sizes: list[int] | None = None
) -> dict[str, Any]:
    n = len(samples_ms)
    if n == 0:
        summary: dict[str, Any] = {
            "n": 0,
            "median_ms": 0.0,
            "p95_ms": 0.0,
            "mean_ms": 0.0,
            "min_ms": 0.0,
            "max_ms": 0.0,
        }
    else:
        summary = {
            "n": n,
            "median_ms": round(percentile(samples_ms, 50.0), 3),
            "p95_ms": round(percentile(samples_ms, 95.0), 3),
            "mean_ms": round(sum(samples_ms) / n, 3),
            "min_ms": round(min(samples_ms), 3),
            "max_ms": round(max(samples_ms), 3),
        }
    if byte_sizes:
        summary["median_bytes"] = int(round(percentile([float(x) for x in byte_sizes], 50.0)))
    return summary


def run_benchmark(
    task_id: int,
    *,
    frames: int = DEFAULT_FRAMES,
    start_frame: int = DEFAULT_START_FRAME,
    quality: str = DEFAULT_QUALITY,
) -> dict[str, Any]:
    setup_django()

    import cv2

    from cvat.apps.engine.media_io.frame_provider import FrameOutputType, TaskFrameProvider
    from cvat.apps.engine.models import FrameQuality, Task
    from cvat.apps.lambda_manager.views import LambdaFunction

    t_bench_start = time.perf_counter()
    db_task = Task.objects.select_related("data").get(pk=task_id)
    if not db_task.data or not db_task.data.size:
        raise RuntimeError(f"Task #{task_id} has no media data initialized.")

    frame_quality = (
        FrameQuality.ORIGINAL if quality == "original" else FrameQuality.COMPRESSED
    )
    deleted = set(db_task.data.deleted_frames or ())
    task_size = int(db_task.data.size)

    frame_indices: list[int] = []
    for idx in range(max(0, start_frame), task_size):
        if idx not in deleted:
            frame_indices.append(idx)
            if len(frame_indices) >= frames:
                break

    if not frame_indices:
        raise RuntimeError(
            f"No non-deleted frames available for task #{task_id} starting at {start_frame} "
            f"(size={task_size})."
        )

    # 1. Current auto-annotation path: LambdaFunction._get_image (new TaskFrameProvider per frame)
    current_get_image_ms: list[float] = []
    current_get_image_bytes: list[int] = []
    for frame in frame_indices:
        t0 = time.perf_counter()
        if frame_quality == FrameQuality.ORIGINAL:
            encoded_str = LambdaFunction._get_image(None, db_task, frame)
        else:
            fp = TaskFrameProvider(db_task)
            img_data = fp.get_frame(frame, quality=frame_quality)
            encoded_str = base64.b64encode(img_data.data.getvalue()).decode("utf-8")
        t1 = time.perf_counter()
        current_get_image_ms.append((t1 - t0) * 1000.0)
        current_get_image_bytes.append(len(encoded_str))

    # 2. Reused single TaskFrameProvider (BUFFER) + base64
    reused_buffer_ms: list[float] = []
    reused_buffer_bytes: list[int] = []
    base64_buffer_ms: list[float] = []
    base64_buffer_bytes: list[int] = []

    provider_buf = TaskFrameProvider(db_task)
    try:
        for frame in frame_indices:
            t0 = time.perf_counter()
            frame_data = provider_buf.get_frame(
                frame, quality=frame_quality, out_type=FrameOutputType.BUFFER
            )
            raw_bytes = frame_data.data.getvalue()
            t1 = time.perf_counter()
            reused_buffer_ms.append((t1 - t0) * 1000.0)
            reused_buffer_bytes.append(len(raw_bytes))

            b0 = time.perf_counter()
            b64_buf = base64.b64encode(raw_bytes).decode("utf-8")
            b1 = time.perf_counter()
            base64_buffer_ms.append((b1 - b0) * 1000.0)
            base64_buffer_bytes.append(len(b64_buf))
    finally:
        provider_buf.unload()

    # 3. Reused single TaskFrameProvider (NUMPY_ARRAY) + PNG + JPEG q95 + base64
    reused_numpy_ms: list[float] = []
    encode_png_ms: list[float] = []
    encode_png_bytes: list[int] = []
    encode_jpeg_ms: list[float] = []
    encode_jpeg_bytes: list[int] = []
    base64_png_ms: list[float] = []
    base64_png_bytes: list[int] = []
    base64_jpeg_ms: list[float] = []
    base64_jpeg_bytes: list[int] = []

    provider_np = TaskFrameProvider(db_task)
    try:
        for frame in frame_indices:
            t0 = time.perf_counter()
            bgr = provider_np.get_frame(
                frame, quality=frame_quality, out_type=FrameOutputType.NUMPY_ARRAY
            ).data
            t1 = time.perf_counter()
            reused_numpy_ms.append((t1 - t0) * 1000.0)

            p0 = time.perf_counter()
            ok, png_arr = cv2.imencode(".PNG", bgr)
            if not ok:
                raise RuntimeError(f"cv2.imencode('.PNG') failed on frame {frame}")
            png_bytes = png_arr.tobytes()
            p1 = time.perf_counter()
            encode_png_ms.append((p1 - p0) * 1000.0)
            encode_png_bytes.append(len(png_bytes))

            j0 = time.perf_counter()
            ok, jpg_arr = cv2.imencode(".jpg", bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 95])
            if not ok:
                raise RuntimeError(f"cv2.imencode('.jpg') failed on frame {frame}")
            jpg_bytes = jpg_arr.tobytes()
            j1 = time.perf_counter()
            encode_jpeg_ms.append((j1 - j0) * 1000.0)
            encode_jpeg_bytes.append(len(jpg_bytes))

            bp0 = time.perf_counter()
            b64_png = base64.b64encode(png_bytes).decode("utf-8")
            bp1 = time.perf_counter()
            base64_png_ms.append((bp1 - bp0) * 1000.0)
            base64_png_bytes.append(len(b64_png))

            bj0 = time.perf_counter()
            b64_jpg = base64.b64encode(jpg_bytes).decode("utf-8")
            bj1 = time.perf_counter()
            base64_jpeg_ms.append((bj1 - bj0) * 1000.0)
            base64_jpeg_bytes.append(len(b64_jpg))
    finally:
        provider_np.unload()

    total_elapsed_ms = round((time.perf_counter() - t_bench_start) * 1000.0, 2)

    steps = {
        "current_get_image": summarize_timings(current_get_image_ms, current_get_image_bytes),
        "reused_provider_buffer": summarize_timings(reused_buffer_ms, reused_buffer_bytes),
        "base64_buffer": summarize_timings(base64_buffer_ms, base64_buffer_bytes),
        "reused_provider_numpy": summarize_timings(reused_numpy_ms),
        "encode_png": summarize_timings(encode_png_ms, encode_png_bytes),
        "encode_jpeg_q95": summarize_timings(encode_jpeg_ms, encode_jpeg_bytes),
        "base64_png": summarize_timings(base64_png_ms, base64_png_bytes),
        "base64_jpeg_q95": summarize_timings(base64_jpeg_ms, base64_jpeg_bytes),
    }

    return {
        "task": {
            "id": db_task.id,
            "name": db_task.name,
            "mode": str(db_task.mode),
            "media_type": str(db_task.media_type),
            "size": task_size,
            "chunk_size": int(db_task.data.chunk_size),
            "original_chunk_type": str(db_task.data.original_chunk_type),
            "compressed_chunk_type": str(db_task.data.compressed_chunk_type),
            "storage_method": str(db_task.data.storage_method),
        },
        "quality": quality,
        "frames_sampled": len(frame_indices),
        "frame_indices": [frame_indices[0], frame_indices[-1]],
        "elapsed_ms": total_elapsed_ms,
        "steps": steps,
    }


def _format_human(report: dict[str, Any]) -> str:
    task = report["task"]
    lines = [
        f"Task #{task['id']} ({task['name']}) | mode={task['mode']} "
        f"chunk_size={task['chunk_size']} orig_chunk={task['original_chunk_type']} "
        f"comp_chunk={task['compressed_chunk_type']} storage={task['storage_method']}",
        f"Sampled {report['frames_sampled']} frames "
        f"(range {report['frame_indices'][0]}..{report['frame_indices'][1]}, quality={report['quality']}) "
        f"in {report['elapsed_ms']:.1f} ms",
        "",
        f"{'Step':<26} {'n':>4} {'median(ms)':>11} {'p95(ms)':>10} {'mean(ms)':>10} {'med bytes':>11}",
        "-" * 78,
    ]
    for step_name, stats in report["steps"].items():
        med_bytes = str(stats["median_bytes"]) if "median_bytes" in stats else "-"
        lines.append(
            f"{step_name:<26} {stats['n']:>4} "
            f"{stats['median_ms']:>11.3f} {stats['p95_ms']:>10.3f} "
            f"{stats['mean_ms']:>10.3f} {med_bytes:>11}"
        )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Benchmark CVAT server frame extraction, PNG/JPEG q95 encoding, and base64 stages."
    )
    parser.add_argument(
        "--task-id",
        type=int,
        default=int(os.environ["BENCH_TASK_ID"]) if "BENCH_TASK_ID" in os.environ else None,
        required="BENCH_TASK_ID" not in os.environ,
        help="CVAT Task ID to benchmark (or set BENCH_TASK_ID).",
    )
    parser.add_argument(
        "--frames",
        type=int,
        default=int(os.environ.get("BENCH_FRAMES", DEFAULT_FRAMES)),
        help=f"Number of frames to sample (default: {DEFAULT_FRAMES}, or BENCH_FRAMES).",
    )
    parser.add_argument(
        "--start-frame",
        type=int,
        default=int(os.environ.get("BENCH_START_FRAME", DEFAULT_START_FRAME)),
        help=f"Starting relative frame index (default: {DEFAULT_START_FRAME}, or BENCH_START_FRAME).",
    )
    parser.add_argument(
        "--quality",
        choices=["original", "compressed"],
        default=os.environ.get("BENCH_QUALITY", DEFAULT_QUALITY),
        help=f"Frame quality to fetch (default: {DEFAULT_QUALITY}, matching _get_image).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        default=os.environ.get("BENCH_JSON", "") in ("1", "true", "TRUE", "yes"),
        help="Print structured JSON output (or set BENCH_JSON=1).",
    )
    return parser


def _argv_from_env() -> list[str]:
    argv: list[str] = []
    if "BENCH_TASK_ID" in os.environ:
        argv.extend(["--task-id", os.environ["BENCH_TASK_ID"]])
    if "BENCH_FRAMES" in os.environ:
        argv.extend(["--frames", os.environ["BENCH_FRAMES"]])
    if "BENCH_START_FRAME" in os.environ:
        argv.extend(["--start-frame", os.environ["BENCH_START_FRAME"]])
    if "BENCH_QUALITY" in os.environ:
        argv.extend(["--quality", os.environ["BENCH_QUALITY"]])
    if os.environ.get("BENCH_JSON", "") in ("1", "true", "TRUE", "yes"):
        argv.append("--json")
    return argv


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.task_id is None:
        parser.error("--task-id or BENCH_TASK_ID is required")

    report = run_benchmark(
        args.task_id,
        frames=args.frames,
        start_frame=args.start_frame,
        quality=args.quality,
    )
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(_format_human(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
elif globals().get("__name__") == "django.core.management.commands.shell":
    main(_argv_from_env())
