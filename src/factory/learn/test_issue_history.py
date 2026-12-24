import unittest
from unittest.mock import Mock

from findings import marker
from history import evidence_marker
from issue_history import load_history

KEY = "a" * 64


class IssueHistoryTests(unittest.TestCase):
    def test_scans_matching_issue_and_projects_comments(self):
        issue = {
            "number": 123,
            "user": {"login": "github-actions[bot]"},
            "body": marker(KEY) + evidence_marker([1]),
            "state": "open",
            "labels": [{"name": "learn"}],
        }
        github = Mock()
        github._pages.side_effect = [[issue], []]
        result = load_history(github, KEY, Mock(return_value=False))
        self.assertEqual(result[0]["run_ids"], [1])
        self.assertEqual(github._pages.call_args_list[1].args[0], "issues/123/comments")

    def test_untrusted_labeled_issue_blocks_admission(self):
        github = Mock()
        github._pages.return_value = [
            {"user": {"login": "someone"}, "body": marker(KEY)}
        ]
        with self.assertRaises(ValueError):
            load_history(github, KEY, Mock())


if __name__ == "__main__":
    unittest.main()
