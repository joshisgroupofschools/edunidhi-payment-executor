import json
import subprocess
import tempfile
import unittest
from contextlib import ExitStack
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import create_cloud_snapshot
import extract_schoolknot_finance as finance
from schoolknot_source import IncompleteReport


def report_rows(students):
    rows = []
    total = Decimal("0.00")
    for name, admission, class_name, amount, past_due in students:
        rows.append([name, admission, "1", class_name, "2020-01-01", f"{amount:.2f}", f"{amount:.2f}"])
        total += amount
    rows.append(["Total", "", "", "", "", "", f"{total:.2f}"])
    return {"top": [
        {"name": "Student Name", "colspan": 1, "rowspan": 2},
        {"name": "Admission No", "colspan": 1, "rowspan": 2},
        {"name": "Roll No", "colspan": 1, "rowspan": 2},
        {"name": "Class", "colspan": 1, "rowspan": 2},
        {"name": "Admission Date", "colspan": 1, "rowspan": 2},
        {"name": "School Fee", "colspan": 1, "rowspan": 1},
        {"name": "Total Due", "colspan": 1, "rowspan": 2},
    ], "sub": [{"name": "INSTALLMENT 1"}], "rows": rows,
        "rowDueDates": [[] for _ in rows]}


class FakeTable:
    def __init__(self, page):
        self.page = page

    def evaluate(self, _script):
        return self.page.report_payload


class FakeLocator:
    def __init__(self, page, selector="", text=""):
        self.page, self.selector, self.text = page, selector, text

    def all(self):
        return [FakeTable(self.page)] if self.selector == "table" else []

    def inner_text(self):
        return self.text

    def count(self):
        return 0 if self.selector == 'input[name="username"]' else 1

    def locator(self, _selector):
        return FakeLocator(self.page)

    def select_option(self, **_kwargs):
        return None

    def click(self):
        return None


class FakePage:
    def __init__(self, due_rows, past_rows, active_rows):
        self.url = "https://schoolknot.invalid/"
        self.due_payload, self.past_payload = report_rows(due_rows), report_rows(past_rows)
        self.active_rows = active_rows
        self.report_payload = self.due_payload

    def set_default_navigation_timeout(self, _value): pass
    def set_default_timeout(self, _value): pass

    def set_content(self, content, **_kwargs):
        self.report_payload = self.past_payload if content == "PAST" else self.due_payload

    def goto(self, url, **_kwargs):
        self.url = url

    def locator(self, selector):
        if selector == "table": return FakeLocator(self, selector)
        return FakeLocator(self, selector, "2026-2027" if "academic_year" in selector else "")

    def wait_for_function(self, *_args, **_kwargs): pass

    def evaluate(self, _script):
        return {"count": len(self.active_rows), "total": len(self.active_rows),
                "records": [dict(row) for row in self.active_rows]}


class FakeContext:
    def __init__(self, page): self.pages, self.page = [page], page
    def new_page(self): return self.page
    def close(self): pass


class FakeChromium:
    def __init__(self, page): self.page = page
    def launch_persistent_context(self, *_args, **_kwargs): return FakeContext(self.page)


class FakePlaywright:
    def __init__(self, page): self.chromium = FakeChromium(page)


class FakePlaywrightManager:
    def __init__(self, page): self.playwright = FakePlaywright(page)
    def __enter__(self): return self.playwright
    def __exit__(self, *_args): return False


def active_rows(people):
    return [{"admission": admission, "name": name, "className": class_name,
             "father": "", "mother": "", "fatherMobile": "", "motherMobile": "",
             "dateOfBirth": ""} for name, admission, class_name, _amount, _past in people]


def receipt_payload(reconciled=True):
    rows = [
        {"invoice_id": "R-SSC", "student_reg_id": "915", "student_name": "Synthetic SSC",
         "student_class_name": "5 SAHAS [SSC]", "academic_year": "AY-26", "total_amount": "50.00", "status": "2",
         "_payment_allocation_lines": [{"fee_head": "School Fee", "amount": "50.00"}], "_payment_allocation_status": "reconciled"},
        {"invoice_id": "R-CBSE", "student_reg_id": "915", "student_name": "Synthetic CBSE",
         "student_class_name": "6 SCHOLARS [CBSE]", "academic_year": "AY-26", "total_amount": "100.00", "status": "2",
         "_payment_allocation_lines": [{"fee_head": "School Fee", "amount": "100.00"}], "_payment_allocation_status": "reconciled"},
    ]
    total = "150.00" if reconciled else "149.00"
    return {"data": rows, "recordsTotal": 2, "recordsFiltered": 2,
            "receipt_reconciliation": [{"academic_year_id": "AY-26", "eligible_receipt_total": "150.00",
                                        "fee_collection_report_total": total, "reconciled": reconciled}]}


