import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

from detectors import (
    Window,
    error_candidates,
    fingerprint,
    latency_candidate,
    workflow_candidates,
)
from fixes import verified_fix

NOW = datetime(2026, 12, 24, 12, tzinfo=UTC)


class LearnDetectorTests(unittest.TestCase):
    def test_errors_require_two_adjacent_qualified_windows(self):
        first = Window(NOW, 100, 5)
        second = Window(NOW + timedelta(minutes=15), 100, 5)
        self.assertEqual(len(error_candidates([second, first], "api", "dev")), 1)
        self.assertEqual(
            error_candidates(
                [first, Window(NOW + timedelta(minutes=30), 100, 5)], "api", "dev"
            ),
            [],
        )
        self.assertEqual(
            error_candidates([first, Window(second.end, 99, 5)], "api", "dev"), []
        )
        self.assertEqual(
            error_candidates([first, Window(second.end, 1000, 5)], "api", "dev"), []
        )

    def test_invalid_or_duplicate_windows_fail_closed(self):
        first = Window(NOW, 100, 5)
        for windows in (
            [first, first],
            [Window(NOW, 1, 2)],
            [Window(NOW, float("nan"), 0)],
        ):
            with self.assertRaises(ValueError):
                error_candidates(windows, "api", "dev")

    def test_latency_requires_observed_and_baseline_sample_sizes(self):
        current = Window(NOW, 120, 0, 1200)
        baseline = Window(NOW - timedelta(days=1), 200, 0, 500)
        self.assertIsNotNone(latency_candidate(current, baseline, "api", "dev"))
        self.assertIsNone(
            latency_candidate(current, Window(baseline.end, 99, 0, 500), "api", "dev")
        )
        self.assertIsNone(
            latency_candidate(current, Window(baseline.end, 200, 0, None), "api", "dev")
        )
        self.assertIsNone(
            latency_candidate(Window(NOW, 120, 0, 900), baseline, "api", "dev")
        )

    def test_workflow_failures_count_distinct_runs_not_attempts(self):
        def job(run, conclusion="failure", workflow="Backend CI"):
            return {
                "workflow": workflow,
                "job": "test",
                "run_id": run,
                "status": "completed",
                "conclusion": conclusion,
                "completed_at": NOW - timedelta(hours=1),
            }

        jobs = [job(1), job(1), job(2), job(3, "cancelled")]
        self.assertEqual(workflow_candidates(jobs, NOW), [])
        jobs.extend([job(3), job(4, workflow="factory-learn")])
        result = workflow_candidates(jobs, NOW)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["run_count"], 3)
        self.assertEqual(set(result[0]["run_ids"]), {1, 2, 3})

    def test_fingerprints_are_stable_and_distinct(self):
        self.assertEqual(
            fingerprint("app-errors", "api", "dev"),
            fingerprint("app-errors", "api", "dev"),
        )
        self.assertNotEqual(
            fingerprint("app-errors", "api", "dev"),
            fingerprint("app-latency", "api", "dev"),
        )

    def test_latest_three_failures_exclude_older_pre_fix_runs(self):
        jobs = [
            {
                "workflow": "Backend CI",
                "job": "backend",
                "run_id": number,
                "status": "completed",
                "conclusion": "failure",
                "run_started_at": NOW - timedelta(hours=5 - number),
                "completed_at": NOW
                - timedelta(hours=5 - number)
                + timedelta(minutes=5),
            }
            for number in range(1, 5)
        ]
        candidate = workflow_candidates(jobs, NOW)[0]
        self.assertEqual(candidate["run_ids"], [4, 3, 2])
        self.assertEqual(candidate["run_count"], 3)
        self.assertEqual(
            candidate["window_start"], jobs[1]["run_started_at"].isoformat()
        )
        github = Mock()
        github.is_ancestor.return_value = True
        github.closed_by_pull_requests.return_value = {
            "pageInfo": {"hasNextPage": False},
            "nodes": [
                {
                    "merged": True,
                    "mergedAt": "2026-12-24T08:00:00Z",
                    "mergeCommit": {"oid": "b" * 40},
                }
            ],
        }
        issue = {"number": 123, "closed_at": "2026-12-24T08:30:00Z"}
        self.assertTrue(verified_fix(issue, candidate, "a" * 40, github))
        self.assertFalse(
            verified_fix(issue, workflow_candidates(jobs[:3], NOW)[0], "a" * 40, github)
        )


if __name__ == "__main__":
    unittest.main()
