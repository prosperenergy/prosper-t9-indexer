#!/bin/zsh
# Launchd runner for the one approved T9 copy-and-verify staging plan.
# It never discovers new files or releases source files. A blocked idle gate is
# a normal no-op so launchd can quietly try again at the next scheduled interval.
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PYTHON_BIN="${PYTHON_BIN:-/Volumes/T9/PROSPER_AI/Hermes/home/hermes-agent/venv/bin/python3}"
MANIFEST="${T9_STAGE_MANIFEST:-/Volumes/T9/04_Fleet-Ops/Control-Plane/t9-indexer/staging/stage-78160b182d1b4fe6a34892e126227ddb.json}"

# launchd has a minimal environment; include only command locations, never secrets.
export PATH="/Users/craigstratton/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

if [[ ! -x "$PYTHON_BIN" || ! -f "$MANIFEST" ]]; then
  exit 1
fi

/usr/bin/nice -n 15 "$PYTHON_BIN" "$REPO_ROOT/scripts/stage_copy_verify.py" \
  --resume-manifest "$MANIFEST" \
  --apply \
  --require-idle \
  --min-cpu-idle 85 \
  --min-user-idle-seconds 600 \
  --min-t9-free-gib 100 \
  --throttle-ms 10 \
  --redis-proof
result=$?

# A busy computer is expected. Treat its safety gate as a clean launchd no-op,
# while preserving all other failures for read-back in the launchd error log.
if [[ $result -eq 3 ]]; then
  exit 0
fi
exit $result
