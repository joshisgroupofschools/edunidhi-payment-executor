"""Send a verified snapshot directly to the private Apps Script receiver."""
from __future__ import annotations

import base64
import gzip
import hashlib
import hmac
import json
import os
import sys
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from endpoint_validation import is_edunidhi_web_app_endpoint


MAX_COMPRESSED_BYTES = 30_000_000
MAX_UNCOMPRESSED_BYTES = 32_000_000
CALLBACK_TIMEOUT_SECONDS = 180
CALLBACK_MAX_ATTEMPTS = 8
CALLBACK_RETRY_DELAY_SECONDS = 5


def main() -> int:
    path = Path(os.environ.get("SNAPSHOT_PATH", "output/cloud_snapshot.json"))
    endpoint = os.environ.get("EDUNIDHI_APPS_SCRIPT_URL", "").strip()
    run_id = os.environ.get("GITHUB_RUN_ID", "").strip()
    run_token = os.environ.get("GITHUB_TOKEN", "").strip()
    callback_secret = os.environ.get("PAYMENT_EXECUTOR_CALLBACK_SECRET", "")
    if not is_edunidhi_web_app_endpoint(endpoint) or not run_id.isdigit() or len(run_token) < 20 or len(callback_secret) < 32:
        print(json.dumps({"status": "failed", "stage": "configuration"}))
        return 1
    try:
        raw = path.read_bytes()
        if not raw or len(raw) > MAX_UNCOMPRESSED_BYTES:
            print(json.dumps({"status": "failed", "stage": "payload_size"}))
            return 1
        snapshot = json.loads(raw)
        if not isinstance(snapshot, dict) or snapshot.get("schema_version") != 1:
            print(json.dumps({"status": "failed", "stage": "snapshot_validation"}))
            return 1
        if snapshot.get("mode") == "payment_delta":
            history = snapshot.get("receipt_history")
            reconciled = isinstance(history, dict) and history.get("collection_reconciled") is True
        else:
            reconciled = snapshot.get("reconciled") is True
        if not reconciled:
            print(json.dumps({"status": "failed", "stage": "snapshot_validation"}))
            return 1
        compressed = gzip.compress(raw, compresslevel=6, mtime=0)
        if not compressed or len(compressed) > MAX_COMPRESSED_BYTES:
            print(json.dumps({"status": "failed", "stage": "payload_size"}))
            return 1
        encoded = base64.b64encode(compressed).decode("ascii")
        digest = hashlib.sha256(compressed).hexdigest()
        message = f"{run_id}\n{digest}\n{len(encoded)}".encode("utf-8")
        signature = hmac.new(callback_secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
        body = json.dumps({
            "action": "completePaymentExecutorRun",
            "runId": run_id,
            "githubToken": run_token,
            "snapshotGzipBase64": encoded,
            "sha256": digest,
            "signature": signature,
        }, separators=(",", ":")).encode("utf-8")
        for attempt in range(CALLBACK_MAX_ATTEMPTS):
            request = Request(endpoint, data=body, headers={"Content-Type": "application/json"}, method="POST")
            try:
                with urlopen(request, timeout=CALLBACK_TIMEOUT_SECONDS) as response:
                    result = json.loads(response.read(10000).decode("utf-8"))
                if result.get("ok"):
                    print(json.dumps({"status": "saved", "duplicate": bool(result.get("duplicate")), "attempt": attempt + 1}))
                    return 0
                if not result.get("retry"):
                    print(json.dumps({"status": "rejected", "attempt": attempt + 1}))
                    return 1
            except (HTTPError, URLError, TimeoutError, OSError, ValueError, TypeError):
                pass
            if attempt + 1 < CALLBACK_MAX_ATTEMPTS:
                time.sleep(CALLBACK_RETRY_DELAY_SECONDS)
        print(json.dumps({"status": "failed", "stage": "private_transfer", "attempts": CALLBACK_MAX_ATTEMPTS}))
        return 1
    except (OSError, ValueError, TypeError):
        print(json.dumps({"status": "failed", "stage": "snapshot_read"}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
