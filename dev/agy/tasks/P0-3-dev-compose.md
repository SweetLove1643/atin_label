# P0-3: development environment

Read `docs/01-nen-tang.md` section 0.3 and `docs/02-tach-app-va-tinh-gon.md` section 2.2.

Create `docker-compose.dev-local.yml`, a complete standalone file (not an override), based on `docker-compose.yml.pre-migration`. Do not change existing compose files.

- `name: atinlabel_dev`; no `container_name`; named volumes only, no host data paths.
- Images `atinlabel/server:dev` and `atinlabel/ui:dev`, with `build` sections (`Dockerfile`, `Dockerfile.ui`).
- Leave out clickhouse, vector, grafana, and the webhooks, quality and consensus workers. Set `CVAT_ANALYTICS: 0`; check what else the backend needs to start without them (`DJANGO_LOG_SERVER_HOST`, entrypoint waits, traefik rules file).
- One worker for `import export notifications cleaning`, one for `annotation`, one for `chunks`. Check `backend_entrypoint.sh` for how to run several queues and the scheduler.
- Bind mount `./cvat` read-only over `/opt/cvat/cvat` in the server and workers, so Python changes need only a restart.
- The only published port is `127.0.0.1:8088` on traefik. Traefik must select only this project's containers (provider constraint on a label) and use its own router names.
- Keep the `opa` and `cvat-server` network aliases.
- Memory: the machine gives Docker 8 GB in total. Set a `mem_limit` on each service that fits in 5 GB altogether.
- A `ui` service must be optional: put it in the compose profile `ui`.

Also create `dev/README.md` (English, under 40 lines): start, create an admin, stop, logs, run backend tests.

Do not start containers or build images; the orchestrator does that.

Acceptance: `docker compose -f docker-compose.dev-local.yml config -q` and the same with `--profile ui` succeed.
