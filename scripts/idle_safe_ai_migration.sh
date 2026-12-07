#!/bin/zsh
# Move the known durable Codex workspace only after the existing idle gate passes.
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PYTHON_BIN="${PYTHON_BIN:-/Volumes/T9/PROSPER_AI/Hermes/home/hermes-agent/venv/bin/python3}"
SOURCE="/Users/craigstratton/Documents/Codex"
DESTINATION="/Volumes/T9/01_Active/AI-Workspaces/Codex"
MANIFEST="/Volumes/T9/04_Fleet-Ops/Control-Plane/t9-indexer/releases/codex-workspace-migration.json"

export PATH="/Users/craigstratton/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
[[ -x "$PYTHON_BIN" && -d "$SOURCE" && ! -e "$DESTINATION" ]] || exit 0

"$PYTHON_BIN" "$REPO_ROOT/t9_indexer.py" idle-gate \
  --min-cpu-idle 85 --min-user-idle-seconds 600 --min-t9-free-gib 100 \
  | "$PYTHON_BIN" -c 'import json,sys; raise SystemExit(0 if json.load(sys.stdin).get("passed") else 3)'
gate=$?
[[ $gate -eq 0 ]] || exit 0

/bin/sleep 20
"$PYTHON_BIN" "$REPO_ROOT/t9_indexer.py" idle-gate \
  --min-cpu-idle 85 --min-user-idle-seconds 600 --min-t9-free-gib 100 \
  | "$PYTHON_BIN" -c 'import json,sys; raise SystemExit(0 if json.load(sys.stdin).get("passed") else 3)'
gate=$?
[[ $gate -eq 0 ]] || exit 0

exec /usr/bin/nice -n 19 "$PYTHON_BIN" "$REPO_ROOT/scripts/migrate_ai_workspace.py" \
  --source "$SOURCE" --destination "$DESTINATION" --manifest "$MANIFEST"
