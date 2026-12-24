import unittest
from unittest.mock import Mock

from fixes import verified_fix


class FixTests(unittest.TestCase):
    def test_requires_fresh_evidence_after_a_merged_ancestor(self):
        github = Mock()
        github.closed_by_pull_requests.return_value = {
            "pageInfo": {"hasNextPage": False},
            "nodes": [
                {
                    "merged": True,
                    "mergedAt": "2026-12-23T10:00:00Z",
                    "mergeCommit": {"oid": "b" * 40},
                }
            ],
        }
        github.is_ancestor.return_value = True
        github.closed_by_pull_requests.return_value["nodes"].insert(
            0, {"merged": False, "mergedAt": None, "mergeCommit": None}
        )
        issue = {"number": 42, "closed_at": "2026-12-23T11:00:00Z"}
        candidate = {
            "detector": "app-errors",
            "service_version": "a" * 40,
            "window_start": "2026-12-24T11:00:00Z",
        }
        self.assertTrue(verified_fix(issue, candidate, "a" * 40, github))
        self.assertFalse(verified_fix(issue, candidate, "c" * 40, github))
        candidate["window_start"] = "2026-12-22T11:00:00Z"
        self.assertFalse(verified_fix(issue, candidate, "a" * 40, github))


if __name__ == "__main__":
    unittest.main()
