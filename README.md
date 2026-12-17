# Prosper T9 Indexer

An intentionally source-preserving storage-index and staging system for the T9. It creates a local SQLite FTS catalog and a route-review plan from file metadata only, then can copy one explicitly approved batch to T9 and verify it without moving, deleting, or releasing the original.

The full catalog is stored locally on T9. Redis receives only aggregate pilot telemetry; raw paths, filenames, hashes, and contents stay out of Redis, Supabase, and GitHub.

## Zoom Media Studio

The T9 Indexer is also the code home for the Zoom media workflow. It catalogs and verifies media locally; it does not store or publish recordings. The companion workflow keeps originals in the T9 archive and a restricted-access Google Drive media library, then sends only privacy-screened social candidates into a separate review queue.

See [`docs/zoom-media-studio.md`](docs/zoom-media-studio.md) and [`config/zoom-media-studio.example.json`](config/zoom-media-studio.example.json). These files are intentionally generic: real Drive links, recording paths, transcript content, customer identities, hashes, and manifests remain local.

## Internal-drive indexing (Macintosh HD)

The indexer supports internal disks as well as T9. For an internal-drive inventory, specify a local owner-only catalog and manifest explicitly. Use the existing protected/runtime exclusions; do not follow symlinks or index secrets. This is metadata-only, not content extraction.

```sh
umask 077
mkdir -p "$HOME/.prosper/macmini-index"
nice -n 15 python3 t9_indexer.py scan \
  --root "$HOME" \
  --database "$HOME/.prosper/macmini-index/catalog.sqlite" \
  --manifest "$HOME/.prosper/macmini-index/manifest.json" \
  --max-files 500000 --max-depth 64 --throttle-ms 5
```

Use selected non-overlapping roots for narrower scans. System and protected/runtime directories remain excluded. Check free space before scanning; a bounded scan may need additional passes. Keep catalogs and manifests local, never commit them. Internal-drive scanning does not authorize staging, deletion, external publication or scheduler activation.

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

## Recurring staging contract

The active worker runs no more often than every 30 minutes, uses `nice 15`, requires two consecutive idle checks, and stops work on user activity. It resumes only the existing approved manifest: it does not rescan roots, discover new files, or create duplicate staging folders. It must never traverse protected or runtime trees.

`scripts/idle_safe_stage_loop.sh` is started through `scripts/start_idle_safe_stage_worker.sh` in a detached screen session. That preserves the interactive user's T9 authorization, which macOS does not extend to LaunchAgent processes on this machine. The LaunchAgent plist is retained as a disabled template for a future native, T9-authorized persistent helper; it must not be re-enabled until that boundary is explicitly resolved.

The worker's only non-T9 artifact is a tiny macOS operational log. The detailed manifest, catalog, and staged data remain on T9. It survives while the logged-in session remains active; a reboot-safe implementation requires an explicit T9 privacy authorization rather than bypassing macOS controls.

## Durable AI workspace routing

`scripts/idle_safe_ai_migration.sh` is called by the same 30-minute screen worker. It handles only the explicitly named durable Codex workspace. After two idle checks and a no-open-files check, it copies the whole tree to T9 with macOS metadata, compares aggregate content and metadata digests before and after the copy, replaces the original directory with a symlink to T9, verifies that link, and only then releases the local tree. Resuming work or changing a source during the check retains the original.

Live application databases, SQLite journals, plugin runtimes, and caches stay on the internal drive: moving those to removable storage would make the running AI apps slower or unstable. New durable downloads and path-preserved workspaces are routed to T9 instead.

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

To resume that exact plan without rediscovery, use:

```sh
nice -n 15 python3 scripts/stage_copy_verify.py \
  --resume-manifest /Volumes/T9/04_Fleet-Ops/Control-Plane/t9-indexer/staging/<approved-plan>.json \
  --apply --require-idle --redis-proof
```

## Redis design

The pilot proves JSON, RediSearch, Streams, TimeSeries, Bloom, Cuckoo, TopK, Count-Min Sketch, t-digest, and an atomic Lua transition using aggregate-only values. Vector Set is deliberately deferred until a safe-text/embedding policy is approved; filenames and file contents are not embedded. Redis Functions are deferred until the idempotent worker contract is approved.

## Tests

```sh
python3 -m unittest discover -s tests -v
```
