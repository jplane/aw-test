import importlib.util
import json
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "dashboard", Path(__file__).with_name("server.py")
)
dashboard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dashboard)

SHA = "a1b2c3d" + "0" * 33


class FakeGitHub:
    def __init__(self, pulls):
        self.token = None
        self.pulls = pulls
        self.paths = []
        self.responses = {
            "/actions/workflows?per_page=100": {"workflows": []},
            "/actions/runs?per_page=100": {"workflow_runs": []},
            "/issues?state=open&per_page=100": [],
            "/pulls?state=open&per_page=100": pulls,
        }

    def get(self, path):
        self.paths.append(path)
        if path.startswith("/commits/"):
            data = {"check_runs": []}
        else:
            data = self.responses[path]
        return {"data": data, "checked_at": "2026-01-01T00:00:00Z", "truncated": False}


def pull(number, head):
    item = {"number": number, "title": f"PR {number}", "draft": False}
    if head is not _MISSING:
        item["head"] = head
    return item


_MISSING = object()


class PullHeadSanitizationTests(unittest.TestCase):
    def test_worker_branch_accepts_the_designated_publisher_only(self):
        pr = {
            "head": {
                "sha": SHA,
                "ref": "factory/issue-76",
                "repo": {"full_name": dashboard.FULL_REPO},
            },
            "base": {"ref": "main", "repo": {"full_name": dashboard.FULL_REPO}},
            "user": {"login": "jplane", "id": 3279259},
        }
        self.assertEqual(dashboard.factory_issue(pr), 76)
        for author in (
            {"login": "jplane", "id": 1},
            {"login": "other", "id": 3279259},
            {"login": "other", "id": 1},
        ):
            with self.subTest(author=author):
                self.assertIsNone(dashboard.factory_issue({**pr, "user": author}))
        self.assertEqual(
            dashboard.factory_issue({**pr, "user": {"login": "github-actions[bot]"}}),
            76,
        )

    def test_same_head_retargeted_away_from_main_cannot_reuse_collected_links(self):
        pr = pull(12, {"sha": SHA})
        pr["base"] = {"ref": "release", "repo": {"full_name": dashboard.FULL_REPO}}
        github = FakeGitHub([pr])
        history = {
            "pulls": {"12": {"pr": 12, "head": SHA, "issues": [7], "open": True}}
        }
        github.responses["/pulls/12/reviews?per_page=100"] = []
        github.responses["/issues/12/events?per_page=100"] = []
        result = dashboard.snapshot(github, history)
        self.assertEqual(result["pulls"]["data"], [])
        self.assertEqual(result["checks"], {})
        self.assertFalse(result["flow"]["attention"])
        self.assertFalse(result["flow"]["partial"])
        self.assertNotIn("/pulls/12/reviews?per_page=100", github.paths)
        pr["base"]["ref"] = "main"
        self.assertEqual(
            dashboard.snapshot(github, history)["pulls"]["data"][0]["issue_numbers"],
            [7],
        )

    def test_valid_sha_is_kept_and_head_object_is_not(self):
        github = FakeGitHub(
            [
                pull(
                    1,
                    {
                        "sha": SHA,
                        "ref": "factory/issue-76",
                        "repo": {"full_name": "private/fork"},
                        "user": {"login": "private-user"},
                        "label": "private-label",
                    },
                )
            ]
        )
        result = dashboard.snapshot(github)
        self.assertEqual(
            result["pulls"]["data"],
            [
                {
                    "number": 1,
                    "title": "PR 1",
                    "draft": False,
                    "head_sha": SHA,
                    "issue_numbers": [],
                    "created_at": None,
                }
            ],
        )
        serialized = json.dumps(result["pulls"])
        for private in (
            "factory/issue-76",
            "private/fork",
            "private-user",
            "private-label",
        ):
            self.assertNotIn(private, serialized)

    def test_invalid_head_values_become_unavailable(self):
        cases = [
            pull(1, _MISSING),
            pull(2, None),
            pull(3, "a" * 40),
            pull(4, {"sha": None}),
            pull(5, {"sha": 12345}),
            pull(6, {"sha": "a" * 39}),
            pull(7, {"sha": "g" * 40}),
            pull(8, {"sha": SHA + "0"}),
        ]
        result = dashboard.snapshot(FakeGitHub(cases))
        self.assertEqual(
            [item["head_sha"] for item in result["pulls"]["data"]],
            [None] * len(cases),
        )

    def test_check_fetch_does_not_drop_heads_after_twenty(self):
        pulls = [pull(number, {"sha": SHA}) for number in range(1, 26)]
        github = FakeGitHub(pulls)
        result = dashboard.snapshot(github)
        check_paths = [p for p in github.paths if p.startswith("/commits/")]
        self.assertEqual(len(check_paths), 25)
        self.assertFalse(result["checks_limit_reached"])


if __name__ == "__main__":
    unittest.main()
