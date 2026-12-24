import unittest
from datetime import UTC, datetime, timedelta

from detectors import (
    Window,
    error_candidates,
    fingerprint,
    latency_candidate,
    workflow_candidates,
)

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


if __name__ == "__main__":
    unittest.main()
