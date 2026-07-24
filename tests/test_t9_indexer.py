import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from t9_indexer import Catalog, DEFAULT_MAX_FILES, scan, sensitivity_for


class T9IndexerTests(unittest.TestCase):
    def setUp(self):
        # macOS' default temporary directory lives below /var, which the
        # production policy correctly treats as a runtime path. Keep fixtures
        # under the repository instead so the tests exercise user-file logic.
        self.temp_dir = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.root = Path(self.temp_dir.name) / "Documents"
        self.root.mkdir(parents=True)
        self.database = Path(self.temp_dir.name) / "catalog.sqlite"
        self.manifest = Path(self.temp_dir.name) / "manifest.json"

    def tearDown(self):
        self.temp_dir.cleanup()

    def run_scan(self):
        catalog = Catalog(self.database)
        try:
            return scan(catalog, [self.root], DEFAULT_MAX_FILES, 8, 0, self.manifest)
        finally:
            catalog.close()

    def test_protected_files_are_not_cataloged_or_written_to_manifest(self):
        (self.root / "proposal.pdf").write_text("safe", encoding="utf-8")
        (self.root / ".env").write_text("DATABASE_URL=never-index", encoding="utf-8")
        (self.root / "credentials.txt").write_text("do-not-index", encoding="utf-8")

        summary = self.run_scan()
        manifest_text = self.manifest.read_text(encoding="utf-8")
        catalog = Catalog(self.database)
        try:
            results = catalog.search("proposal", 10)
            secret_results = catalog.search("credentials", 10)
        finally:
            catalog.close()

        self.assertEqual(summary["files_scanned"], 1)
        self.assertEqual(summary["protected_entries_not_cataloged"], 2)
        self.assertEqual(len(results), 1)
        self.assertEqual(secret_results, [])
        self.assertNotIn("proposal.pdf", manifest_text)
        self.assertNotIn("credentials.txt", manifest_text)

    def test_route_plan_is_metadata_only_and_non_destructive(self):
        zoom = self.root / "Zoom"
        zoom.mkdir()
        report = zoom / "session.mp4"
        report.write_bytes(b"video")
        code = self.root / "tool.py"
        code.write_text("print('safe')", encoding="utf-8")

        summary = self.run_scan()
        manifest = json.loads(self.manifest.read_text(encoding="utf-8"))
        plan_routes = {row["route_suggestion"] for row in summary["route_plan"]}

        self.assertTrue(any(route.startswith("07_Archives/Zoom/") for route in plan_routes))
        self.assertIn("Developer/<validated-project>", plan_routes)
        self.assertEqual(manifest["moves_performed"], 0)
        self.assertTrue(report.exists())
        self.assertTrue(code.exists())

    def test_runtime_subtrees_are_not_cataloged(self):
        runtime = self.root / "Library"
        runtime.mkdir()
        payload = runtime / "cache.db"
        payload.write_text("runtime", encoding="utf-8")

        summary = self.run_scan()
        catalog = Catalog(self.database)
        try:
            results = catalog.search("cache", 10)
        finally:
            catalog.close()

        self.assertEqual(sensitivity_for(payload), "runtime")
        self.assertEqual(summary["candidate_files"], 0)
        self.assertEqual(results, [])
        self.assertGreaterEqual(summary["excluded_entries"], 1)


if __name__ == "__main__":
    unittest.main()
