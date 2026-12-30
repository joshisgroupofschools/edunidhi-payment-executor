"""A receipt made between the two SchoolKnot reads must not fail the whole run."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import schoolknot_http_auth as auth
from schoolknot_source import IncompleteReport


class ReceiptsChangedRetryTest(unittest.TestCase):
    def test_reads_again_when_a_receipt_arrived_between_the_reads(self):
        with patch.object(auth.time, "sleep"), patch.object(
            auth, "_read_receipt_history",
            side_effect=[auth.ReceiptsChangedDuringRead("moved"), {"data": []}],
        ) as read:
            self.assertEqual(auth.schoolknot_receipt_history_payload("2026-12-01", "1"), {"data": []})
        self.assertEqual(read.call_count, 2)
        read.assert_called_with("2026-12-01", "1")

    def test_a_lasting_difference_still_fails(self):
        with patch.object(auth.time, "sleep"), patch.object(
            auth, "_read_receipt_history", side_effect=auth.ReceiptsChangedDuringRead("moved"),
        ) as read:
            with self.assertRaises(IncompleteReport):
                auth.schoolknot_receipt_history_payload()
        self.assertEqual(read.call_count, 3)

    def test_other_problems_are_not_repeated(self):
        with patch.object(auth, "_read_receipt_history", side_effect=IncompleteReport("other")) as read:
            with self.assertRaises(IncompleteReport):
                auth.schoolknot_receipt_history_payload()
        self.assertEqual(read.call_count, 1)


if __name__ == "__main__":
    unittest.main()
