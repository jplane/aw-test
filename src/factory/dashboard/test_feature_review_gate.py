import importlib.util
import json
import unittest
from pathlib import Path
from unittest.mock import Mock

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
                checks = result["data"]["check_runs"]
                if app_slug != "aw-test-review-app" or app_id != 6304265:
                    self.assertEqual(checks, [])
                else:
                    self.assertNotIn("validation_outcome", checks[0])
                    self.assertNotIn("app", checks[0])
                    self.assertNotIn("output", checks[0])

    def test_only_confirmed_retired_workflow_job_is_filtered(self):
        check = {
            "id": 42,
            "name": "Publish review decision",
            "head_sha": "a" * 40,
            "status": "in_progress",
            "app": {"id": 15368},
            "details_url": "https://github.com/jplane/aw-test/actions/runs/99/job/42",
        }
        run = {
            "id": 99,
            "path": ".github/workflows/factory-review-gate.yml",
            "head_sha": "a" * 40,
            "repository": {"full_name": "jplane/aw-test"},
        }
        github = Mock()
        github.get.return_value = {"data": run}

        def sanitized():
            return dashboard.sanitize_check_result(
                {"data": {"check_runs": [check]}}, github
            )["data"]["check_runs"]

        self.assertEqual(sanitized(), [])
        github.get.assert_called_with("/actions/runs/99")
        for field, value in (
            ("path", ".github/workflows/other.yml"),
            ("head_sha", "b" * 40),
            ("repository", {"full_name": "other/repo"}),
            ("id", 100),
        ):
            with self.subTest(field=field):
                original = run[field]
                run[field] = value
                self.assertEqual(len(sanitized()), 1)
                run[field] = original
        github.get.return_value = {"data": None, "error": "unavailable"}
        self.assertEqual(len(sanitized()), 1)

    def test_confirmed_copilot_review_remains_visible_but_optional(self):
        check = {
            "id": 42,
            "name": "copilot-pull-request-reviewer",
            "head_sha": "a" * 40,
            "status": "in_progress",
            "app": {"id": 15368},
            "details_url": "https://github.com/jplane/aw-test/actions/runs/99/job/42",
        }
        run = {
            "id": 99,
            "path": "dynamic/agents/copilot-pull-request-reviewer",
            "head_sha": "a" * 40,
            "repository": {"full_name": "jplane/aw-test"},
        }
        github = Mock()
        github.get.return_value = {"data": run}

        def sanitized():
            return dashboard.sanitize_check_result(
                {"data": {"check_runs": [check]}}, github
            )["data"]["check_runs"][0]

        self.assertTrue(sanitized()["optional_review"])
        run["path"] = ".github/workflows/other.yml"
        self.assertNotIn("optional_review", sanitized())
        github.get.return_value = {"data": None, "error": "unavailable"}
        self.assertNotIn("optional_review", sanitized())
