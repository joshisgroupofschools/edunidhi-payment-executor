"""Export and reconcile SchoolKnot's read-only School Fee SSC Total Due report."""
from __future__ import annotations

import csv
import base64
import gzip
import io
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright
from schoolknot_http_auth import schoolknot_due_report_html, schoolknot_fee_term_schedule_payload
from private_output import write_private_bytes

from schoolknot_source import (
    IncompleteReport,
    SchoolKnotAuthRequired,
    _money,
    parse_due_report,
)


ROOT = Path(__file__).resolve().parent
PROFILE_DIR = ROOT / "data" / "browser-profile"
STORAGE_STATE_ENV = "SCHOOLKNOT_STORAGE_STATE_GZIP_B64"
OUTPUT_FILE = ROOT / "output" / "school_fee_ssc_installments_1_6.csv"
FEE_HEAD = "School Fee SSC"
TARGET_INSTALLMENTS = [f"INSTALLMENT {n}" for n in range(1, 7)]
ALL_INSTALLMENTS = [f"INSTALLMENT {n}" for n in range(1, 13)]
HEADERS = ["Academic Year", "Admission Number", "Student Name", "Class", "Section", "Category",
           *[f"Installment {n}" for n in range(1, 7)],
           "Total Outstanding (Installments 1-6)", "Total Outstanding (All SSC Installments)"]


class SchoolKnotHttpFormFailure(IncompleteReport):
    pass


class SchoolKnotReportHtmlFailure(IncompleteReport):
    pass


class SchoolKnotReportParseFailure(IncompleteReport):
    def __init__(self, cause: Exception):
        text = str(cause)
        markers = {
            "Could not find the complete SchoolKnot Due Report table": "DueReportTableNotFound",
            "SchoolKnot Due Report header is incomplete": "DueReportHeaderIncomplete",
            "SchoolKnot Due Report has no Total Due column": "DueReportTotalColumnMissing",
            "SchoolKnot Due Report total row is missing": "DueReportTotalRowMissing",
            "SchoolKnot Due Report returned no student rows": "DueReportNoStudentRows",
            "SchoolKnot did not show a selected academic year": "AcademicYearNotSelected",
            "Extracted student total does not match SchoolKnot's displayed Total Due": "DueReportTotalMismatch",
            "SchoolKnot Due Report contains a partial student row": "DueReportPartialStudentRow",
        }
        self.source_error_type = next((code for message, code in markers.items() if text.startswith(message)), type(cause).__name__)


