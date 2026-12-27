"""Create a private, short-retention artifact payload after live reconciliation."""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

from extract_ssc_school_fee import fetch_ssc_report
from extract_schoolknot_finance import _read_receipts, fetch_all_finance
from ssc_categories import classify_student
from private_output import write_private_bytes


ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "output" / "cloud_snapshot.json"


def write_private_snapshot(snapshot: dict, path: Path = OUTPUT) -> None:
    """Atomically write transient financial data with owner-only permissions."""
    encoded = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    write_private_bytes(Path(path), encoded)


def failure_location(error: BaseException | None) -> str:
    """Name the source line that first failed. Never include the message, which can hold student data."""
    while error is not None and error.__context__ is not None:
        error = error.__context__
    location, frame = "", getattr(error, "__traceback__", None)
    while frame is not None:
        path = Path(frame.tb_frame.f_code.co_filename)
        if path.parent == ROOT:
            location = f"{path.name}:{frame.tb_lineno}"
        frame = frame.tb_next
    return location


class SnapshotStageError(RuntimeError):
    def __init__(self, stage: str, source_error_type: str):
        super().__init__(stage)
        self.stage = stage
        self.source_error_type = source_error_type
        self.location = failure_location(sys.exc_info()[1])


def money(value) -> str:
    return format(Decimal(str(value or "0")).quantize(Decimal("0.01")), ".2f")


