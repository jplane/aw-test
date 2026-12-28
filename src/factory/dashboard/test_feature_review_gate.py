import importlib.util
import json
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "dashboard", Path(__file__).with_name("server.py")
)
dashboard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dashboard)


def check_result(app_slug, title, app_id=6304265):
    return {
        "data": {
            "check_runs": [
                {
                    "name": "factory-validation",
                    "status": "completed",
                    "conclusion": "success",
                    "app": {"slug": app_slug, "id": app_id},
                    "output": {"title": title, "summary": "private review details"},
                }
            ]
        },
        "truncated": False,
    }


class ValidationGateSanitizationTests(unittest.TestCase):
    def test_trusted_gate_title_becomes_a_sanitized_outcome(self):
        result = dashboard.sanitize_check_result(
            check_result("aw-test-review-app", "Factory validation passed")
        )
        self.assertEqual(
            result["data"]["check_runs"],
            [
                {
                    "name": "factory-validation",
                    "status": "completed",
                    "conclusion": "success",
                    "validation_outcome": "accepted",
                }
            ],
        )
        self.assertNotIn("private review details", json.dumps(result))

    def test_untrusted_or_unrecognized_gate_titles_do_not_set_an_outcome(self):
        for app_slug, title, app_id in (
            ("other-app", "Factory validation passed", 6304265),
            ("aw-test-review-app", "Factory validation passed", 123),
            ("aw-test-review-app", "Unexpected gate result", 6304265),
        ):
            with self.subTest(app_slug=app_slug, title=title, app_id=app_id):
                result = dashboard.sanitize_check_result(
                    check_result(app_slug, title, app_id)
                )
                check = result["data"]["check_runs"][0]
                self.assertNotIn("validation_outcome", check)
                self.assertNotIn("app", check)
                self.assertNotIn("output", check)
