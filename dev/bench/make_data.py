#!/usr/bin/env python3
"""Generate deterministic synthetic benchmark datasets (T1-T4) for CVAT.

What this script measures and produces:
    Generates reproducible 1080p synthetic datasets matching ``docs/01-nen-tang.md``
    section 0.4 and measures per-task synthesis/encoding wall time (``elapsed_ms``),
    frame counts, and output file byte sizes:
      - T1: 200 JPEG images (1920x1080) for image auto-annotation benchmarks.
      - T2: 200-frame MP4 video (1920x1080, 25 fps) for video auto-annotation
        and video-chunk frame extraction benchmarks.
      - T3: 50 JPEG images (1920x1080) for high-density canvas benchmarks
        (populated with 300 boxes/frame by ``setup_tasks.py``).
      - T4: 1000 JPEG images (1920x1080) for multi-job frame switching and
        parallel processing benchmarks.

    Under ``--quick``, reduced frame counts (T1=8, T2=16, T3=4, T4=16) are
    generated at full 1920x1080 resolution so photo-like compression behavior
    is exercised in seconds.

    Images contain multi-scale natural-like gradients, sharp edges, moving
    foreground objects, and sensor grain rather than flat solid colors so PNG,
    JPEG, and H.264/MPEG-4 encoding costs match realistic camera footage.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

DEFAULT_SEED = 20260401
DEFAULT_WIDTH = 1920
DEFAULT_HEIGHT = 1080
DEFAULT_JPEG_QUALITY = 92
DEFAULT_FPS = 25

FULL_COUNTS: dict[str, int] = {
    "T1": 200,
    "T2": 200,
    "T3": 50,
    "T4": 1000,
}

QUICK_COUNTS: dict[str, int] = {
    "T1": 8,
    "T2": 16,
    "T3": 4,
    "T4": 16,
}

TASK_KINDS: dict[str, str] = {
    "T1": "images",
    "T2": "video",
    "T3": "images",
    "T4": "images",
}


@dataclass(frozen=True)
class ForegroundObject:
    x0: float
    y0: float
    w: float
    h: float
    vx: float
    vy: float
    fill: tuple[int, int, int]
    accent: tuple[int, int, int]
    border: tuple[int, int, int]
    shape: str  # "rect" or "ellipse"
    stripes: int


def derive_seed(*parts: object) -> int:
    """Derive a deterministic 64-bit integer seed from arbitrary parts."""
    h = hashlib.blake2b(digest_size=8)
    for part in parts:
        h.update(str(part).encode("utf-8"))
        h.update(b"\x00")
    return int.from_bytes(h.digest(), "little")


class SceneGenerator:
    """Fast, deterministic, photo-like 1080p frame synthesizer."""

    def __init__(self, seed: int, task_name: str, width: int, height: int) -> None:
        self.seed = seed
        self.task_name = task_name
        self.width = width
        self.height = height
        self.pad_x = 256
        self.pad_y = 256
        self.grain_pad = 128

        task_seed = derive_seed(seed, task_name, width, height)
        rng = np.random.default_rng(task_seed)

        self._base_canvas = self._build_base_canvas(rng)
        self._grain_tile = self._build_grain_tile(rng)
        self._objects = self._build_objects(rng)
        self._font = ImageFont.load_default()

    def _build_base_canvas(self, rng: np.random.Generator) -> np.ndarray:
        canvas_w = self.width + self.pad_x
        canvas_h = self.height + self.pad_y

        # Vertical outdoor/street sky-horizon-ground gradient shifted slightly down
        # so adding positive uint8 sensor grain [0, 20] stays strictly in [0, 255].
        y = np.linspace(0.0, 1.0, canvas_h, dtype=np.float32)[:, None, None]
        sky_top = np.array([[[88.0, 128.0, 178.0]]], dtype=np.float32)
        horizon = np.array([[[152.0, 162.0, 155.0]]], dtype=np.float32)
        ground_bot = np.array([[[62.0, 70.0, 64.0]]], dtype=np.float32)

        horizon_y = 0.44
        upper_t = np.clip(y / horizon_y, 0.0, 1.0)
        lower_t = np.clip((y - horizon_y) / (1.0 - horizon_y), 0.0, 1.0)
        grad = np.where(
            y <= horizon_y,
            sky_top * (1.0 - upper_t) + horizon * upper_t,
            horizon * (1.0 - lower_t) + ground_bot * lower_t,
        )
        canvas = np.broadcast_to(grad, (canvas_h, canvas_w, 3)).copy()

        # Subtle horizontal vignette / lighting slope
        x = np.linspace(-1.0, 1.0, canvas_w, dtype=np.float32)[None, :, None]
        canvas += (x * rng.uniform(-12.0, 12.0)) + ((x * x) * -10.0)

        # 4 octaves of multi-scale bicubic-upsampled color noise (mimics natural 1/f detail)
        octaves = [
            (max(4, round(12 * canvas_w / 1920)), max(4, round(8 * canvas_h / 1080)), 0.34),
            (max(8, round(48 * canvas_w / 1920)), max(6, round(27 * canvas_h / 1080)), 0.24),
            (max(16, round(192 * canvas_w / 1920)), max(12, round(108 * canvas_h / 1080)), 0.16),
            (max(32, round(640 * canvas_w / 1920)), max(24, round(360 * canvas_h / 1080)), 0.11),
        ]
        for ow, oh, weight in octaves:
            patch = rng.integers(0, 256, size=(oh, ow, 3), dtype=np.uint8)
            upsampled = Image.fromarray(patch, mode="RGB").resize(
                (canvas_w, canvas_h), Image.Resampling.BICUBIC
            )
            arr = np.asarray(upsampled, dtype=np.float32) - 127.5
            canvas += arr * weight

        base_u8 = np.clip(canvas, 0.0, 235.0).astype(np.uint8)
        base_img = Image.fromarray(base_u8, mode="RGB")
        draw = ImageDraw.Draw(base_img)

        # Draw crisp architectural, road-marking, and foliage-like structures
        horizon_px = int(canvas_h * horizon_y)
        draw.line([(0, horizon_px), (canvas_w, horizon_px)], fill=(95, 102, 96), width=2)

        num_structures = 26
        for idx in range(num_structures):
            sx = int(rng.integers(20, max(21, canvas_w - 180)))
            sw = int(rng.integers(55, 190))
            sh = int(rng.integers(90, max(91, horizon_px // 2 + 120)))
            sy = max(10, horizon_px - sh + int(rng.integers(-10, 30)))
            tone = int(rng.integers(55, 175))
            color = (
                max(0, min(225, tone + int(rng.integers(-18, 19)))),
                max(0, min(225, tone + int(rng.integers(-18, 19)))),
                max(0, min(225, tone + int(rng.integers(-18, 19)))),
            )
            outline = (max(0, color[0] - 28), max(0, color[1] - 28), max(0, color[2] - 28))
            draw.rectangle([sx, sy, sx + sw, sy + sh], fill=color, outline=outline, width=2)

            # Fine window / panel grid inside structures for high-frequency edges
            if idx % 2 == 0 and sw > 60 and sh > 80:
                win_c = (min(230, color[0] + 45), min(230, color[1] + 50), min(230, color[2] + 58))
                for wy in range(sy + 12, sy + sh - 16, 22):
                    for wx in range(sx + 10, sx + sw - 16, 20):
                        draw.rectangle([wx, wy, wx + 11, wy + 12], fill=win_c)

        # Perspective road / pavement lines and fine ground texture strokes
        cx = canvas_w // 2
        for dx in (-420, -210, 0, 210, 420):
            draw.line(
                [(cx + dx // 4, horizon_px), (cx + dx * 2, canvas_h)],
                fill=(185, 185, 170),
                width=3,
            )
        for _ in range(180):
            lx0 = int(rng.integers(0, canvas_w))
            ly0 = int(rng.integers(horizon_px, canvas_h))
            lx1 = min(canvas_w - 1, max(0, lx0 + int(rng.integers(-90, 91))))
            ly1 = min(canvas_h - 1, max(horizon_px, ly0 + int(rng.integers(-18, 25))))
            c_val = int(rng.integers(40, 150))
            draw.line([(lx0, ly0), (lx1, ly1)], fill=(c_val, c_val + 4, c_val - 2), width=1)

        final_u8 = np.clip(np.asarray(base_img, dtype=np.uint8), 0, 235)
        return np.ascontiguousarray(final_u8)

    def _build_grain_tile(self, rng: np.random.Generator) -> np.ndarray:
        gh = self.height + self.grain_pad
        gw = self.width + self.grain_pad
        # Triangular-distributed sensor grain in [0, 20] (uint8 safe with base <= 235)
        a = rng.integers(0, 11, size=(gh, gw, 3), dtype=np.uint8)
        b = rng.integers(0, 11, size=(gh, gw, 3), dtype=np.uint8)
        return np.ascontiguousarray(a + b)

    def _build_objects(self, rng: np.random.Generator) -> list[ForegroundObject]:
        count = 18
        objs: list[ForegroundObject] = []
        for idx in range(count):
            w = float(rng.integers(44, 170))
            h = float(rng.integers(40, 150))
            x0 = float(rng.integers(30, max(31, self.width - int(w) - 30)))
            y0 = float(rng.integers(max(40, int(self.height * 0.25)), max(41, self.height - int(h) - 30)))
            speed_scale = 1.0 if self.task_name == "T2" else 1.5
            vx = float(rng.uniform(-7.5, 7.5) * speed_scale)
            vy = float(rng.uniform(-2.5, 2.5) * speed_scale)
            if abs(vx) < 1.2:
                vx = 2.4 if idx % 2 == 0 else -2.4
            fill = (
                int(rng.integers(45, 220)),
                int(rng.integers(45, 220)),
                int(rng.integers(45, 220)),
            )
            accent = (
                (fill[0] + 95) % 230 + 20,
                (fill[1] + 70) % 230 + 20,
                (fill[2] + 110) % 230 + 20,
            )
            border = (max(0, fill[0] - 50), max(0, fill[1] - 50), max(0, fill[2] - 50))
            shape = "rect" if idx % 3 != 0 else "ellipse"
            stripes = int(rng.integers(2, 5))
            objs.append(
                ForegroundObject(
                    x0=x0,
                    y0=y0,
                    w=w,
                    h=h,
                    vx=vx,
                    vy=vy,
                    fill=fill,
                    accent=accent,
                    border=border,
                    shape=shape,
                    stripes=stripes,
                )
            )
        return objs

    def render_image(self, frame_idx: int) -> Image.Image:
        """Render one deterministic RGB PIL Image at ``(self.width, self.height)``."""
        frame_seed = derive_seed(self.seed, self.task_name, frame_idx)
        frng = np.random.default_rng(frame_seed)

        if self.task_name == "T2":
            # Smooth camera pan across the oversized base canvas for realistic video P-frames
            ox = (frame_idx * 2) % (self.pad_x + 1)
            oy = int((frame_idx * 0.7)) % (self.pad_y + 1)
            nx = (frame_idx * 7) % (self.grain_pad + 1)
            ny = (frame_idx * 5) % (self.grain_pad + 1)
        else:
            ox = int(frng.integers(0, self.pad_x + 1))
            oy = int(frng.integers(0, self.pad_y + 1))
            nx = int(frng.integers(0, self.grain_pad + 1))
            ny = int(frng.integers(0, self.grain_pad + 1))

        base_crop = self._base_canvas[oy : oy + self.height, ox : ox + self.width]
        grain_crop = self._grain_tile[ny : ny + self.height, nx : nx + self.width]

        # Pure uint8 addition: base <= 235 and grain <= 20, guaranteed <= 255
        frame_arr = base_crop + grain_crop
        img = Image.fromarray(frame_arr, mode="RGB")
        draw = ImageDraw.Draw(img)

        max_x = max(1.0, float(self.width - 10))
        max_y = max(1.0, float(self.height - 10))
        for idx, obj in enumerate(self._objects):
            span_x = max(20.0, max_x - obj.w)
            span_y = max(20.0, max_y - obj.h)
            raw_x = obj.x0 + obj.vx * frame_idx
            raw_y = obj.y0 + obj.vy * frame_idx
            # Reflect smoothly inside frame bounds
            px = raw_x % (2.0 * span_x)
            if px > span_x:
                px = 2.0 * span_x - px
            py = raw_y % (2.0 * span_y)
            if py > span_y:
                py = 2.0 * span_y - py

            x1, y1 = int(px), int(py)
            x2, y2 = int(px + obj.w), int(py + obj.h)

            if obj.shape == "rect":
                draw.rectangle([x1, y1, x2, y2], fill=obj.fill, outline=obj.border, width=3)
                # Interior stripes and wheel/detail cutouts for sharp intra-object texture
                step = max(8, (y2 - y1) // (obj.stripes + 1))
                for s in range(1, obj.stripes + 1):
                    sy = y1 + s * step
                    if sy + 4 < y2:
                        draw.rectangle(
                            [x1 + 6, sy, x2 - 6, min(y2 - 4, sy + 4)],
                            fill=obj.accent,
                        )
            else:
                draw.ellipse([x1, y1, x2, y2], fill=obj.fill, outline=obj.border, width=3)
                cx = (x1 + x2) // 2
                cy = (y1 + y2) // 2
                rx = max(4, (x2 - x1) // 4)
                ry = max(4, (y2 - y1) // 4)
                draw.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=obj.accent)

            if idx < 6:
                draw.text((x1 + 6, y1 + 4), f"obj-{idx}", fill=(245, 245, 245), font=self._font)

        # Deterministic timestamp / frame HUD bar
        draw.rectangle([16, 16, 360, 44], fill=(24, 28, 34), outline=(210, 215, 220), width=1)
        draw.text(
            (26, 24),
            f"{self.task_name} frame={frame_idx:04d} seed={self.seed}",
            fill=(242, 246, 250),
            font=self._font,
        )
        return img


def _clean_task_dir(task_dir: Path, kind: str) -> None:
    task_dir.mkdir(parents=True, exist_ok=True)
    if kind == "images":
        for existing in task_dir.glob("frame_*.jpg"):
            existing.unlink()
    else:
        for existing in task_dir.glob("*.mp4"):
            existing.unlink()


def generate_images_task(
    task_name: str,
    count: int,
    out_dir: Path,
    *,
    seed: int,
    width: int,
    height: int,
    jpeg_quality: int,
    workers: int,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    task_dir = out_dir / task_name
    _clean_task_dir(task_dir, "images")

    gen = SceneGenerator(seed=seed, task_name=task_name, width=width, height=height)

    def _write_one(frame_idx: int) -> int:
        img = gen.render_image(frame_idx)
        dst = task_dir / f"frame_{frame_idx:04d}.jpg"
        img.save(dst, format="JPEG", quality=jpeg_quality, subsampling=2)
        return dst.stat().st_size

    total_bytes = 0
    if workers <= 1 or count <= 2:
        for idx in range(count):
            total_bytes += _write_one(idx)
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(workers, count)) as pool:
            for size in pool.map(_write_one, range(count)):
                total_bytes += size

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return {
        "task": task_name,
        "kind": "images",
        "path": str(task_dir),
        "count": count,
        "width": width,
        "height": height,
        "jpeg_quality": jpeg_quality,
        "total_bytes": total_bytes,
        "mean_bytes": round(total_bytes / count, 1) if count else 0.0,
        "elapsed_ms": round(elapsed_ms, 2),
    }


def _resolve_video_backend(requested: str) -> str:
    if requested != "auto":
        return requested

    try:
        import av  # noqa: F401

        return "av"
    except ImportError:
        pass

    try:
        import cv2  # noqa: F401

        return "cv2"
    except ImportError:
        pass

    if shutil.which("ffmpeg"):
        return "ffmpeg"

    raise RuntimeError(
        "No video encoder backend available. Install PyAV (`av`), OpenCV (`opencv-python`), "
        "or ensure `ffmpeg` is on PATH."
    )


def _encode_video_av(
    gen: SceneGenerator, count: int, video_path: Path, fps: int
) -> tuple[str, str]:
    import av

    width, height = gen.width, gen.height
    last_exc: Exception | None = None
    for codec_name in ("libx264", "libopenh264", "mpeg4"):
        container = None
        try:
            container = av.open(str(video_path), mode="w")
            stream = container.add_stream(codec_name, rate=fps)
            stream.width = width
            stream.height = height
            stream.pix_fmt = "yuv420p"
            if codec_name == "libx264":
                stream.options = {"preset": "veryfast", "crf": "22"}

            for idx in range(count):
                rgb = np.asarray(gen.render_image(idx), dtype=np.uint8)
                av_frame = av.VideoFrame.from_ndarray(rgb, format="rgb24")
                for packet in stream.encode(av_frame):
                    container.mux(packet)

            for packet in stream.encode():
                container.mux(packet)
            return "av", codec_name
        except Exception as exc:
            last_exc = exc
            if video_path.exists():
                video_path.unlink()
        finally:
            if container is not None:
                container.close()

    raise RuntimeError(f"PyAV failed to encode MP4 with available codecs: {last_exc}")


def _encode_video_cv2(
    gen: SceneGenerator, count: int, video_path: Path, fps: int
) -> tuple[str, str]:
    import cv2

    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(video_path), fourcc, float(fps), (gen.width, gen.height))
    if not writer.isOpened():
        raise RuntimeError(f"cv2.VideoWriter failed to open {video_path}")
    try:
        for idx in range(count):
            rgb = np.asarray(gen.render_image(idx), dtype=np.uint8)
            bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
            writer.write(bgr)
    finally:
        writer.release()

    if not video_path.exists() or video_path.stat().st_size == 0:
        raise RuntimeError("cv2.VideoWriter produced an empty video file")
    return "cv2", "mp4v"


def _encode_video_ffmpeg(
    gen: SceneGenerator, count: int, video_path: Path, fps: int
) -> tuple[str, str]:
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("`ffmpeg` binary not found on PATH")

    codec_args_options = [
        ("libx264", ["-c:v", "libx264", "-preset", "veryfast", "-crf", "22"]),
        ("mpeg4", ["-c:v", "mpeg4", "-q:v", "4"]),
    ]
    last_err = ""

    for codec_name, codec_args in codec_args_options:
        cmd = [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "rawvideo",
            "-pixel_format",
            "rgb24",
            "-video_size",
            f"{gen.width}x{gen.height}",
            "-framerate",
            str(fps),
            "-i",
            "pipe:0",
            *codec_args,
            "-pix_fmt",
            "yuv420p",
            "-threads",
            "1",
            "-flags",
            "+bitexact",
            "-fflags",
            "+bitexact",
            "-movflags",
            "+faststart",
            str(video_path),
        ]
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        assert proc.stdin is not None
        broken_pipe = False
        try:
            for idx in range(count):
                rgb = np.asarray(gen.render_image(idx), dtype=np.uint8)
                try:
                    proc.stdin.write(rgb.tobytes())
                except BrokenPipeError:
                    broken_pipe = True
                    break
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass

        _, stderr_bytes = proc.communicate()
        stderr_text = stderr_bytes.decode("utf-8", errors="replace").strip()
        if proc.returncode == 0 and not broken_pipe and video_path.exists() and video_path.stat().st_size > 0:
            return "ffmpeg", codec_name

        last_err = f"{codec_name} rc={proc.returncode}: {stderr_text}"
        if video_path.exists():
            video_path.unlink()

    raise RuntimeError(f"ffmpeg failed to encode MP4 ({last_err})")


def generate_video_task(
    task_name: str,
    count: int,
    out_dir: Path,
    *,
    seed: int,
    width: int,
    height: int,
    fps: int,
    video_backend: str,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    task_dir = out_dir / task_name
    _clean_task_dir(task_dir, "video")
    video_path = task_dir / "video_1080p.mp4"

    gen = SceneGenerator(seed=seed, task_name=task_name, width=width, height=height)
    backend = _resolve_video_backend(video_backend)

    if backend == "av":
        used_backend, codec = _encode_video_av(gen, count, video_path, fps)
    elif backend == "cv2":
        used_backend, codec = _encode_video_cv2(gen, count, video_path, fps)
    elif backend == "ffmpeg":
        used_backend, codec = _encode_video_ffmpeg(gen, count, video_path, fps)
    else:
        raise ValueError(f"Unsupported video backend: {backend}")

    total_bytes = video_path.stat().st_size
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return {
        "task": task_name,
        "kind": "video",
        "path": str(video_path),
        "count": count,
        "width": width,
        "height": height,
        "fps": fps,
        "video_backend": used_backend,
        "codec": codec,
        "total_bytes": total_bytes,
        "elapsed_ms": round(elapsed_ms, 2),
    }


def build_parser() -> argparse.ArgumentParser:
    default_out = Path(__file__).resolve().parent / "data"
    parser = argparse.ArgumentParser(
        description="Generate deterministic synthetic CVAT benchmark datasets (T1-T4)."
    )
    parser.add_argument(
        "--output",
        "--out-dir",
        dest="out_dir",
        type=Path,
        default=default_out,
        help=f"Output root directory (default: {default_out})",
    )
    parser.add_argument(
        "--quick",
        action="store_true",
        help="Generate reduced frame counts (T1=8, T2=16, T3=4, T4=16) for fast verification.",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help=f"Deterministic PRNG seed (default: {DEFAULT_SEED}).",
    )
    parser.add_argument(
        "--tasks",
        nargs="+",
        choices=["T1", "T2", "T3", "T4"],
        default=["T1", "T2", "T3", "T4"],
        help="Subset of tasks to generate (default: T1 T2 T3 T4).",
    )
    parser.add_argument("--width", type=int, default=DEFAULT_WIDTH, help="Frame width (default: 1920).")
    parser.add_argument("--height", type=int, default=DEFAULT_HEIGHT, help="Frame height (default: 1080).")
    parser.add_argument(
        "--jpeg-quality",
        type=int,
        default=DEFAULT_JPEG_QUALITY,
        help=f"JPEG quality 1-100 (default: {DEFAULT_JPEG_QUALITY}).",
    )
    parser.add_argument("--fps", type=int, default=DEFAULT_FPS, help=f"T2 video FPS (default: {DEFAULT_FPS}).")
    parser.add_argument(
        "--workers",
        type=int,
        default=min(8, os.cpu_count() or 4),
        help="Worker threads for JPEG image generation.",
    )
    parser.add_argument(
        "--video-backend",
        choices=["auto", "av", "cv2", "ffmpeg"],
        default="auto",
        help="Video encoding backend for T2 (default: auto).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print summary report as JSON to stdout.",
    )
    return parser


def _format_human(report: dict[str, Any]) -> str:
    lines = [
        f"Benchmark data generated in {report['elapsed_ms']:.1f} ms "
        f"(seed={report['seed']}, quick={report['quick']}, {report['width']}x{report['height']})",
        f"Output directory: {report['out_dir']}",
        "",
        f"{'Task':<6} {'Kind':<8} {'Frames':>7} {'Size (MB)':>10} {'Time (ms)':>11}  Path / Notes",
        "-" * 78,
    ]
    for name, info in report["tasks"].items():
        mb = info["total_bytes"] / (1024.0 * 1024.0)
        note = info["path"]
        if info["kind"] == "video":
            note = f"{note} [{info['video_backend']}:{info['codec']}]"
        lines.append(
            f"{name:<6} {info['kind']:<8} {info['count']:>7} {mb:>10.2f} {info['elapsed_ms']:>11.1f}  {note}"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    counts = QUICK_COUNTS if args.quick else FULL_COUNTS
    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    t_total = time.perf_counter()
    tasks_report: dict[str, Any] = {}
    video_backend_used: str | None = None

    for task_name in args.tasks:
        count = counts[task_name]
        if TASK_KINDS[task_name] == "images":
            tasks_report[task_name] = generate_images_task(
                task_name,
                count,
                out_dir,
                seed=args.seed,
                width=args.width,
                height=args.height,
                jpeg_quality=args.jpeg_quality,
                workers=args.workers,
            )
        else:
            info = generate_video_task(
                task_name,
                count,
                out_dir,
                seed=args.seed,
                width=args.width,
                height=args.height,
                fps=args.fps,
                video_backend=args.video_backend,
            )
            video_backend_used = info["video_backend"]
            tasks_report[task_name] = info

    total_elapsed_ms = round((time.perf_counter() - t_total) * 1000.0, 2)
    report: dict[str, Any] = {
        "out_dir": str(out_dir),
        "seed": args.seed,
        "quick": bool(args.quick),
        "width": args.width,
        "height": args.height,
        "jpeg_quality": args.jpeg_quality,
        "fps": args.fps,
        "video_backend": video_backend_used or args.video_backend,
        "elapsed_ms": total_elapsed_ms,
        "tasks": tasks_report,
    }

    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(_format_human(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
