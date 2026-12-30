"""Authenticate to SchoolKnot's normal sign-in form without a browser."""
from __future__ import annotations

import os
import json
import re
import time
from datetime import date, datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from html import unescape
from http.cookiejar import CookieJar
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin
from urllib.request import HTTPCookieProcessor, Request, build_opener, urlopen

from schoolknot_source import IncompleteReport, SchoolKnotAuthRequired


LOGIN_URL = "https://schoolknot.com/management_login.php"
DUE_URL = "https://schoolknot.com/fee/due-report.php"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"


class _Forms(HTMLParser):
    def __init__(self):
        super().__init__()
        self.forms = []
        self.current = None
        self.current_select = None
        self.current_option = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "form":
            self.current = {"action": attrs.get("action", ""), "method": attrs.get("method", "get").lower(), "inputs": [], "selects": []}
            self.forms.append(self.current)
        elif tag == "input" and self.current is not None:
            self.current["inputs"].append({"name": attrs.get("name", ""), "value": attrs.get("value", "")})
        elif tag == "select" and self.current is not None:
            self.current_select = {"name": attrs.get("name", ""), "multiple": "multiple" in attrs, "options": []}
            self.current["selects"].append(self.current_select)
        elif tag == "option" and self.current_select is not None:
            self.current_option = {"value": attrs.get("value", ""), "text": "", "selected": "selected" in attrs}
            self.current_select["options"].append(self.current_option)

    def handle_data(self, data):
        if self.current_option is not None:
            self.current_option["text"] += data.strip()

    def handle_endtag(self, tag):
        if tag == "option":
            self.current_option = None
        elif tag == "select":
            self.current_select = None
        elif tag == "form":
            self.current = None


