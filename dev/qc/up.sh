# up.sh <tree> [dist]: run the dev stack with the code of a checkout
tree="$1"; dist="${2:-}"; extra=()
if [ -n "$dist" ]; then printf 'services:\n  cvat_ui:\n    volumes:\n      - %s:/usr/share/nginx/html:ro\n' "$dist" > /tmp/ui-over.yml; extra=(-f "$(cygpath -m /tmp/ui-over.yml)"); fi
docker compose --project-directory "$tree" -f "$tree/docker-compose.dev-local.yml" "${extra[@]}" --profile ui up -d --no-build cvat_server cvat_ui traefik cvat_worker_chunks 2>&1 | tail -4
for i in $(seq 60); do curl -s http://127.0.0.1:8088/api/server/about | grep -q version && break; sleep 2; done; curl -s -o /dev/null -w "server %{http_code}\n" http://127.0.0.1:8088/api/server/about
