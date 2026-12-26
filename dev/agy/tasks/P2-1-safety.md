# P2-1: auto annotation never loses annotations

Read `docs/03-autolabel-nhanh-va-an-toan.md` sections 3.1 and 3.6. Main file: `cvat/apps/lambda_manager/views.py`.

Implement both sections. Put new logic in small modules next to `views.py` (for example `snapshots.py`), not in a longer `views.py`. A snapshot must be restorable: add the restore function and test it now, its API comes in phase 5. Snapshot files stay under `DATA_ROOT`, with names built only from integers and timestamps.

Tests in `cvat/apps/lambda_manager/tests/`: model failing on the first frame keeps annotations; failure in the middle then restore gives the original annotations (shapes, tags, tracks, attributes); retry, skip and stop-after-10; job request ids and conflicts; job progress 0 to 100%; `threshold=0`.

Acceptance: in the dev server container, `manage.py test cvat.apps.lambda_manager` passes. Paste the summary.
