# How to run checks (for agy tasks)

Run from the root of your worktree. Docker is available; there is no Node.js, Django or FastAPI on the host.
A skipped test counts as not run: use the containers below.

- Backend tests: `python dev/test_backend.py cvat.apps.lambda_manager [more targets]` (about 1 minute, targets run in parallel)
- Raw SQL or database-specific code: also run `python dev/test_backend.py --postgres <targets>` when the dev database is up; the default is SQLite, the app runs on PostgreSQL. If it is not up, say so in the report.
- Permission rules: `python dev/test_backend.py --rules` (slow; only when you changed a `.rego` file or a `permissions.py`)
- Django checks and missing migrations: `python dev/test_backend.py --migrations`
- AI engine tests: `docker run --rm -v "<absolute worktree path>/model-hub:/src:ro" atinlabel/engine:test`
- Do not start, stop or restart the `atinlabel_dev-*` containers: they serve another checkout.
- UI: `bash dev/test_ui.sh` runs type check, lint and the production build (about 6 minutes, 4 GB of RAM, waits when another checkout is running it). While editing use `bash dev/test_ui.sh --lint-only` or `--no-build`; run the full command once at the end.
- Browser smoke test: `dev/smoke/smoke.py` is run by the orchestrator, not by you.
- At most 3 backend test containers run at once on this computer; yours may wait for a slot. That is not a hang.
- UI rules: colours come from the theme (`--cvat-color-*` variables, `currentColor` in icons), never fixed values; both light and dark must work. The server version, annotation formats, models, plugins and requests load after the first render, so their state can be `null` or not initialized on any page.
- API rules: test at least one writing request with a real session login and `enforce_csrf_checks=True`; `ForceLogin` skips the CSRF check, which reads the request body.
