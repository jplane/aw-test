import importlib.util
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import hosted
from fastapi.testclient import TestClient

spec = importlib.util.spec_from_file_location(
    "dashboard", Path(__file__).with_name("server.py")
)
dashboard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dashboard)


class FakeGitHub:
    token = None

    def __init__(self):
        self.paths = []

    def get(self, path):
        self.paths.append(path)
        return {
            "data": {
                "workflow_runs": [
                    {
                        "id": 20,
                        "workflow_id": 1,
                        "name": "Older run",
                        "status": "completed",
                        "conclusion": "success",
                        "run_started_at": "2026-01-02T00:00:00Z",
                        "updated_at": "2026-01-02T00:10:00Z",
                        "private": "do not expose",
                    },
                ]
            },
            "checked_at": "2026-01-01T00:00:00Z",
            "truncated": True,
        }


class RunPaginationTests(unittest.TestCase):
    def setUp(self):
        self.github = FakeGitHub()
        module_patch = patch.object(hosted, "server", dashboard)
        module_patch.start()
        self.addCleanup(module_patch.stop)
        with patch.object(dashboard, "GitHub", return_value=self.github):
            app = hosted.create_app(preview_port=8766)
        self.client = TestClient(app, base_url="http://127.0.0.1:8766")
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def request(self, path):
        response = self.client.get(path)
        return response.status_code, response.content

    def test_run_page_is_sanitized_and_reports_pagination(self):
        status, body = self.request("/api/runs?page=2")
        result = json.loads(body)
        self.assertEqual(status, 200)
        self.assertEqual(self.github.paths, ["/actions/runs?per_page=100&page=2"])
        self.assertEqual(result["page"], 2)
        self.assertTrue(result["truncated"])
        self.assertEqual(
            result["data"]["workflow_runs"],
            [
                {
                    "id": 20,
                    "workflow_id": 1,
                    "name": "Older run",
                    "display_title": None,
                    "status": "completed",
                    "conclusion": "success",
                    "created_at": None,
                    "run_started_at": "2026-01-02T00:00:00Z",
                    "updated_at": "2026-01-02T00:10:00Z",
                    "html_url": None,
                    "head_branch": None,
                    "head_sha": None,
                    "run_attempt": None,
                }
            ],
        )
        self.assertNotIn("private", json.dumps(result))

    def test_invalid_page_values_are_rejected(self):
        for path in (
            "/api/runs",
            "/api/runs?page=1",
            "/api/runs?page=x",
            "/api/runs?page=10001",
            "/api/runs?page=%C2%B2",
            "/api/runs?page=2&page=3",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.request(path)[0], 400)
        self.assertEqual(self.github.paths, [])


if __name__ == "__main__":
    unittest.main()
