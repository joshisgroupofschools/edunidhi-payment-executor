import hashlib
import hmac
import json
import os
import time
import unittest
from unittest.mock import patch

import claim_run


class Response:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, _size):
        return b'{"ok":true}'


class ClaimRunTests(unittest.TestCase):
    def setUp(self):
        secret = "synthetic-shared-secret-value-1234567890"
        issued = str(int(time.time() * 1000))
        request_id = "synthetic-request"
        kind = "PAYMENT_DELTA"
        delta_start_date = "2026-12-21"
        academic_year_id = "13"
        backfill = "0"
        signature = hmac.new(secret.encode(), f"{request_id}\n{issued}\n{kind}\n{delta_start_date}\n{academic_year_id}\n{backfill}".encode(), hashlib.sha256).hexdigest()
        self.env = patch.dict(os.environ, {
            "EDUNIDHI_APPS_SCRIPT_URL": "https://script.google.com/macros/s/test/exec",
            "GITHUB_RUN_ID": "123456789", "GITHUB_TOKEN": "x" * 40,
            "PAYMENT_EXECUTOR_CALLBACK_SECRET": secret, "REQUEST_ID": request_id,
            "REQUEST_ISSUED_AT": issued, "REQUEST_SIGNATURE": signature, "REQUEST_KIND": kind,
            "REQUEST_DELTA_START_DATE": delta_start_date, "REQUEST_DELTA_ACADEMIC_YEAR_ID": academic_year_id,
            "REQUEST_ALLOCATION_BACKFILL": backfill,
        })
        self.env.start()

    def tearDown(self):
        self.env.stop()

    @patch("claim_run.urlopen", return_value=Response())
    def test_valid_authorized_claim_posts_only_signed_metadata(self, opened):
        self.assertEqual(claim_run.main(), 0)
        request = opened.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(payload["action"], "claimPaymentExecutorRun")
        self.assertEqual(payload["runId"], "123456789")
        self.assertEqual(payload["deltaStartDate"], "2026-12-21")
        self.assertEqual(payload["academicYearId"], "13")
        self.assertEqual(payload["allocationBackfill"], "0")
        self.assertNotIn(os.environ["PAYMENT_EXECUTOR_CALLBACK_SECRET"], request.data.decode())

    def test_invalid_request_signature_never_calls_receiver(self):
        with patch.dict(os.environ, {"REQUEST_SIGNATURE": "0" * 64}):
            with patch("claim_run.urlopen") as opened:
                self.assertEqual(claim_run.main(), 1)
                opened.assert_not_called()

    def test_each_extraction_parameter_is_bound_to_the_authorized_signature(self):
        changes = {
            "REQUEST_DELTA_START_DATE": "2026-12-01",
            "REQUEST_DELTA_ACADEMIC_YEAR_ID": "other-year",
            "REQUEST_KIND": "FULL",
            "REQUEST_ALLOCATION_BACKFILL": "1",
        }
        for name, value in changes.items():
            with self.subTest(parameter=name):
                with patch.dict(os.environ, {name: value}):
                    with patch("claim_run.urlopen") as opened:
                        self.assertEqual(claim_run.main(), 1)
                        opened.assert_not_called()


if __name__ == "__main__":
    unittest.main()
