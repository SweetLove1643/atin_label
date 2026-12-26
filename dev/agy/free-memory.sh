#!/usr/bin/env bash
# Stop the dev environment (data is kept) and give the Docker VM's file cache back to Windows.
cd "$(dirname "$0")/../.."
docker compose -f docker-compose.dev-local.yml stop 2>/dev/null
MSYS_NO_PATHCONV=1 docker run --rm --privileged redis:7.2.11-alpine sh -c 'sync; echo 3 > /proc/sys/vm/drop_caches'
