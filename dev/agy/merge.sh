#!/usr/bin/env bash
# Commit a reviewed worktree and merge it. Usage: dev/agy/merge.sh <task-id> "<commit message>"
# The worktree is removed only when it has no ignored files left other than caches and runner state.
set -euo pipefail
cd "$(dirname "$0")/../.."
task="$1"; tree="dev/agy/worktrees/$task"
trailer="Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>"
mkdir -p "dev/agy/state/$task"
cp -r "$tree/dev/agy/state/." "dev/agy/state/$task/"
[ -d "$tree/dev/agy/feedback" ] && cp -r "$tree/dev/agy/feedback" "dev/agy/state/$task/" && rm -r "$tree/dev/agy/feedback"
git -C "$tree" checkout -q -- dev/agy
git -C "$tree" add -A
git -C "$tree" diff --cached --quiet || git -C "$tree" commit -q -m "$2" -m "$trailer"
git merge -q --no-ff "agy/$task" -m "Merge $task" -m "$trailer"
left="$(git -C "$tree" status --short --ignored | grep -vE '__pycache__|dev/agy/state|\.pytest_cache' || true)"
if [ -n "$left" ]; then echo "worktree kept, it still holds:"; echo "$left"; else git worktree remove --force "$tree"; git branch -q -d "agy/$task"; fi
git log --oneline -1
