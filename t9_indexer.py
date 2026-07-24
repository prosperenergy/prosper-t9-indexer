#!/usr/bin/env python3
"""Metadata-only, idle-safe catalog pilot for Prosper's T9 storage.

This tool deliberately has no copy, move, delete, unlink, or process-control
operation.  It inventories explicitly supplied roots, keeps the detailed map
in a local SQLite/FTS catalog on T9, and emits only aggregate metrics to the
optional Redis proof path.
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import uuid
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Sequence


SCHEMA_VERSION = "0.1"
T9_ROOT = Path("/Volumes/T9")
DEFAULT_STATE_DIR = T9_ROOT / "04_Fleet-Ops" / "Control-Plane" / "t9-indexer"
DEFAULT_DATABASE = DEFAULT_STATE_DIR / "t9_catalog.sqlite"
DEFAULT_MANIFEST = DEFAULT_STATE_DIR / "latest-pilot.json"
DEFAULT_MAX_FILES = 5_000
DEFAULT_MAX_DEPTH = 32
SAFETY_HOLD_SECONDS = 30 * 60

SKIP_DIRECTORY_NAMES = {
    ".git",
    ".hg",
    ".svn",
    ".trash",
    ".fseventsd",
    "node_modules",
    "__pycache__",
}
RUNTIME_COMPONENTS = {
    "applications",
    "library",
    "system",
    "private",
    "usr",
    "bin",
    "sbin",
    "var",
    "caches",
    ".cache",
    ".codex",
    ".npm",
}
PROTECTED_COMPONENTS = {
    "protect",
    "secrets-hold",
    ".ssh",
    ".gnupg",
    ".aws",
    ".config",
}
SECRET_NAME_MARKERS = (
    "secret",
    "credential",
    "password",
    "private_key",
    "apikey",
    "api_key",
    "auth.json",
)
SECRET_SUFFIXES = {
    ".env",
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".mobileprovision",
}
CODE_SUFFIXES = {
    ".py",
    ".js",
    ".ts",
    ".tsx",
    ".jsx",
    ".go",
    ".rs",
    ".java",
    ".rb",
    ".php",
    ".sh",
    ".zsh",
    ".toml",
    ".yaml",
    ".yml",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def as_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def relative_or_absolute(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def component_set(path: Path) -> set[str]:
    return {part.lower() for part in path.parts if part not in {"/", ""}}


def sensitivity_for(path: Path) -> str:
    """Classify from metadata only; never inspect file contents."""
    parts = component_set(path)
    name = path.name.lower()
    suffix = path.suffix.lower()
    if parts & PROTECTED_COMPONENTS or name == ".env" or suffix in SECRET_SUFFIXES:
        return "protected"
    if any(marker in name for marker in SECRET_NAME_MARKERS):
        return "protected"
    if parts & RUNTIME_COMPONENTS:
        return "runtime"
    return "normal"


def route_suggestion(path: Path, source_root: Path, modified_at: datetime, sensitivity: str) -> str:
    """Return a review-only T9 route.  This function never performs a move."""
    if sensitivity == "protected":
        return "PROTECT/secrets-hold (manual review)"
    if sensitivity == "runtime":
        return "keep-local-runtime"

    parts = component_set(path)
    year_month = f"{modified_at.year:04d}/{modified_at.month:02d}"
    name = path.name.lower()
    if "zoom" in parts or "zoom" in name:
        return f"07_Archives/Zoom/{year_month}"
    if "backup" in name or "backup" in parts:
        return f"00_BACKUPS/Prosper/{year_month}"
    if path.suffix.lower() in CODE_SUFFIXES:
        return "Developer/<validated-project>"
    root_name = source_root.name.lower()
    if root_name in {"desktop", "downloads"}:
        return f"00_INBOX/{source_root.name}/{year_month}"
    if root_name == "documents":
        return "01_Active/<classified-project>"
    if root_name in {"movies", "music", "pictures"}:
        return f"07_Archives/{source_root.name}/{year_month}"
    return "00_INBOX/Unsorted"


def zone_for(path: Path, source_root: Path) -> str:
    try:
        relative = path.relative_to(T9_ROOT)
    except ValueError:
        return source_root.name or "external"
    return relative.parts[0] if relative.parts else "T9-root"


@dataclass(frozen=True)
class FileRecord:
    path: str
    source_root: str
    relative_path: str
    name: str
    extension: str
    mime_type: str | None
    size_bytes: int
    mtime_ns: int
    modified_at: str
    zone: str
    sensitivity: str
    route_suggestion: str
    eligible_for_migration: bool
    eligibility_reason: str


@dataclass
class ScanStats:
    run_id: str
    started_at: str
    files_scanned: int = 0
    bytes_scanned: int = 0
    candidate_files: int = 0
    directories_seen: int = 0
    excluded_entries: int = 0
    protected_entries: int = 0
    errors: int = 0
    truncated: bool = False
    source_stats: dict[str, dict[str, int]] = field(default_factory=dict)
    zones: Counter[str] = field(default_factory=Counter)
    routes: Counter[str] = field(default_factory=Counter)

    def record(self, record: FileRecord) -> None:
        self.files_scanned += 1
        self.bytes_scanned += record.size_bytes
        self.candidate_files += int(record.eligible_for_migration)
        source = self.source_stats.setdefault(record.source_root, {"files": 0, "bytes": 0, "candidates": 0})
        source["files"] += 1
        source["bytes"] += record.size_bytes
        source["candidates"] += int(record.eligible_for_migration)
        self.zones[record.zone] += 1
        self.routes[record.route_suggestion] += 1

    def public_summary(self, completed_at: str, status: str = "completed") -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "run_id": self.run_id,
            "status": status,
            "started_at": self.started_at,
            "completed_at": completed_at,
            "mode": "metadata-only-dry-run",
            "moves_performed": 0,
            "deletes_performed": 0,
            "files_scanned": self.files_scanned,
            "bytes_scanned": self.bytes_scanned,
            "candidate_files": self.candidate_files,
            "directories_seen": self.directories_seen,
            "excluded_entries": self.excluded_entries,
            "protected_entries_not_cataloged": self.protected_entries,
            "errors": self.errors,
            "truncated": self.truncated,
            "source_stats": self.source_stats,
            "zone_counts": dict(sorted(self.zones.items())),
            "route_counts": dict(sorted(self.routes.items())),
            "privacy": {
                "file_contents_read": False,
                "raw_paths_in_manifest": False,
                "protected_entries_cataloged": False,
                "redis_payload": "aggregate-only",
            },
        }


class Catalog:
    def __init__(self, database_path: Path):
        self.database_path = database_path
        database_path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(database_path)
        # The catalog contains private local paths. Keep it readable only by
        # the workstation owner even when the volume's default umask is broad.
        os.chmod(database_path, 0o600)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA synchronous=NORMAL")
        self.connection.execute("PRAGMA busy_timeout=5000")
        self._initialize()

    def close(self) -> None:
        self.connection.close()

    def _initialize(self) -> None:
        self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS scan_runs (
                run_id TEXT PRIMARY KEY,
                started_at TEXT NOT NULL,
                completed_at TEXT,
                status TEXT NOT NULL,
                roots_json TEXT NOT NULL,
                max_files INTEGER NOT NULL,
                files_scanned INTEGER NOT NULL DEFAULT 0,
                candidate_files INTEGER NOT NULL DEFAULT 0,
                bytes_scanned INTEGER NOT NULL DEFAULT 0,
                errors INTEGER NOT NULL DEFAULT 0,
                truncated INTEGER NOT NULL DEFAULT 0,
                manifest_path TEXT
            );

            CREATE TABLE IF NOT EXISTS files (
                path TEXT PRIMARY KEY,
                source_root TEXT NOT NULL,
                relative_path TEXT NOT NULL,
                name TEXT NOT NULL,
                extension TEXT NOT NULL,
                mime_type TEXT,
                size_bytes INTEGER NOT NULL,
                mtime_ns INTEGER NOT NULL,
                modified_at TEXT NOT NULL,
                zone TEXT NOT NULL,
                sensitivity TEXT NOT NULL,
                route_suggestion TEXT NOT NULL,
                eligible_for_migration INTEGER NOT NULL,
                eligibility_reason TEXT NOT NULL,
                last_seen_run TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_files_seen ON files(last_seen_run);
            CREATE INDEX IF NOT EXISTS idx_files_route ON files(route_suggestion);
            CREATE INDEX IF NOT EXISTS idx_files_zone ON files(zone);
            CREATE VIRTUAL TABLE IF NOT EXISTS files_fts USING fts5(
                path UNINDEXED,
                name,
                extension,
                route_suggestion,
                tokenize='unicode61'
            );
            """
        )
        self.connection.commit()

    def begin_run(self, run_id: str, roots: Sequence[Path], max_files: int) -> None:
        self.connection.execute(
            """
            INSERT INTO scan_runs(run_id, started_at, status, roots_json, max_files)
            VALUES (?, ?, 'running', ?, ?)
            """,
            (run_id, utc_now(), as_json([str(root) for root in roots]), max_files),
        )
        self.connection.commit()

    def upsert(self, record: FileRecord, run_id: str) -> None:
        values = asdict(record)
        self.connection.execute(
            """
            INSERT INTO files(
                path, source_root, relative_path, name, extension, mime_type,
                size_bytes, mtime_ns, modified_at, zone, sensitivity,
                route_suggestion, eligible_for_migration, eligibility_reason,
                last_seen_run
            ) VALUES (
                :path, :source_root, :relative_path, :name, :extension, :mime_type,
                :size_bytes, :mtime_ns, :modified_at, :zone, :sensitivity,
                :route_suggestion, :eligible_for_migration, :eligibility_reason,
                :last_seen_run
            )
            ON CONFLICT(path) DO UPDATE SET
                source_root=excluded.source_root,
                relative_path=excluded.relative_path,
                name=excluded.name,
                extension=excluded.extension,
                mime_type=excluded.mime_type,
                size_bytes=excluded.size_bytes,
                mtime_ns=excluded.mtime_ns,
                modified_at=excluded.modified_at,
                zone=excluded.zone,
                sensitivity=excluded.sensitivity,
                route_suggestion=excluded.route_suggestion,
                eligible_for_migration=excluded.eligible_for_migration,
                eligibility_reason=excluded.eligibility_reason,
                last_seen_run=excluded.last_seen_run
            """,
            {**values, "eligible_for_migration": int(record.eligible_for_migration), "last_seen_run": run_id},
        )
        self.connection.execute("DELETE FROM files_fts WHERE path = ?", (record.path,))
        self.connection.execute(
            "INSERT INTO files_fts(path, name, extension, route_suggestion) VALUES (?, ?, ?, ?)",
            (record.path, record.name, record.extension, record.route_suggestion),
        )

    def checkpoint(self) -> None:
        self.connection.commit()

    def finish_run(self, stats: ScanStats, manifest_path: Path) -> None:
        self.connection.execute(
            """
            UPDATE scan_runs
            SET completed_at=?, status=?, files_scanned=?, candidate_files=?,
                bytes_scanned=?, errors=?, truncated=?, manifest_path=?
            WHERE run_id=?
            """,
            (
                utc_now(),
                "completed" if not stats.errors else "completed-with-errors",
                stats.files_scanned,
                stats.candidate_files,
                stats.bytes_scanned,
                stats.errors,
                int(stats.truncated),
                str(manifest_path),
                stats.run_id,
            ),
        )
        self.connection.commit()

    def route_plan(self, run_id: str) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            """
            SELECT route_suggestion, COUNT(*) AS files, COALESCE(SUM(size_bytes), 0) AS bytes,
                   SUM(eligible_for_migration) AS candidates
            FROM files
            WHERE last_seen_run=?
            GROUP BY route_suggestion
            ORDER BY bytes DESC, route_suggestion ASC
            """,
            (run_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def search(self, query: str, limit: int) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            """
            SELECT files.path, files.name, files.extension, files.size_bytes,
                   files.modified_at, files.zone, files.route_suggestion,
                   files.eligible_for_migration
            FROM files_fts
            JOIN files ON files.path = files_fts.path
            WHERE files_fts MATCH ?
            ORDER BY bm25(files_fts)
            LIMIT ?
            """,
            (query, limit),
        ).fetchall()
        return [dict(row) for row in rows]


