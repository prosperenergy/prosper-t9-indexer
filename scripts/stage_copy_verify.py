#!/usr/bin/env python3
"""Copy safe intake files to T9, verify them, and preserve every source.

This is the approved staging phase after the metadata-only pilot. It never
renames, moves, deletes, releases, or edits source files. Detailed manifests
with local paths and hashes stay owner-only on T9; any Redis proof is aggregate
only. The command is deliberately bounded and must be invoked with --apply to
copy anything.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from t9_indexer import (  # noqa: E402
    SAFETY_HOLD_SECONDS,
    T9_ROOT,
    ScanStats,
    build_record,
    idle_gate,
    iter_files,
    redis_call,
    utc_now,
)


STAGING_SCHEMA_VERSION = "0.1"
DEFAULT_MANIFEST_DIR = T9_ROOT / "04_Fleet-Ops" / "Control-Plane" / "t9-indexer" / "staging"
DEFAULT_MAX_FILES = 250
DEFAULT_MAX_BYTES = 2 * 1024**3
DEFAULT_MAX_DEPTH = 18
ALLOWED_ROOT_NAMES = {"desktop", "downloads", "documents", "movies", "music", "pictures"}


@dataclass
class StageEntry:
    source: str
    destination: str
    relative_path: str
    source_root: str
    size_bytes: int
    status: str
    reason: str
    source_sha256_before: str | None = None
    source_sha256_after: str | None = None
    destination_sha256: str | None = None
    source_xattr_sha256: str | None = None
    destination_xattr_sha256: str | None = None


@dataclass
class StageStats:
    run_id: str
    started_at: str
    apply: bool
    scanned_files: int = 0
    planned_files: int = 0
    planned_bytes: int = 0
    copied_files: int = 0
    copied_bytes: int = 0
    verified_files: int = 0
    already_verified_files: int = 0
    skipped_files: int = 0
    failed_files: int = 0
    excluded_entries: int = 0
    protected_entries: int = 0
    truncated: bool = False
    entries: list[StageEntry] = field(default_factory=list)

    def public_summary(self, completed_at: str, manifest_path: Path, status: str) -> dict[str, Any]:
        return {
            "schema_version": STAGING_SCHEMA_VERSION,
            "run_id": self.run_id,
            "status": status,
            "started_at": self.started_at,
            "completed_at": completed_at,
            "mode": "copy-and-verify-staging" if self.apply else "copy-and-verify-plan",
            "sources_released": 0,
            "sources_deleted": 0,
            "scanned_files": self.scanned_files,
            "planned_files": self.planned_files,
            "planned_bytes": self.planned_bytes,
            "copied_files": self.copied_files,
            "copied_bytes": self.copied_bytes,
            "verified_files": self.verified_files,
            "already_verified_files": self.already_verified_files,
            "skipped_files": self.skipped_files,
            "failed_files": self.failed_files,
            "excluded_entries": self.excluded_entries,
            "protected_entries_not_staged": self.protected_entries,
            "truncated": self.truncated,
            "local_manifest": str(manifest_path),
            "privacy": {
                "raw_paths_external": False,
                "file_contents_external": False,
                "detailed_manifest_local_only": True,
                "source_release_requires_separate_approval": True,
            },
        }


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def xattr_digest(path: Path) -> str:
    """Hash a stable xattr listing without copying its potentially private values elsewhere."""
    executable = shutil.which("xattr")
    if not executable:
        raise RuntimeError("xattr command is unavailable; refusing an unverifiable stage")
    result = subprocess.run([executable, "-l", str(path)], capture_output=True, check=False)
    if result.returncode:
        raise RuntimeError(f"xattr could not read metadata for {path.name}")
    return hashlib.sha256(result.stdout).hexdigest()


def safe_relative(path: Path, source_root: Path) -> Path:
    relative = path.relative_to(source_root)
    if not relative.parts or any(part in {"", ".", ".."} for part in relative.parts):
        raise ValueError("unsafe relative path")
    if any(part.startswith(".") for part in relative.parts):
        raise ValueError("hidden path is not eligible for staging")
    return relative


def stage_parent(target_root: Path, source_root: Path, now: datetime, run_id: str) -> Path:
    stamp = now.strftime("%Y-%m-%d")
    root_name = source_root.name.lower()
    if root_name in {"desktop", "downloads"}:
        return target_root / "00_INBOX" / "Desktop-Routed" / stamp / source_root.name / f"stage-{run_id[:10]}"
    if root_name == "documents":
        return target_root / "00_INBOX" / "Documents-Staged" / stamp / f"stage-{run_id[:10]}"
    if root_name in {"movies", "music", "pictures"}:
        return target_root / "00_INBOX" / f"{source_root.name}-Staged" / stamp / f"stage-{run_id[:10]}"
    raise ValueError(f"root is not allowed for staging: {source_root.name}")


def destination_for(path: Path, source_root: Path, target_root: Path, now: datetime, run_id: str) -> Path:
    relative = safe_relative(path, source_root)
    destination = stage_parent(target_root, source_root, now, run_id) / relative
    try:
        destination.relative_to(target_root)
    except ValueError as exc:
        raise ValueError("destination escaped target root") from exc
    return destination


def collision_destination(destination: Path, run_id: str) -> Path:
    suffix = destination.suffix
    stem = destination.name[:-len(suffix)] if suffix else destination.name
    return destination.with_name(f"{stem}--stage-{run_id[:10]}{suffix}")


def copy_with_metadata(source: Path, destination: Path) -> None:
    ditto = Path("/usr/bin/ditto")
    if not ditto.exists():
        raise RuntimeError("ditto is unavailable; refusing to copy without metadata preservation")
    destination.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        [str(ditto), "--rsrc", "--extattr", str(source), str(destination)],
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "ditto failed")


def is_allowed_root(root: Path) -> bool:
    return root.name.lower() in ALLOWED_ROOT_NAMES


def stage_candidates(
    roots: Sequence[Path],
    target_root: Path,
    manifest_dir: Path,
    max_files: int,
    max_bytes: int,
    max_depth: int,
    throttle_ms: int,
    apply: bool,
) -> tuple[dict[str, Any], Path]:
    if not target_root.is_dir() or not os.access(target_root, os.W_OK):
        raise RuntimeError("T9 target root is unavailable or not writable")
    run_id = uuid.uuid4().hex
    now = datetime.now(timezone.utc)
    stats = StageStats(run_id=run_id, started_at=utc_now(), apply=apply)
    source_now = time.time()

    for source_root in roots:
        if stats.planned_files >= max_files:
            stats.truncated = True
            break
        if not is_allowed_root(source_root) or not source_root.is_dir():
            stats.skipped_files += 1
            continue
        traversal = ScanStats(run_id=run_id, started_at=stats.started_at)
        for source in iter_files(source_root, traversal, max_depth):
            if stats.planned_files >= max_files:
                stats.truncated = True
                break
            stats.scanned_files += 1
            record = build_record(source, source_root, source_now)
            if record is None:
                stats.protected_entries += 1
                continue
            if record.sensitivity != "normal" or not record.eligible_for_migration:
                stats.skipped_files += 1
                continue
            try:
                destination = destination_for(source, source_root, target_root, now, run_id)
            except ValueError:
                stats.skipped_files += 1
                continue
            if record.size_bytes > max_bytes:
                stats.skipped_files += 1
                continue
            if stats.planned_bytes + record.size_bytes > max_bytes:
                stats.truncated = True
                continue

            entry = StageEntry(
                source=str(source),
                destination=str(destination),
                relative_path=record.relative_path,
                source_root=str(source_root),
                size_bytes=record.size_bytes,
                status="planned",
                reason="source-retained-awaiting-release-approval",
            )
            stats.planned_files += 1
            stats.planned_bytes += record.size_bytes
            if apply:
                stage_entry(entry, run_id)
                if entry.status == "verified":
                    stats.copied_files += 1
                    stats.copied_bytes += record.size_bytes
                    stats.verified_files += 1
                elif entry.status == "already-verified":
                    stats.already_verified_files += 1
                    stats.verified_files += 1
                elif entry.status == "failed":
                    stats.failed_files += 1
            stats.entries.append(entry)
            if stats.planned_files % 25 == 0 and throttle_ms:
                time.sleep(throttle_ms / 1000)
        stats.excluded_entries += traversal.excluded_entries
        stats.protected_entries += traversal.protected_entries

    manifest_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = manifest_dir / f"stage-{run_id}.json"
    detailed = {
        "schema_version": STAGING_SCHEMA_VERSION,
        "run_id": run_id,
        "local_only": True,
        "sources_released": 0,
        "entries": [asdict(entry) for entry in stats.entries],
    }
    manifest_path.write_text(json.dumps(detailed, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.chmod(manifest_path, 0o600)
    status = "completed" if not stats.failed_files else "completed-with-errors"
    summary = stats.public_summary(utc_now(), manifest_path, status)
    return summary, manifest_path


def stage_entry(entry: StageEntry, run_id: str) -> None:
    source = Path(entry.source)
    destination = Path(entry.destination)
    try:
        entry.source_sha256_before = sha256_file(source)
        entry.source_xattr_sha256 = xattr_digest(source)
        if destination.exists():
            existing_hash = sha256_file(destination)
            existing_xattr = xattr_digest(destination)
            if existing_hash == entry.source_sha256_before and existing_xattr == entry.source_xattr_sha256:
                entry.destination_sha256 = existing_hash
                entry.destination_xattr_sha256 = existing_xattr
                entry.source_sha256_after = sha256_file(source)
                entry.status = "already-verified" if entry.source_sha256_after == entry.source_sha256_before else "failed"
                entry.reason = "identical-existing-copy" if entry.status == "already-verified" else "source-changed-during-verification"
                return
            destination = collision_destination(destination, run_id)
            entry.destination = str(destination)

        copy_with_metadata(source, destination)
        entry.destination_sha256 = sha256_file(destination)
        entry.destination_xattr_sha256 = xattr_digest(destination)
        entry.source_sha256_after = sha256_file(source)
        verified = (
            entry.source_sha256_before == entry.destination_sha256 == entry.source_sha256_after
            and entry.source_xattr_sha256 == entry.destination_xattr_sha256
            and source.stat(follow_symlinks=False).st_size == destination.stat(follow_symlinks=False).st_size
        )
        entry.status = "verified" if verified else "failed"
        entry.reason = "copy-and-checksum-xattr-verified" if verified else "verification-mismatch-source-retained"
    except (OSError, RuntimeError) as exc:
        entry.status = "failed"
        entry.reason = f"verification-error:{type(exc).__name__}"


def two_step_idle_gate(min_cpu_idle: float, min_user_idle_seconds: int, min_free_gib: float) -> dict[str, Any]:
    first = idle_gate(min_cpu_idle, min_user_idle_seconds, min_free_gib)
    if not first["passed"]:
        return {"passed": False, "first": first, "second": None}
    time.sleep(20)
    second = idle_gate(min_cpu_idle, min_user_idle_seconds, min_free_gib)
    return {"passed": second["passed"], "first": first, "second": second}


def write_redis_stage_proof(summary: dict[str, Any]) -> dict[str, Any]:
    payload = {
        "schema_version": STAGING_SCHEMA_VERSION,
        "run_id": summary["run_id"],
        "status": summary["status"],
        "mode": summary["mode"],
        "completed_at": summary["completed_at"],
        "planned_files": summary["planned_files"],
        "copied_files": summary["copied_files"],
        "verified_files": summary["verified_files"],
        "copied_bytes": summary["copied_bytes"],
        "sources_released": 0,
    }
    key = f"prosper:t9:indexer:stage:{summary['run_id']}"
    redis_call("JSON.SET", key, "$", json.dumps(payload, sort_keys=True, separators=(",", ":")))
    stream_id = redis_call(
        "XADD", "prosper:t9:indexer:events", "MAXLEN", "~", "10000", "*",
        "kind", "copy-and-verify-stage", "run_id", summary["run_id"],
        "planned_files", str(summary["planned_files"]), "verified_files", str(summary["verified_files"]),
        "sources_released", "0", "status", summary["status"], "ts", summary["completed_at"],
    )
    return {"key": key, "stream_id": stream_id, "raw_paths_sent": False}


def parser() -> argparse.ArgumentParser:
    value = argparse.ArgumentParser(description=__doc__)
    value.add_argument("--root", action="append", required=True, type=Path, help="Desktop, Downloads, Documents, Movies, Music, or Pictures root")
    value.add_argument("--target-root", type=Path, default=T9_ROOT)
    value.add_argument("--manifest-dir", type=Path, default=DEFAULT_MANIFEST_DIR)
    value.add_argument("--max-files", type=int, default=DEFAULT_MAX_FILES)
    value.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES)
    value.add_argument("--max-depth", type=int, default=DEFAULT_MAX_DEPTH)
    value.add_argument("--throttle-ms", type=int, default=10)
    value.add_argument("--apply", action="store_true", help="copy only after the idle gate passes")
    value.add_argument("--require-idle", action="store_true")
    value.add_argument("--min-cpu-idle", type=float, default=85.0)
    value.add_argument("--min-user-idle-seconds", type=int, default=600)
    value.add_argument("--min-t9-free-gib", type=float, default=100.0)
    value.add_argument("--redis-proof", action="store_true")
    return value


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.max_files <= 0 or args.max_bytes <= 0 or args.max_depth < 0 or args.throttle_ms < 0:
        raise SystemExit("invalid staging limits")
    if args.apply and args.require_idle:
        gate = two_step_idle_gate(args.min_cpu_idle, args.min_user_idle_seconds, args.min_t9_free_gib)
        if not gate["passed"]:
            print(json.dumps({"status": "idle-gate-blocked", "gate": gate}, indent=2, sort_keys=True))
            return 3
    roots = [root.expanduser().absolute() for root in args.root]
    summary, _ = stage_candidates(
        roots, args.target_root, args.manifest_dir, args.max_files, args.max_bytes,
        args.max_depth, args.throttle_ms, args.apply,
    )
    if args.redis_proof and args.apply:
        summary["redis_proof"] = write_redis_stage_proof(summary)
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0 if summary["failed_files"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
