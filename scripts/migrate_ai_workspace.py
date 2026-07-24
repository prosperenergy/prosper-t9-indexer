#!/usr/bin/env python3
"""Idle-safe, path-preserving relocation of a durable AI workspace to T9."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path


T9_ROOT = Path("/Volumes/T9")
OWNER_ONLY = 0o600


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def xattr_digest(path: Path) -> bytes:
    """Digest metadata without retaining or emitting its values."""
    result = subprocess.run(["/usr/bin/xattr", str(path)], capture_output=True, text=True, check=False)
    if result.returncode:
        raise RuntimeError("metadata listing failed")
    digest = hashlib.sha256()
    for name in sorted(line for line in result.stdout.splitlines() if line != "com.apple.provenance"):
        value = subprocess.run(["/usr/bin/xattr", "-p", "-x", name, str(path)], capture_output=True, check=False)
        if value.returncode:
            raise RuntimeError("metadata read failed")
        digest.update(name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(value.stdout)
        digest.update(b"\0")
    return digest.digest()


def tree_digest(root: Path) -> tuple[str, int, int]:
    """Return an aggregate content-and-metadata digest without exposing paths."""
    digest = hashlib.sha256()
    files = total_bytes = 0
    for path in sorted(root.rglob("*"), key=lambda item: str(item.relative_to(root))):
        relative = str(path.relative_to(root)).encode("utf-8", "surrogateescape")
        stat = path.lstat()
        digest.update(relative)
        digest.update(b"\0")
        digest.update(xattr_digest(path))
        if path.is_symlink():
            digest.update(b"L\0")
            digest.update(os.readlink(path).encode("utf-8", "surrogateescape"))
        elif path.is_dir():
            digest.update(b"D\0")
        elif path.is_file():
            digest.update(b"F\0")
            content = hashlib.sha256()
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    content.update(block)
            digest.update(content.digest())
            files += 1
            total_bytes += stat.st_size
        else:
            raise RuntimeError("unsupported filesystem entry")
    return digest.hexdigest(), files, total_bytes


def has_open_files(source: Path) -> bool:
    result = subprocess.run(["/usr/sbin/lsof", "-nP"], capture_output=True, text=True, check=False)
    if result.returncode not in {0, 1}:
        raise RuntimeError("open-file check unavailable")
    prefix = f"{source}/"
    return any(prefix in line for line in result.stdout.splitlines())


def write_manifest(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.chmod(temporary, OWNER_ONLY)
        os.replace(temporary, path)
        os.chmod(path, OWNER_ONLY)
    finally:
        temporary.unlink(missing_ok=True)


def migrate(source: Path, destination: Path, manifest: Path) -> dict:
    if not source.is_dir() or source.is_symlink() or destination.exists():
        raise RuntimeError("source or destination is not in the required state")
    if source == destination or T9_ROOT not in destination.parents:
        raise RuntimeError("destination must be a new directory inside T9")
    if has_open_files(source):
        return {"status": "deferred-open-files", "sources_released": 0}

    started = utc_now()
    before, files, total_bytes = tree_digest(source)
    if has_open_files(source):
        return {"status": "deferred-open-files", "sources_released": 0}

    stage = destination.with_name(f".{destination.name}.stage-{uuid.uuid4().hex}")
    try:
        stage.parent.mkdir(parents=True, exist_ok=True)
        copy = subprocess.run(["/usr/bin/ditto", "--rsrc", "--extattr", str(source), str(stage)], check=False)
        if copy.returncode:
            raise RuntimeError("copy failed")
        destination_digest, destination_files, destination_bytes = tree_digest(stage)
        after, after_files, after_bytes = tree_digest(source)
        verified = before == after == destination_digest and (files, total_bytes) == (after_files, after_bytes) == (destination_files, destination_bytes)
        if not verified:
            return {"status": "verification-failed-source-retained", "sources_released": 0}
        os.rename(stage, destination)
        holding = source.with_name(f".{source.name}.t9-release-{uuid.uuid4().hex}")
        os.rename(source, holding)
        try:
            os.symlink(destination, source)
            if not source.is_symlink() or source.resolve() != destination.resolve():
                raise RuntimeError("path-preserving link verification failed")
            shutil.rmtree(holding)
        except Exception:
            if source.is_symlink():
                source.unlink()
            if holding.exists():
                os.rename(holding, source)
            raise
        result = {
            "status": "migrated-verified-path-preserved",
            "sources_released": 1,
            "files": files,
            "bytes": total_bytes,
            "started_at": started,
            "completed_at": utc_now(),
        }
        write_manifest(manifest, {"local_only": True, "source": str(source), "destination": str(destination), **result})
        return result
    finally:
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = migrate(args.source.expanduser().absolute(), args.destination.expanduser().absolute(), args.manifest.expanduser().absolute())
    except (OSError, RuntimeError) as exc:
        result = {"status": f"failed-{type(exc).__name__}", "sources_released": 0}
        print(json.dumps(result, sort_keys=True))
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
