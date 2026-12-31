import json
import unittest
from unittest.mock import Mock

from azure.core.exceptions import ResourceNotFoundError
from collect_lineage import iso
from lineage import DAY, REPO
from security_lineage import (
    BOT_ID,
    MAIN,
    DeploymentBusy,
    Security,
    SecurityLimit,
    StaleSecurityWriter,
    decode_group,
    public_issue,
)
from test_collect_lineage import Table

NOW = 1_735_689_600
HEAD = "a" * 40
MERGE = "b" * 40
KEY = "1" * 32


def group(**overrides):
    row = {
        "RowKey": KEY,
        "payload": json.dumps(
            {
                "template": "frontend-npm",
                "package": "fixture-package",
                "version": "1.2.3",
                "alerts": [["dependabot", 2]],
                "publish": True,
                **overrides,
            }
        ),
    }
    return decode_group(row)


class SecurityTests(unittest.TestCase):
    def setUp(self):
        self.collector = Mock(now=NOW, workflow_sha=MERGE)
        self.collector.rows.return_value = []
        self.security = Security(self.collector, Mock())

    def test_both_sources_count_unmapped_open_alerts_after_grace(self):
        self.security.open_alerts = Mock(
            return_value={
                ("codeql", 2): NOW - DAY,
                ("dependabot", 2): NOW - DAY,
                ("dependabot", 3): NOW - DAY + 1,
            }
        )
        self.security.get = Mock(
            return_value={"state": "open", "labels": [{"name": "security"}]}
        )
        bindings = [(None, group(issue=8, pulls={"9": HEAD}))]
        self.assertEqual(self.security.bindings(bindings), {9: [(8, HEAD)]})
        projection, decisions = self.security.decisions(bindings)
        self.assertEqual(projection, {"checked": NOW, "untracked": 1})
        self.assertEqual(decisions, [])
        self.security.get.return_value["state"] = "closed"
        self.assertEqual(self.security.decisions(bindings)[0]["untracked"], 2)

    def test_codeql_intake_requests_only_codeql_and_excludes_other_sarif_tools(self):
        first = {"number": 1, "created_at": iso(NOW - DAY), "state": "open"}
        self.security.pages = Mock(
            side_effect=[
                [
                    {**first, "tool": {"name": "CodeQL"}},
                    {**first, "number": 2, "tool": {"name": "Other scanner"}},
                ],
                [],
            ]
        )
        self.assertEqual(self.security.open_alerts(), {("codeql", 1): NOW - DAY})
        self.assertEqual(
            self.security.pages.call_args_list[0].args[0],
            "/code-scanning/alerts?state=open&ref=refs%2Fheads%2Fmain&tool_name=CodeQL",
        )
        self.assertNotIn(("codeql", 2), self.security.signatures)

    def test_invalid_private_shapes_fall_back(self):
        with self.assertRaises(ValueError):
            decode_group({"RowKey": KEY, "payload": "[]"})
        for pulls in (None, [], "bad"):
            with self.assertRaises(ValueError):
                group(pulls=pulls)

    def test_verification_error_keeps_known_count_and_independent_intake(self):
        alerts = {("codeql", 1): NOW - DAY, ("dependabot", 2): NOW - DAY}
        mapped = group(issue=8, alerts=[["codeql", 3]])
        self.security.get = Mock(
            return_value={"state": "open", "labels": [{"name": "security"}]}
        )
        self.security.verified = Mock(
            side_effect=ValueError("verification unavailable")
        )
        entries = [(None, mapped), (None, group())]
        projection, decisions = self.security.decisions(entries, alerts=alerts)
        self.assertEqual(projection, {"checked": NOW, "untracked": 2, "error": True})
        self.assertEqual([action for action, *_ in decisions], ["create"])
        self.security.verified.reset_mock()
        projection, decisions = self.security.decisions(
            entries, alerts=alerts, verify=False
        )
        self.security.verified.assert_not_called()
        self.assertNotIn("error", projection)

    def test_recovery_batch_does_not_consume_create_or_close_quota(self):
        row = Mock(metadata={"etag": "matched"})
        self.security.table.get_entity.return_value = row
        self.security.recovery_cursor = Mock(return_value="")
        self.security.get = Mock(return_value={"commit": {"sha": MERGE}})
        self.security.groups = Mock(return_value=[])
        self.security.decisions = Mock(
            return_value=(
                {},
                [
                    *(("recover", row, group(reserved=True)) for _ in range(6)),
                    ("create", row, group()),
                    ("close", row, group(issue=8)),
                ],
            )
        )
        self.security.publish = Mock()
        self.security.close_issue = Mock()
        self.security.write(True, True)
        self.assertEqual(self.security.publish.call_count, 6)
        self.security.close_issue.assert_called_once()

    def test_preview_uses_the_same_caps_and_order_as_writer(self):
        self.security.recovery_cursor = Mock(return_value="")
        decisions = [
            *(("create", None, group()) for _ in range(21)),
            ("close", None, group(issue=8)),
            ("recover", None, group(reserved=True)),
        ]
        self.security.preview(decisions)
        payload = self.security.table.upsert_entity.call_args.args[0]["payload"]
        self.assertEqual(
            [entry["action"] for entry in json.loads(payload)],
            ["recover", *(["create"] * 5), "close"],
        )

    def test_stale_approvals_do_not_take_preview_or_writer_slots(self):
        row = Mock(metadata={"etag": "matched"})
        groups = [
            (
                row,
                {
                    **group(
                        template="maintainer-hardening",
                        alerts=[["codeql", number]],
                        rule_generated=True,
                    ),
                    "key": f"{number:032x}",
                },
            )
            for number in range(1, 8)
        ]
        valid = groups[-1][1]
        alerts = {("codeql", number): NOW for number in range(1, 8)}
        self.security.signatures = {
            alert: ("rule", f"file-{alert[1]}") for alert in alerts
        }
        # The first three approvals are gone; the next three no longer match.
        self.security.table.query_entities.return_value = [
            {
                "RowKey": item["key"],
                "payload": json.dumps(
                    {
                        "source": "codeql",
                        "template": "maintainer-hardening",
                        "match": [
                            "rule",
                            f"file-{number}" if item == valid else "old-file",
                        ],
                    }
                ),
            }
            for number, (_, item) in enumerate(groups, 1)
            if number > 3
        ]
        _, decisions = self.security.decisions(groups, alerts=alerts)
        self.security.preview(decisions)
        payload = self.security.table.upsert_entity.call_args.args[0]["payload"]
        self.assertEqual(
            [(item["action"], item["group"]) for item in json.loads(payload)],
            [("create", valid["key"])],
        )
        self.security.groups = Mock(return_value=groups)
        self.security.open_alerts = Mock(return_value=alerts)
        self.security.get = Mock(return_value={"commit": {"sha": MERGE}})
        self.security.table.get_entity.return_value = row
        self.security.publish = Mock()
        self.security.write(True, False)
        self.security.publish.assert_called_once_with(row, valid)

    def test_recovery_rotates_past_unresolved_reservations_across_runs(self):
        row = Mock(metadata={"etag": "matched"})
        cursor = {}

        def get_entity(partition, key):
            if partition == "groups":
                return row
            if key not in cursor:
                raise ResourceNotFoundError("missing cursor")
            return cursor[key]

        def upsert(entity, *, mode):
            cursor[entity["RowKey"]] = entity

        self.security.table.get_entity.side_effect = get_entity
        self.security.table.upsert_entity.side_effect = upsert
        self.security.get = Mock(return_value={"commit": {"sha": MERGE}})
        self.security.groups = Mock(return_value=[])
        keys = [f"{number:032x}" for number in range(1, 8)]
        entries = [
            ("recover", row, {**group(reserved=True), "key": key}) for key in keys
        ]
        self.security.decisions = Mock(return_value=({}, entries))
        recovered = entries[5][2]
        self.security.pages = Mock(
            return_value=[
                {
                    "number": 123,
                    "user": {"id": BOT_ID},
                    "body": public_issue(recovered)["body"],
                }
            ]
        )
        self.security.save_group = Mock()
        self.security.mutate = Mock()
        self.security.write(True, False)
        self.assertEqual(self.security.pages.call_count, 5)
        self.security.save_group.assert_not_called()

        self.security.preview(entries)
        expected = keys[5:] + keys[:3]
        self.assertEqual(
            [entry["group"] for entry in json.loads(cursor["preview"]["payload"])],
            expected,
        )
        self.security.pages.reset_mock()
        self.security.write(True, False)
        self.assertEqual(self.security.pages.call_count, 5)
        self.assertEqual(cursor["recovery"]["cursor"], expected[-1])
        self.security.save_group.assert_called_once_with(
            row, {**recovered, "issue": 123}
        )
        self.security.mutate.assert_not_called()

    def test_writer_reports_verification_failures_after_processing_other_actions(self):
        row = Mock(metadata={"etag": "matched"})
        self.security.table.get_entity.return_value = row
        self.security.get = Mock(return_value={"commit": {"sha": MERGE}})
        self.security.groups = Mock(return_value=[])
        self.security.decisions = Mock(
            side_effect=[
                ({}, [("create", row, group())]),
                ({"error": True}, [("close", row, group(issue=8))]),
            ]
        )
        self.security.publish = Mock()
        self.security.close_issue = Mock()
        with self.assertRaisesRegex(ValueError, "Some security issue decisions"):
            self.security.write(True, True)
        self.security.publish.assert_called_once()
        self.security.close_issue.assert_called_once()

    def test_maintainer_related_pulls_bind_their_current_head(self):
        def pull(number, body="Related to #8", login="maintainer", **overrides):
            return {
                "base": {"repo": {"full_name": REPO}, "ref": "main"},
                "head": {"sha": f"{number:x}" * 40, "repo": {"full_name": REPO}},
                "state": "closed",
                "merged": True,
                "body": body,
                "user": {"login": login, "type": "User"},
                **overrides,
            }

        def reference(number, repo=REPO, pull_request=True):
            source = {"number": number, "repository": {"full_name": repo}}
            if pull_request:
                source["pull_request"] = {"url": "fixture"}
            return {"event": "cross-referenced", "source": {"issue": source}}

        values = {
            "/pulls/1": pull(1, body="Context\n\nrelated to #8."),
            "/pulls/2": pull(2, state="open", merged=False),
            "/pulls/3": pull(3, login="writer"),
            "/pulls/4": pull(4, body="Related to #80"),
            "/pulls/5": pull(5, body="Fixes #8"),
            "/pulls/6": pull(6, merged=False),
            "/pulls/7": pull(7, head={"sha": HEAD, "repo": {"full_name": "a/b"}}),
            "/pulls/9": pull(9, user={"login": "copilot-swe-agent", "type": "Bot"}),
            "/pulls/10": pull(10, base={"repo": {"full_name": REPO}, "ref": "dev"}),
            "/issues/8": {"state": "open", "labels": [{"name": "security"}]},
            "/issues/13": {"state": "closed", "labels": [{"name": "security"}]},
            "/issues/14": {"state": "open", "labels": []},
            "/collaborators/maintainer/permission": {"role_name": "maintain"},
            "/collaborators/writer/permission": {"role_name": "write"},
        }
        timeline = [reference(n) for n in (1, 2, 3, 4, 5, 6, 7, 9, 10, 1)]
        timeline += [reference(11, pull_request=False), reference(12, repo="a/b")]
        timeline.append({"event": "commented"})
        self.security.get = Mock(side_effect=values.__getitem__)
        self.security.pages = Mock(return_value=timeline)
        reviewed = group(issue=8, pulls={"2": HEAD})
        closed = group(issue=12, closed_at=NOW)
        obsolete = [group(issue=13, pulls={"3": HEAD}), group(issue=14)]
        linked = self.security.link_maintainer_pulls(
            [("row", reviewed), ("closed", closed), ("unpublished", group())]
            + [("obsolete", entry) for entry in obsolete]
        )
        self.assertEqual(
            linked[0], ("row", {**reviewed, "pulls": {"1": "1" * 40, "2": HEAD}})
        )
        self.assertEqual(
            linked[1:],
            [("closed", closed), ("unpublished", group())]
            + [("obsolete", entry) for entry in obsolete],
        )
        self.security.pages.assert_called_once_with("/issues/8/timeline")
        permission_reads = [
            call.args[0]
            for call in self.security.get.call_args_list
            if call.args[0].startswith("/collaborators/")
        ]
        self.assertEqual(sorted(permission_reads), sorted(set(permission_reads)))
        self.assertEqual(
            self.security.bindings(linked),
            {1: [(8, "1" * 40)], 2: [(8, HEAD)], 3: [(13, HEAD)]},
        )
        self.assertFalse(self.security.maintainer_links_changed(linked[0][1]))
        values["/pulls/3"]["user"]["login"] = "maintainer"
        self.assertTrue(self.security.maintainer_links_changed(linked[0][1]))
        values["/pulls/3"]["user"]["login"] = "writer"
        values["/pulls/1"]["head"]["sha"] = MERGE
        self.assertTrue(self.security.maintainer_links_changed(linked[0][1]))
        values["/pulls/1"]["head"]["sha"] = "1" * 40
        self.security.related_pulls.clear()
        self.security.pages.reset_mock()
        self.security.pages.return_value = [reference(n) for n in range(1, 13)]
        with self.assertRaisesRegex(ValueError, "Too many related PRs"):
            self.security.link_maintainer_pulls([("row", reviewed)])

    def test_writer_links_maintainer_pulls_only_for_closure(self):
        row = Mock(metadata={"etag": "matched"})
        self.security.get = Mock(return_value={"commit": {"sha": MERGE}})
        self.security.groups = Mock(return_value=[(row, group(issue=8))])
        self.security.link_maintainer_pulls = Mock(return_value=[])
        self.security.decisions = Mock(return_value=({}, []))
        self.security.write(True, False)
        self.security.link_maintainer_pulls.assert_not_called()
        self.security.write(False, True)
        self.security.link_maintainer_pulls.assert_called_once_with(
            [(row, group(issue=8))]
        )
        self.security.decisions.assert_called_with(
            [], verify=True, plan_publication=False
        )

    def test_codeql_fix_uses_a_later_clean_analysis_preferring_the_serving_revision(
        self,
    ):
        # GitHub keeps the last commit where the alert was seen in the instance.
        seen, newer = "c" * 40, "d" * 40
        merged_at, fixed_at = NOW - 300, NOW - 240
        entry = group(issue=8, pulls={"9": HEAD}, alerts=[["codeql", 2]])
        merges = {
            9: {
                "issues": [8],
                "sha": MERGE,
                "merged": merged_at,
                "complete": True,
                "parts": {"dashboard": {"at": NOW - 200}},
            }
        }
        job = {
            "ref": MAIN,
            "analysis_key": "dynamic/github-code-scanning/codeql:analyze",
            "category": "/language:javascript-typescript",
        }

        def analysis(commit, at, **overrides):
            return {
                **job,
                "commit_sha": commit,
                "created_at": iso(at),
                "error": "",
                "tool": {"name": "CodeQL"},
                **overrides,
            }

        listing = [
            analysis(newer, NOW - 60),
            analysis(newer, NOW - 60, category="/language:python"),
            analysis(MERGE, fixed_at),
            analysis(seen, merged_at - 600),
        ]
        values = {
            "/branches/main": {"commit": {"sha": newer}},
            "/pulls/9": {
                "base": {"repo": {"full_name": REPO}, "ref": "main"},
                "head": {"sha": HEAD},
                "merged": True,
                "merge_commit_sha": MERGE,
            },
            "/code-scanning/alerts/2?ref=refs%2Fheads%2Fmain": {
                "number": 2,
                "state": "fixed",
                "fixed_at": iso(fixed_at),
                "tool": {"name": "CodeQL"},
                "most_recent_instance": {**job, "commit_sha": seen, "state": "fixed"},
            },
            f"/compare/{MERGE}...{newer}?per_page=1": {"status": "ahead"},
        }
        self.security.get = Mock(side_effect=values.__getitem__)
        self.security.pages = Mock(return_value=listing)
        current = self.collector.service.get_table_client.return_value.get_entity
        current.return_value = {
            "payload": json.dumps({"verified": {"source_sha": MERGE}})
        }
        evidence = {}
        self.assertTrue(self.security.verified(entry, merges, alert_evidence=evidence))
        self.assertEqual(evidence["codeql", 2][1]["commit_sha"], seen)
        # Without a clean analysis at the serving revision, the newer one needs
        # serving evidence; an analysis before the fix never counts.
        listing[2]["created_at"] = iso(fixed_at - 1)
        self.assertFalse(self.security.verified(entry, merges))
        reviewed = {
            **entry,
            "serving_evidence": {
                "dashboard": {
                    "sha": MERGE,
                    "observed_at": iso(NOW - 30),
                    "alerts": [["codeql", 2]],
                }
            },
        }
        self.assertTrue(self.security.verified(reviewed, merges))
        listing[0]["error"] = "incomplete"
        self.assertFalse(self.security.verified(reviewed, merges))
        listing[0]["error"] = ""
        listing[2]["created_at"] = iso(fixed_at)

        # Stop at the first acceptable analysis instead of exhausting history.
        def history(path):
            self.assertIn("sort=created&direction=desc", path)
            yield listing[2]
            raise SecurityLimit("Security source exceeded read limit")

        self.security.pages = Mock(side_effect=history)
        self.assertTrue(self.security.verified(entry, merges))
        # Without a deployment the evidence must be current main. A newer rerun
        # of an older commit must not hide the current-main analysis.
        merges[9]["parts"] = {}
        values[f"/compare/{MERGE}...{newer}?per_page=1"] = {"status": "ahead"}
        self.security.pages = Mock(
            return_value=[analysis(MERGE, NOW - 30), analysis(newer, NOW - 60)]
        )
        self.assertTrue(self.security.verified(entry, merges))
        self.security.pages = Mock(return_value=[analysis(MERGE, NOW - 30)])
        self.assertFalse(self.security.verified(entry, merges))

    def test_final_verification_and_issue_update_hold_the_deployment_claim(self):
        table = Table()
        original = {"verified": {"source_sha": MERGE}}
        table.create_entity(
            {
                "PartitionKey": "app",
                "RowKey": "current",
                "payload": json.dumps(original),
            }
        )
        self.collector.service.get_table_client.return_value = table
        self.collector.rows.side_effect = lambda part: (
            [
                (None, {"pr": 9, "issues": [8], "parts": {"app": {"at": NOW - 1}}}),
            ]
            if part == "merges"
            else []
        )
        self.security.checkpoint = Mock(return_value="current")

        def final_check(row, entry, checkpoint, merges, claim):
            operation = json.loads(table.get_entity("app", "current")["payload"])[
                "operation"
            ]
            self.assertEqual(operation["claim"], claim)
            with (
                self.assertRaises(DeploymentBusy),
                self.security.deployment_claim("app", "another"),
            ):
                self.fail("competing claim was allowed")
            raise ValueError("simulated issue write failure")

        self.security.close_under_claim = Mock(side_effect=final_check)
        with self.assertRaisesRegex(ValueError, "simulated issue write failure"):
            self.security.close_issue(None, group(issue=8))
        self.security.close_under_claim.assert_called_once()
        self.assertEqual(
            json.loads(table.get_entity("app", "current")["payload"]), original
        )

    def test_old_closed_receipt_no_longer_replays_pr_bindings(self):
        closed = group(issue=8, pulls={"9": HEAD}, closed_at=NOW - 31 * DAY)
        other = group(issue=10, pulls={"11": HEAD})
        self.assertEqual(
            self.security.bindings([(None, closed), (None, other)]), {11: [(10, HEAD)]}
        )

    def test_recent_open_link_or_incomplete_checkpoint_blocks_closure(self):
        entry = group(issue=8)
        self.security.open_links = Mock(return_value={8})
        self.security.get = Mock(
            return_value={
                "state": "open",
                "labels": [{"name": "security"}],
                "commit": {"sha": MERGE},
            }
        )
        self.security.checkpoint = Mock(return_value="current")
        self.security.save_group = Mock()
        self.security.mutate = Mock()
        self.security.close_issue(None, entry)
        self.security.open_links.return_value = set()
        self.security.checkpoint.return_value = None
        self.security.close_issue(None, entry)
        self.security.checkpoint.side_effect = ["first", "changed"]
        self.security.verified = Mock(return_value=True)
        self.security.close_issue(None, entry)
        self.security.save_group.assert_not_called()
        self.security.mutate.assert_not_called()

    def test_close_records_attempt_and_receipt_and_cannot_replay(self):
        entry = group(issue=8)
        self.security.maintainer_pulls = Mock(return_value={})
        row = Mock()
        self.security.open_links = Mock(return_value=set())
        self.security.get = Mock(
            return_value={
                "state": "open",
                "labels": [{"name": "security"}],
                "commit": {"sha": MERGE},
            }
        )
        self.security.checkpoint = Mock(return_value="current")
        self.security.verified = Mock(return_value=True)
        self.security.live_open_link = Mock(return_value=False)
        reserved = {**entry, "close_attempt": NOW}
        self.security.table.get_entity.return_value = {
            "RowKey": KEY,
            "payload": json.dumps({**reserved, "alerts": sorted(reserved["alerts"])}),
        }
        self.security.save_group = Mock()
        self.security.mutate = Mock(return_value={"number": 8, "state": "closed"})
        self.security.close_issue(row, entry)
        self.assertEqual(
            self.security.save_group.call_args_list[0].args, (row, reserved)
        )
        self.assertEqual(
            self.security.save_group.call_args.args[1], {**reserved, "closed_at": NOW}
        )
        self.security.close_issue(row, reserved)
        self.security.mutate.assert_called_once()

    def test_main_advancing_during_final_checks_skips_reservation_and_patch(self):
        entry = group(issue=8)
        self.security.maintainer_pulls = Mock(return_value={})
        row = Mock()
        self.security.open_links = Mock(return_value=set())
        self.security.get = Mock(
            side_effect=[
                {"commit": {"sha": MERGE}},
                {"state": "open", "labels": [{"name": "security"}]},
                {"state": "open", "labels": [{"name": "security"}]},
                {"commit": {"sha": HEAD}},
            ]
        )
        self.security.checkpoint = Mock(return_value="current")
        self.security.verified = Mock(return_value=True)
        self.security.live_open_link = Mock(return_value=False)
        self.security.save_group = Mock()
        self.security.mutate = Mock()
        with self.assertRaises(StaleSecurityWriter):
            self.security.close_issue(row, entry)
        self.security.save_group.assert_not_called()
        self.security.mutate.assert_not_called()

    def test_writer_aborts_if_main_advances_after_planning(self):
        row = Mock(metadata={"etag": "matched"})
        for action in ("create", "close"):
            with self.subTest(action=action):
                entry = group(issue=8) if action == "close" else group()
                self.security.groups = Mock(return_value=[])
                self.security.decisions = Mock(
                    return_value=({}, [(action, row, entry)] * 2)
                )
                self.security.table.get_entity = Mock(return_value=row)
                self.security.checkpoint = Mock(return_value="current")
                self.security.get = Mock(
                    side_effect=[
                        {"commit": {"sha": MERGE}},
                        *(
                            [{}, {"number": 2, "state": "open"}]
                            if action == "create"
                            else []
                        ),
                        {"commit": {"sha": HEAD}},
                    ]
                )
                self.security.save_group = Mock()
                self.security.mutate = Mock()
                with self.assertRaisesRegex(StaleSecurityWriter, "not on current main"):
                    self.security.write(action == "create", action == "close")
                self.security.table.get_entity.assert_called_once_with("groups", KEY)
                self.security.save_group.assert_not_called()
                self.security.mutate.assert_not_called()

    def test_final_live_read_blocks_new_worker_pr_or_incomplete_listing(self):
        entry = group(issue=8)
        row = Mock()
        self.security.open_links = Mock(return_value=set())
        self.security.get = Mock(
            side_effect=lambda path: (
                {"commit": {"sha": MERGE}}
                if path == "/branches/main"
                else {"state": "open", "labels": [{"name": "security"}]}
            )
        )
        self.security.checkpoint = Mock(return_value="current")
        self.security.verified = Mock(return_value=True)
        self.security.save_group = Mock()
        self.security.mutate = Mock()
        self.security.pages = Mock(
            return_value=[
                {
                    "number": 10,
                    "state": "open",
                    "base": {"repo": {"full_name": REPO}, "ref": "main"},
                    "head": {
                        "sha": HEAD,
                        "repo": {"full_name": REPO},
                        "ref": "factory/issue-8",
                    },
                    "user": {"login": "github-actions[bot]"},
                }
            ]
        )
        self.security.close_issue(row, entry)
        self.security.save_group.assert_not_called()
        self.security.pages.side_effect = ValueError("PR list incomplete")
        with self.assertRaisesRegex(ValueError, "PR list incomplete"):
            self.security.close_issue(row, entry)
        self.security.save_group.assert_not_called()
        self.security.mutate.assert_not_called()

    def test_closure_reserves_only_after_final_reads_succeed(self):
        fixed = iso(NOW - 30)
        entry = group(
            issue=8,
            pulls={"9": HEAD},
            dependency_evidence={"2": {"observed_at": fixed, "sha": MERGE}},
        )
        merges = {
            9: {
                "issues": [8],
                "sha": MERGE,
                "merged": NOW - 60,
                "complete": True,
                "parts": {},
            }
        }
        row = Mock()
        attempted = {**entry, "close_attempt": NOW}
        labelled = {"state": "open", "labels": [{"name": "security"}]}
        alert = {"number": 2, "state": "fixed", "fixed_at": fixed}
        for case in (
            "late open link",
            "open links unreadable",
            "late maintainer link",
            "maintainer links unreadable",
            "stale checkpoint",
            "checkpoint unreadable",
            "lost label",
            "issue unreadable",
            "reopened alert",
            "alert refixed",
            "alert unreadable",
            "ownership changed",
            "ambiguous patch",
        ):
            with self.subTest(case=case):
                error = ValueError("unavailable")
                links = {8} if case == "late open link" else set()
                checkpoint = "stale" if case == "stale checkpoint" else "current"
                self.security.open_links = Mock(
                    side_effect=[
                        set(),
                        error if case == "open links unreadable" else links,
                    ]
                )
                self.security.checkpoint = Mock(
                    side_effect=[
                        "current",
                        error if case == "checkpoint unreadable" else checkpoint,
                    ]
                )
                self.security.live_open_link = Mock(return_value=False)
                self.security.maintainer_pulls = Mock(
                    side_effect=error
                    if case == "maintainer links unreadable"
                    else None,
                    return_value={"10": MERGE}
                    if case == "late maintainer link"
                    else {},
                )
                final_issue = (
                    {**labelled, "labels": []} if case == "lost label" else labelled
                )
                final_alert = {
                    "reopened alert": {**alert, "state": "open"},
                    "alert refixed": {**alert, "fixed_at": iso(NOW - 10)},
                    "alert unreadable": error,
                }.get(case, alert)
                reads = {
                    "/branches/main": iter([{"commit": {"sha": MERGE}}] * 3),
                    "/issues/8": iter(
                        [labelled, error if case == "issue unreadable" else final_issue]
                    ),
                    "/dependabot/alerts/2": iter([alert, final_alert]),
                    "/pulls/9": iter(
                        [
                            {
                                "base": {"repo": {"full_name": REPO}, "ref": "main"},
                                "head": {"sha": HEAD},
                                "merged": True,
                                "merge_commit_sha": MERGE,
                            }
                        ]
                    ),
                }

                def get(path):
                    value = next(reads[path])
                    if value is error:
                        raise error
                    return value

                self.security.get = Mock(side_effect=get)
                self.security.table.get_entity.reset_mock()
                self.security.save_group = Mock(
                    side_effect=error if case == "ownership changed" else None
                )
                self.security.mutate = Mock(side_effect=error)
                if case.endswith("unreadable") or case in {
                    "ownership changed",
                    "ambiguous patch",
                }:
                    with self.assertRaisesRegex(ValueError, "unavailable"):
                        self.security.close_under_claim(
                            row, entry, "current", merges, None
                        )
                else:
                    self.security.close_under_claim(row, entry, "current", merges, None)
                self.security.table.get_entity.assert_not_called()
                if case in {"ownership changed", "ambiguous patch"}:
                    self.security.save_group.assert_called_once_with(row, attempted)
                else:
                    self.security.save_group.assert_not_called()
                if case == "ambiguous patch":
                    self.security.mutate.assert_called_once()
                else:
                    self.security.mutate.assert_not_called()

    def test_open_alert_cursor_pagination_does_not_publish_partial_zero(self):
        reader = self.security.dependency_reader
        reader.get.side_effect = [
            {"data": [1], "truncated": True, "next_cursor": "per_page=100&after=abc"},
            {"data": None, "error": "Restricted"},
        ]
        path = "/dependabot/alerts?state=open"
        with self.assertRaises(ValueError):
            list(self.security.pages(path))
        self.assertEqual(reader.get.call_args.args[0], path + "&per_page=100&after=abc")
        self.collector.github.get.assert_not_called()

    def test_public_issue_only_formats_approved_fields(self):
        entry = group(rule="PRIVATE", location="PRIVATE", advisory="PRIVATE")
        fields = public_issue(entry)
        self.assertNotIn("PRIVATE", json.dumps(fields))
        self.assertIn("`fixture-package` to at least `1.2.3`", fields["body"])
        self.assertEqual(fields["labels"], ["security"])
        self.assertIn("`Related to`", fields["body"])
        with self.assertRaises(ValueError):
            group(package="hello`\nraw restricted text")

    def test_approved_rule_groups_exact_matches_without_exposing_rule_details(self):
        self.security.table.query_entities.return_value = [
            {
                "RowKey": KEY,
                "payload": json.dumps(
                    {
                        "source": "codeql",
                        "match": ["private/rule", "private/path"],
                        "template": "maintainer-hardening",
                    }
                ),
            }
        ]
        self.security.signatures = {
            ("codeql", 1): ("private/rule", "private/path"),
            ("codeql", 2): ("private/rule", "private/path"),
            ("codeql", 3): ("private/rule", "different/path"),
            **{("codeql", i): ("wide/rule", "wide/path") for i in range(4, 55)},
        }
        self.security.table.query_entities.return_value.insert(
            0,
            {
                "RowKey": "2" * 32,
                "payload": json.dumps(
                    {
                        "source": "codeql",
                        "match": ["wide/rule", "wide/path"],
                        "template": "maintainer-hardening",
                    }
                ),
            },
        )
        self.security.discover([], dict.fromkeys(self.security.signatures, NOW))
        self.security.table.create_entity.assert_called_once()
        created = decode_group(self.security.table.create_entity.call_args.args[0])
        self.assertEqual(created["alerts"], {("codeql", 1), ("codeql", 2)})
        self.assertIs(created["rule_generated"], True)
        self.assertNotIn("private/rule", json.dumps(public_issue(created)))

    def test_ambiguous_create_recovers_only_one_trusted_receipt(self):
        entry = group(reserved=True)
        self.security.pages = Mock(
            return_value=[
                {"number": 3, "user": {"id": 1}, **public_issue(entry)},
                {"number": 4, "user": {"id": BOT_ID}, **public_issue(entry)},
            ]
        )
        self.security.save_group = Mock()
        self.security.read_alert = Mock()
        self.security.mutate = Mock()
        self.security.publish({}, entry)
        self.security.read_alert.assert_not_called()
        self.security.mutate.assert_not_called()
        self.assertEqual(self.security.save_group.call_args.args[1]["issue"], 4)

    def test_publication_rechecks_all_mapped_alerts_before_reserving(self):
        entry = group(
            template="maintainer-hardening", alerts=[["codeql", 1], ["dependabot", 2]]
        )
        row = Mock()
        open_codeql = {
            "number": 1,
            "state": "open",
            "tool": {"name": "CodeQL"},
            "most_recent_instance": {"ref": MAIN, "state": "open"},
        }
        open_dependency = {"number": 2, "state": "open"}
        codeql_path = "/code-scanning/alerts/1?ref=refs%2Fheads%2Fmain"
        errors = ValueError("Security source unavailable")
        for codeql, dependency in (
            ({**open_codeql, "state": "fixed"}, open_dependency),
            (
                {
                    **open_codeql,
                    "most_recent_instance": {
                        "ref": "refs/heads/other",
                        "state": "open",
                    },
                },
                open_dependency,
            ),
            ({**open_codeql, "tool": {"name": "Other scanner"}}, open_dependency),
            (open_codeql, {**open_dependency, "state": "dismissed"}),
            (open_codeql, errors),
            (open_codeql, open_dependency),
        ):
            with self.subTest(codeql=codeql, dependency=dependency):
                self.security.get = Mock(
                    side_effect=[{}, codeql, dependency, {"commit": {"sha": MERGE}}]
                )
                self.security.save_group = Mock()
                self.security.mutate = Mock(return_value={"number": 8})
                self.security.table.get_entity.reset_mock()
                reserved = {**entry, "reserved": True}
                self.security.table.get_entity.return_value = {
                    "RowKey": KEY,
                    "payload": json.dumps(
                        {**reserved, "alerts": sorted(reserved["alerts"])}
                    ),
                }
                if dependency is errors:
                    with self.assertRaisesRegex(
                        ValueError, "Security source unavailable"
                    ):
                        self.security.publish(row, entry)
                else:
                    self.security.publish(row, entry)
                self.assertEqual(
                    self.security.get.call_args_list[1].args, (codeql_path,)
                )
                if codeql == open_codeql:
                    self.assertEqual(
                        self.security.get.call_args_list[2].args,
                        ("/dependabot/alerts/2",),
                    )
                if codeql == open_codeql and dependency == open_dependency:
                    self.assertEqual(
                        self.security.save_group.call_args_list[0].args, (row, reserved)
                    )
                    self.security.mutate.assert_called_once_with(
                        "POST", "/issues", public_issue(entry)
                    )
                else:
                    self.security.save_group.assert_not_called()
                    self.security.table.get_entity.assert_not_called()
                    self.security.mutate.assert_not_called()

    def test_rule_generated_publication_rechecks_current_approval_and_alert_signature(
        self,
    ):
        manifest = "src/app/frontend/package-lock.json"

        def rule(version):
            return {
                "RowKey": KEY,
                "payload": json.dumps(
                    {
                        "source": "dependabot",
                        "template": "frontend-npm",
                        "match": ["npm", manifest, "fixture-package", version],
                    }
                ),
            }

        self.security.table.query_entities.return_value = [rule("1.2.3")]
        self.security.signatures = {
            ("dependabot", 2): ("npm", manifest, "fixture-package", "1.2.3")
        }
        self.security.discover([], {("dependabot", 2): NOW})
        row = self.security.table.create_entity.call_args.args[0]
        entry = decode_group(row)
        reserved = {
            **row,
            "payload": json.dumps({**json.loads(row["payload"]), "reserved": True}),
        }
        for rule_version, patch_version in (
            ("1.2.3", "2.0.0"),
            ("2.0.0", "2.0.0"),
            (None, "1.2.3"),
            ("1.2.3", "1.2.3"),
        ):
            with self.subTest(rule_version=rule_version, patch_version=patch_version):
                self.security.get = Mock(
                    side_effect=[
                        {},
                        {
                            "number": 2,
                            "state": "open",
                            "dependency": {
                                "package": {
                                    "ecosystem": "npm",
                                    "name": "fixture-package",
                                },
                                "manifest_path": manifest,
                            },
                            "security_vulnerability": {
                                "first_patched_version": {"identifier": patch_version}
                            },
                        },
                        {"commit": {"sha": MERGE}},
                    ]
                )
                self.security.table.get_entity = Mock(
                    side_effect=[
                        rule(rule_version)
                        if rule_version
                        else ResourceNotFoundError("revoked"),
                        reserved,
                    ]
                )
                self.security.save_group = Mock()
                self.security.mutate = Mock(return_value={"number": 8})
                self.security.publish(row, entry)
                self.assertEqual(
                    self.security.table.get_entity.call_args_list[0].args,
                    ("rules", KEY),
                )
                if rule_version == patch_version == "1.2.3":
                    self.security.mutate.assert_called_once_with(
                        "POST", "/issues", public_issue(entry)
                    )
                else:
                    self.security.save_group.assert_not_called()
                    self.security.mutate.assert_not_called()

    def test_all_alerts_must_be_fixed_on_the_bound_merged_revision(self):
        merged_at = NOW - 120
        fixed = iso(NOW - 60)
        entry = group(
            issue=8,
            pulls={"9": HEAD},
            alerts=[["codeql", 2], ["dependabot", 2]],
            dependency_evidence={"2": {"observed_at": fixed, "sha": MERGE}},
        )
        merges = {
            9: {
                "issues": [8],
                "sha": MERGE,
                "merged": merged_at,
                "complete": True,
                "parts": {},
            }
        }
        instance = {
            "ref": MAIN,
            "analysis_key": "workflow:job",
            "category": "category",
            "commit_sha": MERGE,
            "state": "fixed",
        }
        analysis = {
            **instance,
            "error": "",
            "created_at": fixed,
            "tool": {"name": "CodeQL"},
        }
        pull = {
            "base": {"repo": {"full_name": REPO}, "ref": "main"},
            "head": {"sha": HEAD},
            "merged": True,
            "merge_commit_sha": MERGE,
        }
        dependabot = {"number": 2, "state": "fixed", "fixed_at": fixed}
        values = {
            "/branches/main": {"commit": {"sha": MERGE}},
            "/pulls/9": pull,
            "/code-scanning/alerts/2?ref=refs%2Fheads%2Fmain": {
                **dependabot,
                "tool": {"name": "CodeQL"},
                "most_recent_instance": instance,
            },
            "/dependabot/alerts/2": dependabot,
            "/pulls/10": {"state": "closed", "merged": False},
            f"/compare/{HEAD}...{MERGE}?per_page=1": {"status": "ahead"},
            f"/compare/{MERGE}...{HEAD}?per_page=1": {"status": "behind"},
        }
        collections = {
            "runs": [(None, {"pr": 10, "issue": 8})],
            "pulls": [(None, {"pr": 10, "issues": [8], "head": HEAD})],
        }
        self.collector.rows.side_effect = lambda part: collections.get(part, [])
        self.security.get = Mock(side_effect=values.__getitem__)
        self.security.pages = Mock(return_value=[analysis])
        self.assertTrue(self.security.verified(entry, merges))
        newer = "d" * 40
        values["/branches/main"]["commit"]["sha"] = newer
        values[f"/compare/{MERGE}...{newer}?per_page=1"] = {"status": "ahead"}
        for alert in entry["alerts"]:
            self.assertFalse(
                self.security.verified({**entry, "alerts": {alert}}, merges)
            )
        values["/branches/main"]["commit"]["sha"] = MERGE
        self.assertFalse(
            self.security.verified({**entry, "dependency_evidence": None}, merges)
        )
        self.assertFalse(
            self.security.verified({**entry, "dependency_evidence": {"2": []}}, merges)
        )
        self.assertFalse(
            self.security.verified({**entry, "pulls": {"9": HEAD, "10": HEAD}}, merges)
        )
        for record, key, invalid in (
            (dependabot, "state", "dismissed"),
            (dependabot, "fixed_at", iso(merged_at - 1)),
            (analysis, "error", "incomplete"),
            (analysis, "commit_sha", HEAD),
            (pull["head"], "sha", MERGE),
        ):
            with self.subTest(key=key, invalid=invalid):
                original = record[key]
                record[key] = invalid
                self.assertFalse(self.security.verified(entry, merges))
                record[key] = original
        merges[9]["parts"]["app"] = {"at": NOW - 30}
        current = self.collector.service.get_table_client.return_value.get_entity
        current.return_value = {
            "payload": json.dumps({"verified": {"source_sha": MERGE}})
        }
        self.assertTrue(self.security.verified(entry, merges))
        for claim in (None, "security-close-claim"):
            with self.subTest(claim=claim):
                recovered = {
                    "verified": {"source_sha": MERGE},
                    "last_error": "deployment_failed",
                }
                if claim:
                    recovered["operation"] = {"claim": claim, "kind": "security-close"}
                current.return_value = {"payload": json.dumps(recovered)}
                self.assertFalse(self.security.verified(entry, merges, claim=claim))
                del recovered["last_error"]
                current.return_value = {"payload": json.dumps(recovered)}
                self.assertTrue(self.security.verified(entry, merges, claim=claim))
        different = "c" * 40
        values[f"/compare/{MERGE}...{different}?per_page=1"] = {"status": "ahead"}
        current.return_value = {
            "payload": json.dumps({"verified": {"source_sha": different}})
        }
        self.assertFalse(self.security.verified(entry, merges))
        reviewed = {
            **entry,
            "serving_evidence": {
                "app": {
                    "sha": different,
                    "observed_at": fixed,
                    "alerts": [["codeql", 2], ["dependabot", 2]],
                }
            },
        }
        self.assertTrue(self.security.verified(reviewed, merges))
        # The CodeQL alert was fixed again after the serving revision was last reviewed.
        refixed = iso(NOW - 15)
        codeql = values["/code-scanning/alerts/2?ref=refs%2Fheads%2Fmain"]
        codeql["fixed_at"] = refixed
        instance["commit_sha"] = newer
        analysis.update(commit_sha=newer, created_at=refixed)
        values["/branches/main"]["commit"]["sha"] = newer
        self.assertFalse(self.security.verified(reviewed, merges))
        reviewed["serving_evidence"]["app"]["observed_at"] = refixed
        self.assertTrue(self.security.verified(reviewed, merges))
        current.return_value = {
            "payload": json.dumps(
                {"verified": {"source_sha": MERGE}, "rollback_hold": 1}
            )
        }
        self.assertFalse(self.security.verified(entry, merges))
