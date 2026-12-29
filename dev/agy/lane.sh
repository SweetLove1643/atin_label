#!/usr/bin/env bash
# Run several agy tasks one after another in one worktree, one commit per task. Nothing is merged.
# Usage: dev/agy/lane.sh <lane> <task-id>...
set -euo pipefail
cd "$(dirname "$0")/../.."
lane="$1"; shift
tree="dev/agy/worktrees/$lane"
[ -d "$tree" ] || git worktree add -q -b "agy/$lane" "$tree" develop
cd "$tree"
for task in "$@"; do
    code=0
    python dev/agy/run.py "$task" || code=$?
    echo "== $task exit=$code"
    [ "$code" = 0 ] || exit "$code"
    git add -A -- . ':!dev/agy'
    git diff --cached --quiet && { echo "$task changed nothing"; exit 1; }
    git diff --cached --shortstat
    title="$(head -1 "dev/agy/tasks/$task.md" | sed 's/^# [^:]*: //')"
    git commit -q -m "$task: $title" -m "Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>"
done
