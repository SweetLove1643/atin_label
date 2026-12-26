# P5-1: faster frame loading

Read `docs/06-editor.md` sections 6.5, 6.6 and 6.7, and the measurements in `docs/reports/baseline.md`.

- Chunk and other already compressed binary responses are not gzipped, JSON still is.
- Prefetching as described in 6.7, in `cvat-core/src/frames.ts`, with unit-testable pure functions for choosing the next chunk.
- `CVAT_ALLOW_STATIC_CACHE` default and the create task form.

Acceptance: backend tests for response headers; type check, lint and UI build pass. The orchestrator measures speed.
