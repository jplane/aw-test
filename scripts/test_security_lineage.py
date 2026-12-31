import json
import unittest
from unittest.mock import Mock

from collect_lineage import iso
from lineage import DAY, REPO
from security_lineage import BOT_ID, MAIN, Security, decode_group, public_issue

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
        self.assertEqual(projection, {"checked": NOW, "untracked": 1, "waiting": {}})
        self.assertEqual(decisions, [])
        self.security.get.return_value["state"] = "closed"
        self.assertEqual(self.security.decisions(bindings)[0]["untracked"], 2)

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
        }
        self.security.discover([], dict.fromkeys(self.security.signatures, NOW))
        self.security.table.create_entity.assert_called_once()
        created = decode_group(self.security.table.create_entity.call_args.args[0])
        self.assertEqual(created["alerts"], {("codeql", 1), ("codeql", 2)})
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
        self.security.mutate = Mock()
        self.security.publish({}, entry)
        self.security.mutate.assert_not_called()
        self.assertEqual(self.security.save_group.call_args.args[1]["issue"], 4)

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
                "most_recent_instance": instance,
            },
            "/dependabot/alerts/2": dependabot,
        }
        self.security.get = Mock(side_effect=values.__getitem__)
        self.security.pages = Mock(return_value=[analysis])
        self.assertTrue(self.security.verified(entry, merges))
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
        current.return_value = {
            "payload": json.dumps(
                {"verified": {"source_sha": MERGE}, "rollback_hold": 1}
            )
        }
        self.assertFalse(self.security.verified(entry, merges))
