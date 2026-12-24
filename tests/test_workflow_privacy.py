import unittest
from pathlib import Path


class WorkflowPrivacyTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
