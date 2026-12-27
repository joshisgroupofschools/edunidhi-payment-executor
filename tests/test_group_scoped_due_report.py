import unittest

from schoolknot_source import IncompleteReport, parse_due_report, school_group_for_class_name


class FakeTable:
    def __init__(self, raw):
        self.raw = raw

    def evaluate(self, _script):
        return self.raw


class FakeLocator:
    def __init__(self, items=None, text=""):
        self.items = items or []
        self.text = text

    def all(self):
        return self.items

    def inner_text(self):
        return self.text


class FakePage:
    url = "https://schoolknot.invalid/fees"

    def __init__(self, rows):
        self.raw = {
            "top": [
                {"name": "Student Name", "colspan": 1, "rowspan": 2},
                {"name": "Admission No", "colspan": 1, "rowspan": 2},
                {"name": "Roll No", "colspan": 1, "rowspan": 2},
                {"name": "Class", "colspan": 1, "rowspan": 2},
                {"name": "Admission Date", "colspan": 1, "rowspan": 2},
                {"name": "School Fee", "colspan": 1, "rowspan": 1},
                {"name": "Total Due", "colspan": 1, "rowspan": 2},
            ],
            "sub": [{"name": "INSTALLMENT 1"}],
            "rows": rows,
            "rowDueDates": [[] for _ in rows],
        }

    def locator(self, selector):
        if selector == "table":
            return FakeLocator([FakeTable(self.raw)])
        return FakeLocator(text="2026-2027")


class GroupScopedDueReportTests(unittest.TestCase):
    def test_class_labels_match_the_backend_groups(self):
        for label, group in (("JOSHI'S PLAYGROUP", "SSC KG"), ("JOSHI\u2019S PLAYGROUP", "SSC KG"), ("Joshis Playgroup", "SSC KG"),
                             ("NURSERY A", "SSC KG"), ("LKG A [SSC]", "SSC KG"), ("EUROKIDS PLAYGROUP", "EUROKIDS"),
                             ("6 SCHOLARS", "CBSE 1-10"), ("LKG [CBSE]", "CBSE 1-10"), ("10 SAHAS [SSC]", "SSC 6-10"), ("DEMO", "")):
            self.assertEqual(school_group_for_class_name(label), group, label)

    def test_same_admission_in_two_groups_is_retained_as_two_students(self):
        page = FakePage([
            ["Synthetic SSC student", "915", "1", "5 SAHAS [SSC]", "2020-01-01", "100.00", "100.00"],
            ["Synthetic CBSE student", "915", "1", "6 SCHOLARS [CBSE]", "2020-01-01", "200.00", "200.00"],
            ["Total", "", "", "", "", "", "300.00"],
        ])
        parsed = parse_due_report(page, "branch-1")
        self.assertEqual(parsed.displayed_student_count, 2)
        self.assertEqual(
            [(school_group_for_class_name(student["class"]), student["admission_number"], student["total_due"]) for student in parsed.students],
            [("SSC 1-5", "915", 100), ("CBSE 1-10", "915", 200)],
        )

    def test_duplicate_identity_inside_one_group_fails_closed(self):
        page = FakePage([
            ["Synthetic student one", "915", "1", "5 SAHAS [SSC]", "2020-01-01", "100.00", "100.00"],
            ["Synthetic student duplicate", "915", "2", "4 SANKALP [SSC]", "2020-01-01", "100.00", "100.00"],
            ["Total", "", "", "", "", "", "200.00"],
        ])
        with self.assertRaisesRegex(IncompleteReport, "Duplicate school group and admission identity"):
            parse_due_report(page, "branch-1")


if __name__ == "__main__":
    unittest.main()
