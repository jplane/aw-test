import unittest
from datetime import UTC, datetime
from unittest.mock import Mock, patch

from collect_run import collect_candidates

NOW = datetime(2026, 12, 24, 12, tzinfo=UTC)
SHA = "a" * 40


class CollectRunTests(unittest.TestCase):
    def test_selects_bounded_actions_and_isolates_failed_source(self):
        azure = Mock()
        azure.collect.side_effect = ValueError
        github = Mock()
        github.collect.return_value = [
            {
                "detector": "factory-failures",
                "fingerprint": str(number) * 64,
                "run_ids": [number],
            }
            for number in range(1, 5)
        ]
        with patch("collect_run.load_history", return_value=[]):
            result = collect_candidates(github, azure, NOW, None, SHA)
        self.assertFalse(result["sources"]["app"]["available"])
        self.assertTrue(result["sources"]["factory"]["available"])
        self.assertEqual(len(result["candidates"]), 2)
        self.assertTrue(
            all(item["action"]["action"] == "create" for item in result["candidates"])
        )

    def test_missing_issue_history_fails_closed_for_that_source(self):
        azure = Mock()
        azure.collect.return_value = [
            {"detector": "app-errors", "fingerprint": "a" * 64}
        ]
        github = Mock()
        github.collect.return_value = []
        with patch("collect_run.load_history", side_effect=ValueError):
            result = collect_candidates(github, azure, NOW, SHA, SHA)
        self.assertFalse(result["sources"]["app"]["available"])
        self.assertEqual(result["candidates"], [])


if __name__ == "__main__":
    unittest.main()
