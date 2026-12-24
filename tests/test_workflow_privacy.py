import unittest
import contextlib
import io
from pathlib import Path
from unittest.mock import patch


class WorkflowPrivacyTests(unittest.TestCase):
    def test_pull_request_ci_has_no_environment_or_production_secrets(self):
        text = Path('.github/workflows/tests.yml').read_text(encoding='utf-8')
        self.assertIn('pull_request:', text)
        self.assertIn('branches: [main]', text)
        self.assertIn('executor-regression-tests:', text)
        self.assertIn('contents: read', text)
        self.assertIn("python -m unittest discover -s tests -p 'test_*.py' -v", text)
        self.assertNotIn('environment:', text)
        self.assertNotIn('secrets.', text)
        self.assertNotIn('SCHOOLKNOT_PASSWORD', text)
        self.assertNotIn('PAYMENT_EXECUTOR_CALLBACK_SECRET', text)
        self.assertRegex(text, r'actions/checkout@[0-9a-f]{40}')
        self.assertRegex(text, r'actions/setup-python@[0-9a-f]{40}')

    def test_both_private_transfer_stages_validate_the_receiver_url(self):
        for filename in ("claim_run.py", "send_private_snapshot.py"):
            source = Path(filename).read_text(encoding="utf-8")
            self.assertIn("from endpoint_validation import is_edunidhi_web_app_endpoint", source)
            self.assertIn("if not is_edunidhi_web_app_endpoint(endpoint)", source)

    def test_production_workflow_has_no_public_data_transfer_artifact(self):
        text = Path(".github/workflows/payment-sync.yml").read_text(encoding="utf-8")
        self.assertIn("workflow_dispatch:", text)
        self.assertNotIn("pull_request", text)
        self.assertNotIn("upload-artifact", text)
        self.assertNotIn("actions/cache", text)
        self.assertIn("actions: read", text)
        self.assertIn("contents: read", text)
        self.assertIn("python send_private_snapshot.py", text)
        self.assertIn("python claim_run.py", text)
        self.assertIn("request_signature:", text)
        self.assertIn("if: github.ref == 'refs/heads/main'", text)
        self.assertIn("environment: schoolknot-production", text)
        job = text.split("jobs:", 1)[1]
        self.assertLess(job.index("environment: schoolknot-production"), job.index("steps:"), "the environment approval gate must guard the whole job before any credential-bearing step")
        self.assertLess(text.index("python claim_run.py"), text.index("SCHOOLKNOT_PASSWORD"), "Edunidhi authorization is checked before SchoolKnot credentials enter the extraction step")
        self.assertNotIn("upload-pages-artifact", text)

    def test_cloud_dependencies_are_exact_versions(self):
        lines = [line.strip() for line in Path("requirements-cloud.txt").read_text(encoding="utf-8").splitlines() if line.strip() and not line.lstrip().startswith("#")]
        self.assertEqual(lines, ["playwright==1.66.1", "greenlet==3.5.6", "pyee==16.1.1", "typing-extensions==4.16.0"])

    def test_private_sender_does_not_print_payload_or_response_body(self):
        source = Path("send_private_snapshot.py").read_text(encoding="utf-8")
        self.assertNotIn("print(raw", source)
        self.assertNotIn("print(body", source)
        self.assertNotIn("response.read()", source)

    def test_extraction_command_summaries_never_print_financial_payloads(self):
        snapshot_source = Path("create_cloud_snapshot.py").read_text(encoding="utf-8")
        self.assertNotIn("print(json.dumps(main()", snapshot_source)
        self.assertIn('print(json.dumps({"status": "verified" if reconciled else "failed"}))', snapshot_source)

        extraction_source = Path("extract_ssc_school_fee.py").read_text(encoding="utf-8")
        self.assertNotIn("Installment {number}", extraction_source)
        self.assertNotIn("Grand total for installments", extraction_source)

        import extract_ssc_school_fee
        fake_result = {
            "reconciled": True, "path": "synthetic-private.csv", "academic_year": "synthetic",
            "student_count": 9, "report_student_count": 10,
            "installment_totals": {f"INSTALLMENT {number}": 12345 for number in range(1, 7)},
            "grand_total": 99999, "section_column_in_report": True,
        }
        output = io.StringIO()
        with patch.object(extract_ssc_school_fee, "fetch_ssc_report", return_value=fake_result), contextlib.redirect_stdout(output):
            extract_ssc_school_fee.main()
        self.assertEqual(output.getvalue().strip(), '{"status": "verified"}')
        self.assertNotIn("12345", output.getvalue())
        self.assertNotIn("synthetic-private.csv", output.getvalue())


if __name__ == "__main__":
    unittest.main()
