import http.client
import importlib.util
import json
import threading
import unittest
from pathlib import Path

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
        self.server = dashboard.DashboardServer(("127.0.0.1", 0), self.github)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def request(self, path):
        connection = http.client.HTTPConnection(
            "127.0.0.1", self.server.server_port, timeout=5
        )
        connection.request("GET", path)
        response = connection.getresponse()
        result = (response.status, response.read())
        connection.close()
        return result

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
