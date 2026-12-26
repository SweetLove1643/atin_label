#!/usr/bin/env bash
# Run one agy task in its own git worktree and branch, so several can run at once.
# Usage: dev/agy/start.sh <task-id> [run.py options]
set -euo pipefail
cd "$(dirname "$0")/../.."
task="$1"
tree="dev/agy/worktrees/$task"
[ -d "$tree" ] || git worktree add -q -b "agy/$task" "$tree" develop
cd "$tree"
code=0
python dev/agy/run.py "$@" || code=$?
echo "exit=$code"
git status --short | head -60
exit "$code"
