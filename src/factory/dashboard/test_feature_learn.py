import unittest
from unittest.mock import patch

import hosted
import learn_data as learn
import server
from fastapi.testclient import TestClient


class LearnProjectionTests(unittest.TestCase):
    def test_bounded_projection_includes_only_bot_evidence(self):
        body = (
            "Learn-Fingerprint-v1: "
            + "a" * 64
            + '\nLearn-Evidence-v1: {"run_ids":[1,2,3]}'
        )

        class GitHub:
            def get(self, path, *, deadline=None):
                if path.startswith("/issues?"):
                    return {
                        "data": [
                            {
                                "number": 12,
                                "title": "Finding",
                                "body": body,
                                "state": "open",
                                "labels": [{"name": "learn:factory"}],
                                "created_at": "2026-01-01T00:00:00Z",
                                "user": {"login": "github-actions[bot]"},
                            }
                        ]
                    }
                if "/comments?" in path:
                    return {
                        "data": [
                            {
                                "body": body,
                                "created_at": "2026-01-02T00:00:00Z",
                                "user": {"login": "someone"},
                            }
                        ],
                        "truncated": True,
                    }
                return {"data": {"workflow_runs": []}}

        result = learn.read(GitHub())
        self.assertFalse(result["incomplete"])
        self.assertEqual(
            result["issues"][0]["last_evidence_at"], "2026-01-01T00:00:00Z"
        )
        self.assertFalse(result["issues"][0]["evidence_complete"])
        self.assertNotIn("body", result["issues"][0])

    def test_complete_comment_page_requires_recorded_bot_evidence(self):
        issue = {
            "number": 12,
            "title": "Finding",
            "body": "Learn-Fingerprint-v1: " + "a" * 64,
            "state": "open",
            "labels": [{"name": "learn:factory"}],
            "created_at": "2026-01-01T00:00:00Z",
            "user": {"login": "github-actions[bot]"},
        }
        marker = 'Learn-Evidence-v1: {"run_ids":[1,2,3]}'

        class GitHub:
            def __init__(self, comments):
                self.comments = comments

            def get(self, path, *, deadline=None):
                if path.startswith("/issues?"):
                    return {"data": [issue]}
                if "/comments?" in path:
                    return {"data": self.comments}
                return {"data": {"workflow_runs": []}}

        for author, timestamp, expected in (
            (None, None, False),
            ("someone", "2026-01-02T00:00:00Z", False),
            ("github-actions[bot]", None, False),
            ("github-actions[bot]", "2026-01-02T00:00:00Z", True),
        ):
            comments = (
                [{"user": {"login": author}, "body": marker, "created_at": timestamp}]
                if author
                else []
            )
            with self.subTest(author=author, timestamp=timestamp):
                result = learn.read(GitHub(comments))
                self.assertEqual(result["issues"][0]["evidence_complete"], expected)
                self.assertEqual(result["incomplete"], not expected)

    def test_missing_sources_are_unknown_not_empty(self):
        class GitHub:
            def get(self, path, *, deadline=None):
                return {"data": None, "error": "unavailable"}

        result = learn.read(GitHub())
        self.assertIsNone(result["issues"])
        self.assertIsNone(result["runs"])
        self.assertTrue(result["incomplete"])

    def test_learn_run_projection_preserves_only_valid_observed_attempts(self):
        attempts = [1, 2, None, 0, -1, True, 1.0, "1", 9007199254740992]

        class GitHub:
            def get(self, path, *, deadline=None):
                if path.startswith("/issues?"):
                    return {"data": []}
                if "/jobs?" in path:
                    return {"data": None}
                return {
                    "data": {
                        "workflow_runs": [
                            {
                                "id": index + 1,
                                "head_branch": "main",
                                "run_attempt": attempt,
                                "run_started_at": "2026-01-02T00:00:00Z",
                            }
                            for index, attempt in enumerate(attempts)
                        ]
                        + [{"id": 20, "head_branch": "main"}]
                    }
                }

        runs = learn.read(GitHub())["runs"]
        self.assertEqual(
            [run["run_attempt"] for run in runs],
            [1, 2, None, None, None, None, None, None, None, None],
        )
        self.assertEqual(runs[1]["run_started_at"], "2026-01-02T00:00:00Z")

    def test_learn_reuses_attempt_jobs_for_sanitized_phases_and_collection(self):
        class GitHub:
            def __init__(self):
                self.calls = []

            def get(self, path, *, deadline=None):
                self.calls.append((path, deadline))
                if path.startswith("/issues?"):
                    return {"data": []}
                if "/jobs?" in path:
                    return {
                        "data": {
                            "jobs": [
                                {
                                    "id": 87,
                                    "name": "collect",
                                    "status": "completed",
                                    "conclusion": "success",
                                    "steps": [
                                        {
                                            "name": "Gather and admit evidence",
                                            "status": "completed",
                                            "conclusion": "success",
                                        }
                                    ],
                                    "html_url": "https://example.invalid",
                                }
                            ]
                        }
                    }
                return {
                    "data": {
                        "workflow_runs": [
                            {
                                "id": 5,
                                "head_branch": "main",
                                "run_attempt": 2,
                                "status": "in_progress",
                            }
                        ]
                    }
                }

        github = GitHub()
        with patch.object(learn.time, "monotonic", return_value=0):
            result = learn.read(github)
        self.assertEqual(
            github.calls[-1][0], "/actions/runs/5/attempts/2/jobs?per_page=100&page=1"
        )
        self.assertEqual([deadline for _, deadline in github.calls], [12, 12, 12])
        self.assertEqual(result["collection"]["state"], "executed")
        self.assertEqual(result["worker_job"]["attempt"], 2)
        self.assertEqual(result["worker_job"]["jobs"][0]["id"], 87)
        self.assertEqual(result["worker_job"]["jobs"][0]["name"], "collect")
        self.assertNotIn("steps", result["worker_job"]["jobs"][0])
        self.assertNotIn("html_url", result["worker_job"]["jobs"][0])
        self.assertEqual(result["worker_jobs"]["runs"], [result["worker_job"]])

    def test_active_reruns_get_attempt_phases_without_changing_latest_collection(self):
        class GitHub:
            def __init__(self):
                self.calls = []

            def get(self, path, *, deadline=None):
                self.calls.append((path, deadline))
                if path.startswith("/issues?"):
                    return {"data": []}
                if "/workflows/" in path:
                    return {
                        "data": {
                            "workflow_runs": [
                                {
                                    "id": 6,
                                    "head_branch": "main",
                                    "run_attempt": 1,
                                    "status": "completed",
                                },
                                {
                                    "id": 5,
                                    "head_branch": "main",
                                    "run_attempt": 2,
                                    "status": "in_progress",
                                },
                                {
                                    "id": 4,
                                    "head_branch": "main",
                                    "run_attempt": 3,
                                    "status": "waiting",
                                },
                                {
                                    "id": 3,
                                    "head_branch": "main",
                                    "run_attempt": None,
                                    "status": "queued",
                                },
                            ]
                        }
                    }
                if "/runs/6/" in path:
                    return {
                        "data": {
                            "jobs": [
                                {
                                    "name": "collect",
                                    "steps": [
                                        {
                                            "name": "Gather and admit evidence",
                                            "status": "completed",
                                            "conclusion": "success",
                                            "completed_at": "2026-01-02T00:00:00Z",
                                        }
                                    ],
                                }
                            ]
                        }
                    }
                if "/runs/5/" in path:
                    return {
                        "data": {
                            "jobs": [
                                {
                                    "id": 50,
                                    "name": "active",
                                    "steps": [{"secret": "not projected"}],
                                }
                            ]
                        }
                    }
                return {"data": None, "error": "private error"}

        github = GitHub()
        with patch.object(learn.time, "monotonic", return_value=0):
            result = learn.read(github)
        self.assertEqual(result["collection"]["state"], "executed")
        self.assertEqual(result["collection"]["completed_at"], "2026-01-02T00:00:00Z")
        projections = result["worker_jobs"]["runs"]
        self.assertEqual(
            [(item["run_id"], item["attempt"]) for item in projections],
            [(5, 2), (4, 3), (3, None)],
        )
        self.assertEqual(projections[0]["jobs"][0]["name"], "active")
        self.assertNotIn("steps", projections[0]["jobs"][0])
        self.assertIn("could not be loaded", projections[1]["error"])
        self.assertNotIn("private error", str(projections))
        self.assertIn("attempt", projections[2]["error"])
        self.assertEqual(len([path for path, _ in github.calls if "/jobs?" in path]), 3)
        self.assertTrue(all(deadline == 12 for _, deadline in github.calls))

    def test_active_rerun_reports_exhausted_shared_budget_without_extra_read(self):
        clock = [0]

        class GitHub:
            def get(self, path, *, deadline=None):
                if path.startswith("/issues?"):
                    return {"data": []}
                if "/workflows/" in path:
                    return {
                        "data": {
                            "workflow_runs": [
                                {
                                    "id": 6,
                                    "head_branch": "main",
                                    "run_attempt": 1,
                                    "status": "completed",
                                },
                                {
                                    "id": 5,
                                    "head_branch": "main",
                                    "run_attempt": 2,
                                    "status": "in_progress",
                                },
                            ]
                        }
                    }
                if "/runs/6/" in path:
                    clock[0] = 13
                    return {"data": {"jobs": []}}
                raise AssertionError("Unexpected job read after deadline")

        with patch.object(learn.time, "monotonic", side_effect=lambda: clock[0]):
            result = learn.read(GitHub())
        self.assertIn("budget exhausted", result["worker_jobs"]["runs"][0]["error"])

    def test_collection_step_is_independent_of_run_conclusion(self):
        class GitHub:
            def get(self, path, *, deadline=None):
                if path.startswith("/issues?"):
                    return {"data": []}
                if "/jobs?" in path:
                    return {
                        "data": {
                            "jobs": [
                                {
                                    "name": "collect",
                                    "steps": [
                                        {
                                            "name": "Gather and admit evidence",
                                            "status": "completed",
                                            "conclusion": "skipped",
                                        }
                                    ],
                                }
                            ]
                        }
                    }
                return {
                    "data": {
                        "workflow_runs": [
                            {
                                "id": 5,
                                "head_branch": "main",
                                "status": "completed",
                                "conclusion": "success",
                            }
                        ]
                    }
                }

        result = learn.read(GitHub())
        self.assertEqual(result["collection"]["state"], "not_executed")

    def test_collection_step_requires_complete_unambiguous_job_evidence(self):
        step = {
            "name": "Gather and admit evidence",
            "status": "completed",
            "conclusion": "success",
            "completed_at": "2026-01-02T00:00:00Z",
        }

        class GitHub:
            def __init__(self, jobs):
                self.jobs = jobs

            def get(self, path, *, deadline=None):
                if path.startswith("/issues?"):
                    return {"data": []}
                if "/jobs?" in path:
                    return self.jobs
                return {"data": {"workflow_runs": [{"id": 5, "head_branch": "main"}]}}

        cases = [
            ({"data": {"jobs": [{"name": "collect", "steps": [step]}]}}, "executed"),
            (
                {
                    "data": {
                        "jobs": [
                            {
                                "name": "collect",
                                "steps": [{**step, "conclusion": "failure"}],
                            }
                        ]
                    }
                },
                "failed",
            ),
            ({"data": {"jobs": [{"name": "collect", "steps": []}]}}, "unknown"),
            (
                {
                    "data": {"jobs": [{"name": "collect", "steps": [step]}]},
                    "truncated": True,
                },
                "unknown",
            ),
            ({"data": None}, "unknown"),
        ]
        for jobs, expected in cases:
            with self.subTest(expected=expected, jobs=jobs):
                collection = learn.read(GitHub(jobs))["collection"]
                self.assertEqual(collection["state"], expected)
                self.assertEqual(
                    collection["completed_at"],
                    step["completed_at"] if expected == "executed" else None,
                )

    def test_deadline_leaves_unqueried_history_unknown(self):
        class GitHub:
            def get(self, path, *, deadline=None):
                self.assert_path(path)
                return {"data": []}

            def assert_path(self, path):
                if not path.startswith("/issues?"):
                    raise AssertionError(f"Unexpected request after deadline: {path}")

        with patch.object(learn.time, "monotonic", side_effect=[0, 13]):
            result = learn.read(GitHub())
        self.assertIsNone(result["runs"])
        self.assertEqual(result["collection"]["state"], "unknown")

    def test_learn_endpoint_respects_preview_host_and_rejects_query(self):
        with patch.object(server, "GitHub") as github:
            github.return_value.get.return_value = {"data": None}
            with TestClient(
                hosted.create_app(preview_port=8766), base_url="http://127.0.0.1:8766"
            ) as client:
                self.assertEqual(client.get("/api/learn").status_code, 200)
                self.assertEqual(client.get("/api/learn?x=1").status_code, 400)
                self.assertEqual(
                    client.get(
                        "/api/learn", headers={"Host": "attacker.example"}
                    ).status_code,
                    403,
                )
                self.assertEqual(
                    client.get(
                        "/api/learn", headers={"Origin": "https://attacker.example"}
                    ).status_code,
                    403,
                )


if __name__ == "__main__":
    unittest.main()
