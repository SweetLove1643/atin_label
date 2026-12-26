# P5-3: confidence scores and undoing a run (backend)

Read `docs/06-editor.md` sections 6.2 and 6.3.

- `_parse_anno` and the single frame path keep the model's confidence in `score`, for shapes, tags, masks and skeletons. Check that `score` survives save, load, backup and import.
- API to list the snapshots of a job or task and to restore one, using the module from P2-1. Restoring first takes a snapshot of the current state and reports whether annotations changed since the run. Permission: same as updating annotations.

Acceptance: `python dev/test_backend.py --rules --migrations cvat.apps.lambda_manager` passes with new tests.
