#!/usr/bin/env bash
# Run backend tests of a source tree, each target in its own container, in parallel.
# Usage: [JOBS=3] dev/test-backend.sh <tree> <test target>...
# Tests use an in-memory SQLite database and private redis and OPA servers, so targets do not affect each other.
set -uo pipefail
tree="$(cd "$1" && (pwd -W 2>/dev/null || pwd))"; shift
out="$(mktemp -d)"
run() {
    MSYS_NO_PATHCONV=1 docker run --rm -m 1500m --cpus 2 -v "$1/cvat:/opt/cvat/cvat:ro" -v "$1/manage.py:/opt/cvat/manage.py:ro" \
        -e DJANGO_SETTINGS_MODULE=cvat.settings.testing -e PYTHONDONTWRITEBYTECODE=1 -e IAM_OPA_BUNDLE_PATH=/tmp/bundle \
        -e CVAT_REDIS_INMEM_PASSWORD= -e CVAT_BASE_DIR=/home/django -w /opt/cvat --add-host opa:127.0.0.1 atinlabel/server:test "$3" > "$2/$3.log" 2>&1
    code=$?
    printf '%-60s exit=%s %s\n' "$3" "$code" "$(grep -E '^(Ran |OK|FAILED)' "$2/$3.log" | tr '\n' ' ')"
}
export -f run
printf '%s\n' "$@" | xargs -P "${JOBS:-3}" -I{} bash -c 'run "$0" "$1" "$2"' "$tree" "$out" {}
echo "logs: $out"
grep -hE '^(ERROR|FAIL):|^(ImportError|ModuleNotFoundError)' "$out"/*.log | sort | uniq -c | head -40
