# P6-1: import from CVAT

Read `docs/08-chuyen-du-lieu-va-phat-hanh.md` section 8.1.

1. `tools/migrate_from_cvat.py`: copies projects and tasks from a CVAT server (`--source`, read-only, GET requests plus the backup export request only) to this app. Credentials from environment variables. State file for resuming; never imports the same object twice; `--dry-run`; `--only project:1,task:2`; limits disk use by deleting its own temporary backups after a verified import. Plain `requests`, no SDK.
2. Verification after each import: frames, jobs, tags, shapes and tracks per label on both sides. A mismatch gives a non-zero exit code and a readable report.
3. UI page "Import from CVAT": several backup files, queue, progress per file, retry.
4. Compatibility tests: backups with `consensus_replica` jobs and `consensus_replicas`.

Acceptance: unit tests with a fake server for resume, mismatch and interrupted download; UI build passes. The orchestrator tests against a real CVAT.