class _TableRows(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.row = None
        self.cell_open = False
        self.cell_text = ""

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row = []
        elif tag in {"td", "th"} and self.row is not None:
            self.cell_open = True
            self.cell_text = ""

    def handle_data(self, data):
        if self.cell_open:
            self.cell_text += data

    def handle_endtag(self, tag):
        if tag in {"td", "th"} and self.cell_open and self.row is not None:
            self.row.append(" ".join(unescape(self.cell_text).split()))
            self.cell_open = False
        elif tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None


def _request(opener, url, data=None, referer=""):
    headers = {"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"}
    if data is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        headers["Origin"] = "https://schoolknot.com"
    if referer:
        headers["Referer"] = referer
    request = Request(url, data=data, headers=headers)
    # Retry transient failures on idempotent reads only. Authentication POSTs
    # are not replayed, and permanent 4xx responses should fail immediately.
    attempts = 3 if data is None else 1
    for attempt in range(attempts):
        try:
            return opener.open(request, timeout=20)
        except HTTPError as error:
            if error.code not in {429, 500, 502, 503, 504} or attempt + 1 >= attempts:
                raise
        except URLError:
            if attempt + 1 >= attempts:
                raise
        time.sleep(0.4 * (attempt + 1))


def _saved_receipt_allocations(receipt_ids: list[str]) -> dict:
    """Find unchanged recent receipts whose allocations are already verified in Sheets."""
    endpoint = os.environ.get("EDUNIDHI_APPS_SCRIPT_URL", "").strip()
    run_id = os.environ.get("GITHUB_RUN_ID", "").strip()
    action_token = os.environ.get("GITHUB_ACTION_TOKEN", "").strip()
    if not endpoint or not run_id or not action_token or not receipt_ids:
        return {}
    values = urlencode({
        "action": "knownReceiptAllocations", "runId": run_id,
        "githubToken": action_token, "receiptIds": json.dumps(receipt_ids, separators=(",", ":")),
    }).encode("utf-8")
    request = Request(endpoint, data=values, headers={"Content-Type": "application/x-www-form-urlencoded"}, method="POST")
    try:
        with urlopen(request, timeout=35) as response:
            result = json.loads(response.read(2_000_000).decode("utf-8"))
        if result.get("ok") and isinstance(result.get("receipts"), dict):
            return result["receipts"]
    except Exception:
        # A missing cache is safe: fetch and reconcile the receipt normally.
        pass
    return {}


def schoolknot_due_report_html(
    fee_head_label: str | None = None,
    report_type_label: str = "Past Due",
    include_all_statuses: bool = False,
) -> tuple[str, str, str]:
    """Submit SchoolKnot's read-only dues form over HTTPS; return HTML and selected year identifiers."""
    username = os.environ.get("SCHOOLKNOT_USERNAME", "")
    password = os.environ.get("SCHOOLKNOT_PASSWORD", "")
    if not username or not password:
        raise SchoolKnotAuthRequired("SchoolKnot credentials are not configured for the cloud updater")
    stage = "open_login_page"
    try:
        jar = CookieJar()
        opener = build_opener(HTTPCookieProcessor(jar))
        with _request(opener, LOGIN_URL) as response:
            login_html = response.read(1_500_000)
        stage = "read_login_form"
        parser = _Forms()
        parser.feed(login_html.decode("utf-8", "replace"))
        login_form = next((f for f in parser.forms if {x["name"] for x in f["inputs"]} >= {"username", "password"}), None)
        if not login_form:
            raise SchoolKnotAuthRequired("SchoolKnot's normal username/password form is unavailable")
        fields = {x["name"]: x["value"] for x in login_form["inputs"] if x["name"]}
        fields.update(username=username, password=password)
        target = urljoin(LOGIN_URL, login_form["action"] or LOGIN_URL)
        stage = "submit_normal_login"
        with _request(opener, target, urlencode(fields).encode("utf-8"), LOGIN_URL) as response:
            body = response.read(1_500_000)
            path = response.geturl().split("?", 1)[0].casefold()
        if "management_login" in path and b'name="password"' in body.lower():
            raise SchoolKnotAuthRequired("SchoolKnot did not accept the saved sign-in")

        stage = "open_fee_report"
        with _request(opener, DUE_URL, referer=LOGIN_URL) as response:
            body = response.read(2_000_000)
            path = response.geturl().split("?", 1)[0].casefold()
        if "management_login" in path or b'name="password"' in body.lower():
            raise SchoolKnotAuthRequired("SchoolKnot did not authorize the saved sign-in for finance reports")
        stage = "read_fee_report_filters"
        parser = _Forms()
        parser.feed(body.decode("utf-8", "replace"))
        form = next((f for f in parser.forms if any(s["name"] == "academic_year" for s in f["selects"])), None)
        if not form:
            raise SchoolKnotAuthRequired("SchoolKnot finance report form is unavailable")
        params = [(x["name"], x["value"]) for x in form["inputs"] if x["name"]]
        academic_year = ""
        academic_year_id = ""
        for select in form["selects"]:
            options = select["options"]
            if select["multiple"]:
                choices = [o for o in options if o["value"] and o["text"].strip().casefold() != "demo"]
                if fee_head_label and select["name"] == "fee_head_id[]":
                    choices = [o for o in choices if o["text"].strip().casefold() == fee_head_label.casefold()]
                    if not choices:
                        raise IncompleteReport("Requested SchoolKnot fee head was not present in the report form")
            else:
                choices = [o for o in options if o["selected"]] or options[:1]
                if select["name"] == "academic_year":
                    academic_year = choices[0]["text"].strip() if choices else ""
                    academic_year_id = choices[0]["value"].strip() if choices else ""
                elif select["name"] == "student_status":
                    choices = [] if include_all_statuses else ([o for o in options if o["value"] == "2"] or choices)
                elif select["name"] == "report_type":
                    target_value = "2" if "total" in report_type_label.casefold() else "1"
                    choices = [o for o in options if o["value"] == target_value] or choices
                elif select["name"] == "student_type":
                    choices = [o for o in options if o["value"] == "1"] or choices
            params.extend((select["name"], o["value"]) for o in choices if select["name"])
        if not academic_year:
            raise IncompleteReport("SchoolKnot did not show a selected academic year")
        stage = "submit_fee_report_filters"
        report_url = DUE_URL + "?" + urlencode(params)
        with _request(opener, report_url, referer=DUE_URL) as response:
            report = response.read(20_000_000).decode("utf-8", "replace")
            path = response.geturl().split("?", 1)[0].casefold()
        if "management_login" in path or "Total Due" not in report:
            raise IncompleteReport("SchoolKnot did not return the requested Due Report")
        return report, academic_year, academic_year_id
    except (SchoolKnotAuthRequired, IncompleteReport):
        raise
    except Exception as exc:
        raise IncompleteReport(f"SchoolKnot fee report request failed at {stage} ({type(exc).__name__})") from None


_FEE_TERM_SCHEDULE_CACHE: dict[str, dict] = {}


def schoolknot_fee_term_schedule_payload(academic_year_id: str = "") -> dict:
    """Read fee-head term names and due dates from SchoolKnot's own report UI APIs."""
    cache_key = str(academic_year_id or "")
    if cache_key in _FEE_TERM_SCHEDULE_CACHE:
        return _FEE_TERM_SCHEDULE_CACHE[cache_key]
    username = os.environ.get("SCHOOLKNOT_USERNAME", "")
    password = os.environ.get("SCHOOLKNOT_PASSWORD", "")
    if not username or not password:
        raise SchoolKnotAuthRequired("SchoolKnot credentials are not configured for the cloud updater")
    stage = "open_login_page"
    try:
        opener = build_opener(HTTPCookieProcessor(CookieJar()))
        with _request(opener, LOGIN_URL) as response:
            login_html = response.read(1_500_000)
        parser = _Forms()
        parser.feed(login_html.decode("utf-8", "replace"))
        form = next((item for item in parser.forms if {field["name"] for field in item["inputs"]} >= {"username", "password"}), None)
        if not form:
            raise SchoolKnotAuthRequired("SchoolKnot's normal username/password form is unavailable")
        fields = {field["name"]: field["value"] for field in form["inputs"] if field["name"]}
        fields.update(username=username, password=password)
        target = urljoin(LOGIN_URL, form["action"] or LOGIN_URL)
        with _request(opener, target, urlencode(fields).encode("utf-8"), LOGIN_URL) as response:
            body = response.read(1_500_000)
            path = response.geturl().split("?", 1)[0].casefold()
        if "management_login" in path and b'name="password"' in body.lower():
            raise SchoolKnotAuthRequired("SchoolKnot did not accept the saved sign-in")

        stage = "open_fee_term_report"
        report_url = "https://schoolknot.com/fee/student-fee-head-assign-term-report.php"
        with _request(opener, report_url, referer=DUE_URL) as response:
            report_html = response.read(4_000_000).decode("utf-8", "replace")
            path = response.geturl().split("?", 1)[0].casefold()
        if "management_login" in path or b'name="password"' in report_html.encode("utf-8").lower():
            raise SchoolKnotAuthRequired("SchoolKnot did not authorize the fee term report")
        parser = _Forms()
        parser.feed(report_html)
        report_form = next((item for item in parser.forms if any(select["name"] == "academic_year" for select in item["selects"])), None)
        year_select = next((select for select in report_form["selects"] if select["name"] == "academic_year"), None) if report_form else None
        year_options = year_select["options"] if year_select else []
        selected_year = next((option for option in year_options if option["value"] == cache_key), None) if cache_key else None
        selected_year = selected_year or next((option for option in year_options if option["selected"]), None) or (year_options[0] if year_options else None)
        if not selected_year:
            raise IncompleteReport("SchoolKnot did not provide an academic year for fee terms")
        selected_year_id = str(selected_year["value"] or "").strip()
        if cache_key and selected_year_id != cache_key:
            raise IncompleteReport("SchoolKnot fee-term report academic year did not match the dues report")
        stage = "read_fee_head_schedule"
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded",
                   "Origin": "https://schoolknot.com", "Referer": report_url, "X-Requested-With": "XMLHttpRequest"}
        heads_request = Request("https://schoolknot.com/fee/get-fee-heads.php",
                                data=urlencode({"academic_year": selected_year_id}).encode("utf-8"), headers=headers)
        with opener.open(heads_request, timeout=20) as response:
            heads_payload = json.loads(response.read(2_000_000))
        heads = heads_payload if isinstance(heads_payload, list) else heads_payload.get("data", []) if isinstance(heads_payload, dict) else []
        if not heads or not all(isinstance(head, dict) for head in heads):
            raise IncompleteReport("SchoolKnot returned an incomplete fee-head schedule")
        def read_head_terms(head):
            head_id = str(head.get("fee_head_id") or "").strip()
            head_name = str(head.get("fee_head") or "").strip()
            if not head_id or not head_name:
                raise IncompleteReport("SchoolKnot returned a fee head without its name or ID")
            terms_request = Request("https://schoolknot.com/fee/get_fee_terms.php",
                                    data=urlencode({"academic_year": selected_year_id, "fee_head_id": head_id}).encode("utf-8"), headers=headers)
            with opener.open(terms_request, timeout=20) as response:
                terms_payload = json.loads(response.read(1_000_000))
            terms = terms_payload if isinstance(terms_payload, list) else terms_payload.get("data", []) if isinstance(terms_payload, dict) else []
            if not isinstance(terms, list):
                raise IncompleteReport("SchoolKnot returned an invalid fee-term list")
            head_records = []
            for term in terms:
                if not isinstance(term, dict):
                    raise IncompleteReport("SchoolKnot returned an invalid fee-term row")
                term_name = str(term.get("term_name") or "").strip()
                due_date = str(term.get("term_date") or "").strip()
                if due_date.startswith("1970-"):
                    due_date = ""
                if due_date and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", due_date):
                    raise IncompleteReport("SchoolKnot returned an unrecognized term due date")
                head_records.append({"fee_head": head_name, "term_name": term_name, "due_date": due_date})
            return head_records

        # Fee-term lookups are independent. Run a small bounded pool so slow
        # responses for one fee head do not serialize every other head's lookup.
        with ThreadPoolExecutor(max_workers=min(8, len(heads))) as pool:
            head_records = list(pool.map(read_head_terms, heads))
        records = [record for batch in head_records for record in batch]
        if not records:
            raise IncompleteReport("SchoolKnot returned no fee-term schedule rows")
        result = {"academic_year_id": selected_year_id, "academic_year": selected_year["text"].strip(), "records": records}
        _FEE_TERM_SCHEDULE_CACHE[cache_key] = result
        return result
    except (SchoolKnotAuthRequired, IncompleteReport):
        raise
    except Exception as exc:
        raise IncompleteReport(f"SchoolKnot fee-term request failed at {stage} ({type(exc).__name__})") from None

