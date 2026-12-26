# P2-3: robust AI engine

Read `docs/03-autolabel-nhanh-va-an-toan.md` section 3.8. Scope: `model-hub/` only.

- Reference counting, per-model load lock, weight file signature, unload after `MODEL_HUB_IDLE_UNLOAD_SECONDS` (default 600, 0 disables), VRAM cap per process with `MODEL_HUB_VRAM_FRACTION` (default 0.4 of the GPU, via torch when available). The GPU is shared with other production services: an out-of-memory error must return a clear 503, free cached memory, and leave the engine usable.
- The engine refuses to start without `MODEL_HUB_API_KEY` unless `MODEL_HUB_ALLOW_NO_KEY=1`. `/health` needs no key and reveals no paths or model names without one.
- Run inference in a thread pool; `predict-file` must not block the event loop. `/health` must answer while a prediction is running.
- `GET /v1/functions`: metadata CVAT needs to list a model (id, name, kind, labels with types, help text, defaults). Take the logic from `adapters/cvat/nuclio_generator.py`.

Acceptance: `python -m pytest -q` in `model-hub` passes, including the stress test in 3.8.
