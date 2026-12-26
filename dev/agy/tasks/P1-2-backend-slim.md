# P1-2: remove unused backend apps

Read `docs/02-tach-app-va-tinh-gon.md` section 2.3. The new app starts with an empty database, so no data migration is needed.

Remove completely, in this order, checking imports after each: `webhooks`, `consensus`, `quality_control`, `log_viewer`, `growth` (it only drives the GitHub star prompt). Delete their directories, settings, URLs, queues, redis handlers, schema enum overrides, periodic jobs, rego rules, supervisord and entrypoint entries, signals, admin, and tests, including matching files in `tests/python`.

- `events`: keep the app and its request exception handling. Remove the ClickHouse export and the `clickhouse-connect` requirement (edit `.in` and `.txt` consistently, by hand). `POST /api/events` must still accept the client's events and write them to the normal log.
- Remove the smokescreen component if webhooks was its only user. Check cloud storage and remote URL downloads first; if they use it, keep it.
- KEEP: `SourceType.CONSENSUS`, `consensus_replica` and `consensus_replicas` compatibility, Ground Truth jobs, validation layouts, replica jobs, issues and comments. They are needed to import CVAT backups.
- Do not edit existing migrations of apps that stay. If one depends on a removed app, stop and explain.
- Update `cvat/schema.yml` by removing the matching paths and components.

Acceptance: `python -m compileall -q cvat`; `git grep -nE "webhooks|quality_control|log_viewer|apps\.growth|apps\.consensus|clickhouse" -- cvat supervisord backend_entrypoint* rqscheduler.py Dockerfile` is empty or every hit is explained. If the dev containers are running, also run `manage.py check` and `makemigrations --check --dry-run` in the server container.