def fetch_ssc_report():
    state_value = os.environ.get(STORAGE_STATE_ENV, "").strip()
    if state_value:
        # GitHub Actions Secrets are injected only for the job. The compressed
        # Playwright state is decoded to a short-lived file outside the repo.
        state_path = None
        try:
            raw_state = gzip.decompress(base64.b64decode(state_value, validate=True))
            parsed_state = json.loads(raw_state)
            if not isinstance(parsed_state, dict) or not isinstance(parsed_state.get("cookies"), list):
                raise ValueError("The SchoolKnot browser state has an unexpected format")
            with tempfile.NamedTemporaryFile(mode="wb", suffix=".json", delete=False) as state_file:
                state_file.write(raw_state)
                state_path = Path(state_file.name)
        except Exception as exc:
            raise SchoolKnotAuthRequired("The configured SchoolKnot session secret is invalid") from exc
    else:
        state_path = None
        PROFILE_DIR.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        if state_path:
            launch_options = {"headless": True, "timeout": 20000}
            channel = os.environ.get("SCHOOLKNOT_CHROMIUM_CHANNEL", "").strip()
            if channel:
                launch_options["channel"] = channel
            browser = p.chromium.launch(**launch_options)
            context = browser.new_context(
                storage_state=str(state_path), viewport={"width": 1400, "height": 900}
            )
        else:
            browser = None
            context = p.chromium.launch_persistent_context(
                str(PROFILE_DIR), headless=True,
                viewport={"width": 1400, "height": 900}, timeout=20000,
            )
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.set_default_navigation_timeout(20000)
            page.set_default_timeout(10000)
            try:
                report_html, _academic_year, _academic_year_id = schoolknot_due_report_html(
                    fee_head_label=FEE_HEAD, report_type_label="Total Due"
                )
                fee_term_schedule = schoolknot_fee_term_schedule_payload(_academic_year_id)
            except Exception as error:
                raise SchoolKnotHttpFormFailure(type(error).__name__) from None
            try:
                page.set_content(report_html, wait_until="domcontentloaded", timeout=20000)
            except Exception as error:
                raise SchoolKnotReportHtmlFailure(type(error).__name__) from None
            try:
                snapshot = parse_due_report(page, "branch-1", fee_term_schedule)
            except Exception as error:
                raise SchoolKnotReportParseFailure(error) from None
            table = page.locator("table").first
            header_text = table.locator("thead").inner_text().casefold()
            has_section = bool(re.search(r"\bsection\b", header_text))
            if has_section:
                raise IncompleteReport("A separate Section field appeared; update the report field mapping before export")
            total_indexes = table.locator("tbody tr").evaluate_all(
                "rows => rows.map((row,index) => [row,index]).filter(([row]) => row.cells[0]?.innerText.trim().toLowerCase() === 'total').map(([,index]) => index)"
            )
            if len(total_indexes) != 1:
                raise IncompleteReport("SchoolKnot total row could not be identified uniquely")
            total_row = table.locator(f"tbody tr:nth-child({total_indexes[0] + 1})")
            total_cells = total_row.first.locator("th,td").all_inner_texts()
            total_cells = [value.strip() for value in total_cells]

            if any(component["fee_head"].strip().casefold() != FEE_HEAD.casefold()
                   for student in snapshot.students for component in student["fee_components"]):
                raise IncompleteReport("SchoolKnot returned an unexpected fee head")
            displayed_header_installments = [
                re.sub(r"\s+", " ", label.strip().upper())
                for label in table.locator("thead tr").nth(1).locator("th").all_inner_texts()
            ]
            if displayed_header_installments != ALL_INSTALLMENTS:
                raise IncompleteReport("SchoolKnot installment headers are not in the expected 1–12 order")
            installment_columns = {}
            for student in snapshot.students:
                for component in student["fee_components"]:
                    label = re.sub(r"\s+", " ", component["installment"].strip().upper())
                    if label in ALL_INSTALLMENTS:
                        installment_columns[label] = component["source_column"]
            if set(installment_columns) != set(ALL_INSTALLMENTS):
                raise IncompleteReport("SchoolKnot did not return all twelve School Fee SSC installments")

            # The Total Due report displays all twelve aggregates followed by
            # its full-fee grand total. The CSV focuses on installments 1–6.
            if len(total_cells) != len(ALL_INSTALLMENTS) + 2 or total_cells[0].casefold() != "total":
                raise IncompleteReport("SchoolKnot's installment total row has an unexpected layout")
            displayed_all_installment_totals = {
                label: _money(total_cells[index + 1]) for index, label in enumerate(ALL_INSTALLMENTS)
            }
            displayed_grand_total = _money(total_cells[-1])
            if displayed_grand_total != snapshot.displayed_total_due:
                raise IncompleteReport("SchoolKnot total row does not match its Total Due value")

            csv_rows = []
            current_records = []
            extracted_all_installment_totals = {label: _money("0") for label in ALL_INSTALLMENTS}
            for student in snapshot.students:
                by_installment = {label: _money("0") for label in ALL_INSTALLMENTS}
                for component in student["fee_components"]:
                    label = re.sub(r"\s+", " ", component["installment"].strip().upper())
                    if label in by_installment:
                        by_installment[label] = component["due_amount"]
                full_row_total = sum(by_installment.values(), _money("0"))
                if full_row_total != student["total_due"]:
                    raise IncompleteReport(
                        f"Installment sum does not match SchoolKnot Total Due for admission number {student['admission_number']}"
                    )
                for label, amount in by_installment.items():
                    extracted_all_installment_totals[label] += amount
                selected_total = sum((by_installment[label] for label in TARGET_INSTALLMENTS), _money("0"))
                current_records.append({
                    "Academic Year": student["academic_year"],
                    "Admission Number": student["admission_number"],
                    "Student Name": student["student_name"],
                    "Class": student["class"],
                    "Section": "",
                    "Category": next((number for number, label in enumerate(TARGET_INSTALLMENTS, start=1)
                                       if by_installment[label] > 0), None),
                    **{f"Installment {n}": by_installment[f"INSTALLMENT {n}"] for n in range(1, 7)},
                    "Total Outstanding (Installments 1-6)": selected_total,
                    "Total Outstanding (All SSC Installments)": full_row_total,
                })
                if selected_total <= 0:
                    continue
                csv_rows.append(current_records[-1])

            if extracted_all_installment_totals != displayed_all_installment_totals:
                raise IncompleteReport("Extracted installment totals do not match SchoolKnot's displayed totals")
            if sum(extracted_all_installment_totals.values(), _money("0")) != displayed_grand_total:
                raise IncompleteReport("Installment totals do not match SchoolKnot's displayed grand total")
            displayed_installment_totals = {
                label: displayed_all_installment_totals[label] for label in TARGET_INSTALLMENTS
            }

            csv_rows.sort(key=lambda row: (row["Class"].casefold(), row["Admission Number"].casefold()))
            OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
            serialized_csv = io.StringIO(newline="")
            writer = csv.DictWriter(serialized_csv, fieldnames=HEADERS)
            writer.writeheader()
            for row in csv_rows:
                writer.writerow({key: format(value, ".2f") if hasattr(value, "quantize") else value
                                 for key, value in row.items()})
            write_private_bytes(OUTPUT_FILE, serialized_csv.getvalue().encode("utf-8-sig"))

            return {
                "path": OUTPUT_FILE,
                "academic_year": snapshot.academic_year,
                "student_count": len(csv_rows),
                "report_student_count": snapshot.displayed_student_count,
                "installment_totals": displayed_installment_totals,
                "all_installment_totals": displayed_all_installment_totals,
                "grand_total": displayed_grand_total,
                "reconciled": True,
                "section_column_in_report": has_section,
                "captured_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "records": current_records,
            }
        finally:
            context.close()
            if browser:
                browser.close()
            if state_path:
                state_path.unlink(missing_ok=True)


def main():
    result = fetch_ssc_report()
    print(f"CSV: {result['path']}")
    print(f"Academic year: {result['academic_year']}")
    print(f"Students with an outstanding balance in installments 1-6: {result['student_count']}")
    print(f"Students in the complete School Fee SSC Total Due report: {result['report_student_count']}")
    for number in range(1, 7):
        amount = result["installment_totals"][f"INSTALLMENT {number}"]
        print(f"Installment {number}: {amount:,.2f}")
    selected_total = sum(result["installment_totals"].values(), _money("0"))
    print(f"Grand total for installments 1-6: {selected_total:,.2f}")
    print(f"Full School Fee SSC total across all 12 installments: {result['grand_total']:,.2f}")
    print(f"Matched SchoolKnot report totals: {result['reconciled']}")
    if not result["section_column_in_report"]:
        print("Section: SchoolKnot's Due Report has no separate Section field; CSV Section cells are blank.")


if __name__ == "__main__":
    main()
