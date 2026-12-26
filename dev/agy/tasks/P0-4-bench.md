# P0-4: benchmark data and scripts

Read `docs/01-nen-tang.md` section 0.4 and `docs/00-review.md` part A. Create everything in `dev/bench/`. Do not change application code.

1. `make_data.py`: deterministic synthetic T1 to T4 data (Pillow, numpy, PyAV or OpenCV). Images need photo-like detail and noise, not flat colours, because encoding time depends on it. Output to `dev/bench/data/` (add to `.gitignore`).
2. `setup_tasks.py`: create the four tasks through the REST API (`--url`, credentials from environment variables). T3 gets 300 boxes per image. Reuse a task with the same name instead of creating it twice. Print the ids as JSON.
3. `bench_frames.py`: runs inside the server container through `manage.py shell` or a standalone Django setup. For one task id, time each step separately, per frame, over a configurable number of frames (default 40): the current auto annotation path in `cvat/apps/lambda_manager/views.py` (`_get_image`, new `TaskFrameProvider` per frame), a single reused frame provider, PNG and JPEG q95 encoding, base64 encoding. Report n, median, p95 in ms.
4. `bench_http.py`: chunk download time p50/p95, body size, `Content-Encoding`, for one job, through the public URL.

Every script supports `--json`, finishes within about a minute with its defaults, and states what it measures in its docstring. `dev/bench/README.md`: how to run each one.

Acceptance: `python dev/bench/make_data.py --quick` works on this machine, and `python -m compileall -q dev/bench` succeeds. The other scripts need the running app; say clearly that you did not run them.