def main() -> dict:
    started = time.perf_counter()
    if os.environ.get("SCHOOLKNOT_PAYMENT_DELTA", "").strip() == "1":
        academic_year_id = os.environ.get("SCHOOLKNOT_DELTA_ACADEMIC_YEAR_ID", "").strip()
        start_date = os.environ.get("SCHOOLKNOT_DELTA_START_DATE", "").strip()
        if not academic_year_id or not start_date:
            raise SnapshotStageError("payment_delta", "Missing previous-sync date or academic year")
        try:
            receipts = _read_receipts(start_date=start_date, academic_year_id=academic_year_id)
        except Exception as error:
            raise SnapshotStageError("payment_delta", type(error).__name__) from None
        captured_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        snapshot = {
            "schema_version": 1, "mode": "payment_delta", "snapshot_id": os.environ.get("GITHUB_RUN_ID", "local"),
            "captured_at_utc": captured_at, "academic_year_id": academic_year_id,
            "start_date": start_date, "collection_reconciled": receipts.get("collection_reconciled") is True,
            "receipt_history": receipts,
        }
        write_private_snapshot(snapshot)
        return {"mode": "payment_delta", "receipt_record_count": receipts["record_count"],
                "collection_reconciled": receipts["collection_reconciled"],
                "elapsed_seconds": round(time.perf_counter() - started, 2)}
    try:
        result = fetch_ssc_report()
    except Exception as error:
        raise SnapshotStageError("ssc_report", getattr(error, "source_error_type", type(error).__name__)) from None
    try:
        all_finance = fetch_all_finance()
    except Exception as error:
        error_name = type(error).__name__
        stage = {"ReceiptHistoryExtractionError": "receipt_history",
                 "ActiveRosterExtractionError": "active_student_roster"}.get(error_name, "all_fee_due_report")
        source_type = str(error) if stage in {"receipt_history", "active_student_roster"} else error_name
        raise SnapshotStageError(stage, source_type) from None
    records = []
    due_month_totals: dict[str, Decimal] = {}
    dated_component_count = 0
    undated_component_count = 0
    for item in all_finance["positive_components"]:
        due_date = str(item.get("due_date") or "")
        amount = Decimal(str(item["amount"]))
        if due_date:
            month = date.fromisoformat(due_date).strftime("%B %Y")
            due_month_totals[month] = due_month_totals.get(month, Decimal("0.00")) + amount
            dated_component_count += 1
        else:
            undated_component_count += 1
    category_counts = {number: 0 for number in range(1, 7)}
    for source in result["records"]:
        category = classify_student(source)
        if category is not None:
            category_counts[category] += 1
        row = {
            "Academic Year": source["Academic Year"],
            "Admission Number": str(source["Admission Number"]),
            "Student Name": str(source["Student Name"]),
            "Class": str(source["Class"]),
            "Section": str(source.get("Section", "")),
            "Category": category or "",
        }
        for number in range(1, 7):
            row[f"Installment {number}"] = money(source[f"Installment {number}"])
        row["Total Outstanding (Installments 1-6)"] = money(source["Total Outstanding (Installments 1-6)"])
        row["Total Outstanding (All SSC Installments)"] = money(source["Total Outstanding (All SSC Installments)"])
        records.append(row)

    if len(records) != result["report_student_count"]:
        raise RuntimeError("The report record count changed after reconciliation")
    snapshot = {
        "schema_version": 1,
        "snapshot_id": os.environ.get("GITHUB_RUN_ID", "local-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")),
        "captured_at_utc": result["captured_at_utc"],
        "academic_year": result["academic_year"],
        "academic_year_id": all_finance["academic_year_id"],
        "report_student_count": result["report_student_count"],
        "students_with_i1_i6_balance": result["student_count"],
        "section_column_in_report": result["section_column_in_report"],
        "installment_totals": {f"Installment {n}": money(result["installment_totals"][f"INSTALLMENT {n}"]) for n in range(1, 7)},
        "all_ssc_installment_totals": {f"Installment {n}": money(result["all_installment_totals"][f"INSTALLMENT {n}"]) for n in range(1, 13)},
        "selected_total": money(sum(result["installment_totals"].values(), Decimal("0"))),
        "all_ssc_total": money(result["grand_total"]),
        "reconciled": bool(result["reconciled"] and all_finance["reconciled"] and all_finance["past_due_reconciled"]
                            and all_finance.get("active_roster_reconciled")
                            and all_finance["receipts"].get("collection_reconciled")),
        "active_students": all_finance["active_students"],
        "active_student_count": all_finance["active_student_count"],
        "active_roster_reconciled": all_finance["active_roster_reconciled"],
        "category_counts": {str(number): count for number, count in category_counts.items()},
        "elapsed_seconds": round(time.perf_counter() - started, 2),
        "records": records,
        "all_fee_dues": {
            "academic_year": all_finance["academic_year"],
            "academic_year_id": all_finance["academic_year_id"],
            "report_student_count": all_finance["report_student_count"],
            "past_due_student_count": all_finance["past_due_student_count"],
            "displayed_total_due": all_finance["displayed_total_due"],
            "extracted_total_due": all_finance["extracted_total_due"],
            "past_due_displayed_total": all_finance["past_due_displayed_total"],
            "past_due_extracted_total": all_finance["past_due_extracted_total"],
            "reconciled": all_finance["reconciled"],
            "past_due_reconciled": all_finance["past_due_reconciled"],
            "fee_head_totals": all_finance["fee_head_totals"],
            "past_due_fee_head_totals": all_finance["past_due_fee_head_totals"],
            "positive_component_count": all_finance["positive_component_count"],
            "active_admission_numbers": all_finance["active_admission_numbers"],
            "active_student_identities": all_finance["active_student_identities"],
            "past_due_admission_numbers": all_finance["past_due_admission_numbers"],
            "records": all_finance["positive_components"],
            "fee_term_schedule": all_finance["fee_term_schedule"],
        },
        "receipt_history": all_finance["receipts"],
    }
    write_private_snapshot(snapshot)
    return {
        "reconciled": snapshot["reconciled"],
        "academic_year": snapshot["academic_year"],
        "report_student_count": snapshot["report_student_count"],
        "students_with_i1_i6_balance": snapshot["students_with_i1_i6_balance"],
        "installment_totals": snapshot["installment_totals"],
        "selected_total": snapshot["selected_total"],
        "all_ssc_total": snapshot["all_ssc_total"],
        "category_counts": snapshot["category_counts"],
        "all_fee_students": snapshot["all_fee_dues"]["report_student_count"],
        "active_student_count": snapshot["active_student_count"],
        "active_roster_reconciled": snapshot["active_roster_reconciled"],
        "active_students_with_father_mobile": sum(bool(item.get("father_mobile")) for item in snapshot["active_students"]),
        "active_students_with_any_parent_mobile": sum(bool(item.get("father_mobile") or item.get("mother_mobile")) for item in snapshot["active_students"]),
        "all_fee_heads": len(snapshot["all_fee_dues"]["fee_head_totals"]),
        "all_fee_positive_component_count": snapshot["all_fee_dues"]["positive_component_count"],
        "all_fee_total_due": snapshot["all_fee_dues"]["displayed_total_due"],
        "past_due_student_count": snapshot["all_fee_dues"]["past_due_student_count"],
        "past_due_total_due": snapshot["all_fee_dues"]["past_due_displayed_total"],
        "receipt_record_count": snapshot["receipt_history"]["record_count"],
        "receipt_history_complete": snapshot["receipt_history"]["complete"],
        "receipt_collection_reconciled": snapshot["receipt_history"]["collection_reconciled"],
        "receipt_collection_reconciliation": snapshot["receipt_history"]["collection_reconciliation"],
        "receipt_allocation_line_count": sum(len(record.get("allocation_lines", [])) for record in snapshot["receipt_history"]["records"]) + snapshot["receipt_history"].get("cached_allocation_line_count", 0),
        "receipt_allocation_reconciled_count": snapshot["receipt_history"]["allocation_reconciled_count"],
        "receipt_allocation_unavailable_count": snapshot["receipt_history"]["allocation_unavailable_count"],
        "receipt_allocation_mismatch_count": snapshot["receipt_history"]["allocation_mismatch_count"],
        "receipt_allocation_not_loaded_count": sum(
            record.get("allocation_status") == "allocation_not_loaded" and not record.get("allocation_cached")
            for record in snapshot["receipt_history"]["records"]
        ),
        "receipt_allocation_cached_count": snapshot["receipt_history"].get("allocation_cached_count", 0),
        "fee_term_count": len(all_finance["fee_term_schedule"]),
        "dated_outstanding_component_count": dated_component_count,
        "undated_outstanding_component_count": undated_component_count,
        "outstanding_due_totals_by_month": {month: money(amount) for month, amount in sorted(due_month_totals.items())},
    }


if __name__ == "__main__":
    snapshot = main()
    history = snapshot.get("receipt_history")
    reconciled = (
        history.get("collection_reconciled") is True
        if snapshot.get("mode") == "payment_delta" and isinstance(history, dict)
        else snapshot.get("reconciled") is True
    )
    print(json.dumps({"status": "verified" if reconciled else "failed"}))
    if not reconciled:
        raise SystemExit(1)
