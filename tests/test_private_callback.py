import base64
import gzip
import hashlib
import hmac
import io
import json
import os
import tempfile
import unittest
from unittest.mock import patch

import send_private_snapshot


class Response:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, _size):
        return b'{"ok":true,"status":"success"}'


class PrivateCallbackTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.temp.name, "snapshot.json")
        with open(self.path, "w", encoding="utf-8") as target:
            json.dump({"schema_version": 1, "snapshot_id": "synthetic-71", "reconciled": True, "records": []}, target, separators=(",", ":"))
        self.env = patch.dict(os.environ, {
            "SNAPSHOT_PATH": self.path,
            "EDUNIDHI_APPS_SCRIPT_URL": "https://script.google.com/macros/s/test/exec",
            "GITHUB_RUN_ID": "123456789",
            "GITHUB_TOKEN": "g" * 40,
            "PAYMENT_EXECUTOR_CALLBACK_SECRET": "s" * 48,
        })
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    @patch("send_private_snapshot.urlopen", return_value=Response())
    def test_posts_gzipped_snapshot_with_integrity_and_hmac(self, opened):
        self.assertEqual(send_private_snapshot.main(), 0)
        request = opened.call_args.args[0]
        payload = json.loads(request.data)
        compressed = base64.b64decode(payload["snapshotGzipBase64"])
        raw = gzip.decompress(compressed)
        self.assertEqual(hashlib.sha256(compressed).hexdigest(), payload["sha256"])
        signed = f"123456789\n{payload['sha256']}\n{len(payload['snapshotGzipBase64'])}".encode()
        expected = hmac.new(b"s" * 48, signed, hashlib.sha256).hexdigest()
        self.assertTrue(hmac.compare_digest(expected, payload["signature"]))
        self.assertEqual(json.loads(raw)["snapshot_id"], "synthetic-71")
        self.assertNotIn(b"synthetic-71", request.data)

    @patch("send_private_snapshot.urlopen", return_value=Response())
    def test_posts_reconciled_payment_delta_without_full_roster_flag(self, opened):
        with open(self.path, "w", encoding="utf-8") as target:
            json.dump({"schema_version": 1, "mode": "payment_delta", "snapshot_id": "synthetic-72",
                       "receipt_history": {"complete": True, "collection_reconciled": True, "records": []}}, target)
        self.assertEqual(send_private_snapshot.main(), 0)
        payload = json.loads(opened.call_args.args[0].data)
        self.assertEqual(payload["action"], "completePaymentExecutorRun")

    def test_unreconciled_payment_delta_is_not_sent(self):
        with open(self.path, "w", encoding="utf-8") as target:
            json.dump({"schema_version": 1, "mode": "payment_delta",
                       "receipt_history": {"collection_reconciled": False}}, target)
        with patch("send_private_snapshot.urlopen") as opened:
            self.assertEqual(send_private_snapshot.main(), 1)
            opened.assert_not_called()

    def test_unreconciled_snapshot_is_not_sent(self):
        with open(self.path, "w", encoding="utf-8") as target:
            json.dump({"reconciled": False}, target)
        with patch("send_private_snapshot.urlopen") as opened:
            self.assertEqual(send_private_snapshot.main(), 1)
            opened.assert_not_called()

    def test_missing_configuration_is_not_sent(self):
        with patch.dict(os.environ, {"PAYMENT_EXECUTOR_CALLBACK_SECRET": ""}):
            with patch("send_private_snapshot.urlopen") as opened:
                self.assertEqual(send_private_snapshot.main(), 1)
                opened.assert_not_called()


if __name__ == "__main__":
    unittest.main()
