#!/bin/zsh
# Start one detached, low-impact screen worker. It refuses to duplicate a worker.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SESSION_NAME="${T9_STAGE_SCREEN_SESSION:-prosper-t9-indexer-stage}"

SCREEN_LISTING="$(/usr/bin/screen -ls 2>&1 || true)"
if print -r -- "$SCREEN_LISTING" | /usr/bin/grep -Eq "[0-9]+\\.${SESSION_NAME}[[:space:]]"; then
  print -r -- "screen-worker-already-running"
  exit 0
fi

exec /usr/bin/screen -dmS "$SESSION_NAME" /bin/zsh "$REPO_ROOT/scripts/idle_safe_stage_loop.sh"
