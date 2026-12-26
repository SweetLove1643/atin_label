# P1-4: production compose and repository cleanup

Read `docs/02-tach-app-va-tinh-gon.md` sections 2.2 and 2.5.

1. Replace `docker-compose.yml` with the production file for this app: `name: atinlabel`, no `container_name`, images `atinlabel/*`, port `${ATINLABEL_PORT:-8088}`, all data under `${ATINLABEL_DATA_DIR:?}`, own network, own Traefik provider constraint and router names. Same service list as `docker-compose.dev-local.yml` plus `ai_engine` (build `model-hub`, GPU, no published port). Provide `.env.example` with placeholders only.
2. Delete: `docker-compose.dev.yml`, `docker-compose.ci.yml`, `docker-compose.https.yml`, `docker-compose.external_db.yml`, `docker-compose.yml.pre-migration`, `components/analytics`, `helm-chart`, `changelog.d`, and CVAT's own release workflows in `.github`. First search for references from files that stay and fix them.
3. KEEP for now: `components/serverless`, `serverless/`, and the Nuclio code. They are removed in phase 2.

Acceptance: `docker compose config -q` succeeds with a temporary environment, and the rendered output has no `/mnt/atin`, no `container_name`, no port 8080, 8081, 8090 or 8070 on the host.
