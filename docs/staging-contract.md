# Copy-and-Verify Staging Contract

This phase creates T9 copies only. It does not move, rename, delete, release, or modify a source file.

## Eligibility

- Roots are limited to Desktop, Downloads, Documents, Movies, Music, and Pictures.
- Protected paths, hidden paths, symlinks, runtime trees, and files newer than 30 minutes are excluded.
- The first production batches use only Desktop and Downloads because their route is deterministic: dated `00_INBOX/Desktop-Routed` staging folders.
- Each batch is capped at 250 files and 2 GB.

## Verification

For every copied file the worker records, locally and owner-only:

1. Source SHA-256 before copy.
2. Source extended-attribute digest.
3. T9 copy via macOS `ditto --rsrc --extattr`.
4. Destination SHA-256 and extended-attribute digest.
5. Source SHA-256 after copy and size comparison.

Only an exact match is `verified`. Any mismatch leaves both files in place and marks the local manifest as failed.

## Release Gate

No staged source is released in this phase. After Craig reviews a verified manifest, a separate exact approval is required for any source move, archive, or deletion. The rollback state is simply the intact original plus the local staging manifest.
