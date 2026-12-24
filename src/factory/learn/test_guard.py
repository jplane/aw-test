import unittest
from unittest.mock import Mock, patch

from findings import marker
from guard import validate_outputs
from history import evidence_marker, observation_marker

KEY = "a" * 64
COLLECTION = "https://github.com/jplane/aw-test/actions/runs/99"
CANDIDATE = {
    "fingerprint": KEY,
    "detector": "factory-failures",
    "run_ids": [1, 2, 3],
    "action": {"action": "create"},
}
BODY = (
    "Evidence-backed finding. "
    + f"`{marker(KEY)}` "
    + f"`{evidence_marker([1, 2, 3])}` "
    + f"`{observation_marker(CANDIDATE)}` "
    + COLLECTION
)


class GuardTests(unittest.TestCase):
    def test_allows_only_output_bound_to_current_candidate_and_history(self):
        item = {
            "type": "create_issue",
            "title": "Repeated CI failure",
            "body": BODY,
            "labels": ["learn:factory"],
            "output_id": "so_ABCDEFGHIJKL",
        }
        with patch("guard.load_history", return_value=[]):
            self.assertTrue(
                validate_outputs(
                    {"items": [item]},
                    {"candidates": [CANDIDATE], "collection_url": COLLECTION},
                    Mock(),
                    None,
                    "a" * 40,
                )
            )
        with (
            patch("guard.load_history", return_value=[]),
            self.assertRaises(ValueError),
        ):
            validate_outputs(
                {"items": [{**item, "depends-on": "so_ABCDEFGHIJKL"}]},
                {"candidates": [CANDIDATE], "collection_url": COLLECTION},
                Mock(),
                None,
                "a" * 40,
            )
        with patch("guard.load_history", return_value=[]):
            with self.assertRaises(ValueError):
                validate_outputs(
                    {"items": [{**item, "body": BODY.replace(KEY, "b" * 64)}]},
                    {"candidates": [CANDIDATE], "collection_url": COLLECTION},
                    Mock(),
                    None,
                    "a" * 40,
                )

    def test_new_existing_issue_blocks_stale_create_and_wrong_comment(self):
        item = {
            "type": "create_issue",
            "title": "Repeated CI failure",
            "body": BODY,
            "labels": ["learn:factory"],
        }
        existing = {
            "number": 123,
            "body": marker(KEY),
            "state": "open",
            "labels": ["learn"],
            "run_ids": [1, 2, 3],
            "history_complete": True,
        }
        with patch("guard.load_history", return_value=[existing]):
            with self.assertRaises(ValueError):
                validate_outputs(
                    {"items": [item]},
                    {"candidates": [CANDIDATE], "collection_url": COLLECTION},
                    Mock(),
                    None,
                    "a" * 40,
                )

    def test_comment_accepts_framework_metadata_only_for_admitted_target(self):
        candidate = {**CANDIDATE, "action": {"action": "comment", "issue": 123}}
        existing = {
            "number": 123,
            "body": marker(KEY),
            "state": "open",
            "labels": ["learn"],
            "run_ids": [1, 2],
            "history_complete": True,
        }
        item = {
            "type": "add_comment",
            "item_number": 123,
            "body": BODY,
            "temporary_id": "aw_abcd1234",
            "output_id": "so_ABCDEFGHIJKL",
        }
        with patch("guard.load_history", return_value=[existing]):
            self.assertTrue(
                validate_outputs(
                    {"items": [item]},
                    {"candidates": [candidate], "collection_url": COLLECTION},
                    Mock(),
                    None,
                    "a" * 40,
                )
            )
            with self.assertRaises(ValueError):
                validate_outputs(
                    {"items": [{**item, "item_number": 124}]},
                    {"candidates": [candidate], "collection_url": COLLECTION},
                    Mock(),
                    None,
                    "a" * 40,
                )


if __name__ == "__main__":
    unittest.main()
