import unittest
from decimal import Decimal
from unittest.mock import patch

import create_cloud_snapshot
from extract_schoolknot_finance import active_student_identities_from_due
from schoolknot_source import parse_due_report


class FakeTable:
    def __init__(self, raw):
        self.raw = raw

    def evaluate(self, _script):
        return self.raw


class FakeLocator:
    def __init__(self, items=None, text=""):
        self.items, self.text = items or [], text

    def all(self):
        return self.items

    def inner_text(self):
        return self.text


class FakePage:
    url = "https://schoolknot.invalid/fees"

    def locator(self, selector):
        if selector == "table":
            raw = {"top": [
                {"name": "Student Name", "colspan": 1, "rowspan": 2},
                {"name": "Admission No", "colspan": 1, "rowspan": 2},
                {"name": "Roll No", "colspan": 1, "rowspan": 2},
                {"name": "Class", "colspan": 1, "rowspan": 2},
                {"name": "Admission Date", "colspan": 1, "rowspan": 2},
                {"name": "School Fee", "colspan": 1, "rowspan": 1},
                {"name": "Total Due", "colspan": 1, "rowspan": 2},
            ], "sub": [{"name": "INSTALLMENT 1"}], "rows": [
                ["Synthetic SSC", "915", "1", "5 SAHAS [SSC]", "2020-01-01", "100.00", "100.00"],
                ["Synthetic CBSE", "915", "1", "6 SCHOLARS [CBSE]", "2020-01-01", "200.00", "200.00"],
                ["Total", "", "", "", "", "", "300.00"],
            ], "rowDueDates": [[], [], []]}
            return FakeLocator([FakeTable(raw)])
        return FakeLocator(text="2026-2027")


class GroupScopedSnapshotPipelineTests(unittest.TestCase):
    def test_extracted_due_identity_flows_into_snapshot_with_duplicate_admission(self):
        due_students = parse_due_report(FakePage(), "branch-1").students
        identities = active_student_identities_from_due(due_students)
        self.assertEqual(identities, [
            {"group": "SSC 1-5", "admission_number": "915"},
            {"group": "CBSE 1-10", "admission_number": "915"},
        ])
        all_finance = {
            "academic_year": "2026-2027", "academic_year_id": "AY-26", "fee_term_schedule": [],
            "report_student_count": 2, "past_due_student_count": 2,
            "displayed_total_due": "300.00", "extracted_total_due": "300.00",
            "past_due_displayed_total": "300.00", "past_due_extracted_total": "300.00",
            "reconciled": True, "past_due_reconciled": True,
            "fee_head_totals": {"Tuition": "300.00"}, "past_due_fee_head_totals": {"Tuition": "300.00"},
            "positive_component_count": 2, "active_admission_numbers": ["915", "915"],
            "active_student_identities": identities, "past_due_admission_numbers": ["915", "915"],
            "positive_components": [
                {"group": identity["group"], "admission_number": identity["admission_number"], "class_name": due_students[index]["class"], "amount": str(100 * (index + 1)), "due_date": "2026-12-01"}
                for index, identity in enumerate(identities)
            ],
            "active_students": [
                {"group": identity["group"], "admission_number": identity["admission_number"], "class_name": due_students[index]["class"], "student_name": due_students[index]["student_name"]}
                for index, identity in enumerate(identities)
            ],
            "active_student_count": 2, "active_roster_reconciled": True,
            "receipts": {"complete": True, "collection_reconciled": True, "record_count": 2,
                "records_total": 2, "records_filtered": 2, "allocation_reconciled_count": 2,
                "allocation_unavailable_count": 0, "allocation_mismatch_count": 0,
                "collection_reconciliation": [{"reconciled": True}], "records": [
                    {"invoice_id": "R-SSC", "student_reg_id": "915", "student_class_name": "5 SAHAS [SSC]", "allocation_lines": [{"fee_head": "Tuition", "amount": "100.00"}]},
                    {"invoice_id": "R-CBSE", "student_reg_id": "915", "student_class_name": "6 SCHOLARS [CBSE]", "allocation_lines": [{"fee_head": "Tuition", "amount": "200.00"}]},
                ]},
        }
        zero_installments = {f"INSTALLMENT {number}": Decimal("0.00") for number in range(1, 13)}
        ssc_result = {"records": [], "report_student_count": 0, "student_count": 0,
            "captured_at_utc": "2026-12-24T00:00:00Z", "academic_year": "2026-2027",
            "section_column_in_report": "Section", "installment_totals": {f"INSTALLMENT {number}": Decimal("0.00") for number in range(1, 7)},
            "all_installment_totals": zero_installments, "grand_total": Decimal("0.00"), "reconciled": True}
        written = []
        with patch.object(create_cloud_snapshot, "fetch_ssc_report", return_value=ssc_result), \
             patch.object(create_cloud_snapshot, "fetch_all_finance", return_value=all_finance), \
             patch.object(create_cloud_snapshot, "write_private_snapshot", side_effect=written.append):
            result = create_cloud_snapshot.main()

        snapshot = written[0]
        self.assertTrue(result["reconciled"])
        self.assertEqual(snapshot["all_fee_dues"]["active_student_identities"], identities)
        self.assertEqual([(item["group"], item["admission_number"]) for item in snapshot["all_fee_dues"]["records"]], [("SSC 1-5", "915"), ("CBSE 1-10", "915")])
        self.assertEqual([(item["student_class_name"], item["invoice_id"]) for item in snapshot["receipt_history"]["records"]], [("5 SAHAS [SSC]", "R-SSC"), ("6 SCHOLARS [CBSE]", "R-CBSE")])
        self.assertEqual([(item["group"], item["admission_number"]) for item in snapshot["active_students"]], [("SSC 1-5", "915"), ("CBSE 1-10", "915")])


if __name__ == "__main__":
    unittest.main()