def directory_action(path: Path) -> tuple[bool, str]:
    """Whether a directory can be traversed without touching a protected/runtime tree."""
    lowered = path.name.lower()
    if lowered in SKIP_DIRECTORY_NAMES:
        return False, "excluded-directory"
    sensitivity = sensitivity_for(path)
    if sensitivity == "protected":
        return False, "protected-directory"
    if sensitivity == "runtime":
        return False, "runtime-directory"
    return True, ""


def build_record(path: Path, source_root: Path, now_epoch: float) -> FileRecord | None:
    sensitivity = sensitivity_for(path)
    if sensitivity == "protected":
        return None
    try:
        stat = path.stat(follow_symlinks=False)
    except OSError:
        return None
    modified = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc)
    age_seconds = max(0, int(now_epoch - stat.st_mtime))
    is_runtime = sensitivity == "runtime"
    eligible = not is_runtime and age_seconds >= SAFETY_HOLD_SECONDS
    if is_runtime:
        reason = "runtime-path"
    elif age_seconds < SAFETY_HOLD_SECONDS:
        reason = f"younger-than-{SAFETY_HOLD_SECONDS}-seconds"
    else:
        reason = "review-required"
    mime_type, _ = mimetypes.guess_type(path.name, strict=False)
    return FileRecord(
        path=str(path),
        source_root=str(source_root),
        relative_path=relative_or_absolute(path, source_root),
        name=path.name,
        extension=path.suffix.lower(),
        mime_type=mime_type,
        size_bytes=stat.st_size,
        mtime_ns=stat.st_mtime_ns,
        modified_at=modified.replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        zone=zone_for(path, source_root),
        sensitivity=sensitivity,
        route_suggestion=route_suggestion(path, source_root, modified, sensitivity),
        eligible_for_migration=eligible,
        eligibility_reason=reason,
    )


