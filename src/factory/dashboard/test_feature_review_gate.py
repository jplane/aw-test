import importlib.util
import json
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "dashboard", Path(__file__).with_name("server.py")
)
dashboard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dashboard)


def check_result(app_slug, title):
    return {
        "data": {
            "check_runs": [
                {
                    "name": "factory-review",
                    "status": "completed",
                    "conclusion": "failure",
                    "app": {"slug": app_slug},
                    "output": {"title": title, "summary": "private review details"},
                }
            ]
        },
        "truncated": False,
    }


class ReviewGateSanitizationTests(unittest.TestCase):
    def test_trusted_gate_title_becomes_a_sanitized_outcome(self):
        result = dashboard.sanitize_check_result(check_result(
            "aw-test-review-app", "Awaiting current-head owner approval"
        ))
        self.assertEqual(
            result["data"]["check_runs"],
            [
                {
                    "name": "factory-review",
                    "status": "completed",
                    "conclusion": "failure",
                    "review_outcome": "approval_required",
                }
            ],
        )
        self.assertNotIn("private review details", json.dumps(result))

    def test_untrusted_or_unrecognized_gate_titles_do_not_set_an_outcome(self):
        for app_slug, title in (
            ("other-app", "Awaiting current-head owner approval"),
            ("aw-test-review-app", "Unexpected gate result"),
        ):
            with self.subTest(app_slug=app_slug, title=title):
                result = dashboard.sanitize_check_result(check_result(app_slug, title))
                check = result["data"]["check_runs"][0]
                self.assertNotIn("review_outcome", check)
                self.assertNotIn("app", check)
                self.assertNotIn("output", check)
