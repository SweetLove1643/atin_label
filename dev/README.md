# Local Development (ATIN Label)

Uses `docker-compose.dev-local.yml` (project `atinlabel_dev`, `http://127.0.0.1:8088`, `./cvat` mounted read-only).

## Start

```bash
docker compose -f docker-compose.dev-local.yml up -d --build
# Include the optional UI container (profile: ui)
docker compose -f docker-compose.dev-local.yml --profile ui up -d --build
```

Restart backend services after editing Python files under `cvat/`:

```bash
docker compose -f docker-compose.dev-local.yml restart cvat_server cvat_worker_main cvat_worker_annotation cvat_worker_chunks
```

## Create an admin

```bash
docker compose -f docker-compose.dev-local.yml exec cvat_server python3 manage.py createsuperuser
```

## Logs and stop

```bash
docker compose -f docker-compose.dev-local.yml logs -f cvat_server
docker compose -f docker-compose.dev-local.yml --profile ui down
```

## Run backend tests

```bash
# Replace the target with any app or test module under cvat.apps
docker compose -f docker-compose.dev-local.yml exec cvat_server python3 manage.py test cvat.apps.engine.tests.test_validators
```
