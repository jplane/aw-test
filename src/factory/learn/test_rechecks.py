import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock, patch

from detectors import fingerprint
from findings import decide, marker
from history import evidence_marker, observation_marker
from rechecks import app_rechecks, factory_rechecks, friction_rechecks

NOW = datetime(2026, 12, 24, 12, tzinfo=UTC)
SHA = "a" * 40
KEY = fingerprint("app-errors", "enterprise-api", "development")
ORIGINAL = {
    "detector": "app-errors",
    "service": "enterprise-api",
    "environment": "development",
}


class RecheckTests(unittest.TestCase):
    def setUp(self):
        self.github = Mock()
        self.github._pages.return_value = [
            {
                "number": 123,
                "state": "closed",
                "state_reason": "completed",
                "user": {"login": "github-actions[bot]"},
                "body": marker(KEY)
                + evidence_marker([])
                + observation_marker(ORIGINAL),
                "closed_at": "2026-12-23T12:00:00Z",
            }
        ]
        self.azure = Mock()
        self.azure.service = "enterprise-api"
        self.azure.environment = "development"
        self.azure.selector = '{__name__="http.server.request.duration"'
        end = datetime.fromtimestamp(int((NOW.timestamp() - 900) // 900) * 900, UTC)
        self.times = [(end - timedelta(minutes=15)).timestamp(), end.timestamp()]

    def test_sufficient_windows_distinguish_improvement_and_persistence(self):
        for failures, expected in (([0, 1], "improved"), ([5, 5], "persists")):
            with self.subTest(expected=expected):
                self.azure._query.side_effect = [
                    dict.fromkeys(self.times, 100),
                    dict(zip(self.times, failures)),
                ]
                with patch("rechecks.verified_fix", return_value=True):
                    result = app_rechecks(self.github, self.azure, NOW, SHA)
                self.assertEqual(result[0]["recheck_outcome"], expected)

    def test_no_traffic_and_unverified_fix_never_claim_recovery(self):
        self.azure._query.side_effect = [{}, {}]
        with patch("rechecks.verified_fix", return_value=True):
            self.assertEqual(
                app_rechecks(self.github, self.azure, NOW, SHA)[0]["recheck_outcome"],
                "insufficient",
            )
        with patch("rechecks.verified_fix", return_value=False):
            self.assertEqual(app_rechecks(self.github, self.azure, NOW, SHA), [])

    def test_comments_only_when_recheck_outcome_changes(self):
        issue = {
            "number": 123,
            "body": marker(KEY),
            "state": "closed",
            "state_reason": "completed",
            "labels": ["learn", "learn:fixed"],
            "fix_verified": True,
            "history_complete": True,
            "last_recheck": "insufficient",
            "closed_at": "2026-12-23T12:00:00Z",
        }
        candidate = {
            "fingerprint": KEY,
            "recheck_outcome": "improved",
            "recheck_issue": 123,
        }
        self.assertEqual(
            decide(candidate, [issue], True), {"action": "comment", "issue": 123}
        )
        issue["last_recheck"] = "improved"
        self.assertEqual(decide(candidate, [issue], True), {"action": "noop"})

    def test_recheck_targets_latest_closed_lifecycle_without_active_duplicate(self):
        older = {
            "number": 123,
            "body": marker(KEY),
            "state": "closed",
            "state_reason": "completed",
            "labels": ["learn", "learn:fixed"],
            "fix_verified": True,
            "history_complete": True,
            "closed_at": "2026-12-22T12:00:00Z",
        }
        recent = {**older, "number": 124, "closed_at": "2026-12-23T12:00:00Z"}
        candidate = {
            "fingerprint": KEY,
            "recheck_outcome": "improved",
            "recheck_issue": 124,
        }
        self.assertEqual(
            decide(candidate, [older, recent], True),
            {"action": "comment", "issue": 124},
        )
        self.assertEqual(
            decide({**candidate, "recheck_issue": 123}, [older, recent], True),
            {"action": "incomplete"},
        )
        self.assertEqual(
            decide(
                candidate,
                [older, recent, {**recent, "number": 125, "state": "open"}],
                True,
            ),
            {"action": "incomplete"},
        )

    def test_factory_recheck_uses_distinct_subsequent_completed_jobs(self):
        target = {
            "detector": "factory-failures",
            "workflow": "Backend CI",
            "job": "backend",
        }
        key = fingerprint("factory-failures", "Backend CI", "backend")
        issue = {
            "number": 124,
            "user": {"login": "github-actions[bot]"},
            "body": marker(key) + observation_marker(target),
            "closed_at": "2026-12-23T12:00:00Z",
        }
        runs = [
            {
                "id": n,
                "status": "completed",
                "event": "push",
                "head_branch": "main",
                "head_repository": {"full_name": "jplane/aw-test"},
                "created_at": "2026-12-24T08:00:00Z",
            }
            for n in (1, 2, 3)
        ]

        def pages(path, key):
            if path.startswith("issues?"):
                return [issue]
            if "/runs?" in path:
                return runs
            number = int(path.split("/")[2])
            return [
                {
                    "name": "backend",
                    "status": "completed",
                    "conclusion": "success" if number == 3 else "failure",
                }
            ]

        self.github._pages.side_effect = pages
        with patch("rechecks.verified_fix", return_value=True):
            result = factory_rechecks(self.github, NOW, SHA)
        self.assertEqual(result[0]["recheck_outcome"], "improved")
        self.assertEqual(set(result[0]["run_ids"]), {1, 2, 3})
        runs.append({**runs[0], "id": 4})
        with patch("rechecks.verified_fix", return_value=True):
            self.assertEqual(
                factory_rechecks(self.github, NOW, SHA)[0]["recheck_outcome"],
                "persists",
            )
        runs.pop()
        runs.pop()
        with patch("rechecks.verified_fix", return_value=True):
            self.assertEqual(
                factory_rechecks(self.github, NOW, SHA)[0]["recheck_outcome"],
                "insufficient",
            )

    def test_friction_recheck_requires_fresh_attempts_and_matching_pr(self):
        agent_end = "2026-12-24T08:30:00Z"
        target = {"detector": "factory-attempts", "issue": 42}
        key = fingerprint("factory-attempts", 42)
        issue = {
            "number": 124,
            "user": {"login": "github-actions[bot]"},
            "body": marker(key) + observation_marker(target),
            "closed_at": "2026-12-23T12:00:00Z",
        }
        runs = [
            {
                "id": n,
                "status": "completed",
                "event": "issues",
                "display_title": "Factory Coding Worker - Issue #42",
                "head_branch": "main",
                "head_repository": {"full_name": "jplane/aw-test"},
                "created_at": "2026-12-24T08:00:00Z",
            }
            for n in (1, 2, 3)
        ]

        def pages(path, key):
            if path.startswith("issues?"):
                return [issue]
            if "/runs?" in path:
                return runs
            if "/jobs?" in path:
                return [
                    {
                        "name": "agent",
                        "status": "completed",
                        "conclusion": "success",
                        "started_at": "2026-12-24T08:01:00Z",
                        "completed_at": agent_end,
                    }
                ]
            return [{"created_at": "2026-12-24T09:00:00Z"}]

        def read(url, headers):
            if "/variables/" in url:
                raise AssertionError("Friction flags must come from trusted inputs")
            if "/actions/workflows/" in url:
                return {"state": "active"}, ""
            return {"state": "open", "labels": [{"name": "factory:ready"}]}, ""

        self.github._pages.side_effect = pages
        self.github.worker_enabled = True
        self.github.tiered_scope_enabled = True
        with (
            patch("rechecks._read", side_effect=read),
            patch("rechecks.verified_fix", return_value=True),
        ):
            result = friction_rechecks(self.github, NOW, SHA)
            self.assertEqual(result[0]["recheck_outcome"], "improved")
            runs.pop()
            self.assertEqual(
                friction_rechecks(self.github, NOW, SHA)[0]["recheck_outcome"],
                "insufficient",
            )
            runs.append({**runs[0], "id": 3})
            target["detector"] = "factory-dwell"
            issue["body"] = marker(
                fingerprint("factory-dwell", 42)
            ) + observation_marker(target)
            agent_end = "2026-12-24T08:46:00Z"
            self.assertEqual(
                friction_rechecks(self.github, NOW, SHA)[0]["recheck_outcome"],
                "persists",
            )
            agent_end = "2026-12-24T08:45:00Z"
            self.assertEqual(
                friction_rechecks(self.github, NOW, SHA)[0]["recheck_outcome"],
                "improved",
            )
            self.github.worker_enabled = False
            self.assertEqual(
                friction_rechecks(self.github, NOW, SHA)[0]["recheck_outcome"],
                "insufficient",
            )


if __name__ == "__main__":
    unittest.main()
