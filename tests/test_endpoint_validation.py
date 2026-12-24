import unittest

from endpoint_validation import is_edunidhi_web_app_endpoint


class EndpointValidationTests(unittest.TestCase):
    def test_accepts_expected_apps_script_web_app_shape(self):
        self.assertTrue(is_edunidhi_web_app_endpoint("https://script.google.com/macros/s/Abc_def-123/exec"))
        self.assertTrue(is_edunidhi_web_app_endpoint(" https://script.google.com:443/macros/s/Abc/exec "))

    def test_rejects_host_lookalikes_and_non_web_app_urls(self):
        invalid = [
            "http://script.google.com/macros/s/Abc/exec",
            "https://script.google.com.evil.test/macros/s/Abc/exec",
            "https://evil.test@script.google.com.evil.test/macros/s/Abc/exec",
            "https://script.google.com.evil.test/macros/s/Abc/exec",
            "https://script.google.com/other",
            "https://script.google.com/macros/s/Abc/exec?redirect=https://evil.test",
            "https://script.google.com/macros/s/Abc/exec#fragment",
            "https://script.google.com:444/macros/s/Abc/exec",
            "not a url",
        ]
        for value in invalid:
            with self.subTest(value=value):
                self.assertFalse(is_edunidhi_web_app_endpoint(value))


if __name__ == "__main__":
    unittest.main()
