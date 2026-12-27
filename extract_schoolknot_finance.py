"""Read SchoolKnot's active dues report and receipt history through its UI."""
from __future__ import annotations

import base64
import gzip
import json
import os
import re
import tempfile
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlencode

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError, sync_playwright
from schoolknot_http_auth import LOGIN_URL, schoolknot_due_report_html, schoolknot_fee_term_schedule_payload, schoolknot_receipt_history_payload

from schoolknot_source import (
    IncompleteReport,
    SchoolKnotAuthRequired,
    parse_due_report,
    school_group_for_class_name,
)


ROOT = Path(__file__).resolve().parent
PROFILE_DIR = ROOT / "data" / "browser-profile"
STORAGE_STATE_ENV = "SCHOOLKNOT_STORAGE_STATE_GZIP_B64"


class ReceiptHistoryExtractionError(RuntimeError):
    """Safe stage marker; deliberately carries no response body or student data."""


class ActiveRosterExtractionError(RuntimeError):
    """Safe stage marker for an incomplete or unmatched active-student roster."""


def active_student_identities_from_due(due_students: list[dict]) -> list[dict]:
    """Build the extractor's authoritative group/admission identities."""
    identities, seen = [], set()
    for student in due_students:
        group = school_group_for_class_name(student.get("class"))
        admission = re.sub(r"\s+", "", str(student.get("admission_number") or "")).casefold()
        identity = (group.casefold(), admission)
        if not group or not admission or identity in seen:
            raise ActiveRosterExtractionError("SchoolKnot due report has a missing, unmapped or repeated group/admission identity")
        seen.add(identity)
        identities.append({"group": group, "admission_number": str(student["admission_number"]).strip()})
    return identities


def normalize_active_student_records(records: list[dict]) -> list[dict]:
    """Normalize SchoolKnot active roster rows with group-scoped uniqueness."""
    seen = set()
    for record in records:
        admission = re.sub(r"\s+", "", str(record.get("admission") or "")).casefold()
        group = school_group_for_class_name(record.get("className"))
        identity = (group.casefold(), admission)
        if not admission or not group or identity in seen:
            raise IncompleteReport("SchoolKnot active-student roster has a missing, unmapped or repeated group/admission identity")
        if not record.get("name") or not record.get("className"):
            raise IncompleteReport("SchoolKnot active-student roster has a missing student name or class")
        record["admission_number"] = str(record.pop("admission", "")).strip()
        record["student_name"] = str(record.pop("name", "")).strip()
        record["father_name"] = str(record.pop("father", "") or "").strip()
        record["mother_name"] = str(record.pop("mother", "") or "").strip()
        record["father_mobile"] = str(record.pop("fatherMobile", "") or "").strip()
        record["mother_mobile"] = str(record.pop("motherMobile", "") or "").strip()
        record["class_name"] = str(record.pop("className", "") or "").strip()
        record["date_of_birth"] = str(record.pop("dateOfBirth", "") or "").strip()
        record["group"] = group
        seen.add(identity)
    return records


