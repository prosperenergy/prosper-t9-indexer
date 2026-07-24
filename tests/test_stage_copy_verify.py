import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.stage_copy_verify import apply_plan_manifest, sha256_file, stage_candidates


class StageCopyVerifyTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.base = Path(self.temp_dir.name)
        self.source_root = self.base / "Desktop"
        self.source_root.mkdir()
        self.target_root = self.base / "T9"
        self.target_root.mkdir()
        self.manifest_dir = self.base / "manifests"

    def tearDown(self):
        self.temp_dir.cleanup()

    def old_file(self, relative: str, text: str = "safe content") -> Path:
        path = self.source_root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        old = path.stat().st_mtime - 7200
        os.utime(path, (old, old))
        return path

    def run_stage(self, apply: bool):
        return stage_candidates(
            [self.source_root], self.target_root, self.manifest_dir,
            max_files=25, max_bytes=1024 * 1024, max_depth=8,
            throttle_ms=0, apply=apply,
        )

    def test_dry_run_creates_local_manifest_without_copying(self):
        source = self.old_file("report.txt")

        summary, manifest = self.run_stage(apply=False)
        details = json.loads(manifest.read_text(encoding="utf-8"))

        self.assertEqual(summary["planned_files"], 1)
        self.assertEqual(summary["copied_files"], 0)
        self.assertEqual(summary["sources_released"], 0)
        self.assertTrue(source.exists())
        self.assertFalse(Path(details["entries"][0]["destination"]).exists())
        self.assertEqual(oct(manifest.stat().st_mode & 0o777), "0o600")

    def test_apply_copies_and_verifies_without_touching_source(self):
        source = self.old_file("nested/report.txt", "copy me safely")
        before_hash = sha256_file(source)

        summary, manifest = self.run_stage(apply=True)
        details = json.loads(manifest.read_text(encoding="utf-8"))
        entry = details["entries"][0]
        destination = Path(entry["destination"])

        self.assertEqual(summary["copied_files"], 1)
        self.assertEqual(summary["verified_files"], 1)
        self.assertEqual(summary["failed_files"], 0)
        self.assertEqual(entry["status"], "verified")
        self.assertTrue(source.exists())
        self.assertTrue(destination.exists())
        self.assertEqual(before_hash, sha256_file(source))
        self.assertEqual(before_hash, sha256_file(destination))
        self.assertEqual(entry["source_xattr_sha256"], entry["destination_xattr_sha256"])
        self.assertIn("stage-", str(destination.relative_to(self.target_root)))

    def test_protected_file_is_never_staged(self):
        secret = self.old_file(".env", "SECRET=not-staged")

        summary, manifest = self.run_stage(apply=True)
        details = json.loads(manifest.read_text(encoding="utf-8"))

        self.assertEqual(summary["planned_files"], 0)
        self.assertEqual(summary["copied_files"], 0)
        self.assertGreaterEqual(summary["protected_entries_not_staged"], 1)
        self.assertTrue(secret.exists())
        self.assertEqual(details["entries"], [])

    def test_resume_plan_copies_once_then_becomes_a_noop(self):
        source = self.old_file("nested/report.txt", "resumable copy")
        before_hash = sha256_file(source)
        _, manifest = self.run_stage(apply=False)

        first, _ = apply_plan_manifest(manifest, self.target_root, throttle_ms=0)
        details = json.loads(manifest.read_text(encoding="utf-8"))
        destination = Path(details["entries"][0]["destination"])
        second, _ = apply_plan_manifest(manifest, self.target_root, throttle_ms=0)

        self.assertEqual(first["status"], "completed")
        self.assertEqual(first["copied_files"], 1)
        self.assertEqual(first["verified_files"], 1)
        self.assertTrue(source.exists())
        self.assertEqual(sha256_file(source), before_hash)
        self.assertTrue(destination.exists())
        self.assertEqual(second["status"], "already-complete")
        self.assertEqual(second["copied_files"], 0)
        self.assertEqual(second["already_verified_files"], 1)

    def test_resume_rejects_an_outside_t9_destination(self):
        source = self.old_file("report.txt")
        _, manifest = self.run_stage(apply=False)
        details = json.loads(manifest.read_text(encoding="utf-8"))
        details["entries"][0]["destination"] = str(self.base / "outside-t9" / "report.txt")
        manifest.write_text(json.dumps(details), encoding="utf-8")
        os.chmod(manifest, 0o600)

        summary, _ = apply_plan_manifest(manifest, self.target_root, throttle_ms=0)
        updated = json.loads(manifest.read_text(encoding="utf-8"))

        self.assertEqual(summary["status"], "completed-with-errors")
        self.assertEqual(summary["failed_files"], 1)
        self.assertEqual(updated["entries"][0]["reason"], "unsafe-staged-destination")
        self.assertTrue(source.exists())


if __name__ == "__main__":
    unittest.main()
