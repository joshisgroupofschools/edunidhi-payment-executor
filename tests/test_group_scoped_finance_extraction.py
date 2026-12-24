import unittest

from extract_schoolknot_finance import normalize_active_student_records, school_group_for_class_name


class GroupScopedFinanceExtractionTests(unittest.TestCase):
    def test_class_names_map_to_existing_groups(self):
        cases = {
            "UKG SAHAS [SSC]": "SSC KG", "5 SAHAS [SSC]": "SSC 1-5",
            "6 SANKALP [SSC]": "SSC 6-10", "10 SCHOLARS [CBSE]": "CBSE 1-10",
            "EUROKIDS EUROJUNIOR": "EUROKIDS", "Kakatiya School Grade 4": "Kakatiya School",
            "Sri Gayatri School Grade 6": "Sri Gayatri School",
        }
        for class_name, expected in cases.items():
            with self.subTest(class_name=class_name):
                self.assertEqual(school_group_for_class_name(class_name), expected)

    def test_active_roster_accepts_same_admission_across_groups(self):
        records = [
            {"admission": "915", "name": "Synthetic SSC", "className": "5 SAHAS [SSC]"},
            {"admission": "915", "name": "Synthetic CBSE", "className": "6 SCHOLARS [CBSE]"},
        ]
        normalized = normalize_active_student_records(records)
        self.assertEqual([(row["group"], row["admission_number"]) for row in normalized], [("SSC 1-5", "915"), ("CBSE 1-10", "915")])

    def test_duplicate_identity_inside_group_fails_closed(self):
        records = [
            {"admission": "915", "name": "Synthetic SSC one", "className": "5 SAHAS [SSC]"},
            {"admission": " 915 ", "name": "Synthetic SSC duplicate", "className": "4 SANKALP [SSC]"},
        ]
        with self.assertRaisesRegex(Exception, "repeated group/admission identity"):
            normalize_active_student_records(records)


if __name__ == "__main__":
    unittest.main()
