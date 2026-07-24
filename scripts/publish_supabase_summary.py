#!/usr/bin/env python3
"""Publish a redacted catalog-run summary to existing Supabase ledgers.

This intentionally uses existing tables only. It refuses manifests that do not
assert the privacy contract and never uploads paths, filenames, hashes, or
document content.
"""

from __future__ import annotations

import argparse
import json
import os
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


DEFAULT_SOURCE_ID = "wiki/engineering/t9-storage-indexer-pilot"


def request(base: str, key: str, method: str, table: str, query: str = "", payload: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    headers = {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Prefer": "return=representation",
    }
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(f"{base}/rest/v1/{table}{query}", data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=20) as response:
        return json.load(response)


def safe_summary(manifest: dict[str, Any]) -> dict[str, Any]:
    privacy = manifest.get("privacy", {})
    if privacy.get("raw_paths_in_manifest") is not False or privacy.get("file_contents_read") is not False:
        raise ValueError("manifest does not meet the redacted publishing contract")
    return {
        "run_id": str(manifest["run_id"]),
        "completed_at": str(manifest["completed_at"]),
        "status": str(manifest["status"]),
        "files_scanned": int(manifest["files_scanned"]),
        "bytes_scanned": int(manifest["bytes_scanned"]),
        "candidate_files": int(manifest["candidate_files"]),
        "truncated": bool(manifest["truncated"]),
        "moves_performed": int(manifest["moves_performed"]),
        "deletes_performed": int(manifest["deletes_performed"]),
    }


def publish(summary: dict[str, Any], source_id: str) -> dict[str, Any]:
    base = os.environ["SUPABASE_URL"].rstrip("/")
    key = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
    content = (
        f"T9 metadata-only storage-index run {summary['run_id']} completed at {summary['completed_at']}: "
        f"{summary['files_scanned']} records / {summary['bytes_scanned']} bytes scanned; "
        f"{summary['candidate_files']} review candidates; truncated={summary['truncated']}. "
        "No contents, paths, filenames, hashes, moves, deletes, process closures, or runtime changes were published."
    )
    knowledge = {
        "category": "engineering",
        "subcategory": "storage-index",
        "title": "T9 storage indexer dry-run pilot",
        "content": content,
        "tags": ["t9", "storage", "indexer", "dry-run", "redis"],
        "source": "wiki",
        "source_id": source_id,
        "author": "sam",
        "status": "active",
    }
    predicate = urllib.parse.quote(f"eq.{source_id}", safe=".")
    existing = request(base, key, "GET", "knowledge_base", f"?select=id&source_id={predicate}&limit=1")
    knowledge_rows = request(base, key, "PATCH" if existing else "POST", "knowledge_base", f"?source_id={predicate}" if existing else "", knowledge)

    activity = {
        "agent": "sam",
        "action": "Published redacted T9 storage-index run summary",
        "category": "engineering",
        "details": content,
        "files_affected": ["prosper-t9-indexer", "local-metadata-catalog"],
        "data_impact": "Redacted durable telemetry only; no source data changed.",
        "records_affected": summary["files_scanned"],
        "source_environment": "Mac and T9 indexer",
        "status": summary["status"],
        "timestamp": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
    }
    activity_rows = request(base, key, "POST", "agent_activity_log", payload=activity)
    return {
        "knowledge_base_id": knowledge_rows[0]["id"],
        "agent_activity_log_id": activity_rows[0]["id"],
        "records_affected": activity_rows[0]["records_affected"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--source-id", default=DEFAULT_SOURCE_ID)
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    result = publish(safe_summary(manifest), args.source_id)
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