def _read_active_students(page, academic_year_id: str) -> list[dict]:
    """Read the SchoolKnot active-student table through its normal signed-in UI."""
    username = os.environ.get("SCHOOLKNOT_USERNAME", "")
    password = os.environ.get("SCHOOLKNOT_PASSWORD", "")
    roster_url = "https://schoolknot.com/manage_students.php?" + urlencode({
        "academicYear": str(academic_year_id), "ststatus": "2", "Get": "Get"
    })

    stage = "open_login_page"
    try:
        page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=30000)
        if page.locator('input[name="username"]').count():
            if not username or not password:
                raise SchoolKnotAuthRequired("SchoolKnot roster sign-in is not configured")
            stage = "submit_normal_login"
            page.locator('input[name="username"]').fill(username)
            page.locator('input[name="password"]').fill(password)
            page.locator("form").filter(has=page.locator('input[name="username"]')).evaluate(
                "element => element.requestSubmit()"
            )
            # SchoolKnot has changed its successful-login landing route more
            # than once. Wait for the normal login page to be left instead of
            # requiring one hard-coded dashboard URL.
            try:
                page.wait_for_url(
                    lambda url: "management_login.php" not in str(url).casefold(),
                    timeout=30000,
                    wait_until="domcontentloaded",
                )
            except PlaywrightTimeoutError:
                if page.locator('input[name="password"]').count():
                    raise SchoolKnotAuthRequired("SchoolKnot did not accept the saved roster sign-in") from None
                # A valid session may submit without changing the address.
            page.wait_for_load_state("domcontentloaded", timeout=15000)
        stage = "open_active_roster"
        page.goto(roster_url, wait_until="domcontentloaded", timeout=45000)
        if "admin-dashboard-ang" in page.url.casefold():
            page.wait_for_load_state("domcontentloaded", timeout=10000)
            page.wait_for_timeout(1000)
            page.goto(roster_url, wait_until="domcontentloaded", timeout=45000)
        if "manage_students.php" not in page.url.casefold():
            raise IncompleteReport("SchoolKnot did not open the active-student roster")
        stage = "set_active_roster_filters"
        year = page.locator("#academicYear")
        status = page.locator('select[name="ststatus"]')
        search = page.locator('button[name="student_search"], input[name="student_search"]')
        if not year.count() or not status.count() or not search.count():
            raise IncompleteReport("SchoolKnot active-student search form is incomplete")
        if not year.locator(f'option[value="{academic_year_id}"]').count():
            raise IncompleteReport("The roster does not offer the finance report's academic year")
        year.select_option(value=str(academic_year_id))
        if not status.locator('option[value="2"]').count():
            raise IncompleteReport("SchoolKnot active-student status is unavailable")
        status.select_option(value="2")
        search.click()
        stage = "wait_for_roster_rows"
        page.wait_for_function(
            """() => {
              const t = document.querySelector('#manage_table');
              return !!(t && window.jQuery && window.jQuery.fn.dataTable &&
                window.jQuery.fn.dataTable.isDataTable(t) &&
                window.jQuery(t).DataTable().page.info().recordsTotal > 0);
            }""",
            timeout=30000,
        )
        result = page.evaluate("""() => {
          const table = document.querySelector('#manage_table');
          const api = window.jQuery(table).DataTable();
          const clean = value => String(value || '').replace(/<[^>]*>/g, '').trim();
          const headers = Array.from(table.querySelectorAll('thead th')).map(th =>
            th.textContent.toLowerCase().replace(/[^a-z]/g, ''));
          const find = test => headers.findIndex(test);
          const columns = {
            admission: find(x => x.includes('admision') || x.includes('admission')),
            name: find(x => x.includes('studentname')),
            father: find(x => x === 'fathername'),
            mother: find(x => x === 'mothername'),
            fatherMobile: find(x => x.includes('father') && x.includes('mobile')),
            motherMobile: find(x => x.includes('mother') && x.includes('mobile')),
            className: find(x => x.includes('classname')),
            dateOfBirth: find(x => x === 'dob' || x.includes('dateofbirth'))
          };
          const nodes = api.rows({page:'all', search:'applied'}).nodes().toArray();
          const records = nodes.map(row => {
            const cells = Array.from(row.cells).map(cell => cell.textContent.trim());
            return Object.fromEntries(Object.entries(columns).map(([key,index]) => [key, index >= 0 ? clean(cells[index]) : '']));
          });
          return {count:api.page.info().recordsDisplay, total:api.page.info().recordsTotal, columns, records};
        }""")
    except (SchoolKnotAuthRequired, IncompleteReport):
        raise
    except Exception as exc:
        raise IncompleteReport(f"SchoolKnot active-student report failed at {stage} ({type(exc).__name__})") from None

    records = result.get("records") if isinstance(result, dict) else None
    if not isinstance(records, list) or not records or len(records) != int(result.get("count", -1)) or len(records) != int(result.get("total", -1)):
        raise IncompleteReport("SchoolKnot active-student roster returned an incomplete page")
    return normalize_active_student_records(records)


