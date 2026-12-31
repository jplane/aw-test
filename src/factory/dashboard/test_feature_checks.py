import copy
import importlib.util
import json
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "dashboard", Path(__file__).with_name("server.py")
)
dashboard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dashboard)

SHA = "b" * 40


class FakeGitHub:
    def __init__(self, check_runs):
        self.token = None
        self.responses = {
            "/actions/workflows?per_page=100": {"workflows": []},
            "/actions/runs?per_page=100": {"workflow_runs": []},
            "/issues?state=open&per_page=100": [],
            "/pulls?state=open&per_page=100": [
                {"number": 9, "title": "PR", "draft": False, "head": {"sha": SHA}},
            ],
            f"/commits/{SHA}/check-runs?per_page=100": {"check_runs": check_runs},
        }

    def get(self, path, *, deadline=None):
        return {
            "data": self.responses[path],
            "checked_at": "2026-01-01T00:00:00Z",
            "truncated": False,
        }


class CheckRunSanitizationTests(unittest.TestCase):
    def test_check_enrichment_rotates_ordinary_links_before_private_links(self):
        github = FakeGitHub([])
        github._cache_lock = threading.Lock()
        github._enrichment_cursor = {"next": 0}
        pulls, history = [], {"pulls": {}}
        for number in (11, 9, 10, 12):
            sha = f"{number:040x}"
            pulls.append(
                {
                    "number": number,
                    "head": {"sha": sha},
                    "base": {"ref": "main", "repo": {"full_name": "jplane/aw-test"}},
                }
            )
            github.responses[f"/commits/{sha}/check-runs?per_page=100"] = {
                "check_runs": [{"name": str(number)}]
            }
            if number != 12:
                history["pulls"][str(number)] = {
                    "pr": number,
                    "head": sha,
                    "open": True,
                    "issues": [number] if number != 11 else [],
                    "security_issues": [number] if number == 11 else [],
                }
                github.responses[f"/pulls/{number}/reviews?per_page=100"] = []
                github.responses[f"/issues/{number}/events?per_page=100"] = []
        github.responses["/pulls?state=open&per_page=100"] = pulls
        orders = []
        for _ in range(2):
            with patch.object(
                dashboard,
                "sanitize_check_result",
                wraps=dashboard.sanitize_check_result,
            ) as sanitize:
                dashboard.snapshot(copy.copy(github), history)
            orders.append(
                [
                    call.args[0]["data"]["check_runs"][0]["name"]
                    for call in sanitize.call_args_list
                ]
            )
        self.assertEqual(orders, [["9", "10", "11", "12"], ["10", "9", "11", "12"]])

    def test_reviews_are_read_before_bounded_check_enrichment(self):
        check = {
            "id": 42,
            "name": "copilot-pull-request-reviewer",
            "head_sha": SHA,
            "status": "in_progress",
            "app": {"id": 15368},
            "details_url": "https://github.com/jplane/aw-test/actions/runs/99/job/42",
        }
        github = FakeGitHub([check])
        github.responses["/pulls?state=open&per_page=100"][0]["base"] = {
            "ref": "main",
            "repo": {"full_name": "jplane/aw-test"},
        }
        github.responses["/pulls/9/reviews?per_page=100"] = []
        github.responses["/issues/9/events?per_page=100"] = []
        github.responses["/actions/runs/99"] = {
            "id": 99,
            "path": "dynamic/agents/copilot-pull-request-reviewer",
            "head_sha": SHA,
            "repository": {"full_name": "jplane/aw-test"},
        }
        history = {"pulls": {"9": {"pr": 9, "head": SHA, "open": True, "issues": [7]}}}
        with patch.object(github, "get", wraps=github.get) as get:
            dashboard.snapshot(github, history)
        paths = [call.args[0] for call in get.call_args_list]
        self.assertLess(
            paths.index("/pulls/9/reviews?per_page=100"),
            paths.index("/actions/runs/99"),
        )
        enrichment = next(
            call for call in get.call_args_list if call.args[0] == "/actions/runs/99"
        )
        self.assertIsNotNone(enrichment.kwargs["deadline"])

    def test_slow_earlier_reads_cannot_consume_hosted_enrichment_budget(self):
        check = {
            "id": 42,
            "name": "copilot-pull-request-reviewer",
            "head_sha": SHA,
            "status": "in_progress",
            "app": {"id": 15368},
            "details_url": "https://github.com/jplane/aw-test/actions/runs/99/job/42",
        }
        clock = [100.0]
        observed = []

        class DeadlineGitHub(FakeGitHub):
            def __init__(self):
                super().__init__([check])
                self.deadline = 115.0
                self.responses["/actions/workflows?per_page=100"] = {
                    "workflows": [{"path": ".github/workflows/publish-images.yml"}]
                }
                self.responses[
                    "/actions/workflows/publish-images.yml/runs?branch=main&status=success&per_page=100"
                ] = {"workflow_runs": []}
                self.responses["/pulls?state=open&per_page=100"][0]["base"] = {
                    "ref": "main",
                    "repo": {"full_name": "jplane/aw-test"},
                }
                self.responses["/pulls/9/reviews?per_page=100"] = []
                self.responses["/actions/runs/99"] = {
                    "id": 99,
                    "path": "dynamic/agents/copilot-pull-request-reviewer",
                    "head_sha": SHA,
                    "repository": {"full_name": "jplane/aw-test"},
                }

            def get(self, path, *, deadline=None):
                effective = min(self.deadline, deadline or self.deadline)
                observed.append((path, effective))
                if path == "/issues/9/events?per_page=100":
                    clock[0] = effective
                    return {"data": None, "error": "timeout"}
                if clock[0] >= effective:
                    return {"data": None, "error": "timeout"}
                return super().get(path, deadline=deadline)

        github = DeadlineGitHub()
        history = {"pulls": {"9": {"pr": 9, "head": SHA, "open": True, "issues": [7]}}}
        with patch.object(dashboard.time, "monotonic", side_effect=lambda: clock[0]):
            result = dashboard.snapshot(github, history)
        self.assertEqual(github.deadline, 115.0)
        self.assertIn(("/issues/9/events?per_page=100", 112.0), observed)
        self.assertIn(("/actions/runs/99", 112.3), observed)
        paths = [path for path, _ in observed]
        self.assertLess(
            paths.index("/actions/runs/99"),
            paths.index(
                "/actions/workflows/publish-images.yml/runs?branch=main&status=success&per_page=100"
            ),
        )
        self.assertTrue(
            result["checks"]["9"]["data"]["check_runs"][0]["optional_review"]
        )
        github.responses["/actions/workflows?per_page=100"] = {"workflows": []}
        clock[0] = 100.0
        observed.clear()
        with patch.object(dashboard.time, "monotonic", side_effect=lambda: clock[0]):
            dashboard.snapshot(github, history)
        self.assertIn(("/issues/9/events?per_page=100", 113.0), observed)
        self.assertIn(("/actions/runs/99", 113.3), observed)

    def test_slow_enrichment_leaves_time_for_publication_history(self):
        clock = [100.0]
        observed = []
        checks = [
            {
                "id": number,
                "name": "copilot-pull-request-reviewer",
                "head_sha": SHA,
                "status": "in_progress",
                "app": {"id": 15368},
                "details_url": (
                    f"https://github.com/jplane/aw-test/actions/runs/{number}/job/{number}"
                ),
            }
            for number in range(1, 8)
        ]
        publication_path = "/actions/workflows/publish-images.yml/runs?branch=main&status=success&per_page=100"

        class DeadlineGitHub(FakeGitHub):
            def __init__(self):
                super().__init__(checks)
                self.deadline = 115.0
                self.responses["/actions/workflows?per_page=100"] = {
                    "workflows": [{"path": ".github/workflows/publish-images.yml"}]
                }
                self.responses[publication_path] = {
                    "workflow_runs": [
                        {
                            "head_sha": SHA,
                            "head_branch": "main",
                            "status": "completed",
                            "conclusion": "success",
                        }
                    ]
                }
                self.responses["/pulls?state=open&per_page=100"][0]["base"] = {
                    "ref": "main",
                    "repo": {"full_name": "jplane/aw-test"},
                }
                self.responses["/pulls/9/reviews?per_page=100"] = []

            def get(self, path, *, deadline=None):
                effective = min(self.deadline, deadline or self.deadline)
                observed.append((path, clock[0], effective))
                if path == "/issues/9/events?per_page=100":
                    clock[0] = effective
                    return {"data": None, "error": "timeout"}
                if clock[0] >= effective:
                    return {"data": None, "error": "timeout"}
                if path.startswith("/actions/runs/"):
                    number = int(path.rsplit("/", 1)[-1])
                    clock[0] = effective
                    return {
                        "data": {
                            "id": number,
                            "path": "dynamic/agents/copilot-pull-request-reviewer",
                            "head_sha": SHA,
                            "repository": {"full_name": "jplane/aw-test"},
                        }
                    }
                return super().get(path, deadline=deadline)

        github = DeadlineGitHub()
        history = {"pulls": {"9": {"pr": 9, "head": SHA, "open": True, "issues": [7]}}}
        release = {"images": {"app": "published"}}
        with (
            patch.object(dashboard.time, "monotonic", side_effect=lambda: clock[0]),
            patch.object(dashboard, "fetch_release", return_value=release) as fetch,
        ):
            result = dashboard.snapshot(github, history)
        self.assertIn((publication_path, 114.0, 115.0), observed)
        self.assertEqual(result["release"]["data"], release)
        fetch.assert_called_once_with(SHA)

    def test_only_name_status_and_conclusion_are_retained(self):
        github = FakeGitHub(
            [
                {
                    "name": "backend",
                    "status": "completed",
                    "conclusion": "failure",
                    "details_url": "https://example.invalid/private",
                    "html_url": "https://example.invalid/html",
                    "output": {"title": "private title", "text": "private log"},
                    "app": {"slug": "private-app"},
                    "external_id": "private-external-id",
                },
            ]
        )
        result = dashboard.snapshot(github)
        runs = result["checks"]["9"]["data"]["check_runs"]
        self.assertEqual(
            runs,
            [{"name": "backend", "status": "completed", "conclusion": "failure"}],
        )
        serialized = json.dumps(result)
        for private in (
            "example.invalid",
            "private title",
            "private log",
            "private-app",
            "private-external-id",
        ):
            self.assertNotIn(private, serialized)

    def test_missing_name_is_kept_as_none_without_other_fields(self):
        github = FakeGitHub([{"status": "completed", "conclusion": "failure"}])
        runs = dashboard.snapshot(github)["checks"]["9"]["data"]["check_runs"]
        self.assertEqual(
            runs, [{"name": None, "status": "completed", "conclusion": "failure"}]
        )


if __name__ == "__main__":
    unittest.main()
