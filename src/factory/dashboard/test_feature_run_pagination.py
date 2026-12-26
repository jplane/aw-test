import importlib.util
import json
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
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

    def get(self, path, *, deadline=None):
        self.paths.append(path)
        if "/jobs?" in path:
            return {
                "data": {
                    "jobs": [
                        {"name": "build", "status": "completed", "steps": ["private"]}
                    ]
                },
                "truncated": False,
            }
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

    def test_phase_batches_accept_only_observed_attempts_and_sanitize_jobs(self):
        workflows = {
            "workflows": [{"id": 1, "path": ".github/workflows/backend-ci.yml"}]
        }
        snapshot = {
            "workflows": {"data": workflows},
            "runs": {
                "data": {
                    "workflow_runs": [
                        {
                            "id": 10,
                            "workflow_id": 1,
                            "run_attempt": 2,
                            "status": "completed",
                        }
                    ]
                }
            },
            "publication_runs": {"data": None},
        }
        with patch.object(dashboard, "snapshot", return_value=snapshot):
            self.assertEqual(self.request("/api/snapshot")[0], 200)
        status, body = self.request("/api/run-phases?run=10:2")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["runs"][0]["jobs"][0]["name"], "build")
        self.assertNotIn("private", body.decode())
        self.assertEqual(
            self.github.paths, ["/actions/runs/10/attempts/2/jobs?per_page=100"]
        )
        for path in (
            "/api/run-phases?run=10:1",
            "/api/run-phases?run=11:2",
            "/api/run-phases?run=10:2&run=10:2",
            "/api/run-phases?run=10:2&other=1",
            "/api/run-phases?run=10:x",
            "/api/run-phases?" + "&".join(f"run={n}:1" for n in range(1, 7)),
        ):
            with self.subTest(path=path):
                self.assertEqual(self.request(path)[0], 400)
        self.assertEqual(len(self.github.paths), 1)

    def test_older_page_registers_observed_run_for_phases(self):
        snapshot = {
            "workflows": {
                "data": {
                    "workflows": [{"id": 1, "path": ".github/workflows/backend-ci.yml"}]
                }
            },
            "runs": {"data": {"workflow_runs": []}},
            "publication_runs": {"data": None},
        }
        original_get = self.github.get

        def get(path, *, deadline=None):
            result = original_get(path, deadline=deadline)
            if "workflow_runs" in result["data"]:
                result["data"]["workflow_runs"][0]["run_attempt"] = 1
            return result

        self.github.get = get
        with patch.object(dashboard, "snapshot", return_value=snapshot):
            self.assertEqual(self.request("/api/snapshot")[0], 200)
        self.assertEqual(self.request("/api/runs?page=2")[0], 200)
        self.assertEqual(self.request("/api/run-phases?run=20:1")[0], 200)

    def test_slow_phase_reads_do_not_block_cached_snapshots(self):
        snapshot = {
            "workflows": {
                "data": {
                    "workflows": [{"id": 1, "path": ".github/workflows/backend-ci.yml"}]
                }
            },
            "runs": {
                "data": {
                    "workflow_runs": [{"id": 10, "workflow_id": 1, "run_attempt": 1}]
                }
            },
        }
        started = threading.Event()
        release = threading.Event()

        def slow_jobs(*_args):
            started.set()
            release.wait(5)
            return {"runs": []}

        with (
            patch.object(dashboard, "snapshot", return_value=snapshot),
            patch.object(dashboard, "worker_jobs", side_effect=slow_jobs),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            self.assertEqual(self.request("/api/snapshot")[0], 200)
            phase = pool.submit(self.request, "/api/run-phases?run=10:1")
            try:
                self.assertTrue(started.wait(2))
                snapshot_read = pool.submit(self.request, "/api/snapshot")
                self.assertEqual(snapshot_read.result(timeout=2)[0], 200)
            finally:
                release.set()
            self.assertEqual(phase.result(timeout=2)[0], 200)


if __name__ == "__main__":
    unittest.main()
