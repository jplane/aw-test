import unittest

from findings import marker
from history import evidence_marker, observation_marker, project_issue

KEY = "a" * 64


class HistoryTests(unittest.TestCase):
    def test_only_bot_evidence_is_used(self):
        issue = {
            "number": 123,
            "user": {"login": "github-actions[bot]"},
            "body": marker(KEY)
            + evidence_marker([1, 2])
            + observation_marker({"detector": "factory-failures"}),
            "state": "open",
            "labels": [{"name": "learn"}],
        }
        comments = [
            {"user": {"login": "github-actions[bot]"}, "body": evidence_marker([3])},
            {"user": {"login": "someone"}, "body": evidence_marker([4])},
        ]
        result = project_issue(issue, comments)
        self.assertEqual(result["run_ids"], [1, 2, 3])
        self.assertEqual(result["body"], marker(KEY))
        self.assertTrue(result["history_complete"])

    def test_rejects_untrusted_issue_and_invalid_marker(self):
        with self.assertRaises(ValueError):
            project_issue({"user": {"login": "someone"}}, [])
        with self.assertRaises(ValueError):
            evidence_marker([1, 1])


if __name__ == "__main__":
    unittest.main()