def iter_files(root: Path, stats: ScanStats, max_depth: int) -> Iterator[Path]:
    stack: list[tuple[Path, int]] = [(root, 0)]
    while stack:
        current, depth = stack.pop()
        try:
            entries = list(os.scandir(current))
        except OSError:
            stats.errors += 1
            continue
        stats.directories_seen += 1
        for entry in entries:
            path = Path(entry.path)
            try:
                if entry.is_symlink():
                    stats.excluded_entries += 1
                    continue
                if entry.is_dir(follow_symlinks=False):
                    allowed, reason = directory_action(path)
                    if not allowed:
                        stats.excluded_entries += 1
                        stats.protected_entries += int(reason == "protected-directory")
                    elif depth < max_depth:
                        stack.append((path, depth + 1))
                    else:
                        stats.excluded_entries += 1
                    continue
                if entry.is_file(follow_symlinks=False):
                    yield path
            except OSError:
                stats.errors += 1


def scan(
    catalog: Catalog,
    roots: Sequence[Path],
    max_files: int,
    max_depth: int,
    throttle_ms: int,
    manifest_path: Path,
) -> dict[str, Any]:
    run_id = uuid.uuid4().hex
    stats = ScanStats(run_id=run_id, started_at=utc_now())
    catalog.begin_run(run_id, roots, max_files)
    now_epoch = time.time()
    try:
        for root in roots:
            if stats.files_scanned >= max_files:
                stats.truncated = True
                break
            if not root.is_dir():
                stats.errors += 1
                continue
            allowed, reason = directory_action(root)
            if not allowed:
                stats.excluded_entries += 1
                stats.protected_entries += int(reason == "protected-directory")
                continue
            for path in iter_files(root, stats, max_depth):
                if stats.files_scanned >= max_files:
                    stats.truncated = True
                    break
                record = build_record(path, root, now_epoch)
                if record is None:
                    stats.protected_entries += 1
                    continue
                catalog.upsert(record, run_id)
                stats.record(record)
                if stats.files_scanned % 250 == 0:
                    catalog.checkpoint()
                    if throttle_ms:
                        time.sleep(throttle_ms / 1000)
        catalog.checkpoint()
        completed_at = utc_now()
        summary = stats.public_summary(completed_at, "completed" if not stats.errors else "completed-with-errors")
        summary["route_plan"] = catalog.route_plan(run_id)
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.chmod(manifest_path, 0o600)
        catalog.finish_run(stats, manifest_path)
        return summary
    except Exception:
        catalog.connection.execute(
            "UPDATE scan_runs SET completed_at=?, status='failed', errors=? WHERE run_id=?",
            (utc_now(), stats.errors + 1, run_id),
        )
        catalog.connection.commit()
        raise


