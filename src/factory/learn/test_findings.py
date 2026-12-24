import unittest

from findings import decide, issue_fingerprint, marker

KEY = "a" * 64
CANDIDATE = {"fingerprint": KEY, "window_end": "2026-12-24T12:00:00+00:00"}


def issue(**overrides):
    return {
        "body": marker(KEY),
        "number": 123,
        "state": "open",
        "labels": ["learn"],
        "history_complete": True,
        **overrides,
    }


class FindingTests(unittest.TestCase):
    def test_incomplete_history_never_creates(self):
        self.assertEqual(decide(CANDIDATE, [], False)["action"], "incomplete")
        self.assertEqual(decide(CANDIDATE, [], True)["action"], "create")

    def test_open_duplicate_and_human_suppression(self):
        self.assertEqual(decide(CANDIDATE, [issue()], True)["action"], "noop")
        self.assertEqual(
            decide(CANDIDATE, [issue(labels=["learn", "learn:expected"])], True)[
                "action"
            ],
            "suppressed",
        )
        self.assertEqual(
            decide(CANDIDATE, [issue(), issue(number=124)], True)["action"],
            "incomplete",
        )
        self.assertEqual(
            decide(
                CANDIDATE,
                [issue(labels=["learn", "learn:accepted", "learn:rejected"])],
                True,
            )["action"],
            "incomplete",
        )

    def test_closed_recurrence_requires_explicit_fixed_and_verified_evidence(self):
        previous = issue(
            state="closed",
            state_reason="completed",
            labels=["learn", "learn:fixed"],
            fix_verified=True,
            closed_at="2026-12-23T12:00:00Z",
        )
        self.assertEqual(
            decide(CANDIDATE, [previous], True),
            {"action": "create", "previous_issue": 123},
        )
        self.assertEqual(
            decide(CANDIDATE, [{**previous, "fix_verified": False}], True)["action"],
            "incomplete",
        )
        self.assertEqual(
            decide(CANDIDATE, [{**previous, "history_complete": False}], True)[
                "action"
            ],
            "incomplete",
        )
        self.assertEqual(
            decide(
                CANDIDATE, [{**previous, "closed_at": "2026-12-25T12:00:00Z"}], True
            )["action"],
            "noop",
        )

    def test_new_failure_runs_are_material_only_with_complete_history(self):
        candidate = {**CANDIDATE, "run_ids": [1, 2, 3]}
        existing = issue(run_ids=[1, 2], history_complete=True)
        self.assertEqual(
            decide(candidate, [existing], True), {"action": "comment", "issue": 123}
        )
        self.assertEqual(
            decide(candidate, [{**existing, "history_complete": False}], True)[
                "action"
            ],
            "incomplete",
        )

    def test_new_affected_version_is_material(self):
        candidate = {**CANDIDATE, "service_version": "a" * 40}
        existing = issue(service_versions=["b" * 40])
        self.assertEqual(
            decide(candidate, [existing], True), {"action": "comment", "issue": 123}
        )
        existing["service_versions"].append("a" * 40)
        self.assertEqual(decide(candidate, [existing], True), {"action": "noop"})

    def test_invalid_fingerprint_markers_are_rejected(self):
        with self.assertRaises(ValueError):
            issue_fingerprint(marker(KEY) + marker(KEY))


if __name__ == "__main__":
    unittest.main()
