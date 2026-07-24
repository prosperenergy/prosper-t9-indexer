#!/usr/bin/env python3
"""Verify an already-copied T9 file without changing either copy."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import uuid
from pathlib import Path

from stage_copy_verify import StageEntry, sha256_file, write_detailed_manifest


DESTINATION_ONLY_XATTRS = {"com.apple.provenance"}


def comparable_xattr_digest(path: Path) -> str:
    """Hash xattrs while ignoring T9's destination-only provenance stamp."""
    names = subprocess.run(
        ["/usr/bin/xattr", str(path)], capture_output=True, text=True, check=False
    )
    if names.returncode:
        raise RuntimeError("xattr could not list metadata")
    digest = hashlib.sha256()
    for name in sorted(line for line in names.stdout.splitlines() if line not in DESTINATION_ONLY_XATTRS):
        value = subprocess.run(
            ["/usr/bin/xattr", "-p", "-x", name, str(path)], capture_output=True, check=False
        )
        if value.returncode:
            raise RuntimeError("xattr could not read metadata")
        digest.update(name.encode("utf-8"))
        digest.update(b"\\0")
        digest.update(value.stdout)
        digest.update(b"\\0")
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args()

    source = args.source.expanduser().absolute()
    destination = args.destination.expanduser().absolute()
    if not source.is_file() or not destination.is_file():
        raise SystemExit("source and destination must both be regular files")

    run_id = uuid.uuid4().hex
    entry = StageEntry(
        source=str(source),
        destination=str(destination),
        relative_path=source.name,
        source_root=str(source.parent),
        size_bytes=source.stat().st_size,
        status="planned",
        reason="verify-existing-copy-no-source-release",
    )
    try:
        entry.source_sha256_before = sha256_file(source)
        entry.source_xattr_sha256 = comparable_xattr_digest(source)
        entry.destination_sha256 = sha256_file(destination)
        entry.destination_xattr_sha256 = comparable_xattr_digest(destination)
        entry.source_sha256_after = sha256_file(source)
        verified = (
            entry.source_sha256_before == entry.destination_sha256 == entry.source_sha256_after
            and entry.source_xattr_sha256 == entry.destination_xattr_sha256
            and source.lstat().st_size == destination.lstat().st_size
        )
        entry.status = "verified" if verified else "failed"
        entry.reason = "existing-copy-checksum-xattr-verified" if verified else "verification-mismatch-source-retained"
    except (OSError, RuntimeError) as exc:
        entry.status = "failed"
        entry.reason = f"verification-error:{type(exc).__name__}"
    write_detailed_manifest(args.manifest.expanduser().absolute(), run_id, [entry])
    print(json.dumps({
        "status": entry.status,
        "bytes": entry.size_bytes,
        "source_released": 0,
        "manifest_owner_only": True,
    }, sort_keys=True))
    return 0 if entry.status in {"verified", "already-verified"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
