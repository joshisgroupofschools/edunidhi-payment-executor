import json
import os
import tempfile
import unittest
from unittest.mock import patch

import create_cloud_snapshot


class SnapshotSchemaTests(unittest.TestCase):
    def test_payment_delta_has_version_and_explicit_reconciliation(self):
        receipt_history = {
            "complete": True,
            "collection_reconciled": True,
            "records": [],
            "record_count": 0,
            "records_total": 0,
            "records_filtered": 0,
            "collection_reconciliation": [],
        }
        with tempfile.TemporaryDirectory() as directory:
            target = os.path.join(directory, "snapshot.json")
            write_snapshot = create_cloud_snapshot.write_private_snapshot
            with patch.dict(os.environ, {"SCHOOLKNOT_PAYMENT_DELTA": "1", "SCHOOLKNOT_DELTA_ACADEMIC_YEAR_ID": "2026", "SCHOOLKNOT_DELTA_START_DATE": "2026-12-23", "GITHUB_RUN_ID": "123456789"}), \
                    patch.object(create_cloud_snapshot, "write_private_snapshot", side_effect=lambda snapshot: write_snapshot(snapshot, create_cloud_snapshot.Path(target))), \
                    patch.object(create_cloud_snapshot, "_read_receipts", return_value=receipt_history):
                result = create_cloud_snapshot.main()
            with open(target, encoding="utf-8") as source:
                snapshot = json.load(source)
        self.assertEqual(result["collection_reconciled"], True)
        self.assertEqual(snapshot["schema_version"], 1)
        self.assertEqual(snapshot["snapshot_id"], "123456789")
        self.assertEqual(snapshot["collection_reconciled"], True)
        self.assertEqual(snapshot["receipt_history"], receipt_history)


if __name__ == "__main__":
    unittest.main()