def _open_context(playwright):
    """Use the encrypted cloud session when present, otherwise the local profile."""
    value = os.environ.get(STORAGE_STATE_ENV, "").strip()
    if not value:
        PROFILE_DIR.parent.mkdir(parents=True, exist_ok=True)
        channel = os.environ.get("SCHOOLKNOT_CHROMIUM_CHANNEL", "").strip()
        context = playwright.chromium.launch_persistent_context(
            str(PROFILE_DIR), headless=True, channel=channel or None,
            viewport={"width": 1400, "height": 900}, timeout=20000,
        )
        return context, None, None

    state_path = None
    browser = None
    try:
        raw = gzip.decompress(base64.b64decode(value, validate=True))
        state = json.loads(raw)
        if not isinstance(state, dict) or not isinstance(state.get("cookies"), list):
            raise ValueError("Unexpected session format")
        with tempfile.NamedTemporaryFile(mode="wb", suffix=".json", delete=False) as target:
            target.write(raw)
            state_path = Path(target.name)
        options = {"headless": True, "timeout": 20000}
        channel = os.environ.get("SCHOOLKNOT_CHROMIUM_CHANNEL", "").strip()
        if channel:
            options["channel"] = channel
        browser = playwright.chromium.launch(**options)
        context = browser.new_context(storage_state=str(state_path), viewport={"width": 1400, "height": 900})
        return context, browser, state_path
    except Exception as exc:
        if browser:
            browser.close()
        if state_path:
            state_path.unlink(missing_ok=True)
        raise SchoolKnotAuthRequired("The saved SchoolKnot sign-in could not be opened") from exc


def _read_receipts(start_date: str | None = None, academic_year_id: str | None = None) -> dict:
    payload = schoolknot_receipt_history_payload(start_date=start_date, academic_year_id=academic_year_id)

    source_rows = payload.get("data")
    total = payload.get("recordsTotal")
    filtered = payload.get("recordsFiltered")
    if not isinstance(source_rows, list) or (not source_rows and not start_date):
        raise IncompleteReport("SchoolKnot returned no receipt-history records")
    if len(source_rows) != total or len(source_rows) != filtered:
        raise IncompleteReport("SchoolKnot receipt history is incomplete or filtered")

    fields = [
        "invoice_id", "school_invoice_id", "transaction_id", "student_id", "student_reg_id",
        "student_name", "student_class_name", "class_name", "mobile_no", "academic_year", "total_amount",
        "payment_mode", "payment_type", "payment_date", "timestamp", "fee_head_id", "fee_head",
        "status", "cancel_reason", "cancel_comments", "remarks", "received_by", "transaction_type",
        "cheque_status", "cheque_date", "cheque_deposit_date", "cheque_clear_bounce_date",
    ]
    records = []
    seen = set()
    for row in source_rows:
        receipt_id = str(row.get("invoice_id") or "").strip()
        if not receipt_id or receipt_id in seen:
            raise IncompleteReport("SchoolKnot receipt history has a missing or duplicate receipt ID")
        seen.add(receipt_id)
        amount_text = re.sub(r"[^0-9.\-]", "", str(row.get("total_amount") or 0))
        amount = Decimal(amount_text or "0").quantize(Decimal("0.01"))
        record = {field: ("" if row.get(field) is None else str(row.get(field))) for field in fields}
        record["invoice_id"] = receipt_id
        record["total_amount"] = format(amount, ".2f")
        record["student_class_name"] = record["student_class_name"] or record["class_name"]
        record["allocation_lines"] = row.get("_payment_allocation_lines", [])
        record["allocation_status"] = row.get("_payment_allocation_status", "allocation_unavailable")
        record["allocation_cached"] = bool(row.get("_payment_allocation_cached"))
        record["cached_allocation_line_count"] = int(row.get("_payment_cached_allocation_line_count", 0))
        records.append(record)

    return {
        "records_total": int(total),
        "records_filtered": int(filtered),
        "record_count": len(records),
        "complete": True,
        "allocation_reconciled_count": sum(1 for record in records if record["allocation_status"].startswith("reconciled") or record["allocation_cached"]),
        "allocation_cached_count": sum(1 for record in records if record["allocation_cached"]),
        "cached_allocation_line_count": sum(record["cached_allocation_line_count"] for record in records),
        "allocation_unavailable_count": sum(1 for record in records if record["allocation_status"] == "allocation_unavailable"),
        "allocation_mismatch_count": sum(1 for record in records if record["allocation_status"] == "allocation_mismatch"),
        "collection_reconciliation": payload.get("receipt_reconciliation", []),
        "collection_reconciled": bool(payload.get("receipt_reconciliation")) and all(
            item.get("reconciled") is True for item in payload.get("receipt_reconciliation", [])
        ),
        "records": records,
    }


