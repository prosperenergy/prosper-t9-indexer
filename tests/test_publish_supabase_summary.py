import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.publish_supabase_summary import safe_summary


class SupabaseSummaryTests(unittest.TestCase):
    def manifest(self):
        return {
            "run_id": "run-1",
            "completed_at": "2026-07-24T00:00:00Z",
            "status": "completed",
            "files_scanned": 10,
            "bytes_scanned": 100,
            "candidate_files": 9,
            "truncated": False,
            "moves_performed": 0,
            "deletes_performed": 0,
            "privacy": {"raw_paths_in_manifest": False, "file_contents_read": False},
        }

    def test_returns_only_redacted_aggregate_fields(self):
        output = safe_summary(self.manifest())
        self.assertEqual(output["files_scanned"], 10)
        self.assertNotIn("route_plan", output)
        self.assertNotIn("path", output)

    def test_rejects_manifest_without_the_privacy_contract(self):
        manifest = self.manifest()
        manifest["privacy"]["raw_paths_in_manifest"] = True
        with self.assertRaises(ValueError):
            safe_summary(manifest)


if __name__ == "__main__":
    unittest.main()
