#!/bin/zsh
# Template only. This file is not installed as a LaunchAgent by the pilot.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
INDEXER="$REPO_ROOT/t9_indexer.py"
PYTHON_BIN="${PYTHON_BIN:-python3}"
USER_HOME="${USER_HOME:-$HOME}"
STATE_DIR="${T9_INDEXER_STATE_DIR:-/Volumes/T9/04_Fleet-Ops/Control-Plane/t9-indexer}"

gate_passes() {
  "$PYTHON_BIN" "$INDEXER" idle-gate \
    --min-cpu-idle 85 \
    --min-user-idle-seconds 600 \
    --min-t9-free-gib 100 \
    | "$PYTHON_BIN" -c 'import json,sys; raise SystemExit(0 if json.load(sys.stdin).get("passed") else 1)'
}

# A first gate avoids work while Craig is active. A second gate 20 seconds
# later prevents a scan from starting if activity resumes in the interim.
if ! gate_passes; then
  exit 0
fi
/bin/sleep 20
if ! gate_passes; then
  exit 0
fi

exec /usr/bin/nice -n 15 "$PYTHON_BIN" "$INDEXER" scan \
  --root "$USER_HOME/Desktop" \
  --root "$USER_HOME/Documents" \
  --root "$USER_HOME/Downloads" \
  --max-files 250 \
  --max-depth 18 \
  --throttle-ms 10 \
  --require-idle \
  --min-cpu-idle 85 \
  --min-user-idle-seconds 600 \
  --min-t9-free-gib 100 \
  --manifest "$STATE_DIR/latest-scheduled.json" \
  --redis-proof
