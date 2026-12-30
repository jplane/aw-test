import copy
import importlib.util
import json
import time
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
                    "name": "factory-pr-integrity-gate",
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
            check_result("aw-test-review-app", "Factory PR integrity passed")
        )
        self.assertEqual(
            result["data"]["check_runs"],
            [
                {
                    "name": "factory-pr-integrity-gate",
                    "status": "completed",
                    "conclusion": "success",
                    "validation_outcome": "accepted",
                }
            ],
        )
        self.assertNotIn("private review details", json.dumps(result))

    def test_untrusted_or_unrecognized_gate_titles_do_not_set_an_outcome(self):
        for app_slug, title, app_id in (
            ("other-app", "Factory PR integrity passed", 6304265),
            ("aw-test-review-app", "Factory PR integrity passed", 123),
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

    def test_legacy_gate_is_retired_only_after_a_new_gate_passes(self):
        head = "a" * 40
        new_gate = check_result("aw-test-review-app", "Factory PR integrity passed")[
            "data"
        ]["check_runs"][0]
        new_gate.update(
            head_sha=head,
            started_at="2026-01-01T00:02:00Z",
            details_url="https://github.com/jplane/aw-test/actions/runs/100",
        )
        legacy_gate = {
            "name": "factory-validation",
            "status": "completed",
            "conclusion": "failure",
            "head_sha": head,
            "app": {"slug": "aw-test-review-app", "id": 6304265},
            "output": {"title": "Factory validation failed"},
        }

        result = dashboard.sanitize_check_result(
            {"data": {"check_runs": [legacy_gate, new_gate]}}
        )
        self.assertEqual(
            [check["name"] for check in result["data"]["check_runs"]],
            ["factory-pr-integrity-gate"],
        )

        legacy_gate["head_sha"] = "b" * 40
        result = dashboard.sanitize_check_result(
            {"data": {"check_runs": [legacy_gate, new_gate]}}
        )
        self.assertEqual(
            [check["name"] for check in result["data"]["check_runs"]],
            ["factory-validation", "factory-pr-integrity-gate"],
        )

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
        self.assertEqual(github.get.call_args.args[0], "/actions/runs/99")
        self.assertIsInstance(github.get.call_args.kwargs["deadline"], float)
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
        self.assertTrue(sanitized()["provenance_unknown"])

    def test_verified_workflow_identity_survives_reader_copy_and_expired_budget(self):
        check = {
            "id": 42,
            "name": "copilot-pull-request-reviewer",
            "head_sha": "a" * 40,
            "status": "in_progress",
            "app": {"id": 15368},
            "details_url": "https://github.com/jplane/aw-test/actions/runs/99/job/42",
        }
        github = dashboard.GitHub()
        github.get = Mock(
            return_value={
                "data": {
                    "id": 99,
                    "path": "dynamic/agents/copilot-pull-request-reviewer",
                    "head_sha": "a" * 40,
                    "repository": {"full_name": "jplane/aw-test"},
                }
            }
        )
        self.assertEqual(
            dashboard.check_workflow(github, check, time.monotonic() + 1),
            "dynamic/agents/copilot-pull-request-reviewer",
        )
        reader = copy.copy(github)
        expired = time.monotonic() - 1
        self.assertEqual(
            dashboard.check_workflow(reader, check, expired),
            "dynamic/agents/copilot-pull-request-reviewer",
        )
        result = dashboard.sanitize_check_result(
            {"data": {"check_runs": [check]}}, reader, expired
        )
        self.assertTrue(result["data"]["check_runs"][0]["optional_review"])
        for altered in (
            {**check, "head_sha": "b" * 40},
            {**check, "details_url": check["details_url"].replace("/99/", "/100/")},
            {**check, "id": 43},
            {**check, "app": {"id": 1}},
        ):
            self.assertIsNone(dashboard.check_workflow(reader, altered, expired))
        self.assertEqual(github.get.call_count, 1)

    def test_untrusted_or_failed_workflow_lookup_is_not_cached(self):
        check = {
            "id": 42,
            "name": "copilot-pull-request-reviewer",
            "head_sha": "a" * 40,
            "app": {"id": 15368},
            "details_url": "https://github.com/jplane/aw-test/actions/runs/99/job/42",
        }
        github = dashboard.GitHub()
        run = {
            "id": 99,
            "path": "dynamic/agents/copilot-pull-request-reviewer",
            "head_sha": "a" * 40,
            "repository": {"full_name": "other/repo"},
        }
        github.get = Mock(
            side_effect=[{"data": run}, {"data": None, "error": "unavailable"}]
        )
        for _ in range(2):
            self.assertIsNone(
                dashboard.check_workflow(github, check, time.monotonic() + 1)
            )
        self.assertIsNone(dashboard.check_workflow(github, check, time.monotonic() - 1))
        self.assertEqual(github.get.call_count, 2)

    def test_failed_lookup_is_reused_only_within_one_check_batch(self):
        checks = [
            {
                "id": number,
                "name": "copilot-pull-request-reviewer",
                "head_sha": "a" * 40,
                "status": "in_progress",
                "app": {"id": 15368},
                "details_url": (
                    f"https://github.com/jplane/aw-test/actions/runs/99/job/{number}"
                ),
            }
            for number in (42, 43)
        ]
        github = dashboard.GitHub()
        github.get = Mock(return_value={"data": None, "error": "unavailable"})
        for expected in (1, 2):
            result = dashboard.sanitize_check_result(
                {"data": {"check_runs": checks}}, github, time.monotonic() + 1
            )
            self.assertTrue(
                all(c["provenance_unknown"] for c in result["data"]["check_runs"])
            )
            self.assertEqual(github.get.call_count, expected)

    def test_only_confirmed_older_validation_evaluator_is_superseded(self):
        head = "a" * 40
        gate = check_result("aw-test-review-app", "Factory PR integrity passed")[
            "data"
        ]["check_runs"][0]
        gate.update(
            head_sha=head,
            started_at="2026-01-01T00:02:00Z",
            details_url="https://github.com/jplane/aw-test/actions/runs/100",
        )
        job = {
            "id": 42,
            "name": "evaluate",
            "head_sha": head,
            "status": "completed",
            "conclusion": "failure",
            "completed_at": "2026-01-01T00:01:00Z",
            "app": {"id": 15368},
            "details_url": "https://github.com/jplane/aw-test/actions/runs/99/job/42",
        }
        run = {
            "id": 99,
            "path": ".github/workflows/factory-pr-integrity-gate.yml",
            "head_sha": head,
            "repository": {"full_name": "jplane/aw-test"},
        }
        github = Mock()
        github.get.return_value = {"data": run}

        def names(deadline=None):
            return [
                c["name"]
                for c in dashboard.sanitize_check_result(
                    {"data": {"check_runs": [job, gate]}}, github, deadline
                )["data"]["check_runs"]
            ]

        self.assertEqual(names(), ["factory-pr-integrity-gate"])
        deadline = time.monotonic() + 30
        names(deadline)
        self.assertLessEqual(github.get.call_args.kwargs["deadline"], deadline)
        self.assertIn("evaluate", names(time.monotonic() - 1))
        job["completed_at"] = "2026-01-01T00:03:00Z"
        self.assertIn("evaluate", names())
        job["completed_at"] = "2026-01-01T00:01:00Z"
        run["path"] = ".github/workflows/other.yml"
        self.assertIn("evaluate", names())
        run["path"] = ".github/workflows/factory-pr-integrity-gate.yml"
        gate["conclusion"] = "failure"
        self.assertIn("evaluate", names())

    def test_confirmed_legacy_workflow_evaluator_is_superseded_by_new_gate(self):
        head = "a" * 40
        gate = check_result("aw-test-review-app", "Factory PR integrity passed")[
            "data"
        ]["check_runs"][0]
        gate.update(
            head_sha=head,
            started_at="2026-01-01T00:02:00Z",
            details_url="https://github.com/jplane/aw-test/actions/runs/100",
        )
        job = {
            "id": 42,
            "name": "evaluate",
            "head_sha": head,
            "status": "completed",
            "conclusion": "failure",
            "completed_at": "2026-01-01T00:01:00Z",
            "app": {"id": 15368},
            "details_url": "https://github.com/jplane/aw-test/actions/runs/99/job/42",
        }
        github = Mock()
        github.get.return_value = {
            "data": {
                "id": 99,
                "path": ".github/workflows/factory-validation-gate.yml",
                "head_sha": head,
                "repository": {"full_name": "jplane/aw-test"},
            }
        }

        result = dashboard.sanitize_check_result(
            {"data": {"check_runs": [job, gate]}}, github
        )
        self.assertEqual(
            [check["name"] for check in result["data"]["check_runs"]],
            ["factory-pr-integrity-gate"],
        )

    def test_in_progress_job_is_ignored_only_for_its_confirmed_passing_gate(self):
        head = "a" * 40
        gate = check_result("aw-test-review-app", "Factory PR integrity passed")[
            "data"
        ]["check_runs"][0]
        gate.update(
            head_sha=head,
            started_at="2026-01-01T00:02:00Z",
            details_url="https://github.com/jplane/aw-test/actions/runs/99",
        )
        job = {
            "id": 42,
            "name": "evaluate",
            "head_sha": head,
            "status": "in_progress",
            "conclusion": None,
            "started_at": "2026-01-01T00:01:00Z",
            "app": {"id": 15368},
            "details_url": "https://github.com/jplane/aw-test/actions/runs/99/job/42",
        }
        run = {
            "id": 99,
            "path": ".github/workflows/factory-pr-integrity-gate.yml",
            "head_sha": head,
            "repository": {"full_name": "jplane/aw-test"},
        }
        github = Mock()
        github.get.return_value = {"data": run}

        def checks():
            return dashboard.sanitize_check_result(
                {"data": {"check_runs": [job, gate]}}, github
            )["data"]["check_runs"]

        def names():
            return [check["name"] for check in checks()]

        running_checks = checks()
        self.assertEqual(
            [check["name"] for check in running_checks], ["factory-pr-integrity-gate"]
        )
        job["status"] = "completed"
        job["conclusion"] = "success"
        job["completed_at"] = "2026-01-01T00:03:00Z"
        self.assertEqual(checks(), running_checks)
        job["status"] = "in_progress"
        job["conclusion"] = None
        job.pop("completed_at")
        for status, conclusion in (("in_progress", None), ("completed", "success")):
            job["status"], job["conclusion"] = status, conclusion
            for start in ("2026-01-01T00:02:00Z", "2026-01-01T00:03:00Z", None):
                with self.subTest(status=status, job_started_at=start):
                    job["started_at"] = start
                    self.assertIn("evaluate", names())
        job["status"], job["conclusion"] = "in_progress", None
        job["started_at"] = "2026-01-01T00:01:00Z"
        for field, value in (
            ("path", ".github/workflows/other.yml"),
            ("head_sha", "b" * 40),
            ("repository", {"full_name": "other/repo"}),
        ):
            with self.subTest(field=field):
                old = run[field]
                run[field] = value
                self.assertIn("evaluate", names())
                run[field] = old
        github.get.return_value = {"data": None, "error": "unavailable"}
        self.assertIn("evaluate", names())
        github.get.return_value = {"data": run}
        job["details_url"] = "https://github.com/jplane/aw-test/actions/runs/100/job/42"
        self.assertIn("evaluate", names())
        job["details_url"] = "https://github.com/jplane/aw-test/actions/runs/99/job/42"
        job["status"] = "completed"
        job["conclusion"] = "failure"
        job["completed_at"] = "2026-01-01T00:03:00Z"
        self.assertIn("evaluate", names())
        job["status"] = "in_progress"
        job["conclusion"] = None
        gate["conclusion"] = "failure"
        self.assertIn("evaluate", names())