def fetch_all_finance() -> dict:
    """Fetch all remaining dues, past-due balances and receipt history."""
    with sync_playwright() as playwright:
        context, browser, state_path = _open_context(playwright)
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.set_default_navigation_timeout(20000)
            page.set_default_timeout(10000)
            report_html, academic_year, academic_year_id = schoolknot_due_report_html(report_type_label="Total Due")
            past_due_html, past_due_year, past_due_year_id = schoolknot_due_report_html(report_type_label="Past Due")
            if past_due_year != academic_year or past_due_year_id != academic_year_id:
                raise IncompleteReport("SchoolKnot returned different academic years for total-due and past-due reports")
            fee_term_schedule = schoolknot_fee_term_schedule_payload(academic_year_id)
            page.set_content(report_html, wait_until="domcontentloaded", timeout=20000)
            due = parse_due_report(page, "branch-1", fee_term_schedule)
            page.set_content(past_due_html, wait_until="domcontentloaded", timeout=20000)
            past_due = parse_due_report(page, "branch-1", fee_term_schedule)
            try:
                active_students = _read_active_students(page, academic_year_id)
            except Exception as exc:
                safe_detail = str(exc) if isinstance(exc, (IncompleteReport, SchoolKnotAuthRequired)) else type(exc).__name__
                raise ActiveRosterExtractionError(safe_detail) from None

            def identity_key(group: str, admission: str) -> tuple[str, str]:
                return re.sub(r"\s+", " ", str(group or "")).strip().casefold(), re.sub(r"\s+", "", str(admission or "")).casefold()

            roster_identities = {identity_key(item["group"], item["admission_number"]) for item in active_students}
            active_student_identities = active_student_identities_from_due(due.students)
            due_identities = {identity_key(item["group"], item["admission_number"]) for item in active_student_identities}
            if any(not group for group, _admission in roster_identities | due_identities):
                raise ActiveRosterExtractionError("SchoolKnot has an active or due-report student with an unmapped school group")
            if len(roster_identities) != len(active_students) or len(due_identities) != len(due.students):
                raise ActiveRosterExtractionError("SchoolKnot repeated a group and admission identity in its active roster or due report")
            due_outside_roster = due_identities - roster_identities
            if due_outside_roster:
                raise ActiveRosterExtractionError("SchoolKnot due-report students do not all match its active-student roster")

            def component_key(student, component):
                return (*identity_key(school_group_for_class_name(student["class"]), student["admission_number"]),
                        *(re.sub(r"\s+", " ", str(value or "")).strip().casefold() for value in (component["fee_head"], component["installment"])))

            past_due_by_component: dict[tuple[str, str, str], Decimal] = {}
            for student in past_due.students:
                for component in student["fee_components"]:
                    key = component_key(student, component)
                    past_due_by_component[key] = past_due_by_component.get(key, Decimal("0.00")) + component["due_amount"]

            fee_head_totals: dict[str, Decimal] = {}
            past_due_fee_head_totals: dict[str, Decimal] = {}
            positive_rows = []
            for student in due.students:
                for component in student["fee_components"]:
                    head = component["fee_head"].strip()
                    fee_head_totals[head] = fee_head_totals.get(head, Decimal("0.00")) + component["due_amount"]
                    key = component_key(student, component)
                    past_amount = past_due_by_component.pop(key, Decimal("0.00"))
                    if past_amount < 0 or past_amount > component["due_amount"]:
                        raise IncompleteReport("SchoolKnot past-due amount exceeds the matching total outstanding component")
                    past_due_fee_head_totals[head] = past_due_fee_head_totals.get(head, Decimal("0.00")) + past_amount
                    amount = component["due_amount"]
                    if amount > 0:
                        group = school_group_for_class_name(student["class"])
                        positive_rows.append({
                            "academic_year": due.academic_year,
                            "group": group,
                            "admission_number": student["admission_number"],
                            "student_name": student["student_name"],
                            "roll_number": student["roll_number"],
                            "class_name": student["class"],
                            "fee_head": head,
                            "installment": component["installment"],
                            "due_date": component.get("due_date", ""),
                            "amount": format(amount, ".2f"),
                            "past_due_amount": format(past_amount, ".2f"),
                        })
            if any(amount > 0 for amount in past_due_by_component.values()):
                raise IncompleteReport("A positive past-due component was absent from SchoolKnot's total-due report")
            if sum(fee_head_totals.values(), Decimal("0.00")) != due.displayed_total_due:
                raise IncompleteReport("All-fee component totals do not match SchoolKnot's displayed total")
            if sum(past_due_fee_head_totals.values(), Decimal("0.00")) != past_due.displayed_total_due:
                raise IncompleteReport("Past-due component totals do not match SchoolKnot's displayed total")

            try:
                receipts = _read_receipts()
            except Exception as exc:
                safe_detail = str(exc) if isinstance(exc, IncompleteReport) else type(exc).__name__
                raise ReceiptHistoryExtractionError(safe_detail) from None
            return {
                "academic_year": due.academic_year,
                "academic_year_id": academic_year_id,
                "fee_term_schedule": fee_term_schedule["records"],
                "report_student_count": due.displayed_student_count,
                "past_due_student_count": past_due.displayed_student_count,
                "displayed_total_due": format(due.displayed_total_due, ".2f"),
                "extracted_total_due": format(due.extracted_total_due, ".2f"),
                "past_due_displayed_total": format(past_due.displayed_total_due, ".2f"),
                "past_due_extracted_total": format(past_due.extracted_total_due, ".2f"),
                "reconciled": due.displayed_total_due == due.extracted_total_due,
                "past_due_reconciled": past_due.displayed_total_due == past_due.extracted_total_due,
                "fee_head_totals": {key: format(value, ".2f") for key, value in sorted(fee_head_totals.items())},
                "past_due_fee_head_totals": {key: format(value, ".2f") for key, value in sorted(past_due_fee_head_totals.items())},
                "positive_component_count": len(positive_rows),
                "positive_components": positive_rows,
                "active_admission_numbers": [student["admission_number"] for student in due.students],
                "active_student_identities": active_student_identities,
                "past_due_admission_numbers": [student["admission_number"] for student in past_due.students],
                "active_students": active_students,
                "active_student_count": len(active_students),
                "active_roster_reconciled": True,
                "all_fee_students_in_active_roster": len(due_identities),
                "receipts": receipts,
            }
        finally:
            context.close()
            if browser:
                browser.close()
            if state_path:
                state_path.unlink(missing_ok=True)
