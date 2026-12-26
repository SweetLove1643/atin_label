# P4-1: statistics API

Read `docs/05-giao-dien-va-thong-ke.md` section 5.3, including its counting conventions. Implement `GET /api/{projects,tasks,jobs}/{id}/statistics` in a new module (for example `cvat/apps/engine/statistics.py`), not inside the large `views.py`.

- Aggregate in the database. Only track visibility may need Python, processed in batches and never loading a whole project at once. No query count that grows with the number of tasks or jobs.
- Add one summary field set for list pages (total frames, annotated frames, jobs completed, jobs total) computed in one query per page, not per row.
- Permission: identical to viewing the object. Cache by the newest `updated_date` of the included jobs; a changed annotation must invalidate it (check which date changes when annotations are saved).
- Update `cvat/schema.yml` and `cvat-core` (typed `statistics()` methods).

Tests: a hand-counted fixture with shapes, tags, tracks with `outside` gaps, deleted frames, a Ground Truth job, replica jobs, overlapping segments, and 403 for a user without access. Assert the number of queries.

Acceptance: `python dev/test_backend.py --rules --migrations cvat.apps.engine.tests.<new module>` passes.
