import io
import json
import unittest
import zipfile
from unittest.mock import Mock

from lineage import DAY, REQUIRED, admission, pr_state, project, usage_window
from server import WORKER, pages, review_status, snapshot

NOW = 1735689600


def evidence():
    checks = [
        {
            "name": name,
            "status": "completed",
            "conclusion": "success",
            "completed_at": "2024-12-31T23:59:00Z",
        }
        for name in sorted(REQUIRED)
    ]
    gate = next(
        check for check in checks if check["name"] == "factory-pr-integrity-gate"
    )
    gate.update(validation_outcome="accepted")
    return {"data": {"check_runs": checks}}


def fixture():
    return {
        "generated_at": "2025-01-01T00:00:00Z",
        "issues": {
            "data": [
                {
                    "number": 7,
                    "title": "Example",
                    "labels": [{"name": "factory:ready"}],
                    "created_at": "2024-12-01T00:00:00Z",
                }
            ]
        },
        "pulls": {"data": []},
        "checks": {},
    }


class FlowTests(unittest.TestCase):
    def test_security_attention_and_post_deployment_wait_do_not_change_delivery(self):
        snapshot = fixture()
        snapshot["issues"]["data"][0]["labels"].append({"name": "security"})
        history = {
            "cutover": NOW - 45 * DAY,
            "checked": NOW,
            "merges": [
                {
                    "pr": 9,
                    "issues": [],
                    "security_issues": [7],
                    "merged": NOW - 60,
                    "complete": True,
                    "parts": {},
                }
            ],
            "security": {"checked": NOW - 10 * 3600, "untracked": 3, "tracked": [7]},
        }
        flow = project(snapshot, history)
        self.assertEqual(flow["items"][0]["status"], "Awaiting security verification")
        self.assertTrue(flow["items"][0]["security"])
        self.assertEqual(flow["pending"], [])
        self.assertEqual(flow["attention"][0]["reason"], "3 untracked")
        history["security"]["error"] = True
        flow = project(snapshot, history)
        self.assertTrue(flow["load_error"])
        self.assertEqual(flow["attention"][0]["reason"], "3 untracked")
        history["security"]["checked"] = NOW - DAY
        flow = project(snapshot, history)
        self.assertTrue(flow["load_error"])
        self.assertFalse(flow["attention"])

    def test_private_security_links_do_not_add_or_hide_delivery_cycles(self):
        snap = fixture()
        snap["issues"]["data"][0]["labels"].append({"name": "security"})
        merge = {
            "pr": 9,
            "issues": [],
            "security_issues": [7],
            "merged": NOW - 120,
            "complete": True,
            "parts": {"app": {"at": NOW - 60}},
        }
        history = {
            "cutover": NOW - 10 * DAY,
            "checked": NOW,
            "issues": {"7": {"first": NOW - 180, "ready": NOW - 180}},
            "security": {"checked": NOW, "tracked": [7]},
            "merges": [merge],
        }
        flow = project(snap, history)
        self.assertEqual(flow["cycles"], [])
        self.assertEqual(flow["items"][0]["status"], "Awaiting security verification")

        merge.update(issues=[7], security_issues=[])
        baseline = project(snap, history)
        self.assertEqual([cycle["issue"] for cycle in baseline["cycles"]], [7])
        snap["pulls"]["data"] = [
            {
                "number": 10,
                "issue_numbers": [],
                "security_issue_numbers": [7],
                "draft": True,
            },
        ]
        flow = project(snap, history)
        self.assertEqual(flow["items"][0]["prs"], [10])
        self.assertEqual(flow["cycles"], baseline["cycles"])
        self.assertEqual(flow["pending"], baseline["pending"])

    def test_human_approval_is_optional_and_change_requests_remain_visible(self):
        github = Mock()
        pr = {
            "number": 8,
            "head": {"sha": "a" * 40, "ref": "factory/issue-7"},
            "user": {"id": 1},
        }
        reviews = []
        github.get.side_effect = lambda path: {"data": reviews}
        for author, kind, sha in ((1, "User", "a"), (2, "Bot", "a"), (3, "User", "b")):
            reviews.append(
                {
                    "user": {"id": author, "type": kind},
                    "commit_id": sha * 40,
                    "state": "APPROVED",
                }
            )
        self.assertFalse(review_status(github, pr)["review_required"])
        current = {
            "user": {"id": 3, "type": "User"},
            "commit_id": "a" * 40,
            "state": "APPROVED",
        }
        reviews.append(current)
        self.assertFalse(review_status(github, pr)["review_required"])
        reviews.append({**current, "state": "CHANGES_REQUESTED"})
        self.assertTrue(review_status(github, pr)["changes_requested"])

    def test_latest_decision_precedes_head_matching_on_push_and_revert(self):
        github = Mock()
        head, other = "a" * 40, "b" * 40
        pr = {
            "number": 8,
            "draft": False,
            "head": {"sha": head, "ref": "factory/issue-7"},
        }
        reviewer = {"id": 3, "type": "User"}
        reviews = [
            {"id": 1, "user": reviewer, "commit_id": head, "state": "APPROVED"},
            {
                "id": 2,
                "user": reviewer,
                "commit_id": other,
                "state": "CHANGES_REQUESTED",
            },
            {"id": 3, "user": reviewer, "commit_id": head, "state": "COMMENTED"},
        ]
        github.get.side_effect = lambda path: {"data": list(reversed(reviews))}
        checks = evidence()
        gate = next(
            c
            for c in checks["data"]["check_runs"]
            if c["name"] == "factory-pr-integrity-gate"
        )
        gate.update(validation_outcome="accepted", conclusion="success")

        def stage():
            return pr_state({**pr, **review_status(github, pr)}, checks)[0]

        self.assertEqual(stage(), "validate")
        reviews.append(
            {"id": 4, "user": reviewer, "commit_id": other, "state": "APPROVED"}
        )
        self.assertEqual(stage(), "delivery")
        reviews.append(
            {"id": 5, "user": reviewer, "commit_id": head, "state": "APPROVED"}
        )
        self.assertEqual(stage(), "delivery")
        reviews.append(
            {"id": 6, "user": reviewer, "commit_id": other, "state": "DISMISSED"}
        )
        self.assertEqual(stage(), "delivery")

    def test_review_request_does_not_restart_finalize_age(self):
        snap = fixture()
        checks = evidence()
        gate = next(
            c
            for c in checks["data"]["check_runs"]
            if c["name"] == "factory-pr-integrity-gate"
        )
        gate.update(validation_outcome="accepted", conclusion="success")
        snap["checks"]["9"] = checks
        history = {"cutover": NOW - DAY}
        pr = {
            "number": 9,
            "issue_numbers": [7],
            "draft": False,
            "head": {"sha": "a" * 40, "ref": "topic"},
        }
        snap["pulls"]["data"] = [pr]
        self.assertEqual(project(snap, history)["pending"], [{"issue": 7, "prs": [9]}])
        for key, target in (
            ("requested_reviewer", {"id": 3, "type": "User"}),
            ("requested_team", {"id": 3}),
        ):
            with self.subTest(key=key):
                requested = {**pr, key + "s": [target]}
                events = [
                    {
                        "event": "review_requested",
                        key: target,
                        "created_at": "2024-12-31T23:58:00Z",
                    },
                    {
                        "event": "review_requested",
                        key: target,
                        "created_at": "2024-12-31T23:59:50Z",
                    },
                    {
                        "event": "review_requested",
                        key: {"id": 4},
                        "created_at": "2024-12-31T23:59:59Z",
                    },
                ]
                for source, expected in (
                    ({"data": events}, NOW - 60),
                    ({"data": events[:1]}, NOW - 60),
                    ({"data": events, "truncated": True}, None),
                    ({"data": None, "error": "unavailable"}, None),
                    ({"data": []}, NOW - 60),
                ):
                    github = Mock()
                    github.get.side_effect = lambda path: (
                        source if path.startswith("/issues/9/events?") else {"data": []}
                    )
                    snap["pulls"]["data"] = [{**pr, **review_status(github, requested)}]
                    item = project(snap, history)["items"][0]
                    self.assertEqual(item["stage"], "approve")
                    self.assertEqual(item["since"], expected)

    def test_finalize_age_starts_when_checks_clear(self):
        snap = fixture()
        snap["checks"]["9"] = evidence()
        pr = {
            "number": 9,
            "issue_numbers": [7],
            "draft": False,
            "review_required": True,
        }
        snap["pulls"]["data"] = [pr]
        for requested in (NOW - 10, NOW - 90, None):
            with self.subTest(requested=requested):
                pr["review_requested_at"] = requested
                item = project(snap, {"cutover": NOW - DAY})["items"][0]
                self.assertEqual(item["status"], "Review requested")
                self.assertEqual(item["since"], NOW - 60)

    def test_a_pending_reviewer_cannot_inherit_a_previous_rounds_request_time(self):
        github = Mock()
        user = {"id": 3, "type": "User"}
        pr = {
            "number": 9,
            "head": {"sha": "a" * 40, "ref": "topic"},
            "requested_reviewers": [user],
        }
        review = {
            "user": user,
            "state": "APPROVED",
            "commit_id": "a" * 40,
            "submitted_at": "2024-12-31T23:59:30Z",
        }
        events = [
            {
                "event": "review_requested",
                "requested_reviewer": user,
                "created_at": "2024-12-31T23:58:00Z",
            }
        ]
        github.get.side_effect = lambda path: {
            "data": events if path.startswith("/issues/") else [review]
        }
        self.assertIsNone(review_status(github, pr)["review_requested_at"])
        events.append({**events[0], "created_at": "2024-12-31T23:59:50Z"})
        self.assertEqual(review_status(github, pr)["review_requested_at"], NOW - 10)

    def test_worker_does_not_wait_for_an_unrequested_approval(self):
        snap = fixture()
        pr = {
            "number": 9,
            "issue_numbers": [7],
            "draft": False,
            "head": {"sha": "a" * 40, "ref": "factory/issue-7"},
            "user": {"id": 1},
        }
        github = Mock()
        github.get.return_value = {"data": []}
        snap["pulls"]["data"] = [{**pr, **review_status(github, pr)}]
        checks = evidence()
        gate = next(
            c
            for c in checks["data"]["check_runs"]
            if c["name"] == "factory-pr-integrity-gate"
        )
        gate.update(validation_outcome="accepted", conclusion="success")
        snap["checks"]["9"] = checks
        result = project(snap, {"cutover": NOW - DAY})
        self.assertEqual(result["pending"], [{"issue": 7, "prs": [9]}])
        self.assertEqual(result["items"][0]["status"], "Awaiting merge")
        self.assertEqual(result["items"][0]["stage"], "approve")

    def test_wait_resumes_only_after_the_last_change_request_clears(self):
        snap = fixture()
        snap["checks"]["9"] = evidence()
        pr = {
            "number": 9,
            "issue_numbers": [7],
            "head": {"sha": "a" * 40, "ref": "topic"},
            "draft": False,
        }
        github = Mock()
        reviews = []
        github.get.side_effect = lambda path: {"data": reviews}
        for user, state, second in [
            (1, "CHANGES_REQUESTED", 10),
            (2, "CHANGES_REQUESTED", 20),
            (2, "APPROVED", 30),
            (1, "APPROVED", 40),
        ]:
            reviews.append(
                {
                    "user": {"type": "User", "id": user},
                    "state": state,
                    "commit_id": "a" * 40,
                    "submitted_at": f"2024-12-31T23:59:{second}Z",
                }
            )
            snap["pulls"]["data"] = [
                {**pr, **review_status(github, pr), "review_required": True}
            ]
            item = project(snap, {"cutover": NOW - DAY})["items"][0]
            self.assertEqual(item["stage"], "validate" if second < 40 else "approve")
        self.assertEqual(item["since"], NOW - 20)

    def test_dismissed_change_request_uses_the_dismissal_not_the_submission(self):
        snap = fixture()
        snap["checks"]["9"] = evidence()
        pr = {
            "number": 9,
            "issue_numbers": [7],
            "head": {"sha": "a" * 40, "ref": "topic"},
            "draft": False,
        }
        review = {
            "id": 42,
            "user": {"type": "User", "id": 3},
            "state": "DISMISSED",
            "submitted_at": "2024-12-31T23:59:10Z",
        }
        dismissal = {
            "event": "review_dismissed",
            "dismissed_review": {"review_id": 42, "state": "changes_requested"},
            "created_at": "2024-12-31T23:59:40Z",
        }
        approved = {
            **dismissal,
            "dismissed_review": {"review_id": 42, "state": "approved"},
        }
        other = {
            **dismissal,
            "dismissed_review": {"review_id": 43, "state": "changes_requested"},
        }
        early = {**dismissal, "created_at": "2024-12-31T23:59:01Z"}
        for source, expected in (
            ({"data": [dismissal]}, NOW - 20),
            ({"data": [other]}, None),
            ({"data": [dismissal], "truncated": True}, None),
            ({"data": None, "error": "unavailable"}, None),
            ({"data": [early]}, None),
            ({"data": [approved]}, NOW - 60),
        ):
            with self.subTest(source=source):
                github = Mock()
                github.get.side_effect = lambda path: (
                    source
                    if path.startswith("/issues/9/events?")
                    else {"data": [review]}
                )
                snap["pulls"]["data"] = [
                    {**pr, **review_status(github, pr), "review_required": True}
                ]
                item = project(snap, {"cutover": NOW - DAY})["items"][0]
                self.assertEqual(item["stage"], "approve")
                self.assertEqual(item["since"], expected)

    def test_dismissal_and_approval_use_the_last_clearance_in_either_order(self):
        pr = {"number": 9, "head": {"sha": "a" * 40, "ref": "topic"}}
        change = {
            "user": {"type": "User", "id": 1},
            "state": "CHANGES_REQUESTED",
            "submitted_at": "2024-12-31T23:59:20Z",
        }
        dismissed = {
            **change,
            "id": 42,
            "user": {"type": "User", "id": 2},
            "state": "DISMISSED",
            "submitted_at": "2024-12-31T23:59:10Z",
        }
        reviews = [dismissed, change]
        event = {
            "event": "review_dismissed",
            "dismissed_review": {"review_id": "42", "state": "changes_requested"},
            "created_at": "2024-12-31T23:59:40Z",
        }
        github = Mock()
        github.get.side_effect = lambda path: {
            "data": [event] if path.startswith("/issues/") else reviews
        }
        for second, expected in ((15, NOW - 40), (40, NOW - 50)):
            event["created_at"] = f"2024-12-31T23:59:{second}Z"
            status = review_status(github, pr)
            self.assertTrue(status["changes_requested"])
            self.assertEqual(status["changes_requested_at"], expected)
        event["created_at"] = "2024-12-31T23:59:40Z"
        for second, expected in ((30, NOW - 20), (50, NOW - 10)):
            reviews[2:] = [
                {
                    **change,
                    "state": "APPROVED",
                    "submitted_at": f"2024-12-31T23:59:{second}Z",
                }
            ]
            status = review_status(github, pr)
            self.assertFalse(status["changes_requested"])
            self.assertEqual(status["review_resumed_at"], expected)

    def test_dismissing_a_superseded_request_does_not_restart_approval_wait(self):
        snap = fixture()
        snap["checks"]["9"] = evidence()
        pr = {
            "number": 9,
            "issue_numbers": [7],
            "head": {"sha": "a" * 40, "ref": "topic"},
            "draft": False,
        }

        def review(number, user, state, second):
            return {
                "id": number,
                "user": {"type": "User", "id": user},
                "state": state,
                "submitted_at": f"2024-12-31T23:59:{second}Z",
            }

        dismissed = review(1, 1, "DISMISSED", 10)
        approved = review(2, 1, "APPROVED", 30)
        dismissal = {
            "event": "review_dismissed",
            "dismissed_review": {"review_id": 1, "state": "changes_requested"},
            "created_at": "2024-12-31T23:59:50Z",
        }
        for reviews, expected in (
            ([dismissed, approved], NOW - 30),
            ([dismissed, review(3, 1, "CHANGES_REQUESTED", 20), approved], NOW - 30),
            (
                [
                    dismissed,
                    review(3, 2, "CHANGES_REQUESTED", 20),
                    approved,
                    review(4, 2, "APPROVED", 40),
                ],
                NOW - 20,
            ),
        ):
            with self.subTest(reviews=reviews):
                github = Mock()
                github.get.side_effect = [
                    {"data": list(reversed(reviews))},
                    {"data": [dismissal]},
                ]
                snap["pulls"]["data"] = [
                    {**pr, **review_status(github, pr), "review_required": True}
                ]
                item = project(snap, {"cutover": NOW - DAY})["items"][0]
                self.assertEqual(item["stage"], "approve")
                self.assertEqual(item["since"], expected)

    def test_worker_finished_between_passes_uses_its_own_admission(self):
        snap = fixture()
        github = Mock(token=None)
        run = {
            "id": 12,
            "run_attempt": 2,
            "path": WORKER,
            "event": "issues",
            "head_branch": "main",
            "repository": {"full_name": "jplane/aw-test"},
            "head_repository": {"full_name": "jplane/aw-test"},
            "status": "completed",
            "conclusion": "failure",
            "run_started_at": "2024-12-31T23:59:00Z",
            "updated_at": "2024-12-31T23:59:50Z",
        }
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr(
                "admission.json", json.dumps({"issue": 7, "run": 12, "attempt": 2})
            )
        github.download_artifact.return_value = {"data": archive.getvalue()}
        sources = {
            "/actions/workflows": {"workflows": []},
            "/actions/runs": {"workflow_runs": [run]},
            "/issues": snap["issues"]["data"],
            "/pulls": [],
            "/actions/runs/12/artifacts": {
                "artifacts": [{"name": "factory-admission-2", "id": 55}]
            },
        }
        github.get.side_effect = lambda path, **kwargs: {
            "data": sources[path.split("?")[0]]
        }
        history = {
            "cutover": NOW - DAY,
            "checked": NOW - 90,
            "runs": [
                {
                    "id": 11,
                    "attempt": 1,
                    "at": NOW - 120,
                    "issue": 7,
                    "state": "timed_out",
                }
            ],
        }
        result = snapshot(github, history)["flow"]
        self.assertEqual([a["run"] for a in result["attention"]], [12])
        self.assertEqual(result["items"][0]["since"], NOW - 10)

    def test_new_worker_completion_cannot_revive_an_earlier_failure(self):
        snap = fixture()
        history = {
            "cutover": NOW - DAY,
            "runs": [
                {
                    "id": 11,
                    "attempt": 1,
                    "issue": 7,
                    "state": "failure",
                    "at": NOW - 900,
                    "end": NOW - 800,
                },
                {
                    "id": 12,
                    "attempt": 1,
                    "issue": 7,
                    "state": "in_progress",
                    "at": NOW - 300,
                },
            ],
        }
        snap["runs"] = {
            "data": {
                "workflow_runs": [
                    {
                        "id": 11,
                        "run_attempt": 1,
                        "status": "completed",
                        "conclusion": "failure",
                    },
                    {
                        "id": 12,
                        "run_attempt": 1,
                        "status": "completed",
                        "conclusion": "success",
                        "updated_at": "2024-12-31T23:59:00Z",
                    },
                ]
            }
        }
        result = project(snap, history)
        self.assertEqual(result["attention"], [])
        self.assertEqual(result["items"][0]["run"], 12)
        self.assertEqual(result["items"][0]["status"], "Awaiting sync")
        self.assertEqual(result["superseded_runs"], [11])
        snap["runs"]["data"]["workflow_runs"][1]["conclusion"] = "timed_out"
        self.assertEqual(
            [alert["run"] for alert in project(snap, history)["attention"]], [12]
        )

    def test_completed_attempt_cannot_keep_issue_in_build_after_refresh(self):
        snap = fixture()
        snap["runs"] = {
            "data": {
                "workflow_runs": [{"id": 4, "run_attempt": 2, "status": "completed"}]
            }
        }
        history = {
            "cutover": NOW - 300,
            "runs": [
                {
                    "issue": 7,
                    "at": NOW - 60,
                    "attempt": 1,
                    "state": "in_progress",
                    "id": 4,
                }
            ],
        }
        self.assertEqual(project(snap, history)["items"][0]["stage"], "triage")

    def test_same_head_review_round_between_polls_restarts_only_after_checks_clear(
        self,
    ):
        snap = fixture()
        head = "a" * 40
        pr = {
            "number": 9,
            "issue_numbers": [7],
            "head": {"sha": head, "ref": "topic"},
            "head_sha": head,
            "draft": False,
        }
        previous = {"head": head, "at_gate": False, "validation_at": NOW - 50}
        history = {"cutover": NOW - DAY, "pulls": {"9": previous}}
        github = Mock()
        reviews = [
            {
                "user": {"type": "User", "id": 1},
                "state": state,
                "commit_id": head,
                "submitted_at": f"2024-12-31T23:59:{second}Z",
            }
            for state, second in (
                ("CHANGES_REQUESTED", 10),
                ("APPROVED", 30),
                ("CHANGES_REQUESTED", 50),
            )
        ]
        github.get.return_value = {"data": reviews}

        def age_start():
            snap["pulls"]["data"] = [{**pr, **review_status(github, pr)}]
            item = project(snap, history)["items"][0]
            self.assertEqual(item["stage"], "validate")
            return item["since"]

        checks = snap["checks"]["9"] = evidence()
        self.assertEqual(age_start(), NOW - 10)
        checks["data"]["check_runs"].extend(
            [
                {"name": "factory-review", "status": "in_progress"},
                {
                    "name": "copilot-pull-request-reviewer",
                    "status": "in_progress",
                    "optional_review": True,
                },
            ]
        )
        self.assertEqual(age_start(), NOW - 10)
        del checks["data"]["check_runs"][-2:]
        unknown = {
            "name": "evaluate",
            "status": "completed",
            "conclusion": "success",
            "provenance_unknown": True,
            "completed_at": "2024-12-31T23:59:55Z",
        }
        checks["data"]["check_runs"].append(unknown)
        self.assertEqual(age_start(), NOW - 50)
        unknown["completed_at"] = "2024-12-31T23:59:20Z"
        self.assertEqual(age_start(), NOW - 10)
        checks["data"]["check_runs"].pop()
        checks["truncated"] = True
        self.assertEqual(age_start(), NOW - 50)
        checks["truncated"] = False
        check = checks["data"]["check_runs"][0]
        for completed in (None, "2024-12-31T23:59:55Z"):
            check["completed_at"] = completed
            self.assertEqual(age_start(), NOW - 50)
        snap["checks"]["9"] = evidence()
        pr["draft"] = True
        self.assertEqual(age_start(), NOW - 50)
        pr["draft"] = False
        reviews.pop(1)
        self.assertEqual(age_start(), NOW - 50)

    def test_reopened_pr_waits_exclude_closed_time_without_hiding_later_checks(self):
        snap = fixture()
        snap["checks"]["9"] = evidence()
        history = {"cutover": NOW - DAY}
        pr = {
            "number": 9,
            "issue_numbers": [7],
            "head": {"sha": "a" * 40, "ref": "topic"},
            "created_at": "2024-12-31T23:50:00Z",
        }
        events = [
            {"event": "reopened", "created_at": "2024-12-31T23:59:40Z"},
            {"event": "closed", "created_at": "2024-12-31T23:59:10Z"},
            {"event": "reopened", "created_at": "2024-12-31T23:58:00Z"},
        ]
        github = Mock()
        for source, expected in (
            ({"data": events}, NOW - 20),
            ({"data": events[1:]}, None),
            ({"data": events, "truncated": True}, None),
            ({"data": None, "error": "unavailable"}, None),
        ):
            github.get.side_effect = lambda path: (
                source if path.startswith("/issues/") else {"data": []}
            )
            for draft, stage in ((True, "validate"), (False, "approve")):
                with self.subTest(stage=stage, source=source):
                    snap["pulls"]["data"] = [
                        {
                            **pr,
                            "draft": draft,
                            **review_status(github, pr),
                            "review_required": True,
                        }
                    ]
                    item = project(snap, history)["items"][0]
                    self.assertEqual(item["stage"], stage)
                    self.assertEqual(item["since"], expected)

        github.get.side_effect = [{"data": []}, {"data": events}]
        snap["pulls"]["data"] = [
            {**pr, "draft": False, **review_status(github, pr), "review_required": True}
        ]
        snap["checks"]["9"]["data"]["check_runs"][0]["completed_at"] = (
            "2024-12-31T23:59:50Z"
        )
        self.assertEqual(project(snap, history)["items"][0]["since"], NOW - 10)

    def test_new_head_after_approval_does_not_reuse_the_original_validation_age(self):
        snap = fixture()
        snap["pulls"]["data"] = [
            {
                "number": 5,
                "head_sha": "b" * 40,
                "draft": True,
                "issue_numbers": [7],
                "created_at": "2024-12-31T23:01:00Z",
            }
        ]
        previous = {"head": "a" * 40, "at_gate": True}
        history = {"cutover": NOW - DAY, "pulls": {"5": previous}}
        self.assertIsNone(project(snap, history)["items"][0]["since"])
        previous.update(head="b" * 40, at_gate=False, validation_at=NOW - 50)
        self.assertEqual(project(snap, history)["items"][0]["since"], NOW - 50)

    def test_single_lane_through_retries_drafts_and_owner_gate(self):
        snap = fixture()
        issue = snap["issues"]["data"][0]
        history = {
            "cutover": NOW - 8 * DAY,
            "issues": {"7": {"first": NOW - 900, "ready": NOW - 600}},
        }

        def lane(name, age):
            result = project(snap, history)
            self.assertEqual(
                [(r["stage"], r["since"]) for r in result["items"]],
                [(name, NOW - age if age else None)],
            )
            return result

        issue["labels"] = []
        lane("backlog", None)
        issue["labels"] = [{"name": "factory:ready"}]
        lane("triage", 600)
        worker = {"id": 1, "attempt": 1, "at": NOW - 500, "issue": 7, "state": "queued"}
        history["runs"] = [worker]
        lane("triage", 600)
        worker["state"] = "in_progress"
        lane("build", 500)
        pr = {
            "number": 9,
            "issue_numbers": [7],
            "draft": True,
            "created_at": "2024-12-31T23:55:00Z",
        }
        snap["pulls"]["data"] = [pr]
        snap["checks"]["9"] = evidence()
        self.assertFalse(lane("validate", 300)["attention"])
        pr["draft"] = False
        pr["review_required"] = True
        self.assertEqual(lane("approve", 60)["attention"][0]["pr"], 9)
        gate = next(
            c
            for c in snap["checks"]["9"]["data"]["check_runs"]
            if c["name"] == "factory-pr-integrity-gate"
        )
        gate.update(validation_outcome="accepted", conclusion="success")
        pr["review_required"] = False
        cleared = project(snap, history)
        self.assertEqual(cleared["items"][0]["status"], "Awaiting merge")
        self.assertEqual(cleared["items"][0]["stage"], "approve")
        self.assertEqual(cleared["pending"], [{"issue": 7, "prs": [9]}])
        pr["changes_requested"] = True
        self.assertEqual(
            lane("validate", 300)["attention"][0]["action"], "Changes requested"
        )

    def test_partial_checks_preserve_observed_blockers_without_clearing_work(self):
        snap = fixture()
        pr = {"number": 9, "issue_numbers": [7], "draft": False}
        snap["pulls"]["data"] = [pr]
        failed = {
            "name": "frontend",
            "id": 42,
            "status": "completed",
            "conclusion": "failure",
        }
        for source, changes, action in (
            ({"data": {"check_runs": [failed]}, "truncated": True}, False, "CI failed"),
            ({"data": {"check_runs": [failed]}, "truncated": True}, True, "CI failed"),
            (
                {"data": {"check_runs": [failed]}, "error": "incomplete"},
                False,
                "CI failed",
            ),
            ({"data": None, "error": "unavailable"}, True, "Changes requested"),
            ({**evidence(), "truncated": True}, True, "Changes requested"),
            ({**evidence(), "truncated": True}, False, None),
        ):
            with self.subTest(source=source, changes=changes):
                snap["checks"]["9"] = source
                pr["changes_requested"] = changes
                result = project(snap)
                self.assertEqual(result["items"][0]["stage"], "validate")
                self.assertFalse(result["pending"])
                self.assertEqual(
                    result["load_error"],
                    bool(source.get("error")) or not source["data"],
                )
                self.assertEqual(
                    [a["action"] for a in result["attention"]],
                    [action] if action else [],
                )
                if action == "CI failed":
                    self.assertEqual(result["attention"][0]["check"], 42)
                    if changes:
                        self.assertEqual(
                            result["attention"][0]["reason"], "Changes requested"
                        )

    def test_missing_checks_or_untrusted_gate_never_clear_work(self):
        pr = {"draft": False}
        checks = evidence()
        self.assertEqual(pr_state(pr, {**checks, "truncated": True})[0], "validate")
        checks["data"]["check_runs"].pop()
        self.assertEqual(pr_state(pr, checks)[0], "validate")
        checks = evidence()
        for check in checks["data"]["check_runs"]:
            check.pop("validation_outcome", None)
            check["conclusion"] = "success"
        self.assertEqual(pr_state(pr, checks)[0], "validate")

    def test_unknown_reviews_are_not_reported_ready_to_ship(self):
        snap = fixture()
        snap["pulls"]["data"] = [
            {"number": 9, "issue_numbers": [7], "draft": False, "review_unknown": True}
        ]
        checks = evidence()
        checks["data"]["check_runs"].append(
            {"name": "factory-review", "status": "in_progress", "conclusion": None}
        )
        snap["checks"]["9"] = checks
        result = project(snap)
        self.assertEqual(result["pending"], [])
        self.assertEqual(result["items"][0]["status"], "Review status unknown")
        self.assertTrue(result["load_error"])
        checks["data"]["check_runs"][-1].update(
            status="completed", conclusion="failure"
        )
        self.assertEqual(
            pr_state(snap["pulls"]["data"][0], checks),
            ("validate", "Review status unknown", None),
        )
        snap["pulls"]["data"][0]["review_unknown"] = False
        self.assertEqual(pr_state(snap["pulls"]["data"][0], checks)[0], "delivery")

    def test_unavailable_review_reads_keep_their_status_unknown(self):
        github = Mock()
        pr = {"number": 9, "draft": False, "user": {"id": 1}}
        for reviews, expected in (
            ({"data": None, "error": "timeout"}, "Review status unknown"),
            ({"data": [], "truncated": True}, "Review status unknown"),
            ({"data": [], "error": "incomplete"}, "Review status unknown"),
            ({"data": []}, "Awaiting merge"),
        ):
            with self.subTest(reviews=reviews):
                github.get.side_effect = lambda path: (
                    reviews if "/reviews?" in path else {"data": []}
                )
                state = pr_state({**pr, **review_status(github, pr)}, evidence())
                self.assertEqual(state[1], expected)
        github.get.side_effect = lambda path: (
            {
                "data": [
                    {
                        "user": {"id": 2, "type": "User"},
                        "state": "CHANGES_REQUESTED",
                    }
                ],
                "truncated": True,
            }
            if "/reviews?" in path
            else {"data": []}
        )
        self.assertEqual(
            pr_state({**pr, **review_status(github, pr)}, evidence())[1],
            "Changes requested",
        )

    def test_optional_copilot_review_does_not_block_merge_readiness(self):
        checks = evidence()
        review = {
            "name": "copilot-pull-request-reviewer",
            "status": "in_progress",
            "conclusion": None,
            "optional_review": True,
        }
        checks["data"]["check_runs"].append(review)
        self.assertEqual(pr_state({"draft": False}, checks)[0], "delivery")
        review.update(status="completed", conclusion="failure")
        self.assertEqual(pr_state({"draft": False}, checks)[0], "delivery")
        review.pop("optional_review")
        self.assertEqual(pr_state({"draft": False}, checks)[0], "validate")
        review["provenance_unknown"] = True
        self.assertEqual(
            pr_state({"draft": False}, checks), ("validate", "Checks unknown", None)
        )
        review.update(status="completed", conclusion="success")
        self.assertEqual(pr_state({"draft": False}, checks)[0], "delivery")

    def test_attention_remains_partial_with_known_and_unknown_failures(self):
        snap = fixture()
        checks = evidence()
        checks["data"]["check_runs"].extend(
            [
                {"name": "other", "status": "completed", "conclusion": "failure"},
                {
                    "name": "evaluate",
                    "status": "completed",
                    "conclusion": "failure",
                    "provenance_unknown": True,
                },
            ]
        )
        snap["checks"]["9"] = checks
        snap["pulls"]["data"] = [{"number": 9, "issue_numbers": [7], "draft": False}]
        result = project(snap)
        self.assertTrue(result["load_error"])
        self.assertEqual(result["attention"][0]["action"], "CI failed")

    def test_issue_needs_every_pr_and_component_with_a_known_first_ready(self):
        snap = fixture()
        first = {
            "issues": [7, 8],
            "pr": 1,
            "sha": "a" * 40,
            "merged": NOW - 800,
            "complete": True,
            "parts": {"app": {"at": NOW - 400}, "dashboard": {"at": NOW - 300}},
        }
        second = {
            "issues": [7],
            "pr": 2,
            "sha": "b" * 40,
            "merged": NOW - 200,
            "complete": True,
            "parts": {"relay": None},
        }
        history = {
            "cutover": NOW - 8 * DAY,
            "issues": {"7": {"first": NOW - 1000, "ready": NOW - 900}},
            "merges": [second, first],
        }
        pending = project(snap, history)
        self.assertEqual(pending["pending"][0]["issue"], 7)
        self.assertEqual(
            [(item["number"], item["status"]) for item in pending["items"]],
            [(7, "Awaiting deployment")],
        )
        self.assertIsNone(pending["median"])
        second["parts"]["relay"] = {"at": NOW - 100}
        result = project(snap, history)
        self.assertEqual(result["median"], 900)
        self.assertEqual(len(result["cycles"]), 1)
        self.assertFalse(result["items"])
        self.assertEqual(project(snap, {**history, "partial": True})["median"], 900)
        history["cutover"] = NOW - 950
        self.assertIsNone(project(snap, history)["median"])

    def test_retired_unresolved_relay_does_not_block_or_invent_a_delivery(self):
        history = {
            "cutover": NOW - 8 * DAY,
            "issues": {"7": {"first": NOW - 1000}},
            "merges": [
                {
                    "issues": [7],
                    "pr": 1,
                    "merged": NOW - 500,
                    "complete": True,
                    "parts": {"app": {"at": NOW - 200}},
                    "retired_parts": {"relay": None},
                }
            ],
        }
        result = project(fixture(), history)
        self.assertFalse(result["pending"])
        self.assertFalse(result["cycles"])
        self.assertIsNone(result["median"])

    def test_usage_includes_only_covered_attempts_in_the_reporting_window(self):
        usage = {
            "aic": 2.5,
            "input_tokens": 50,
            "output_tokens": 20,
            "workflow": "worker",
        }
        rows = [
            {"at": NOW - 10, "usage": usage, "issue": 7},
            {"at": NOW - 30},
            {"at": NOW - DAY, "usage": usage},
        ]
        result = usage_window({"runs": rows, "cutover": NOW - 2 * DAY}, NOW)
        self.assertEqual(result["aic"], 2.5)
        self.assertEqual(result["runs"][0]["issue"], 7)
        self.assertEqual(result["by_workflow"][0]["input_tokens"], 50)
        self.assertTrue(result["incomplete"])
        rows[1]["usage_error"] = "Could not load agent usage data."
        result = usage_window({"runs": rows, "cutover": NOW - 2 * DAY}, NOW)
        self.assertEqual(result["error"], "Could not load agent usage data.")

    def test_reopened_work_stays_active_until_the_new_merge_is_delivered(self):
        snap = fixture()
        first = {
            "issues": [7],
            "pr": 8,
            "merged": NOW - 600,
            "complete": True,
            "parts": {"app": None},
        }
        info = {"first": NOW - 900, "ready": NOW - 900, "reopened": NOW - 400}
        history = {"cutover": NOW - 8 * DAY, "issues": {"7": info}, "merges": [first]}
        waiting = project(snap, history)
        self.assertEqual(waiting["pending"], [{"issue": 7, "prs": [8]}])
        self.assertEqual(waiting["items"][0]["stage"], "triage")
        self.assertEqual(waiting["items"][0]["since"], NOW - 400)

        snap["admitted"] = [
            {
                "issue": 7,
                "id": 42,
                "attempt": 1,
                "at": NOW - 350,
                "state": "in_progress",
            }
        ]
        self.assertEqual(project(snap, history)["items"][0]["stage"], "build")
        first["parts"]["app"] = {"at": NOW - 300}
        for reentry in ({"reopened": NOW - 400}, {"ready": NOW - 400}, {}):
            with self.subTest(reentry=reentry):
                history["issues"]["7"] = {"first": NOW - 900, **reentry}
                active = project(snap, history)
                self.assertEqual(active["items"][0]["stage"], "build")
                self.assertFalse(active["cycles"])
                self.assertIsNone(active["median"])

        snap["admitted"] = []
        history["issues"]["7"] = info
        self.assertFalse(project(snap, history)["cycles"])
        history["merges"].append(
            {**first, "pr": 9, "merged": NOW - 200, "parts": {"app": {"at": NOW - 50}}}
        )
        delivered = project(snap, history)
        self.assertFalse(delivered["items"])
        self.assertEqual(delivered["median"], 850)
        self.assertEqual(delivered["cycles"][0]["prs"], [8, 9])

    def test_live_reopen_or_label_change_awaits_issue_sync_without_hiding_other_cycles(
        self,
    ):
        snap = fixture()
        issue = snap["issues"]["data"][0]
        history = {
            "cutover": NOW - 8 * DAY,
            "issues": {"8": {"first": NOW - 800}},
            "merges": [
                {
                    "pr": 9,
                    "issues": [7, 8],
                    "merged": NOW - 600,
                    "complete": True,
                    "parts": {"app": {"at": NOW - 300}},
                }
            ],
        }
        for stored, stage in (
            ({"closed": NOW - 600, "ready": None}, "backlog"),
            ({"closed": NOW - 600, "ready": NOW - 900}, "triage"),
            ({"ready": NOW - 900}, "backlog"),
            ({"first": None, "ready": NOW - 900}, "backlog"),
            ({"ready": None, "backlog": NOW - 700}, "triage"),
        ):
            with self.subTest(stored=stored, stage=stage):
                issue["labels"] = (
                    [] if stage == "backlog" else [{"name": "factory:ready"}]
                )
                history["issues"]["7"] = {"first": NOW - 900, **stored}
                result = project(snap, history)
                self.assertEqual(
                    [(i["number"], i["stage"], i["since"]) for i in result["items"]],
                    [(7, stage, None)],
                )
                self.assertEqual([c["issue"] for c in result["cycles"]], [8])
                self.assertEqual(result["median"], 500)
                self.assertTrue(result["cycle_partial"])

        issue["labels"] = []
        history["issues"]["7"] = {"first": NOW - 900, "closed": NOW - 600}
        history["merges"][0]["parts"]["app"] = None
        awaiting = project(snap, history)
        issue = next(item for item in awaiting["items"] if item["number"] == 7)
        self.assertEqual(issue["stage"], "backlog")
        self.assertIn({"issue": 7, "prs": [9]}, awaiting["pending"])

    def test_open_rework_does_not_hide_or_replace_a_pending_rollout(self):
        snap = fixture()
        history = {
            "cutover": NOW - 8 * DAY,
            "issues": {"7": {"first": NOW - 900}},
            "merges": [
                {
                    "pr": 8,
                    "issues": [7],
                    "merged": NOW - 600,
                    "complete": True,
                    "parts": {"app": None},
                },
                {
                    "pr": 6,
                    "issues": [7],
                    "merged": NOW - 700,
                    "complete": True,
                    "parts": {"relay": {"at": NOW - 400}},
                },
            ],
        }
        pr = {"number": 9, "issue_numbers": [7], "draft": True}
        snap["pulls"]["data"] = [pr]
        checks = evidence()
        snap["checks"]["9"] = checks
        validating = project(snap, history)
        self.assertEqual(validating["items"][0]["stage"], "validate")
        self.assertEqual(validating["pending"], [{"issue": 7, "prs": [8]}])
        pr["draft"] = False
        gate = next(
            c
            for c in checks["data"]["check_runs"]
            if c["name"] == "factory-pr-integrity-gate"
        )
        gate.update(validation_outcome="accepted", conclusion="success")
        self.assertEqual(
            project(snap, history)["pending"], [{"issue": 7, "prs": [8, 9]}]
        )
        history["merges"][0]["parts"]["app"] = {"at": NOW - 50}
        result = project(snap, history)
        self.assertEqual(result["pending"], [{"issue": 7, "prs": [9]}])
        self.assertIsNone(result["median"])

    def test_ready_pr_stays_pending_while_a_sibling_needs_validation_or_approval(self):
        snap = fixture()
        ready = {"number": 9, "issue_numbers": [7], "draft": False}
        sibling = {"number": 10, "issue_numbers": [7], "draft": True}
        snap["checks"] = {"9": evidence(), "10": evidence()}
        gate = next(
            c
            for c in snap["checks"]["9"]["data"]["check_runs"]
            if c["name"] == "factory-pr-integrity-gate"
        )
        gate.update(validation_outcome="accepted", conclusion="success")
        history = {
            "cutover": NOW - 8 * DAY,
            "merges": [
                {
                    "pr": 8,
                    "issues": [7],
                    "merged": NOW - 600,
                    "complete": True,
                    "parts": {"app": None},
                }
            ],
        }
        for draft, stage in ((True, "validate"), (False, "approve")):
            sibling["draft"] = draft
            sibling["review_required"] = not draft
            for order in ([ready, sibling], [sibling, ready]):
                with self.subTest(stage=stage, first=order[0]["number"]):
                    snap["pulls"]["data"] = order
                    result = project(snap, history)
                    expected = {8, 9, 10} if not draft else {8, 9}
                    self.assertEqual(set(result["pending"][0]["prs"]), expected)
                    self.assertEqual(
                        [(i["stage"], i["pr"]) for i in result["items"]], [(stage, 10)]
                    )
                    self.assertCountEqual(result["items"][0]["prs"], [9, 10])
                    self.assertIsNone(result["median"])

    def test_verified_noop_clears_only_its_component_without_counting_as_deployment(
        self,
    ):
        parts = {"app": {"at": NOW - 100, "unchanged": True}}
        history = {
            "cutover": NOW - 8 * DAY,
            "issues": {"7": {"first": NOW - 900}},
            "merges": [
                {
                    "pr": 8,
                    "issues": [7],
                    "merged": NOW - 600,
                    "complete": True,
                    "parts": parts,
                }
            ],
        }
        result = project(fixture(), history)
        self.assertFalse(result["pending"])
        self.assertIsNone(result["median"])
        parts["dashboard"] = None
        self.assertEqual(
            project(fixture(), history)["pending"], [{"issue": 7, "prs": [8]}]
        )
        parts["dashboard"] = {"at": NOW - 300}
        result = project(fixture(), history)
        self.assertEqual(result["median"], 600)
        self.assertEqual(result["cycles"][0]["releases"], [parts["dashboard"]])
        # A valid deployment cannot cover an invalid receipt for another component.
        for invalid in (None, NOW - 601, NOW + 1):
            with self.subTest(receipt_at=invalid):
                parts["app"]["at"] = invalid
                result = project(fixture(), history)
                self.assertEqual(result["pending"], [{"issue": 7, "prs": [8]}])
                self.assertIsNone(result["median"])

    def test_startup_failure_is_a_worker_handoff(self):
        history = {
            "cutover": NOW - DAY,
            "runs": [
                {
                    "id": 11,
                    "attempt": 1,
                    "issue": 7,
                    "state": "startup_failure",
                    "at": NOW - 90,
                    "end": NOW - 60,
                }
            ],
        }
        result = project(fixture(), history)
        self.assertEqual(result["items"][0]["status"], "Worker failed to start")
        self.assertEqual(result["attention"][0]["run"], 11)

    def test_collector_lag_does_not_complete_an_issue_when_a_linked_pr_leaves_open_list(
        self,
    ):
        snap = fixture()
        history = {
            "cutover": NOW - 8 * DAY,
            "issues": {"7": {"first": NOW - 900}, "8": {"first": NOW - 800}},
            "merges": [
                {
                    "pr": 10,
                    "issues": [7, 8],
                    "merged": NOW - 600,
                    "complete": True,
                    "parts": {"app": {"at": NOW - 300}},
                }
            ],
            "pulls": {"11": {"pr": 11, "issues": [7], "open": True}},
        }
        result = project(snap, history)
        self.assertEqual([cycle["issue"] for cycle in result["cycles"]], [8])
        self.assertEqual(result["median"], 500)
        self.assertTrue(result["cycle_partial"])
        self.assertFalse(result["pending"])

        history["pulls"]["11"].update(open=False, closed=NOW - 100)
        history["merges"].append(
            {
                "pr": 11,
                "issues": [7],
                "merged": NOW - 100,
                "complete": True,
                "parts": {"relay": None},
            }
        )
        waiting = project(snap, history)
        self.assertEqual(waiting["pending"], [{"issue": 7, "prs": [11]}])
        self.assertEqual(waiting["median"], 500)
        history["merges"][1]["parts"]["relay"] = {"at": NOW - 50}
        self.assertEqual(project(snap, history)["median"], 675)

    def test_shipping_readiness_does_not_require_the_issue_to_still_be_open(self):
        snap = fixture()
        snap["pulls"]["data"] = [
            {
                "number": 9,
                "issue_numbers": [7, 8],
                "draft": False,
                "review_required": True,
            }
        ]
        checks = evidence()
        snap["checks"]["9"] = checks
        self.assertEqual({a["issue"] for a in project(snap)["attention"]}, {7, 8})
        gate = next(
            c
            for c in checks["data"]["check_runs"]
            if c["name"] == "factory-pr-integrity-gate"
        )
        gate.update(validation_outcome="accepted", conclusion="success")
        snap["pulls"]["data"][0]["review_required"] = False
        result = project(snap)
        self.assertEqual(
            result["pending"], [{"issue": 7, "prs": [9]}, {"issue": 8, "prs": [9]}]
        )
        self.assertEqual(
            [(item["number"], item["status"]) for item in result["items"]],
            [(7, "Awaiting merge"), (8, "Awaiting merge")],
        )

    def test_closed_issue_remains_in_finalize_until_verified_deployment(self):
        snap = fixture()
        snap["issues"]["data"] = []
        merge = {
            "issues": [7],
            "pr": 9,
            "merged": NOW - 600,
            "complete": True,
            "parts": {"app": None},
        }
        history = {"cutover": NOW - DAY, "merges": [merge]}
        item = project(snap, history)["items"][0]
        self.assertEqual(
            (item["stage"], item["status"]), ("approve", "Awaiting deployment")
        )
        self.assertEqual(item["since"], NOW - 600)
        self.assertEqual(item["title"], "Issue #7")
        merge["parts"]["app"] = {"at": NOW - 300}
        self.assertFalse(project(snap, history)["items"])

    def test_worker_timeout_is_actionable_before_and_after_reconciliation(self):
        snap = fixture()
        worker = {
            "id": 11,
            "attempt": 1,
            "issue": 7,
            "state": "in_progress",
            "at": NOW - 900,
        }
        history = {"cutover": NOW - DAY, "runs": [worker]}
        live = {
            "id": 11,
            "run_attempt": 1,
            "status": "completed",
            "conclusion": "timed_out",
            "updated_at": "2024-12-31T23:59:00Z",
        }
        snap["runs"] = {"data": {"workflow_runs": [live]}}
        for state in ("in_progress", "timed_out"):
            if state == "timed_out":
                worker.update(state=state, end=NOW - 60)
                snap.pop("runs")
            with self.subTest(state=state):
                result = project(snap, history)
                issue = result["items"][0]
                self.assertEqual(
                    (issue["stage"], issue["status"], issue["since"]),
                    ("triage", "Worker timed out", NOW - 60),
                )
                self.assertEqual(
                    result["attention"],
                    [{"issue": 7, "run": 11, "action": "Worker timed out"}],
                )
        live.update(run_attempt=2, status="queued", conclusion=None)
        snap["runs"] = {"data": {"workflow_runs": [live]}}
        self.assertFalse(project(snap, history)["attention"])

    def test_unlinked_open_pr_does_not_hide_known_cycles(self):
        snap = fixture()
        snap["pulls"]["data"] = [{"number": 9, "issue_numbers": []}]
        history = {
            "cutover": NOW - 8 * DAY,
            "issues": {"7": {"first": NOW - 900}},
            "merges": [
                {
                    "issues": [7],
                    "pr": 8,
                    "merged": NOW - 600,
                    "complete": True,
                    "parts": {"app": {"at": NOW - 300}},
                }
            ],
        }
        result = project(snap, history)
        self.assertEqual(result["median"], 600)
        snap["pulls"]["data"][0]["issue_numbers"] = [10]
        self.assertEqual(project(snap, history)["median"], 600)

    def test_incomplete_attention_sources_do_not_hide_otherwise_valid_metrics(self):
        snap = fixture()
        pr = {"number": 9, "issue_numbers": [7], "draft": False}
        snap["pulls"]["data"] = [pr]
        self.assertTrue(project(snap)["load_error"])
        snap["checks"]["9"] = evidence()
        self.assertFalse(project(snap)["load_error"])
        self.assertTrue(project({**snap, "admission_incomplete": True})["load_error"])
        history = {"cutover": NOW - 7 * 86400, "checked": NOW, "runs": []}
        run = {"id": 1, "attempt": 1, "at": NOW - 300}
        history["runs"] = [{**run, "admission_pending": True}]
        self.assertTrue(project(snap, history)["load_error"])
        # A usage failure outside the 24h usage window must not stick.
        history["runs"] = [{**run, "usage_error": True}]
        current = {**snap}
        project(current, history)
        self.assertIn("error", current["ai_usage"])
        history["runs"] = [{**run, "at": NOW - 2 * 86400, "usage_error": True}]
        self.assertFalse(project(current, history)["load_error"])
        self.assertNotIn("error", current["ai_usage"])
        pr["review_unknown"] = True
        result = project(snap)
        self.assertTrue(result["load_error"])
        self.assertFalse(result["partial"])

    def test_admission_is_attempt_bound_and_unambiguous(self):
        github = Mock()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr(
                "admission.json", json.dumps({"issue": 7, "run": 100, "attempt": 2})
            )
        github.download_artifact.return_value = {"data": buf.getvalue()}
        items = [{"id": 8, "name": "factory-admission-2"}]
        run = {"id": 100, "run_attempt": 2}
        self.assertEqual(admission(github, run, items, 10), 7)
        self.assertIsNone(admission(github, run, items * 2, 10))
        self.assertIsNone(admission(github, {**run, "id": 99}, items, 10))

    def test_github_pagination_preserves_incomplete_coverage_without_mutating_cache(
        self,
    ):
        github = Mock()
        first = {"data": list(range(100)), "truncated": True}
        github.get.side_effect = [
            first,
            {"data": [100], "truncated": False},
            first,
            {"error": "failure", "data": None},
        ]
        self.assertEqual(len(pages(github, "/issues?per_page=100")["data"]), 101)
        failed = pages(github, "/issues?per_page=100")
        self.assertTrue(failed["truncated"])
        self.assertEqual(failed["error"], "failure")
        self.assertEqual(len(failed["data"]), 100)
        self.assertEqual(len(first["data"]), 100)
        self.assertNotIn("error", first)
