#!/usr/bin/env bash
# Type check, lint and build the UI in a container. Usage: bash dev/test_ui.sh [--no-build|--lint-only]
# Set UI_DIST_DIR to an existing folder to keep the build (for browser tests without building the image).
# Uses up to 4 GB of RAM, so runs from different checkouts wait for each other.
set -euo pipefail
cd "$(dirname "$0")/.."
root="$(pwd -W 2>/dev/null || pwd)"
# Creating the container takes the name, so only one checkout runs at a time and the others wait here.
until MSYS_NO_PATHCONV=1 docker create -i --rm --name atinlabel_ui_test -m 4g -e NO_BUILD="${1:-}" -e DISABLE_HUSKY=1 \
    -e COREPACK_ENABLE_DOWNLOAD_PROMPT=0 \
    ${UI_DIST_DIR:+-v "$UI_DIST_DIR:/out"} -v "$root:/src:ro" -v atinlabel_dev_node_modules:/w/node_modules node:lts-slim bash -s >/dev/null 2>/tmp/ui_create.$$; do
    grep -q "already in use" /tmp/ui_create.$$ || { cat /tmp/ui_create.$$; exit 1; }
    sleep 5
done
rm -f /tmp/ui_create.$$
docker start -ai atinlabel_ui_test <<'IN'
set -uo pipefail
cd /w
tar -C /src --exclude=node_modules --exclude=dist -cf - package.json yarn.lock .yarnrc.yml eslint.config.mjs .eslintrc.cjs \
    $(cd /src && ls -d tsconfig*.json .stylelintrc* 2>/dev/null) \
    $(cd /src && ls -a tests/.eslintrc* site/.eslintrc* */.eslintrc* 2>/dev/null | sort -u) \
    cvat-core cvat-data cvat-canvas cvat-canvas3d cvat-ui | tar xf -
npm install -g corepack >/dev/null 2>&1
yarn install --immutable >/tmp/install.log 2>&1 || { tail -30 /tmp/install.log; exit 1; }
status=0
report() { if wait "$2"; then echo "ok   $1"; else echo "FAIL $1"; tail -40 "$3"; status=1; fi; }
if [ "$NO_BUILD" = "--lint-only" ]; then
    yarn eslint --quiet cvat-core cvat-canvas cvat-ui >/tmp/lint.log 2>&1 & report "lint" $! /tmp/lint.log
    exit $status
fi
yarn run tsc -p cvat-core/tsconfig.json >/tmp/core.log 2>&1 & core=$!
yarn run tsc -p cvat-ui/tsconfig.json >/tmp/ui.log 2>&1 & ui=$!
yarn eslint --quiet cvat-core cvat-canvas cvat-ui >/tmp/lint.log 2>&1 & lint=$!
report "type check cvat-core" $core /tmp/core.log
report "type check cvat-ui" $ui /tmp/ui.log
report "lint" $lint /tmp/lint.log
if [ "$NO_BUILD" != "--no-build" ]; then
    if yarn run build:cvat-ui >/tmp/build.log 2>&1; then
        echo "ok   build ($(du -sm cvat-ui/dist | cut -f1) MB)"
        if [ -d /out ]; then cp -r cvat-ui/dist/. /out/; fi
    else
        echo "FAIL build"; tail -40 /tmp/build.log; status=1
    fi
fi
exit $status
IN
