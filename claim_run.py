"""Claim an Edunidhi-authorized workflow run before source credentials are used."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from urllib.request import Request, urlopen

from endpoint_validation import is_edunidhi_web_app_endpoint


def main() -> int:
    endpoint = os.environ.get("EDUNIDHI_APPS_SCRIPT_URL", "").strip()
    run_id = os.environ.get("GITHUB_RUN_ID", "").strip()
    run_token = os.environ.get("GITHUB_TOKEN", "").strip()
    secret = os.environ.get("PAYMENT_EXECUTOR_CALLBACK_SECRET", "")
    issued_at = os.environ.get("REQUEST_ISSUED_AT", "").strip()
    signature = os.environ.get("REQUEST_SIGNATURE", "").strip().lower()
    kind = os.environ.get("REQUEST_KIND", "").strip()
    delta_start_date = os.environ.get("REQUEST_DELTA_START_DATE", "").strip()
    academic_year_id = os.environ.get("REQUEST_DELTA_ACADEMIC_YEAR_ID", "").strip()
    allocation_backfill = os.environ.get("REQUEST_ALLOCATION_BACKFILL", "0").strip()
    if not is_edunidhi_web_app_endpoint(endpoint) or not run_id.isdigit() or len(run_token) < 20 or len(secret) < 32:
        print(json.dumps({"status": "rejected", "stage": "configuration"}))
        return 1
    try:
        issued = int(issued_at)
        age = int(time.time() * 1000) - issued
        if kind not in {"FULL", "PAYMENT_DELTA"} or age > 20 * 60 * 1000 or age < -60_000:
            raise ValueError("expired")
        if allocation_backfill not in {"0", "1"}:
            raise ValueError("backfill")
        if kind == "PAYMENT_DELTA" and (not delta_start_date or not academic_year_id):
            raise ValueError("delta parameters")
        if kind == "FULL" and (delta_start_date or academic_year_id):
            raise ValueError("full parameters")
        message = f"{os.environ.get('REQUEST_ID', '')}\n{issued_at}\n{kind}\n{delta_start_date}\n{academic_year_id}\n{allocation_backfill}".encode("utf-8")
        expected = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, signature):
            raise ValueError("signature")
    except (ValueError, TypeError):
        print(json.dumps({"status": "rejected", "stage": "authorization"}))
        return 1
    body = json.dumps({"action": "claimPaymentExecutorRun", "runId": run_id, "githubToken": run_token,
                       "issuedAt": issued_at, "requestSignature": signature, "kind": kind,
                       "deltaStartDate": delta_start_date, "academicYearId": academic_year_id,
                       "allocationBackfill": allocation_backfill}, separators=(",", ":")).encode()
    for attempt in range(12):
        try:
            request = Request(endpoint, data=body, headers={"Content-Type": "application/json"}, method="POST")
            with urlopen(request, timeout=45) as response:
                result = json.loads(response.read(5000).decode("utf-8"))
            if result.get("ok"):
                print(json.dumps({"status": "authorized", "attempt": attempt + 1}))
                return 0
            if not result.get("retry"):
                print(json.dumps({"status": "rejected", "attempt": attempt + 1}))
                return 1
        except Exception:
            pass
        if attempt < 11:
            time.sleep(3)
    print(json.dumps({"status": "failed", "stage": "authorization_check", "attempts": 12}))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