class ReceiptsChangedDuringRead(IncompleteReport):
    """The receipt list and the collection total disagree, usually for a moment."""


def schoolknot_receipt_history_payload(start_date: str | None = None, academic_year_id: str | None = None) -> dict:
    """Read receipts that match SchoolKnot's own collection total exactly.

    The list and the total are two separate requests. A receipt made or
    cancelled between them makes them disagree, so both are read again. They
    must still agree in the end; a lasting difference is never accepted.
    """
    for attempt in range(3):
        try:
            return _read_receipt_history(start_date, academic_year_id)
        except ReceiptsChangedDuringRead:
            if attempt == 2:
                raise
            time.sleep(3)


def _read_receipt_history(start_date: str | None = None, academic_year_id: str | None = None) -> dict:
    """Read the full available receipt history, not the page's short default date window."""
    username = os.environ.get("SCHOOLKNOT_USERNAME", "")
    password = os.environ.get("SCHOOLKNOT_PASSWORD", "")
    if not username or not password:
        raise SchoolKnotAuthRequired("SchoolKnot credentials are not configured for the cloud updater")
    jar = CookieJar()
    opener = build_opener(HTTPCookieProcessor(jar))
    with _request(opener, LOGIN_URL) as response:
        login_html = response.read(1_500_000)
    parser = _Forms()
    parser.feed(login_html.decode("utf-8", "replace"))
    form = next((item for item in parser.forms if {x["name"] for x in item["inputs"]} >= {"username", "password"}), None)
    if not form:
        raise SchoolKnotAuthRequired("SchoolKnot's normal username/password form is unavailable")
    fields = {item["name"]: item["value"] for item in form["inputs"] if item["name"]}
    fields.update(username=username, password=password)
    target = urljoin(LOGIN_URL, form["action"] or LOGIN_URL)
    with _request(opener, target, urlencode(fields).encode("utf-8"), LOGIN_URL) as response:
        body = response.read(1_500_000)
        path = response.geturl().split("?", 1)[0].casefold()
    if "management_login" in path and b'name="password"' in body.lower():
        raise SchoolKnotAuthRequired("SchoolKnot did not accept the saved sign-in")
    endpoint = "https://schoolknot.com/fee/getInvoiceData.php"
    # SchoolKnot's page silently defaults to the last few days. The date
    # controls must be sent explicitly or a small recent slice looks complete.
    local_today = (datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)).date()
    requested_start = datetime.strptime(start_date, "%Y-%m-%d").date() if start_date else date(2000, 1, 1)
    params = {"start_date": requested_start.strftime("%d-%m-%Y"), "end_date": local_today.strftime("%d-%m-%Y")}
    request_url = endpoint + "?" + urlencode(params)
    with _request(opener, request_url, referer="https://schoolknot.com/fee/receipts-history.php") as response:
        raw = response.read(30_000_000)
        path = response.geturl().split("?", 1)[0].casefold()
    if "management_login" in path:
        raise SchoolKnotAuthRequired("SchoolKnot did not authorize receipt-history access")
    try:
        payload = json.loads(raw)
    except Exception:
        raise IncompleteReport("SchoolKnot receipt-history response was not valid JSON") from None
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise IncompleteReport("SchoolKnot receipt-history response has an unexpected structure")
    all_receipt_rows = payload["data"]
    if not all_receipt_rows and not start_date:
        raise IncompleteReport("SchoolKnot returned no receipt-history records")
    if len(all_receipt_rows) != payload.get("recordsTotal") or len(all_receipt_rows) != payload.get("recordsFiltered"):
        raise IncompleteReport("SchoolKnot receipt history is incomplete or filtered")
    receipt_rows = [row for row in all_receipt_rows if not academic_year_id or str(row.get("academic_year") or "").strip() == str(academic_year_id)]
    payload["data"] = receipt_rows
    payload["recordsTotal"] = payload["recordsFiltered"] = len(receipt_rows)

    # Reconcile each returned academic year to SchoolKnot's own Fee Collection
    # Report. Status 2 is the collected receipt state; status 3 is cancelled.
    # Never use the raw receipt sum as paid money: cancelled entries are present
    # in the history endpoint and inflate that sum.
    local_today = (datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)).date()
    years = sorted({str(row.get("academic_year") or "").strip() for row in receipt_rows} - {""})
    if start_date and academic_year_id and str(academic_year_id) not in years:
        years.append(str(academic_year_id))
    receipt_reconciliation = []
    for year_id in years:
        year_rows = [row for row in receipt_rows if str(row.get("academic_year") or "").strip() == year_id]
        unknown_statuses = {str(row.get("status") or "").strip() for row in year_rows} - {"2", "3"}
        if unknown_statuses:
            raise IncompleteReport("SchoolKnot returned a receipt status that has not been reconciled")
        valid_rows = [row for row in year_rows if str(row.get("status") or "").strip() == "2"]
        valid_total = sum((Decimal(re.sub(r"[^0-9.\-]", "", str(row.get("total_amount") or "0")) or "0").quantize(Decimal("0.01")) for row in valid_rows), Decimal("0.00"))
        report_params = urlencode({
            "start_date": requested_start.strftime("%d-%m-%Y"),
            "end_date": local_today.strftime("%d-%m-%Y"),
            "academic_year": year_id,
        })
        collection_url = "https://schoolknot.com/fee/report-collection.php?" + report_params
        with _request(opener, collection_url, referer="https://schoolknot.com/fee/report-collection.php") as response:
            collection_html = response.read(12_000_000).decode("utf-8", "replace")
            collection_path = response.geturl().split("?", 1)[0].casefold()
        if "management_login" in collection_path or 'name="password"' in collection_html.casefold():
            raise SchoolKnotAuthRequired("SchoolKnot did not authorize the Fee Collection Report")
        collection_tables = re.findall(r"<table\b[^>]*>(.*?)</table>", collection_html, re.I | re.S)
        report_totals = []
        for table_html in collection_tables:
            table_parser = _TableRows()
            table_parser.feed("<table>" + table_html + "</table>")
            for cells in table_parser.rows:
                if cells and cells[0].strip().casefold() in {"sub total", "grand total"}:
                    amount_text = re.sub(r"[^0-9.\-]", "", cells[-1].replace(",", ""))
                    if amount_text:
                        report_totals.append(Decimal(amount_text).quantize(Decimal("0.01")))
        if len(report_totals) != 1:
            raise IncompleteReport("SchoolKnot Fee Collection Report total is missing or ambiguous")
        report_total = report_totals[0]
        receipt_reconciliation.append({
            "academic_year_id": year_id,
            "eligible_receipt_count": len(valid_rows),
            "cancelled_receipt_count": len(year_rows) - len(valid_rows),
            "eligible_receipt_total": format(valid_total, ".2f"),
            "fee_collection_report_total": format(report_total, ".2f"),
            "reconciled": valid_total == report_total,
        })
        if valid_total != report_total:
            raise ReceiptsChangedDuringRead("Valid SchoolKnot receipts do not match the Fee Collection Report")
    payload["receipt_reconciliation"] = receipt_reconciliation

    allocation_cutoff = (requested_start - timedelta(days=1)) if start_date else local_today - timedelta(days=7)
    fetch_historical_allocations = os.environ.get("SCHOOLKNOT_FETCH_ALL_ALLOCATIONS", "").strip() == "1"

    def payment_day(row):
        date_text = str(row.get("payment_date") or row.get("timestamp") or "")[:10]
        for pattern in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y"):
            try:
                return datetime.strptime(date_text, pattern).date()
            except ValueError:
                pass
        return None

    recent_ids = [
        str(row.get("invoice_id") or "").strip() for row in receipt_rows
        if (day := payment_day(row)) is not None and day >= allocation_cutoff
    ]
    saved_allocations = {} if fetch_historical_allocations else _saved_receipt_allocations(recent_ids)

    def allocation_signature(row):
        amount = Decimal(re.sub(r"[^0-9.\-]", "", str(row.get("total_amount") or "0")) or "0").quantize(Decimal("0.01"))
        return [
            str(row.get("student_id") or ""), str(row.get("student_reg_id") or ""),
            str(row.get("academic_year") or ""), str(int(amount * 100)),
            str(row.get("payment_date") or ""), str(row.get("timestamp") or ""),
            str(row.get("status") or ""),
        ]

    def fetch_allocation(row):
        paid_on = payment_day(row)
        # The full receipt list supports accurate paid totals and last-paid
        # dates. Only the slow allocation details are limited to recent rows;
        # the Sheets importer retains previously reconciled splits.
        if paid_on and paid_on < allocation_cutoff and not fetch_historical_allocations:
            return [], "allocation_not_loaded"
        invoice_id = str(row.get("invoice_id") or "").strip()
        if not invoice_id:
            raise IncompleteReport("SchoolKnot returned a receipt without an invoice ID")
        cached = saved_allocations.get(invoice_id)
        if cached and cached.get("signature") == allocation_signature(row):
            return [], "allocation_cached"
        receipt_amount = Decimal(re.sub(r"[^0-9.\-]", "", str(row.get("total_amount") or "0")) or "0").quantize(Decimal("0.01"))

        def read_lines(endpoint_name, description_header):
            url = "https://schoolknot.com/fee/" + endpoint_name + "?" + urlencode({"invoice_id": invoice_id})
            with _request(opener, url, referer="https://schoolknot.com/fee/receipts-history.php") as response:
                detail_html = response.read(2_000_000).decode("utf-8", "replace")
                final_path = response.geturl().split("?", 1)[0].casefold()
            if "management_login" in final_path or "Failed to load invoice" in detail_html:
                raise IncompleteReport("SchoolKnot did not return receipt payment details")
            table_parser = _TableRows()
            table_parser.feed(detail_html)
            header = next((cells for cells in table_parser.rows if any(description_header in cell.casefold() for cell in cells)), None)
            if not header:
                return []
            description_index = next(i for i, cell in enumerate(header) if description_header in cell.casefold())
            amount_index = next((i for i, cell in enumerate(header) if "amount" in cell.casefold()), None)
            if amount_index is None:
                return []
            lines = []
            for cells in table_parser.rows:
                if cells == header or len(cells) <= max(description_index, amount_index):
                    continue
                description = cells[description_index].strip()
                if not description or description.casefold() in {"total", "grand total"}:
                    continue
                cleaned = re.sub(r"[^0-9.\-]", "", cells[amount_index].replace(",", ""))
                if not cleaned:
                    continue
                try:
                    amount = Decimal(cleaned).quantize(Decimal("0.01"))
                except InvalidOperation:
                    continue
                lines.append({"fee_head": description, "amount": format(amount, ".2f")})
            return lines

        allocations = read_lines("get_invoice_payment_details.php", "fee head")
        allocation_sum = sum((Decimal(item["amount"]) for item in allocations), Decimal("0.00"))
        if allocations and allocation_sum == receipt_amount:
            return allocations, "reconciled"
        fallback = read_lines("get_invoice_details.php", "description")
        fallback_sum = sum((Decimal(item["amount"]) for item in fallback), Decimal("0.00"))
        if fallback and fallback_sum == receipt_amount:
            return fallback, "reconciled_fallback"
        if allocations:
            return allocations, "allocation_mismatch"
        return [], "allocation_unavailable"

    # A small fixed worker pool makes one read-only detail request per receipt
    # without overloading SchoolKnot or making the user wait for each serial call.
    with ThreadPoolExecutor(max_workers=8) as pool:
        allocation_lists = list(pool.map(fetch_allocation, receipt_rows))
    for row, (allocations, allocation_status) in zip(receipt_rows, allocation_lists):
        if allocation_status == "allocation_cached":
            row["_payment_allocation_cached"] = True
            row["_payment_cached_allocation_line_count"] = int(saved_allocations.get(str(row.get("invoice_id") or ""), {}).get("allocationLineCount", 0))
            allocation_status = "allocation_not_loaded"
        row["_payment_allocation_lines"] = allocations
        row["_payment_allocation_status"] = allocation_status
    return payload


