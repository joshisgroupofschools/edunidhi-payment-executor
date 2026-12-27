"""Start the browser the production job uses, without a saved session or any SchoolKnot access."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import extract_schoolknot_finance as finance
import extract_ssc_school_fee as ssc
from playwright.sync_api import sync_playwright

ENVIRONMENT = {"SCHOOLKNOT_STORAGE_STATE_GZIP_B64": "", "SCHOOLKNOT_CHROMIUM_CHANNEL": "chrome"}


class RealBrowserLaunchTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.profile = Path(folder.name) / "data" / "browser-profile"

    def test_ssc_report_reaches_the_parser_without_a_saved_session(self):
        # An empty report must be refused by the parser, which runs only after the browser has started.
        with patch.dict(os.environ, ENVIRONMENT), patch.object(ssc, "PROFILE_DIR", self.profile), \
                patch.object(ssc, "schoolknot_due_report_html", return_value=("<p>empty</p>", "2026-27", "1")), \
                patch.object(ssc, "schoolknot_fee_term_schedule_payload", return_value={}):
            with self.assertRaises(ssc.SchoolKnotReportParseFailure):
                ssc.fetch_ssc_report()

    def test_finance_context_opens_and_reopens_without_a_saved_session(self):
        with patch.dict(os.environ, ENVIRONMENT), patch.object(finance, "PROFILE_DIR", self.profile):
            for _ in range(2):
                with sync_playwright() as playwright:
                    context, browser, state_path = finance._open_context(playwright)
                    try:
                        page = context.new_page()
                        page.set_content("<b>ready</b>")
                        self.assertEqual(page.inner_text("b"), "ready")
                        self.assertIsNone(browser)
                        self.assertIsNone(state_path)
                    finally:
                        context.close()


if __name__ == "__main__":
    unittest.main()