def parse_cpu_idle() -> float | None:
    try:
        result = subprocess.run(
            ["/usr/bin/top", "-l", "1", "-n", "0"],
            text=True,
            capture_output=True,
            timeout=8,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = re.search(r"([0-9]+(?:\.[0-9]+)?)%\s+idle", result.stdout, flags=re.IGNORECASE)
    return float(match.group(1)) if match else None


def parse_user_idle_seconds() -> float | None:
    try:
        result = subprocess.run(
            ["/usr/sbin/ioreg", "-c", "IOHIDSystem"],
            text=True,
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = re.search(r'"HIDIdleTime"\s*=\s*(\d+)', result.stdout)
    return int(match.group(1)) / 1_000_000_000 if match else None


def idle_gate(min_cpu_idle: float, min_user_idle_seconds: int, min_free_gib: float) -> dict[str, Any]:
    usage = shutil.disk_usage(T9_ROOT) if T9_ROOT.is_dir() else None
    free_gib = round(usage.free / (1024**3), 2) if usage else None
    cpu_idle = parse_cpu_idle()
    user_idle_seconds = parse_user_idle_seconds()
    checks = {
        "t9_mounted": T9_ROOT.is_dir(),
        "t9_writable": os.access(T9_ROOT, os.W_OK),
        "t9_free_space": free_gib is not None and free_gib >= min_free_gib,
        "cpu_idle": cpu_idle is not None and cpu_idle >= min_cpu_idle,
        "user_idle": user_idle_seconds is not None and user_idle_seconds >= min_user_idle_seconds,
    }
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "cpu_idle_percent": cpu_idle,
        "user_idle_seconds": user_idle_seconds,
        "t9_free_gib": free_gib,
        "thresholds": {
            "min_cpu_idle_percent": min_cpu_idle,
            "min_user_idle_seconds": min_user_idle_seconds,
            "min_t9_free_gib": min_free_gib,
        },
    }


def redis_call(*args: str) -> Any:
    result = subprocess.run(
        ["redis-prosper", "--json", *args],
        text=True,
        capture_output=True,
        timeout=20,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip() or "redis command failed")
    output = result.stdout.strip()
    try:
        return json.loads(output)
    except json.JSONDecodeError:
        return output


def ensure_redis_key(key: str, create_command: Sequence[str]) -> None:
    if int(redis_call("EXISTS", key)) == 0:
        redis_call(*create_command)


def redis_safe_payload(summary: dict[str, Any]) -> dict[str, Any]:
    """The network payload intentionally excludes paths, filenames, and document text."""
    return {
        "schema_version": SCHEMA_VERSION,
        "run_id": summary["run_id"],
        "status": summary["status"],
        "mode": summary["mode"],
        "completed_at": summary["completed_at"],
        "files_scanned": summary["files_scanned"],
        "bytes_scanned": summary["bytes_scanned"],
        "candidate_files": summary["candidate_files"],
        "truncated": summary["truncated"],
        "privacy": summary["privacy"],
    }


def write_redis_pilot_proof(summary: dict[str, Any]) -> dict[str, Any]:
    """Exercise safe Redis modules with aggregate-only, short-lived pilot telemetry."""
    run_id = summary["run_id"]
    prefix = "prosper:t9:indexer:pilot:"
    key = f"{prefix}{run_id}"
    payload = redis_safe_payload(summary)
    outcomes: dict[str, Any] = {"key": key, "modules": {}, "deferred": {}}

    redis_call("JSON.SET", key, "$", as_json(payload))
    outcomes["modules"]["json"] = "ok"

    index_name = "idx:prosper:t9:indexer:pilot"
    indexes = redis_call("FT._LIST")
    if index_name not in indexes:
        redis_call(
            "FT.CREATE", index_name, "ON", "JSON", "PREFIX", "1", prefix,
            "SCHEMA", "$.run_id", "AS", "run_id", "TAG",
            "$.status", "AS", "status", "TAG",
            "$.files_scanned", "AS", "files_scanned", "NUMERIC", "SORTABLE",
        )
    redis_call("FT.SEARCH", index_name, f"@run_id:{{{run_id}}}", "LIMIT", "0", "1")
    outcomes["modules"]["search"] = "ok"

    stream_id = redis_call(
        "XADD", "prosper:t9:indexer:events", "MAXLEN", "~", "10000", "*",
        "kind", "metadata-only-pilot", "run_id", run_id,
        "files_scanned", str(summary["files_scanned"]),
        "status", summary["status"], "ts", summary["completed_at"],
    )
    outcomes["modules"]["streams"] = stream_id

    ts_key = "prosper:t9:indexer:metrics:files_scanned"
    ensure_redis_key(ts_key, ("TS.CREATE", ts_key, "RETENTION", "604800000", "DUPLICATE_POLICY", "LAST"))
    redis_call("TS.ADD", ts_key, "*", str(summary["files_scanned"]))
    outcomes["modules"]["timeseries"] = "ok"

    bf_key = "prosper:t9:indexer:telemetry:run-bloom"
    cf_key = "prosper:t9:indexer:telemetry:run-cuckoo"
    redis_call("BF.ADD", bf_key, run_id)
    redis_call("CF.ADD", cf_key, run_id)
    outcomes["modules"]["bloom"] = "ok"
    outcomes["modules"]["cuckoo"] = "ok"

    topk_key = "prosper:t9:indexer:telemetry:routes"
    ensure_redis_key(topk_key, ("TOPK.RESERVE", topk_key, "10", "100", "7", "0.9"))
    redis_call("TOPK.ADD", topk_key, "metadata-only-pilot")
    outcomes["modules"]["topk"] = "ok"

    cms_key = "prosper:t9:indexer:telemetry:operation-counts"
    ensure_redis_key(cms_key, ("CMS.INITBYDIM", cms_key, "100", "5"))
    redis_call("CMS.INCRBY", cms_key, "metadata-only-pilot", "1")
    outcomes["modules"]["cms"] = "ok"

    digest_key = "prosper:t9:indexer:telemetry:files-per-run"
    ensure_redis_key(digest_key, ("TDIGEST.CREATE", digest_key, "COMPRESSION", "100"))
    redis_call("TDIGEST.ADD", digest_key, str(summary["files_scanned"]))
    outcomes["modules"]["tdigest"] = "ok"

    redis_call(
        "EVAL",
        "redis.call('HSET', KEYS[1], 'last_run', ARGV[1], 'status', ARGV[2]); return 1",
        "1", "prosper:t9:indexer:pilot:state", run_id, summary["status"],
    )
    outcomes["modules"]["atomic_lua"] = "ok"

    outcomes["deferred"]["vectorset"] = "requires an explicit safe-text policy; filenames and file contents are never embedded"
    outcomes["deferred"]["redis_functions"] = "deferred until the idempotent worker contract is approved; the pilot used an atomic Lua proof instead"
    return outcomes


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    scan_parser = subparsers.add_parser("scan", help="run a bounded metadata-only inventory")
    scan_parser.add_argument("--root", action="append", required=True, type=Path, help="root to inventory; repeatable")
    scan_parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    scan_parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    scan_parser.add_argument("--max-files", type=int, default=DEFAULT_MAX_FILES)
    scan_parser.add_argument("--max-depth", type=int, default=DEFAULT_MAX_DEPTH)
    scan_parser.add_argument("--throttle-ms", type=int, default=3, help="sleep after every 250 files")
    scan_parser.add_argument("--require-idle", action="store_true")
    scan_parser.add_argument("--min-cpu-idle", type=float, default=85.0)
    scan_parser.add_argument("--min-user-idle-seconds", type=int, default=600)
    scan_parser.add_argument("--min-t9-free-gib", type=float, default=100.0)
    scan_parser.add_argument("--redis-proof", action="store_true", help="write aggregate-only pilot telemetry to Redis")

    search_parser = subparsers.add_parser("search", help="search the local FTS catalog")
    search_parser.add_argument("query")
    search_parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    search_parser.add_argument("--limit", type=int, default=20)

    plan_parser = subparsers.add_parser("plan", help="show route totals for one local scan run")
    plan_parser.add_argument("run_id")
    plan_parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)

    gate_parser = subparsers.add_parser("idle-gate", help="report whether an automated scan may start")
    gate_parser.add_argument("--min-cpu-idle", type=float, default=85.0)
    gate_parser.add_argument("--min-user-idle-seconds", type=int, default=600)
    gate_parser.add_argument("--min-t9-free-gib", type=float, default=100.0)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = make_parser()
    args = parser.parse_args(argv)
    if args.command == "idle-gate":
        print(json.dumps(idle_gate(args.min_cpu_idle, args.min_user_idle_seconds, args.min_t9_free_gib), indent=2, sort_keys=True))
        return 0

    catalog = Catalog(args.database)
    try:
        if args.command == "search":
            print(json.dumps(catalog.search(args.query, args.limit), indent=2, sort_keys=True))
            return 0
        if args.command == "plan":
            print(json.dumps(catalog.route_plan(args.run_id), indent=2, sort_keys=True))
            return 0

        if args.max_files <= 0 or args.max_depth < 0 or args.throttle_ms < 0:
            parser.error("max-files must be positive; max-depth and throttle-ms cannot be negative")
        if args.require_idle:
            gate = idle_gate(args.min_cpu_idle, args.min_user_idle_seconds, args.min_t9_free_gib)
            if not gate["passed"]:
                print(json.dumps({"status": "idle-gate-blocked", "gate": gate}, indent=2, sort_keys=True))
                return 3
        roots = [root.expanduser().absolute() for root in args.root]
        summary = scan(catalog, roots, args.max_files, args.max_depth, args.throttle_ms, args.manifest)
        if args.redis_proof:
            summary["redis_proof"] = write_redis_pilot_proof(summary)
            args.manifest.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            os.chmod(args.manifest, 0o600)
        print(json.dumps(summary, indent=2, sort_keys=True))
        return 0
    finally:
        catalog.close()


if __name__ == "__main__":
    raise SystemExit(main())