def schoolknot_playwright_cookies() -> list[dict]:
    """Sign in normally by HTTPS, verify the due form, and return session cookies."""
    username = os.environ.get("SCHOOLKNOT_USERNAME", "")
    password = os.environ.get("SCHOOLKNOT_PASSWORD", "")
    if not username or not password:
        raise SchoolKnotAuthRequired("SchoolKnot credentials are not configured for the cloud updater")

    jar = CookieJar()
    opener = build_opener(HTTPCookieProcessor(jar))
    try:
        with _request(opener, LOGIN_URL) as response:
            login_html = response.read(1_500_000)
        parser = _Forms()
        parser.feed(login_html.decode("utf-8", "replace"))
        form = next(
            (item for item in parser.forms if {x["name"] for x in item["inputs"]} >= {"username", "password"}),
            None,
        )
        if not form:
            raise SchoolKnotAuthRequired("SchoolKnot's normal username/password form is unavailable")

        fields = {item["name"]: item["value"] for item in form["inputs"] if item["name"]}
        fields["username"] = username
        fields["password"] = password
        target = urljoin(LOGIN_URL, form["action"] or LOGIN_URL)
        with _request(opener, target, urlencode(fields).encode("utf-8"), LOGIN_URL) as response:
            page_html = response.read(1_500_000)
            final_path = response.geturl().split("?", 1)[0].casefold()
        if "management_login" in final_path and b'name="password"' in page_html.lower():
            raise SchoolKnotAuthRequired("SchoolKnot did not accept the saved sign-in")

        with _request(opener, DUE_URL, referer=LOGIN_URL) as response:
            due_html = response.read(1_500_000)
            due_path = response.geturl().split("?", 1)[0].casefold()
        if "management_login" in due_path or b'name="password"' in due_html.lower():
            raise SchoolKnotAuthRequired("SchoolKnot did not authorize the saved sign-in for finance reports")
        if b'id="feeForm"' not in due_html and b"id='feeForm'" not in due_html:
            raise SchoolKnotAuthRequired("SchoolKnot sign-in worked, but the finance report form was unavailable")
    except SchoolKnotAuthRequired:
        raise
    except Exception:
        raise SchoolKnotAuthRequired("SchoolKnot's normal HTTPS sign-in could not be completed") from None

    cookies = []
    for cookie in jar:
        domain = (cookie.domain or "").lstrip(".").casefold()
        if domain != "schoolknot.com" and not domain.endswith(".schoolknot.com"):
            continue
        item = {
            "name": cookie.name,
            "value": cookie.value,
            "domain": cookie.domain,
            "path": cookie.path or "/",
            "secure": bool(cookie.secure),
            "httpOnly": any(key.casefold() == "httponly" for key in (cookie._rest or {})),
            "expires": float(cookie.expires) if cookie.expires else -1,
        }
        same_site = next((value for key, value in (cookie._rest or {}).items() if key.casefold() == "samesite"), "")
        if str(same_site).casefold() in {"strict", "lax", "none"}:
            item["sameSite"] = str(same_site).capitalize()
        cookies.append(item)
    if not cookies:
        raise SchoolKnotAuthRequired("SchoolKnot returned no reusable sign-in session")
    return cookies