def fixture_dependencies(people, *, receipt_reconciled=True):
    past = [(name, admission, klass, due, min(due, past_due)) for name, admission, klass, due, past_due in people]
    page = FakePage(people, past, active_rows(people))
    report_provider = lambda report_type_label: ("PAST" if report_type_label == "Past Due" else "DUE", "2026-2027", "AY-26")
    return [
        patch.object(finance, "sync_playwright", return_value=FakePlaywrightManager(page)),
        patch.object(finance, "schoolknot_due_report_html", side_effect=report_provider),
        patch.object(finance, "schoolknot_fee_term_schedule_payload", return_value={"records": []}),
        patch.object(finance, "schoolknot_receipt_history_payload", return_value=receipt_payload(receipt_reconciled)),
    ]


def ssc_report():
    records = []
    for number in range(1, 7):
        records.append({f"Installment {number}": "100.00" if number == 1 else "0.00"})
    row = {"Academic Year": "2026-2027", "Admission Number": "915", "Student Name": "Synthetic SSC",
           "Class": "5 SAHAS [SSC]", "Section": ""}
    for number in range(1, 7): row[f"Installment {number}"] = "100.00" if number == 1 else "0.00"
    row["Total Outstanding (Installments 1-6)"] = "100.00"
    row["Total Outstanding (All SSC Installments)"] = "100.00"
    all_totals = {f"INSTALLMENT {number}": Decimal("100.00") if number == 1 else Decimal("0.00") for number in range(1, 13)}
    return {"records": [row], "report_student_count": 1, "student_count": 1,
            "captured_at_utc": "2026-12-25T06:00:00Z", "academic_year": "2026-2027",
            "section_column_in_report": "Section", "installment_totals": {f"INSTALLMENT {number}": all_totals[f"INSTALLMENT {number}"] for number in range(1, 7)},
            "all_installment_totals": all_totals, "grand_total": Decimal("100.00"), "reconciled": True}


class ActualFetchAllFinancePipelineTests(unittest.TestCase):
    def test_real_fetch_return_and_snapshot_accept_duplicate_admissions_across_groups(self):
        people = [("Synthetic SSC", "915", "5 SAHAS [SSC]", Decimal("100.00"), Decimal("50.00")),
                  ("Synthetic CBSE", "915", "6 SCHOLARS [CBSE]", Decimal("200.00"), Decimal("100.00"))]
        with ExitStack() as stack:
            temporary = stack.enter_context(tempfile.TemporaryDirectory())
            for dependency in fixture_dependencies(people): stack.enter_context(dependency)
            stack.enter_context(patch.object(create_cloud_snapshot, "fetch_ssc_report", return_value=ssc_report()))
            snapshot_path = Path(temporary, "snapshot.json")
            stack.enter_context(patch.object(create_cloud_snapshot, "write_private_snapshot", side_effect=lambda snapshot: snapshot_path.write_text(json.dumps(snapshot, default=str), encoding="utf-8")))
            fetched = finance.fetch_all_finance()
            self.assertEqual(fetched["all_fee_students_in_active_roster"], 2)
            self.assertEqual(fetched["active_student_identities"], [
                {"group": "SSC 1-5", "admission_number": "915"},
                {"group": "CBSE 1-10", "admission_number": "915"},
            ])
            result = create_cloud_snapshot.main()
            snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
            self.assertTrue(result["reconciled"])
            self.assertEqual(snapshot["all_fee_dues"]["active_student_identities"], fetched["active_student_identities"])
            self.assertEqual([(row["group"], row["admission_number"]) for row in snapshot["all_fee_dues"]["records"]],
                             [("SSC 1-5", "915"), ("CBSE 1-10", "915")])
            self.assertEqual([row["invoice_id"] for row in snapshot["receipt_history"]["records"]], ["R-SSC", "R-CBSE"])
            self.assertTrue(snapshot["reconciled"])

    def test_actual_fetch_rejects_duplicate_identity_inside_one_group(self):
        people = [("Synthetic one", "915", "5 SAHAS [SSC]", Decimal("100.00"), Decimal("50.00")),
                  ("Synthetic duplicate", "915", "4 SANKALP [SSC]", Decimal("100.00"), Decimal("50.00"))]
        with ExitStack() as stack:
            for dependency in fixture_dependencies(people): stack.enter_context(dependency)
            with self.assertRaisesRegex(IncompleteReport, "Duplicate school group and admission identity"):
                finance.fetch_all_finance()

    def test_actual_fetch_handles_zero_due_and_marks_receipt_mismatch_unreconciled(self):
        people = [("Synthetic cleared", "915", "5 SAHAS [SSC]", Decimal("0.00"), Decimal("0.00"))]
        with ExitStack() as stack:
            for dependency in fixture_dependencies(people): stack.enter_context(dependency)
            fetched = finance.fetch_all_finance()
        self.assertEqual(fetched["displayed_total_due"], "0.00")
        self.assertEqual(fetched["positive_component_count"], 0)
        self.assertTrue(fetched["reconciled"])
        with ExitStack() as stack:
            for dependency in fixture_dependencies(people, receipt_reconciled=False): stack.enter_context(dependency)
            unreconciled = finance.fetch_all_finance()
        self.assertFalse(unreconciled["receipts"]["collection_reconciled"])


if __name__ == "__main__":
    unittest.main()
