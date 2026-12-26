# CVAT Benchmark Suite (`dev/bench/`)

Synthetic benchmark data generator and measurement scripts for Phase 0 baseline profiling (`docs/01-nen-tang.md` section 0.4 and `docs/00-review.md` part A).

Generated media is written to `dev/bench/data/` (gitignored). All scripts support `--json` and document what they measure in their module docstring.

## Benchmark Tasks

| Key | Default Data | Purpose |
| :-- | :-- | :-- |
| `T1` | 200 JPEG images (`1920x1080`) | Image auto-annotation baseline |
| `T2` | 200-frame MP4 video (`1920x1080`, `25 fps`) | Video auto-annotation & chunk decode/encode baseline (hypotheses A1/A2/A3) |
| `T3` | 50 JPEG images (`1920x1080`), 300 boxes/frame | High-density canvas baseline |
| `T4` | 1000 JPEG images (`1920x1080`), 4 jobs | Frame switching, chunk HTTP transfer (D1), parallel jobs |

## Requirements

- Host scripts (`make_data.py`, `setup_tasks.py`, `bench_http.py`): Python 3.11+, `Pillow`, `numpy`, `requests`, plus one of PyAV (`av`), OpenCV (`cv2`), or `ffmpeg` on `PATH` for `T2` MP4 encoding.
- Container script (`bench_frames.py`): runs inside the `cvat_server` environment (Django + `cv2` + `av`).

## 1. Generate Synthetic Data (`make_data.py`)

Generates deterministic photo-like 1080p images and video with multi-scale textures, sharp edges, moving foreground objects, and sensor grain so JPEG/PNG/H.264 encoding costs match real camera footage.

```bash
# Quick verification run (reduced counts: T1=8, T2=16, T3=4, T4=16)
python dev/bench/make_data.py --quick

# Full benchmark dataset (T1=200, T2=200 frames, T3=50, T4=1000)
python dev/bench/make_data.py

# JSON output
python dev/bench/make_data.py --quick --json
```

## 2. Create Benchmark Tasks via REST API (`setup_tasks.py`)

Creates (or reuses by exact name) the four tasks on a running CVAT server, uploads the files from `dev/bench/data/`, populates `T3` with 300 rectangle boxes per image, and prints task and job IDs as JSON.

Provide authentication via environment variables:
- `CVAT_TOKEN`, or
- `CVAT_USERNAME` and `CVAT_PASSWORD`.

```bash
export CVAT_USERNAME=admin
export CVAT_PASSWORD=your-password

python dev/bench/setup_tasks.py --url http://localhost:8080
```

## 3. Measure Server Frame Extraction & Encoding (`bench_frames.py`)

Runs inside the `cvat_server` container (standalone Django setup or `manage.py shell`) for one `task_id` over `N` frames (default `40`). Measures each stage separately (`n`, `median_ms`, `p95_ms`, `mean_ms`, `min_ms`, `max_ms`):
- `current_get_image`: `LambdaFunction._get_image` (new `TaskFrameProvider` per frame + base64)
- `reused_provider_buffer` / `base64_buffer`: single reused `TaskFrameProvider(..., FrameOutputType.BUFFER)`
- `reused_provider_numpy`: single reused `TaskFrameProvider(..., FrameOutputType.NUMPY_ARRAY)`
- `encode_png` / `encode_jpeg_q95`: `cv2.imencode` PNG vs JPEG q95
- `base64_png` / `base64_jpeg_q95`: base64 encoding cost for each format

```bash
# Standalone inside container
docker compose exec cvat_server python3 dev/bench/bench_frames.py --task-id 2 --frames 40 --json

# Or via manage.py shell (reads BENCH_* environment variables)
docker compose exec -T -e BENCH_TASK_ID=2 -e BENCH_FRAMES=40 -e BENCH_JSON=1 \
  cvat_server python3 manage.py shell < dev/bench/bench_frames.py
```

## 4. Measure HTTP Chunk Download (`bench_http.py`)

Downloads chunks for one job through CVAT's public URL and measures total download latency (`p50_ms` / `p95_ms`), TTFB, raw HTTP wire `body_bytes`, decoded chunk bytes, and `Content-Encoding`.

```bash
export CVAT_USERNAME=admin
export CVAT_PASSWORD=your-password

# Default (Accept-Encoding: gzip, deflate — shows GZipMiddleware behavior)
python dev/bench/bench_http.py --url http://localhost:8080 --job-id 4 --json

# Compare without gzip compression
python dev/bench/bench_http.py --url http://localhost:8080 --job-id 4 --accept-encoding identity --json
```
