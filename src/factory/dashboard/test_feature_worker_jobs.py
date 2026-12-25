import importlib.util
import io
import json
import unittest
import zipfile
from datetime import UTC, datetime, timedelta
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
    def test_usage_archive_is_parsed_and_aggregated_safely(self):
        archive = io.BytesIO()
        usage = {
            "aic": 2.5,
            "input_tokens": 1200,
            "output_tokens": 300,
            "cache_read_tokens": 900,
            "cache_write_tokens": 100,
        }
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("agent_usage.json", json.dumps(usage))
        parsed = dashboard._parse_usage_archive(archive.getvalue())
        self.assertEqual(parsed["aic"], 2.5)
        self.assertEqual(parsed["input_tokens"], 1200)
        self.assertEqual(parsed["output_tokens"], 300)

    def test_usage_archive_reads_ai_credits_and_prefers_canonical_records(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr(
                "usage/agent/agent_usage.json",
                json.dumps({"aic": 9.0, "input_tokens": 9000}),
            )
            bundle.writestr(
                "usage/agent/token_usage.jsonl",
                "\n".join(
                    [
                        json.dumps(
                            {
                                "ai_credits": 2.5,
                                "input_tokens": 1200,
                                "output_tokens": 300,
                            }
                        ),
                        json.dumps(
                            {
                                "ai_credits": "1.5",
                                "input_tokens": "800",
                                "output_tokens": "200",
                            }
                        ),
                    ]
                ),
            )
        parsed = dashboard._parse_usage_archive(archive.getvalue())
        self.assertEqual(parsed["aic"], 4.0)
        self.assertEqual(parsed["input_tokens"], 2000)
        self.assertEqual(parsed["output_tokens"], 500)

    def test_usage_archive_rejects_nonfinite_and_preserves_unknown_counters(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr(
                "usage/agent/token_usage.jsonl",
                json.dumps(
                    {
                        "ai_credits": "Infinity",
                        "input_tokens": "NaN",
                        "output_tokens": 300,
                    }
                ),
            )
        parsed = dashboard._parse_usage_archive(archive.getvalue())
        self.assertIsNone(parsed["aic"])
        self.assertIsNone(parsed["input_tokens"])
        self.assertEqual(parsed["output_tokens"], 300)

    def test_usage_archive_reads_per_response_credits_and_producer_fallbacks(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr(
                "usage/agent/agent_usage.json",
                json.dumps({"aic": 3.0, "input_tokens": 1000}),
            )
            bundle.writestr(
                "usage/detection/token_usage.jsonl",
                json.dumps(
                    {
                        "ai_credits_this_response": 1.25,
                        "input_tokens": 250,
                        "output_tokens": 50,
                    }
                ),
            )
        parsed = dashboard._parse_usage_archive(archive.getvalue())
        self.assertEqual(parsed["aic"], 4.25)
        self.assertEqual(parsed["input_tokens"], 1250)
        self.assertEqual(parsed["output_tokens"], 50)

    def test_usage_archive_marks_missing_counters_incomplete(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr(
                "usage/agent/token_usage.jsonl",
                json.dumps({"ai_credits": 1.0}),
            )
        parsed = dashboard._parse_usage_archive(archive.getvalue())
        self.assertEqual(parsed["aic"], 1.0)
        self.assertFalse(parsed["_complete"]["input_tokens"])

    def test_usage_archive_enforces_expanded_entry_budget(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr(
                "usage/agent/token_usage.jsonl",
                "x" * (600 * 1024),
            )
        self.assertIsNone(dashboard._parse_usage_archive(archive.getvalue()))

    def test_usage_projection_marks_missing_artifacts_incomplete(self):
        class UsageGitHub(FakeGitHub):
            def download_artifact(self, archive_url):
                return {"data": None, "error": "Unavailable"}

        github = UsageGitHub()
        runs = {
            "workflow_runs": [
                {
                    "id": 5,
                    "workflow_id": 2,
                    "status": "completed",
                    "created_at": (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
                }
            ]
        }
        result = dashboard.gh_aw_usage(github, WORKFLOWS, runs)
        self.assertFalse(result["available"])
        self.assertTrue(result["incomplete"])
        self.assertIn("Usage", result["error"] or "")

    def test_usage_completeness_is_independent_per_workflow_and_run_order(self):
        workflows = {
            "workflows": [
                {"id": 2, "name": "A", "path": "a.lock.yml"},
                {"id": 3, "name": "B", "path": "b.lock.yml"},
            ]
        }
        records = {
            1: {"aic": 1, "output_tokens": 10},
            2: {"aic": 2, "input_tokens": 200, "output_tokens": 20},
            3: {"aic": 3, "input_tokens": 300, "output_tokens": 30},
        }

        class UsageGitHub:
            def get(self, path):
                run_id = int(path.split("/")[3])
                return {
                    "data": {
                        "artifacts": [
                            {"name": "usage", "archive_download_url": str(run_id)}
                        ]
                    }
                }

            def download_artifact(self, archive_url):
                archive = io.BytesIO()
                with zipfile.ZipFile(archive, "w") as bundle:
                    bundle.writestr(
                        "agent_usage.json", json.dumps(records[int(archive_url)])
                    )
                return {"data": archive.getvalue()}

        for order in [(1, 2, 3), (3, 2, 1)]:
            with self.subTest(order=order):
                runs = {
                    "workflow_runs": [
                        {
                            "id": run_id,
                            "workflow_id": 3 if run_id == 3 else 2,
                            "created_at": (
                                datetime.now(UTC) - timedelta(minutes=index)
                            ).isoformat(),
                        }
                        for index, run_id in enumerate(order)
                    ]
                }
                result = dashboard.gh_aw_usage(UsageGitHub(), workflows, runs)
                by_workflow = {
                    entry["workflow"]: entry for entry in result["by_workflow"]
                }
                self.assertIsNone(result["input_tokens"])
                self.assertIsNone(by_workflow["A"]["input_tokens"])
                self.assertEqual(by_workflow["B"]["input_tokens"], 300)
                self.assertEqual(by_workflow["A"]["output_tokens"], 30)
                self.assertEqual(by_workflow["B"]["output_tokens"], 30)
                self.assertTrue(result["incomplete"])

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

    def test_job_projection_includes_mapped_actions_and_prioritizes_active_runs(self):
        workflows = {
            "workflows": WORKFLOWS["workflows"]
            + [
                {"id": 3, "path": ".github/workflows/frontend-ci.yml"},
                {"id": 4, "path": ".github/workflows/unmapped.yml"},
            ]
        }
        runs = {
            "workflow_runs": [
                {"id": 7, "workflow_id": 3, "status": "completed", "run_attempt": 1},
                {"id": 8, "workflow_id": 2, "status": "in_progress", "run_attempt": 2},
                {"id": 9, "workflow_id": 4, "status": "in_progress", "run_attempt": 1},
            ]
        }
        github = FakeGitHub()
        result = dashboard.worker_jobs(github, workflows, runs)
        self.assertEqual([run["run_id"] for run in result["runs"]], [8, 7])
        self.assertEqual(
            github.paths,
            [
                "/actions/runs/8/attempts/2/jobs?per_page=100",
                "/actions/runs/7/attempts/1/jobs?per_page=100",
            ],
        )
        self.assertNotIn("steps", result["runs"][1]["jobs"][0])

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
