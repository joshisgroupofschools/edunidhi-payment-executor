import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

from create_cloud_snapshot import write_private_snapshot


class SnapshotPrivacyTests(unittest.TestCase):
    def test_snapshot_is_written_atomically_with_private_posix_permissions(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "output" / "cloud_snapshot.json"
            write_private_snapshot({"student": "synthetic", "amount": "125.00"}, target)
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")),
                             {"student": "synthetic", "amount": "125.00"})
            leftovers = list(target.parent.glob(".cloud_snapshot.*.tmp"))
            self.assertEqual(leftovers, [], "atomic temp files must not remain after a successful write")
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
                self.assertEqual(stat.S_IMODE(target.parent.stat().st_mode), 0o700)

    def test_failed_serialization_preserves_previous_snapshot_and_cleans_temp_file(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "cloud_snapshot.json"
            target.write_text('{"previous":"verified"}', encoding="utf-8")
            with self.assertRaises(TypeError):
                write_private_snapshot({"not_json": object()}, target)
            self.assertEqual(target.read_text(encoding="utf-8"), '{"previous":"verified"}')
            self.assertEqual(list(target.parent.glob(".cloud_snapshot.*.tmp")), [])

    def test_transient_financial_output_is_git_ignored(self):
        ignore = Path(".gitignore").read_text(encoding="utf-8")
        self.assertIn("/output/", ignore)
        self.assertIn("/data/browser-profile/", ignore)
        self.assertIn("*.storage-state.json.gz", ignore)
        self.assertIn("playwright/.auth/", ignore)


if __name__ == "__main__":
    unittest.main()
