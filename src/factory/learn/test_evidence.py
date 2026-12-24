import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock, patch

from evidence import AzureMetrics, GitHubEvidence, collect

NOW = datetime(2026, 12, 24, 12, tzinfo=UTC)
ENDPOINT = "https://aw-test-metrics.centralus.prometheus.monitor.azure.com"


class EvidenceTests(unittest.TestCase):
    def test_metrics_use_histogram_counts_and_consecutive_windows(self):
        client = AzureMetrics(ENDPOINT, Mock())
        end = datetime.fromtimestamp(int((NOW.timestamp() - 900) // 900) * 900, UTC)
        first = (end - timedelta(minutes=15)).timestamp()
        second = end.timestamp()
        with patch.object(
            client,
            "_query",
            side_effect=[
                {first: 100, second: 120},
                {first: 5, second: 6},
                {second: 120},
                {second: 1200},
                {second: 200},
                {second: 500},
            ],
        ) as query:
            result = client.collect(NOW)
        self.assertEqual(
            [item["detector"] for item in result], ["app-errors", "app-latency"]
        )
        self.assertIn("histogram_count", query.call_args_list[0].args[0])
        self.assertIn("http.response.status_code", query.call_args_list[1].args[0])

    def test_metric_endpoint_is_fixed_and_cannot_redirect_to_untrusted_host(self):
        for endpoint in (
            "https://example.com",
            ENDPOINT + "/api/v1",
            "https://user:pass@aw-test-metrics.centralus.prometheus.monitor.azure.com",
            ENDPOINT + "?query=x",
        ):
            with self.assertRaises(ValueError):
                AzureMetrics(endpoint, Mock())

    def test_metric_detectors_isolate_missing_or_invalid_sources(self):
        client = AzureMetrics(ENDPOINT, Mock())
        end = datetime.fromtimestamp(int((NOW.timestamp() - 900) // 900) * 900, UTC)
        first = (end - timedelta(minutes=15)).timestamp()
        second = end.timestamp()
        with patch.object(
            client,
            "_query",
            side_effect=[
                {first: 100, second: 100},
                {first: 5, second: 5},
                ValueError("p95 unavailable"),
            ],
        ):
            result = client.collect(NOW)
        self.assertEqual([item["detector"] for item in result], ["app-errors"])
        self.assertEqual(
            client.detector_status, {"errors": "available", "latency": "unavailable"}
        )
        with patch.object(
            client,
            "_query",
            side_effect=[
                ValueError("count unavailable"),
                {second: 120},
                {second: 1200},
                {second: 200},
                {second: 500},
            ],
        ):
            result = client.collect(NOW)
        self.assertEqual([item["detector"] for item in result], ["app-latency"])
        self.assertEqual(
            client.detector_status, {"errors": "unavailable", "latency": "available"}
        )

    def test_partial_sources_are_isolated_and_not_reported_healthy(self):
        azure = Mock()
        azure.collect.side_effect = ValueError
        github = Mock()
        github.collect.return_value = [{"detector": "factory-failures"}]
        result = collect(azure, github, NOW)
        self.assertFalse(result["sources"]["app"]["available"])
        self.assertTrue(result["sources"]["factory"]["available"])
        self.assertEqual(len(result["candidates"]), 1)

    def test_github_pages_fail_closed_on_unfinished_pagination(self):
        github = GitHubEvidence("token")
        with patch(
            "evidence._read", return_value=({"workflow_runs": []}, '<x>; rel="next"')
        ):
            with self.assertRaises(ValueError):
                github._pages("actions/runs", "workflow_runs", limit=2)

    def test_factory_collection_excludes_untrusted_branches_and_unknown_jobs(self):
        github = GitHubEvidence("token")
        run = {
            "id": 1,
            "status": "completed",
            "conclusion": "failure",
            "event": "push",
            "head_branch": "main",
            "head_repository": {"full_name": "jplane/aw-test"},
            "created_at": "2026-12-24T10:00:00Z",
        }
        job = {
            "name": "backend",
            "status": "completed",
            "conclusion": "failure",
            "completed_at": "2026-12-24T11:00:00Z",
        }

        def pages(path, key):
            if "backend-ci.yml" in path:
                return [
                    run,
                    {**run, "id": 2, "head_branch": "pull-request"},
                    {**run, "id": 3, "event": "pull_request"},
                ]
            if "actions/runs/1/jobs" in path:
                return [job, {**job, "name": "Untrusted injected instructions"}]
            self.assertNotIn("actions/runs/2/jobs", path)
            self.assertNotIn("actions/runs/3/jobs", path)
            return []

        with patch.object(github, "_pages", side_effect=pages):
            with patch("evidence.workflow_candidates", return_value=[]) as detect:
                github.collect(NOW)
        self.assertEqual(len(detect.call_args.args[0]), 1)
        self.assertEqual(detect.call_args.args[0][0]["job"], "backend")

    def test_friction_requires_executed_attempts_and_no_existing_pr(self):
        github = GitHubEvidence("token", worker_enabled=True, tiered_scope_enabled=True)
        runs = [
            {
                "id": number,
                "event": "issues",
                "display_title": "Factory Coding Worker - Issue #42",
                "head_branch": "main",
                "head_repository": {"full_name": "jplane/aw-test"},
                "created_at": f"2026-12-24T{number + 6:02d}:00:00Z",
                "status": "completed",
            }
            for number in (1, 2, 3, 4)
        ]

        def read(url, headers):
            if "/variables/" in url:
                raise AssertionError("Friction flags must come from trusted inputs")
            if "/actions/workflows/" in url:
                return {"state": "active"}, ""
            return {"state": "open", "labels": [{"name": "factory:ready"}]}, ""

        def pages(path, key):
            if "/runs?" in path:
                return runs
            if "/jobs?" in path:
                return [
                    {"name": "agent", "status": "completed", "conclusion": "failure"}
                ]
            return []

        with (
            patch("evidence._read", side_effect=read),
            patch.object(github, "_pages", side_effect=pages),
        ):
            result = github.collect_friction(NOW)
        self.assertEqual([item["detector"] for item in result], ["factory-attempts"])
        self.assertEqual(set(result[0]["run_ids"]), {2, 3, 4})
        self.assertEqual(result[0]["window_start"], "2026-12-24T08:00:00+00:00")
        self.assertEqual(result[0]["run_count"], 3)
        with (
            patch("evidence._read", side_effect=read),
            patch.object(
                github,
                "_pages",
                side_effect=lambda path, key: (
                    [{"number": 99}] if path.startswith("pulls?") else pages(path, key)
                ),
            ),
        ):
            self.assertEqual(github.collect_friction(NOW), [])

    def test_friction_ignores_disabled_worker_and_approval_waits(self):
        github = GitHubEvidence("token")
        with patch("evidence._read", side_effect=AssertionError("Unexpected API read")):
            self.assertEqual(github.collect_friction(NOW), [])
        github = GitHubEvidence("token", worker_enabled=True, tiered_scope_enabled=True)

        run = {
            "id": 5,
            "event": "issues",
            "display_title": "Factory Coding Worker - Issue #42",
            "head_branch": "main",
            "head_repository": {"full_name": "jplane/aw-test"},
            "created_at": "2026-12-24T08:00:00Z",
            "status": "in_progress",
        }

        def read(url, headers):
            if "/variables/" in url:
                raise AssertionError("Friction flags must come from trusted inputs")
            if "/actions/workflows/" in url:
                return {"state": "active"}, ""
            return {"state": "open", "labels": [{"name": "factory:ready"}]}, ""

        def pages(path, key):
            if "/runs?" in path:
                return [run]
            if "/jobs?" in path:
                return [
                    {
                        "name": "agent",
                        "status": "in_progress",
                        "started_at": "2026-12-24T11:15:00Z",
                    }
                ]
            return []

        with (
            patch("evidence._read", side_effect=read),
            patch.object(github, "_pages", side_effect=pages),
        ):
            self.assertEqual(
                github.collect_friction(NOW)[0]["detector"], "factory-dwell"
            )
        with (
            patch("evidence._read", side_effect=read),
            patch.object(
                github,
                "_pages",
                side_effect=lambda path, key: (
                    [
                        {
                            "name": "agent",
                            "status": "in_progress",
                            "started_at": "2026-12-24T11:30:00Z",
                        }
                    ]
                    if "/jobs?" in path
                    else pages(path, key)
                ),
            ),
        ):
            self.assertEqual(github.collect_friction(NOW), [])
        with (
            patch("evidence._read", side_effect=read),
            patch.object(
                github,
                "_pages",
                side_effect=lambda path, key: (
                    [{"name": "agent", "status": "in_progress"}, {"status": "waiting"}]
                    if "/jobs?" in path
                    else pages(path, key)
                ),
            ),
        ):
            self.assertEqual(github.collect_friction(NOW), [])


if __name__ == "__main__":
    unittest.main()
