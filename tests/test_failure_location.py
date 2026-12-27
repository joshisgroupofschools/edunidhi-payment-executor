import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import create_cloud_snapshot


class FailureLocationTests(unittest.TestCase):
    def test_location_names_the_line_and_never_the_message(self):
        def refuse():
            create_cloud_snapshot.money("PRIVATE STUDENT")
        with patch.dict("os.environ", {"SCHOOLKNOT_PAYMENT_DELTA": ""}), patch.object(create_cloud_snapshot, "fetch_ssc_report", side_effect=refuse):
            with self.assertRaises(create_cloud_snapshot.SnapshotStageError) as caught:
                create_cloud_snapshot.main()
        self.assertRegex(caught.exception.location, r"^create_cloud_snapshot\.py:\d+$")
        self.assertNotIn("PRIVATE", caught.exception.location + str(caught.exception) + caught.exception.source_error_type)


if __name__ == "__main__":
    unittest.main()
