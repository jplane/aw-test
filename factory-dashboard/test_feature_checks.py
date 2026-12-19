import importlib.util
import json
import unittest
from pathlib import Path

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

    def get(self, path):
        return {
            "data": self.responses[path],
            "checked_at": "2026-01-01T00:00:00Z",
            "truncated": False,
        }


class CheckRunSanitizationTests(unittest.TestCase):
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
        self.assertEqual(runs, [{"name": None, "status": "completed", "conclusion": "failure"}])


if __name__ == "__main__":
    unittest.main()
