#!/bin/zsh
# T9-authorized screen-worker fallback for macOS LaunchAgent volume restrictions.
# Each tick resumes only the approved manifest and then sleeps for 30 minutes.
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
INTERVAL_SECONDS="${T9_STAGE_INTERVAL_SECONDS:-1800}"
LOG_DIR="${T9_STAGE_LOG_DIR:-/Users/craigstratton/Library/Logs/Prosper}"

case "$INTERVAL_SECONDS" in
  (''|*[!0-9]*) exit 2 ;;
esac
if (( INTERVAL_SECONDS < 60 )); then
  exit 2
fi

umask 077
mkdir -p "$LOG_DIR"
exec >> "$LOG_DIR/t9-indexer-screen.log" 2>&1

while true; do
  print -r -- "$(/bin/date -u +%Y-%m-%dT%H:%M:%SZ) stage-worker tick-start"
  /bin/zsh "$REPO_ROOT/scripts/idle_safe_stage.sh"
  stage_result=$?
  /bin/zsh "$REPO_ROOT/scripts/idle_safe_ai_migration.sh"
  ai_result=$?
  print -r -- "$(/bin/date -u +%Y-%m-%dT%H:%M:%SZ) stage-worker tick-finish stage-exit=$stage_result ai-migration-exit=$ai_result next-in-seconds=$INTERVAL_SECONDS"
  /bin/sleep "$INTERVAL_SECONDS"
done
