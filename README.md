# Prosper T9 Indexer

An intentionally non-destructive storage-index pilot for the T9. It creates a local SQLite FTS catalog and a route-review plan from file metadata only. It has no move, copy, delete, process-close, credential, or scheduler activation command.

The local catalog is the full private map. Redis receives only aggregate pilot telemetry; raw paths, filenames, hashes, and contents stay out of Redis, Supabase, and GitHub.

## Pilot use

```sh
nice -n 15 python3 t9_indexer.py scan \
  --root /Users/craigstratton/Desktop \
  --root /Users/craigstratton/Documents \
  --root /Users/craigstratton/Downloads \
  --max-files 3000 \
  --throttle-ms 5 \
  --redis-proof
```

The command stores the local catalog at `/Volumes/T9/04_Fleet-Ops/Control-Plane/t9-indexer/t9_catalog.sqlite` and a redacted run manifest beside it. A move phase requires a separate approval and must copy, verify, then explicitly release source files; this pilot cannot perform that phase.

To publish a redacted durable summary after a run, source the local Prosper environment and run `scripts/publish_supabase_summary.py` against that manifest. It uses only the existing `knowledge_base` and `agent_activity_log` tables and refuses any manifest that fails the privacy contract.

## Automation contract (not activated)

The future launchd wrapper must run no more often than every 30 minutes, use `nice 15`, require two consecutive idle checks, stop on user activity, cap each batch at 250 files or 2 GB, and use FSEvents deltas rather than recurring broad scans. It must never traverse protected or runtime trees.

`scripts/idle_safe_scan.sh` and `launchd/com.prosper.t9-indexer.plist.template` are intentionally uninstalled templates. They cannot activate themselves; loading the agent remains a later, separate approval gate.

## Approved staging phase

When Craig gives the separate staging GO, use the copy-and-verify engine for deterministic intake roots first:

```sh
nice -n 15 python3 scripts/stage_copy_verify.py \
  --root "$HOME/Desktop" \
  --root "$HOME/Downloads" \
  --max-files 250 \
  --max-bytes 2147483648 \
  --apply \
  --require-idle \
  --redis-proof
```

It requires two idle checks, copies with macOS metadata preservation, verifies SHA-256 plus extended attributes, keeps source files in place, and writes a local owner-only manifest. It never releases a source; that remains a separate exact approval.

## Redis design

The pilot proves JSON, RediSearch, Streams, TimeSeries, Bloom, Cuckoo, TopK, Count-Min Sketch, t-digest, and an atomic Lua transition using aggregate-only values. Vector Set is deliberately deferred until a safe-text/embedding policy is approved; filenames and file contents are not embedded. Redis Functions are deferred until the idempotent worker contract is approved.

## Tests

```sh
python3 -m unittest discover -s tests -v
```
