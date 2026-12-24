import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "dashboard_jobs", Path(__file__).with_name("server.py")
)
dashboard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dashboard)

WORKFLOWS = {
    "workflows": [{"id": 2, "path": ".github/workflows/factory-coding-worker.lock.yml"}]
}


class FakeGitHub:
    def __init__(self):
        self.paths = []

    def get(self, path):
        self.paths.append(path)
        if path.startswith("/actions/runs/3/"):
            return {"data": None, "error": "Unavailable"}
        return {
            "data": {
                "jobs": [
                    {
                        "name": "agent",
                        "status": "in_progress",
                        "conclusion": None,
                        "started_at": "2026-01-01T00:00:00Z",
                        "completed_at": None,
                        "steps": [{"name": "private log"}],
                        "html_url": "https://example.invalid",
                    }
                ]
            },
            "checked_at": "2026-01-01T00:00:00Z",
            "truncated": True,
        }


class WorkerJobsTests(unittest.TestCase):
    def test_budget_attempts_and_safe_projection(self):
        github = FakeGitHub()
        runs = {
            "workflow_runs": [
                {"id": n, "workflow_id": 2, "status": "in_progress", "run_attempt": 2}
                for n in range(1, 8)
            ]
            + [{"id": 99, "workflow_id": 8, "status": "in_progress", "run_attempt": 1}]
        }
        result = dashboard.worker_jobs(github, WORKFLOWS, runs)
        self.assertEqual(len(github.paths), 5)
        self.assertEqual(result["omitted"], 2)
        self.assertEqual(
            github.paths[0], "/actions/runs/1/attempts/2/jobs?per_page=100"
        )
        self.assertEqual(result["runs"][0]["attempt"], 2)
        self.assertTrue(result["runs"][0]["truncated"])
        self.assertEqual(
            result["runs"][0]["jobs"],
            [
                {
                    "name": "agent",
                    "status": "in_progress",
                    "conclusion": None,
                    "started_at": "2026-01-01T00:00:00Z",
                    "completed_at": None,
                }
            ],
        )
        self.assertEqual(result["runs"][2]["error"], "Unavailable")

    def test_invalid_ids_or_attempts_do_not_construct_paths(self):
        github = FakeGitHub()
        runs = {
            "workflow_runs": [
                {
                    "id": "../other",
                    "workflow_id": 2,
                    "status": "queued",
                    "run_attempt": 1,
                },
                {
                    "id": 7,
                    "workflow_id": 2,
                    "status": "in_progress",
                    "run_attempt": None,
                },
                {"id": True, "workflow_id": 2, "status": "waiting", "run_attempt": 1},
            ]
        }
        result = dashboard.worker_jobs(github, WORKFLOWS, runs)
        self.assertEqual(github.paths, [])
        self.assertTrue(all(entry.get("error") for entry in result["runs"]))
        self.assertIsNone(result["runs"][0]["run_id"])

    def test_missing_workflow_or_runs_are_unknown(self):
        github = FakeGitHub()
        for workflows, runs in [(None, {}), (WORKFLOWS, None), ({"workflows": []}, {})]:
            self.assertIn("error", dashboard.worker_jobs(github, workflows, runs))
        self.assertEqual(github.paths, [])

    def test_snapshot_includes_worker_job_projection(self):
        class SnapshotGitHub(FakeGitHub):
            token = None

            def get(self, path):
                responses = {
                    "/actions/workflows?per_page=100": WORKFLOWS,
                    "/actions/runs?per_page=100": {
                        "workflow_runs": [
                            {
                                "id": 4,
                                "workflow_id": 2,
                                "status": "in_progress",
                                "run_attempt": 3,
                            }
                        ]
                    },
                    "/issues?state=open&per_page=100": [],
                    "/pulls?state=open&per_page=100": [],
                }
                if path in responses:
                    return {"data": responses[path], "truncated": False}
                return super().get(path)

        github = SnapshotGitHub()
        result = dashboard.snapshot(github)
        self.assertEqual(github.paths, ["/actions/runs/4/attempts/3/jobs?per_page=100"])
        self.assertEqual(result["worker_jobs"]["runs"][0]["jobs"][0]["name"], "agent")
        self.assertNotIn("steps", result["worker_jobs"]["runs"][0]["jobs"][0])


if __name__ == "__main__":
    unittest.main()
