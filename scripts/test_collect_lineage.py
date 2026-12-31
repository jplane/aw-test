import json
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

import collect_lineage as collect
from azure.core.exceptions import ResourceNotFoundError
from cloud_status import read_lineage
from lineage import project


class Entity(dict):
    metadata = {"etag": "test"}


class Table:
    def __init__(self):
        self.rows = {}

    def get_entity(self, partition, key):
        if (partition, key) not in self.rows:
            raise ResourceNotFoundError("missing")
        return Entity(self.rows[partition, key])

    def create_entity(self, entity):
        key = entity["PartitionKey"], entity["RowKey"]
        if key in self.rows:
            raise AssertionError("Duplicate inserted")
        self.rows[key] = entity

    def update_entity(self, entity, **kwargs):
        assert kwargs["etag"] == "test"
        self.rows[entity["PartitionKey"], entity["RowKey"]] = entity

    def delete_entity(self, partition, key, **kwargs):
        assert kwargs["etag"] == "test"
        del self.rows[partition, key]

    def query_entities(self, *, parameters, **kwargs):
        return [
            Entity(r)
            for (p, _), r in self.rows.items()
            if p == parameters["part"]
            and r.get("ingested", 0) < parameters.get("before", float("inf"))
        ]


def labeled(at, kind="labeled"):
    return {
        "created_at": collect.iso(at),
        "event": kind,
        "id": at,
        "label": {"name": "factory:ready"},
    }


def runs_in_range(path, runs):
    bounds = parse_qs(path.split("?")[1])["created"][0].split("..")
    start, end = map(collect.timestamp, bounds)
    return [r for r in runs if start <= collect.timestamp(r["created_at"]) <= end]


class RunHistoryTests(unittest.TestCase):
    def setUp(self):
        self.now = 1735689600
        self.checked = self.now - 8 * collect.DAY
        self.table = Table()
        self.table.create_entity(
            {
                "PartitionKey": "control",
                "RowKey": "current",
                "cutover": self.now - 45 * collect.DAY,
                "checked": self.checked,
                "partial": False,
            }
        )
        self.service = Mock()
        self.service.get_table_client.return_value = self.table
        self.github = Mock()
        self.github.get.side_effect = self.response
        self.history = []
        with patch.object(collect.time, "time", return_value=self.now):
            self.collector = collect.Collector(self.service, self.github)

    def history_with_boundaries(self, count):
        start = self.now - 7 * collect.DAY + 1
        middle = (start + self.now) // 2
        self.history = [
            {
                "id": index + 1,
                "run_attempt": 1,
                "workflow_id": 11,
                "path": ".github/workflows/backend-ci.yml",
                "repository": {"full_name": collect.REPO},
                "head_repository": {"full_name": collect.REPO},
                "head_branch": "main",
                "event": "schedule",
                "created_at": collect.iso(
                    start + index * (self.now - start) // (count - 1)
                ),
                "status": "completed",
                "conclusion": "success",
            }
            for index in range(count)
        ]
        self.expected = {1, count // 2 + 1, count // 2 + 2, count}
        for number, at in zip(
            sorted(self.expected), (start, middle, middle + 1, self.now), strict=True
        ):
            self.history[number - 1].update(
                path=".github/workflows/factory-learn.lock.yml",
                created_at=collect.iso(at),
            )

    def response(self, path, **kwargs):
        if not path.startswith("/actions/runs?"):
            return {"data": [], "truncated": False}
        runs = sorted(
            runs_in_range(path, self.history),
            key=lambda run: run["created_at"],
            reverse=True,
        )
        page = int(parse_qs(path.split("?")[1])["page"][0])
        return {
            "data": {
                "total_count": len(runs),
                "workflow_runs": runs[(page - 1) * 100 : page * 100],
            },
            "truncated": page * 100 < len(runs),
        }

    def reconcile(self):
        with patch.object(
            collect.server, "gh_aw_usage", return_value={"runs": []}
        ) as usage:
            self.collector.reconcile()
        return usage

    def assert_reconciled(self):
        self.assertEqual(
            {run["id"] for run in read_lineage(self.table)["runs"]}, self.expected
        )
        state = self.table.get_entity("control", "current")
        self.assertEqual(state["checked"], self.now)
        self.assertFalse(state["writing"])

    def test_exactly_one_thousand_runs_are_fully_paginated(self):
        self.history_with_boundaries(1000)
        self.reconcile()
        self.assert_reconciled()

    def test_security_source_failure_does_not_hold_back_lineage_checkpoint(self):
        self.history_with_boundaries(6)
        with (
            patch.dict(
                collect.os.environ,
                {
                    "FACTORY_SECURITY_COLLECT": "true",
                    "FACTORY_SECURITY_REFRESH": "true",
                },
            ),
            patch.object(collect.Security, "groups", return_value=[]),
            patch.object(collect.Security, "open_alerts", side_effect=ValueError),
        ):
            self.reconcile()
        self.assert_reconciled()
        self.assertTrue(read_lineage(self.table)["security"]["error"])

    def test_invalid_security_projection_preserves_ordinary_checkpoint(self):
        self.history_with_boundaries(6)
        for stored, groups_error, expected in (
            ("{", ValueError("Security groups unavailable"), {"error": True}),
            ("[]", None, {"error": True, "tracked": []}),
        ):
            with self.subTest(stored=stored):
                self.table.rows["control", "current"].update(
                    checked=self.checked, security=stored
                )
                with (
                    patch.dict(
                        collect.os.environ,
                        {
                            "FACTORY_SECURITY_COLLECT": "true",
                            "FACTORY_SECURITY_REFRESH": "false",
                        },
                    ),
                    patch.object(
                        collect.Security,
                        "groups",
                        return_value=[],
                        side_effect=groups_error,
                    ),
                ):
                    self.reconcile()
                self.assert_reconciled()
                state = self.table.get_entity("control", "current")
                self.assertEqual(json.loads(state["security"]), expected)

    def test_archived_private_links_stop_driving_finalize_when_removed_or_disabled(
        self,
    ):
        self.history_with_boundaries(6)
        merged_at = self.now - 10 * collect.DAY
        head = "a" * 40
        groups = [
            (None, {"issue": 7}),
            (None, {"issue": 8, "pulls": {"71": head, "72": "b" * 40}}),
        ]
        snapshot = {
            "generated_at": collect.iso(self.now),
            "issues": {
                "data": [
                    {
                        "number": n,
                        "title": f"Issue {n}",
                        "labels": [],
                        "created_at": collect.iso(merged_at - 1),
                    }
                    for n in (7, 8, 9)
                ]
            },
        }
        for enabled, error, expected in (
            (
                "true",
                ValueError("Private bindings unavailable"),
                {70: [7], 71: [8], 72: [8]},
            ),
            ("true", None, {71: [8]}),
            ("false", None, {}),
        ):
            with self.subTest(enabled=enabled, error=error):
                for pr, security_issues, issues in (
                    (70, [7], [9]),
                    (71, [8], []),
                    (72, [8], []),
                ):
                    link = {
                        "pr": pr,
                        "issues": issues,
                        "security_issues": security_issues,
                    }
                    self.collector.save(
                        "pulls",
                        pr,
                        {**link, "open": False, "head": head, "closed": merged_at},
                    )
                    self.collector.save(
                        "merges",
                        pr,
                        {
                            **link,
                            "sha": head,
                            "merged": merged_at,
                            "complete": True,
                            "parts": {"app": None},
                            **({"head": head} if pr == 72 else {}),
                        },
                    )
                with (
                    patch.dict(
                        collect.os.environ,
                        {
                            "FACTORY_SECURITY_COLLECT": enabled,
                            "FACTORY_SECURITY_REFRESH": "false",
                        },
                    ),
                    patch.object(
                        collect.Security,
                        "groups",
                        return_value=groups,
                        side_effect=error,
                    ),
                    patch.object(
                        collect.Security, "link_maintainer_pulls", side_effect=list
                    ),
                    patch.object(self.collector, "bound_issue", return_value=False),
                    patch.object(self.collector, "pull") as read_pull,
                ):
                    self.reconcile()
                read_pull.assert_not_called()
                self.assert_reconciled()
                history = read_lineage(self.table)
                for item in (*history["merges"], *history["pulls"].values()):
                    self.assertEqual(
                        item.get("security_issues"), expected.get(item["pr"])
                    )
                lanes = {
                    item["number"]: item for item in project(snapshot, history)["items"]
                }
                self.assertEqual(lanes[9]["status"], "Awaiting deployment")
                for issue in (7, 8):
                    prs = [pr for pr, issues in expected.items() if issue in issues]
                    self.assertEqual(lanes[issue]["merged"], prs)
                    self.assertEqual(
                        lanes[issue]["status"],
                        "Awaiting deployment" if prs else "Untriaged",
                    )

    def test_maintainer_related_pulls_become_private_bindings(self):
        self.history_with_boundaries(6)
        head = "a" * 40
        with (
            patch.dict(
                collect.os.environ,
                {
                    "FACTORY_SECURITY_COLLECT": "true",
                    "FACTORY_SECURITY_REFRESH": "false",
                },
            ),
            patch.object(
                collect.Security, "groups", return_value=[(None, {"issue": 8})]
            ),
            patch.object(
                collect.Security, "maintainer_pulls", return_value={"71": head}
            ) as related,
            patch.object(
                collect.Security,
                "get",
                return_value={"state": "open", "labels": [{"name": "security"}]},
            ),
            patch.object(self.collector, "pull"),
        ):
            self.reconcile()
        related.assert_called_once_with(8)
        self.assertEqual(self.collector.security_bindings, {71: [(8, head)]})

    def test_preview_failure_and_rule_limit_preserve_loaded_count(self):
        self.history_with_boundaries(6)
        with (
            patch.dict(
                collect.os.environ,
                {
                    "FACTORY_SECURITY_COLLECT": "true",
                    "FACTORY_SECURITY_REFRESH": "true",
                },
            ),
            patch.object(
                collect.Security,
                "groups",
                return_value=[
                    (None, {"issue": 42, "alerts": {("codeql", 9)}}),
                ],
            ),
            patch.object(
                collect.Security,
                "open_alerts",
                return_value={
                    ("codeql", 1): self.now - 2 * collect.DAY,
                },
            ),
            patch.object(
                collect.Security, "discover", side_effect=collect.SecurityLimit
            ),
            patch.object(collect.Security, "preview", side_effect=ValueError),
            patch.object(
                collect.Security,
                "get",
                return_value={
                    "state": "open",
                    "labels": [{"name": "security"}],
                },
            ),
        ):
            self.reconcile()
        self.assert_reconciled()
        summary = read_lineage(self.table)["security"]
        self.assertEqual(summary["tracked"], [42])
        self.assertEqual(summary["untracked"], 1)
        self.assertTrue(summary["error"])

    def test_recursive_splits_preserve_both_sides_of_window_boundaries(self):
        self.history_with_boundaries(2001)
        usage = self.reconcile()
        self.assert_reconciled()
        self.assertEqual(usage.call_count, len(self.expected))

    def test_count_growth_does_not_expose_an_incomplete_parent_window(self):
        self.history_with_boundaries(1001)

        def growing(path, **kwargs):
            result = self.response(path, **kwargs)
            if (
                path.startswith("/actions/runs?")
                and result["data"]["total_count"] > 1000
                and parse_qs(path.split("?")[1])["page"] == ["1"]
            ):
                result["data"]["total_count"] = 1000
            return result

        self.github.get.side_effect = growing
        usage = self.reconcile()
        self.assert_reconciled()
        self.assertEqual(usage.call_count, len(self.expected))

    def test_failed_child_retains_checkpoint_and_the_next_pass_recovers(self):
        self.history_with_boundaries(2001)
        start = self.now - 7 * collect.DAY + 1
        middle = (start + self.now) // 2

        def interrupted(path, **kwargs):
            if path.startswith("/actions/runs?"):
                bounds = parse_qs(path.split("?")[1])["created"][0]
                if bounds == f"{collect.iso(start)}..{collect.iso(middle)}":
                    return {"data": None}
            return self.response(path, **kwargs)

        self.github.get.side_effect = interrupted
        with self.assertRaisesRegex(ValueError, "retain checkpoint"):
            self.reconcile()
        self.assertEqual(
            self.table.get_entity("control", "current")["checked"], self.checked
        )
        self.assertTrue(read_lineage(self.table)["runs"])
        self.github.get.side_effect = self.response
        with patch.object(collect.time, "time", return_value=self.now):
            self.collector = collect.Collector(self.service, self.github)
        self.reconcile()
        self.assert_reconciled()

    def test_overfull_single_second_fails_without_advancing_checkpoint(self):
        self.github.get.side_effect = None
        self.github.get.return_value = {
            "data": {"total_count": 1001, "workflow_runs": []},
            "truncated": True,
        }
        with self.assertRaisesRegex(ValueError, "one second.*retain checkpoint"):
            self.reconcile()
        self.assertEqual(
            self.table.get_entity("control", "current")["checked"], self.checked
        )

    def test_subdivision_stops_at_the_shared_run_request_budget(self):
        self.collector.run_pages_left = 2
        self.github.get.side_effect = None
        self.github.get.return_value = {
            "data": {"total_count": 1001, "workflow_runs": []},
            "truncated": True,
        }
        with self.assertRaisesRegex(ValueError, "request budget.*retain checkpoint"):
            self.reconcile()
        self.assertEqual(self.github.get.call_count, 2)
        self.assertEqual(
            self.table.get_entity("control", "current")["checked"], self.checked
        )

    def test_expired_deadline_stops_before_requesting_run_history(self):
        with (
            patch.object(
                collect.time, "monotonic", return_value=self.collector.deadline
            ),
            self.assertRaisesRegex(TimeoutError, "budget"),
        ):
            self.reconcile()
        self.github.get.assert_not_called()
        self.assertEqual(
            self.table.get_entity("control", "current")["checked"], self.checked
        )


class CollectorTests(unittest.TestCase):
    def test_oversized_partitions_recover_without_losing_active_evidence(self):
        now = 1735689600
        old = now - 45 * collect.DAY
        table = Table()
        service = Mock()
        service.get_table_client.return_value = table
        github = Mock()
        github.get.side_effect = lambda path, **kwargs: {
            "data": {"workflow_runs": []} if path.startswith("/actions/runs?") else [],
            "truncated": False,
        }
        with patch.object(collect.time, "time", return_value=old):
            seed = collect.Collector(service, github)
        for n in range(1, 5102):
            seed.save(
                "issues",
                n,
                {"first": old, "event": n, "closed": old + 20 if n != 1 else None},
            )
            seed.save(
                "runs",
                f"{n}:1",
                {
                    "id": n,
                    "attempt": 1,
                    "at": old,
                    "state": "blocked" if n == 1 else "success",
                    "issue": n,
                },
            )
            seed.save(
                "pulls", n, {"pr": n, "open": False, "issues": [n], "closed": old + 10}
            )
            seed.save(
                "merges",
                n,
                {
                    "pr": n,
                    "issues": [n, 3] if n == 5101 else [n],
                    "complete": True,
                    "merged": old + 10,
                    "parts": {"app": None if n in (1, 5101) else {"at": old + 15}},
                },
            )
        table.rows["control", "current"].update(checked=now - 60, writing=True)
        with patch.object(collect.time, "time", return_value=now):
            collect.Collector(service, github).reconcile()
            state = table.get_entity("control", "current")
            self.assertFalse(state["writing"])
            self.assertEqual(state["checked"], now)
            self.assertEqual(sum(p == "runs" for p, k in table.rows), 5001)
            self.assertEqual(len(read_lineage(table)["runs"]), 5000)
            collect.Collector(service, github).reconcile()
        history = read_lineage(table)
        self.assertFalse(history["partial"])
        self.assertEqual(history["issues"]["1"]["first"], old)
        self.assertIn("1", history["pulls"])
        self.assertTrue(
            any(r["issue"] == 1 and r["state"] == "blocked" for r in history["runs"])
        )
        self.assertTrue(
            any(m["pr"] == 1 and m["parts"]["app"] is None for m in history["merges"])
        )
        self.assertNotIn("2", history["issues"])
        # A pending dependency past the HUD cap protects an earlier row.
        self.assertIn("3", history["issues"])
        self.assertTrue(any(m["pr"] == 3 for m in history["merges"]))

        # Reopening an archived issue must not restart its first-ready clock.
        def reopened(path, **kwargs):
            responses = {
                "/actions/runs": {"workflow_runs": []},
                "/pulls": [],
                "/issues": [{"number": 2}],
                "/issues/2": {"created_at": collect.iso(old)},
                "/issues/2/events": [
                    {
                        "event": "reopened",
                        "created_at": collect.iso(now - 1),
                        "id": 9999,
                    },
                    labeled(now),
                ],
            }
            return {"data": responses[path.split("?")[0]], "truncated": False}

        github.get.side_effect = reopened
        with patch.object(collect.time, "time", return_value=now):
            collect.Collector(service, github).reconcile()
        restored = read_lineage(table)["issues"]["2"]
        self.assertEqual(
            (restored["first"], restored["event"], restored["ready"]), (old, 2, now)
        )

    def test_compaction_persists_first_ready_before_removing_the_live_row(self):
        table = Table()
        service = Mock()
        service.get_table_client.return_value = table
        old = 1735689600
        with patch.object(collect.time, "time", return_value=old):
            collect.Collector(service, Mock()).save(
                "issues", 8, {"first": old, "event": 15, "closed": old + 60}
            )
        with patch.object(collect.time, "time", return_value=old + 45 * collect.DAY):
            collector = collect.Collector(service, Mock())
        with patch.object(
            table, "delete_entity", side_effect=RuntimeError("interrupted")
        ):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                collector.prune()
        self.assertIn(("issues", "8"), table.rows)
        anchor = table.get_entity("anchors", "8")
        self.assertEqual(json.loads(anchor["payload"]), {"first": old, "event": 15})
        collector.prune()
        self.assertNotIn(("issues", "8"), table.rows)
        self.assertEqual(table.get_entity("anchors", "8"), anchor)

    def test_retention_preserves_unresolved_issue_evidence_only(self):
        now = 1735689600
        old = now - 45 * collect.DAY
        tables = {
            name: Table()
            for name in (
                "factorylineage",
                "deploymentsapp",
                "deploymentsdashboard",
            )
        }
        table = tables["factorylineage"]
        service = Mock()
        service.get_table_client.side_effect = tables.__getitem__
        github = Mock()
        head = "a" * 40
        sources = {
            "/actions/runs": {"workflow_runs": []},
            "/pulls/7": {
                "base": {"ref": "main", "repo": {"full_name": collect.REPO}},
                "head": {"ref": "topic", "sha": head},
                "state": "open",
                "created_at": collect.iso(old),
            },
            f"/commits/{head}/check-runs": {"check_runs": []},
            "/issues/5": {
                "created_at": collect.iso(old),
                "closed_at": collect.iso(old + 100),
            },
            "/issues/5/events": [labeled(old)],
        }
        github.get.side_effect = lambda path, **kwargs: {
            "data": sources.get(path.split("?")[0], []),
            "truncated": False,
        }
        with patch.object(collect.time, "time", return_value=old):
            seed = collect.Collector(service, github)
        for number in (1, 2, 3, 4, 5):
            seed.save(
                "issues",
                number,
                {
                    "first": old,
                    "ready": old,
                    "closed": old + 100 if number in (3, 4, 5) else None,
                },
            )
        for number in (1, 2, 3):
            seed.save(
                "runs",
                f"{number}:1",
                {
                    "id": number,
                    "attempt": 1,
                    "issue": number,
                    "at": old,
                    "state": "blocked" if number == 1 else "unresolved",
                    "end": old + 50,
                },
            )
            seed.save(
                "pulls",
                number,
                {
                    "pr": number,
                    "issues": [number],
                    "open": False,
                    "closed": old + 75,
                },
            )
        for number in (3, 4, 5):
            seed.save(
                "merges",
                number,
                {
                    "pr": number,
                    "issues": [number],
                    "merged": old + 100,
                    "complete": True,
                    "parts": {"app": {"at": old + 200}},
                },
            )
        seed.save(
            "merges",
            6,
            {
                "pr": 6,
                "issues": [4],
                "merged": old + 300,
                "complete": True,
                "parts": {"dashboard": None},
            },
        )
        seed.save("pulls", 7, {"pr": 7, "issues": [5], "open": True})
        table.rows["control", "current"]["checked"] = now - 60
        with (
            patch.object(collect.time, "time", return_value=now),
            patch.object(collect, "closing_issues", return_value={5}),
        ):
            collect.Collector(service, github).reconcile()
        history = read_lineage(table)
        self.assertEqual({m["pr"] for m in history["merges"]}, {4, 5, 6})
        self.assertEqual(set(history["pulls"]), {"1", "2", "7"})
        self.assertEqual({r["id"] for r in history["runs"]}, {1, 2})
        snap = {
            "generated_at": collect.iso(now),
            "issues": {
                "data": [
                    {
                        "number": n,
                        "title": "Worker",
                        "labels": [{"name": "factory:ready"}],
                    }
                    for n in (1, 2)
                ]
            },
        }
        items = project(snap, history)["items"]
        self.assertEqual(
            [(i["status"], i["since"]) for i in items],
            [
                ("Needs input", old + 75),
                ("Check worker result", old + 75),
                ("Awaiting deployment", old + 300),
            ],
        )

    def test_replay_catches_outage_retries_and_unfinished_attempts(self):
        now = 1735689600
        day = collect.DAY
        table = Table()
        table.create_entity(
            {
                "PartitionKey": "control",
                "RowKey": "current",
                "checked": now - 3 * day,
                "cutover": now - 45 * day,
                "partial": False,
            }
        )
        service = Mock()
        service.get_table_client.return_value = table
        github = Mock()
        with patch.object(collect.time, "time", return_value=now):
            collector = collect.Collector(service, github)

        def run(number, created, started, attempt=1):
            return {
                "id": number,
                "run_attempt": attempt,
                "workflow_id": 11,
                "path": ".github/workflows/factory-learn.lock.yml",
                "repository": {"full_name": collect.REPO},
                "head_repository": {"full_name": collect.REPO},
                "head_branch": "main",
                "created_at": collect.iso(created),
                "run_started_at": collect.iso(started),
                "status": "completed",
                "conclusion": "success",
                "updated_at": collect.iso(started + 60),
            }

        original = now - 8 * day
        old = now - 40 * day
        for number, at, state in [
            (1, original, "in_progress"),
            (2, original, "failure"),
            (3, old, "waiting"),
        ]:
            collector.save(
                "runs",
                f"{number}:1",
                {"id": number, "attempt": 1, "at": at, "state": state},
            )
        latest = [
            run(1, original, now - 90, 2),
            run(2, original, now - 80, 3),
            run(4, now - 2 * day, now - 2 * day),
        ]
        attempts = {
            "/actions/runs/1/attempts/1": run(1, original, original),
            "/actions/runs/2/attempts/2": run(2, original, now - day, 2),
            "/actions/runs/3/attempts/1": run(3, old, old),
        }

        def get(path, **kwargs):
            if path.startswith("/actions/runs?"):
                data = {"workflow_runs": runs_in_range(path, latest)}
            elif path.startswith("/actions/runs/"):
                data = attempts[path]
            else:
                data = []
            return {"data": data, "truncated": False}

        github.get.side_effect = get
        with patch.object(
            collect.server, "gh_aw_usage", return_value={"runs": []}
        ) as usage:
            collector.reconcile()
        rows = read_lineage(table)["runs"]
        self.assertEqual(
            {(r["id"], r["attempt"]) for r in rows},
            {(1, 1), (1, 2), (2, 1), (2, 2), (2, 3), (3, 1), (4, 1)},
        )
        self.assertFalse(any(r["state"] in ("in_progress", "waiting") for r in rows))
        self.assertEqual(
            [call.args[2]["workflow_runs"][0]["id"] for call in usage.call_args_list],
            [4],
        )
        self.assertEqual(usage.call_args.kwargs["cutoff"], collector.start)

    def test_replay_recovers_earlier_attempt_after_interrupted_pass(self):
        table = Table()
        service = Mock()
        service.get_table_client.return_value = table
        github = Mock()
        now = 1735689600
        table.create_entity(
            {
                "PartitionKey": "control",
                "RowKey": "current",
                "cutover": now - 600,
                "checked": now - 400,
                "partial": False,
            }
        )

        def run(attempt):
            return {
                "id": 7,
                "run_attempt": attempt,
                "workflow_id": 12,
                "path": ".github/workflows/factory-learn.lock.yml",
                "repository": {"full_name": collect.REPO},
                "head_repository": {"full_name": collect.REPO},
                "head_branch": "main",
                "created_at": collect.iso(now - 300),
                "run_started_at": collect.iso(now - 360 + attempt * 60),
                "status": "completed",
                "conclusion": "failure",
            }

        fetched = []

        def get(path, **kwargs):
            if path.startswith("/actions/runs?"):
                data = {"workflow_runs": runs_in_range(path, [run(3)])}
            elif path.startswith("/actions/runs/7/attempts/"):
                attempt = int(path.rsplit("/", 1)[1])
                fetched.append(attempt)
                data = None if fetched == [2, 1] else run(attempt)
            else:
                data = []
            return {"data": data, "truncated": False}

        github.get.side_effect = get
        with patch.object(collect.time, "time", return_value=now):
            with self.assertRaisesRegex(ValueError, "retain checkpoint"):
                collect.Collector(service, github).reconcile()
            self.assertEqual(
                table.get_entity("control", "current")["checked"], now - 400
            )
            self.assertEqual(
                {key for part, key in table.rows if part == "runs"}, {"7:2", "7:3"}
            )
            collect.Collector(service, github).reconcile()
        self.assertEqual(fetched, [2, 1, 1])
        self.assertEqual({r["attempt"] for r in read_lineage(table)["runs"]}, {1, 2, 3})
        self.assertEqual(table.get_entity("control", "current")["checked"], now)

    def test_failed_attempt_refresh_does_not_advance_checkpoint(self):
        table = Table()
        service = Mock()
        service.get_table_client.return_value = table
        github = Mock()
        github.get.side_effect = lambda path, **kwargs: {
            "data": {"workflow_runs": []}
            if path.startswith("/actions/runs?")
            else None,
            "truncated": False,
        }
        collector = collect.Collector(service, github)
        collector.save(
            "runs",
            "12:1",
            {"id": 12, "attempt": 1, "at": collector.start, "state": "in_progress"},
        )
        with self.assertRaisesRegex(ValueError, "retain checkpoint"):
            collector.reconcile()
        self.assertEqual(table.get_entity("control", "current")["checked"], 0)
        self.assertTrue(read_lineage(table)["partial"])

    def test_retry_after_cutover_never_imports_the_original_run_or_its_usage(self):
        table = Table()
        service = Mock()
        service.get_table_client.return_value = table
        github = Mock()
        collector = collect.Collector(service, github)
        original = {
            "id": 7,
            "run_attempt": 1,
            "workflow_id": 12,
            "path": ".github/workflows/factory-learn.lock.yml",
            "repository": {"full_name": collect.REPO},
            "head_repository": {"full_name": collect.REPO},
            "head_branch": "main",
            "created_at": collect.iso(collector.start - 2 * collect.DAY),
            "status": "completed",
            "conclusion": "success",
        }
        retry = {
            **original,
            "run_attempt": 2,
            "run_started_at": collect.iso(collector.start),
        }
        github.get.return_value = {"data": original}
        with (
            patch.object(
                collector,
                "pages",
                side_effect=lambda path, key: runs_in_range(path, [retry]),
            ),
            patch.object(collect.server, "gh_aw_usage") as usage,
        ):
            rows = list(collector.runs([]))
        self.assertEqual([(r["id"], r["attempt"]) for r in rows], [(7, 2)])
        self.assertNotIn("usage", rows[0])
        usage.assert_not_called()

    def test_interrupted_collection_keeps_the_initial_checkpoint(self):
        table = Table()
        service = Mock()
        service.get_table_client.return_value = table
        github = Mock()
        github.get.return_value = {"data": None}
        with self.assertRaisesRegex(ValueError, "retain checkpoint"):
            collect.Collector(service, github).reconcile()
        result = read_lineage(table)
        self.assertTrue(result["partial"])
        self.assertEqual(result["merges"], [])
        self.assertEqual(result["checked"], 0)

    def test_worker_retries_admission_after_usage_was_cached(self):
        table = Table()
        service = Mock()
        service.get_table_client.return_value = table
        collector = collect.Collector(service, Mock())
        run = {
            "id": 5,
            "workflow_id": 12,
            "path": collect.WORKER,
            "event": "issues",
            "head_branch": "main",
            "head_repository": {"full_name": collect.REPO},
            "repository": {"full_name": collect.REPO},
            "run_attempt": 1,
            "status": "completed",
            "conclusion": "success",
            "created_at": collect.iso(collector.start),
            "updated_at": collect.iso(collector.start + 5),
        }

        def pages(path, key):
            if key == "artifacts":
                return [{"id": 7, "name": "factory-admission-1"}]
            return runs_in_range(path, [run])

        with (
            patch.object(collector, "pages", side_effect=pages),
            patch.object(
                collect.server, "gh_aw_usage", return_value={"runs": [{"aic": 3}]}
            ),
            patch.object(collect, "admission", side_effect=[None, 71]),
            patch.object(
                collect,
                "artifact",
                return_value=[
                    {
                        "type": "create_pull_request",
                        "status": "success",
                        "staged": False,
                        "url": "https://github.com/jplane/aw-test/pull/72",
                    }
                ],
            ),
        ):
            first = list(collector.runs([]))
            self.assertNotIn("issue", first[0])
            self.assertEqual(first[0]["usage"]["aic"], 3)
            recovered = list(collector.runs(first))
        self.assertEqual(len(recovered), 1)
        self.assertEqual((recovered[0]["issue"], recovered[0]["pr"]), (71, 72))

    def test_usage_fetch_error_is_recorded_and_cleared_after_retry(self):
        table = Table()
        service = Mock()
        service.get_table_client.return_value = table
        collector = collect.Collector(service, Mock())
        run = {
            "id": 5,
            "workflow_id": 12,
            "path": ".github/workflows/factory-learn.lock.yml",
            "event": "schedule",
            "head_branch": "main",
            "head_repository": {"full_name": collect.REPO},
            "repository": {"full_name": collect.REPO},
            "run_attempt": 1,
            "status": "completed",
            "conclusion": "success",
            "created_at": collect.iso(collector.start),
            "updated_at": collect.iso(collector.start + 5),
        }
        error = "Could not load agent usage data."
        with (
            patch.object(
                collector,
                "pages",
                side_effect=lambda path, key: runs_in_range(path, [run]),
            ),
            patch.object(
                collect.server,
                "gh_aw_usage",
                side_effect=[{"runs": [], "error": error}, {"runs": [{"aic": 3}]}],
            ),
        ):
            failed = list(collector.runs([]))
            self.assertEqual(failed[0]["usage_error"], error)
            recovered = list(collector.runs(failed))
        self.assertNotIn("usage_error", recovered[0])
        self.assertEqual(recovered[0]["usage"]["aic"], 3)

    def test_retry_links_only_one_matching_bot_pr_created_during_admitted_attempt(self):
        service = Mock()
        service.get_table_client.return_value = Table()
        collector = collect.Collector(service, Mock())
        now = collector.now
        run = {
            "id": 5,
            "workflow_id": 12,
            "path": collect.WORKER,
            "event": "issues",
            "status": "completed",
            "conclusion": "success",
            "run_attempt": 2,
            "created_at": collect.iso(now - 1000),
            "run_started_at": collect.iso(now - 30),
            "updated_at": collect.iso(now),
        }
        pr = {
            "number": 72,
            "user": {"login": "github-actions[bot]"},
            "base": {"ref": "main", "repo": {"full_name": collect.REPO}},
            "head": {
                "ref": "factory/issue-71",
                "repo": {"full_name": collect.REPO},
                "sha": "a" * 40,
            },
            "created_at": collect.iso(now - 15),
        }
        prs = []
        with (
            patch.object(
                collector,
                "pages",
                side_effect=lambda path, key=None: [] if key == "artifacts" else prs,
            ),
            patch.object(collect, "admission", return_value=71),
            patch.object(collect, "artifact") as artifact,
            patch.object(collect.server, "gh_aw_usage") as usage,
        ):
            for candidates in (
                [{**pr, "created_at": collect.iso(now - 40)}],
                [{**pr, "user": {"login": "someone-else"}}],
                [{**pr, "head": {**pr["head"], "repo": {"full_name": "other/fork"}}}],
                [{**pr, "head": {**pr["head"], "ref": "factory/issue-99"}}],
                [pr, {**pr, "number": 73}],
            ):
                prs[:] = candidates
                self.assertNotIn("pr", collector.run_record(run))
            prs[:] = [pr]
            self.assertEqual(collector.run_record(run)["pr"], 72)
            artifact.assert_not_called()
            usage.assert_not_called()

    def test_new_head_validation_age_ignores_retired_checks(self):
        table = Table()
        service = Mock()
        service.get_table_client.return_value = table
        github = Mock()
        collector = collect.Collector(service, github)
        head = "b" * 40
        github.get.return_value = {
            "data": {
                "number": 72,
                "user": {"id": 1},
                "base": {"ref": "main", "repo": {"full_name": collect.REPO}},
                "head": {"ref": "factory/issue-71", "sha": head},
                "draft": False,
                "state": "open",
                "created_at": collect.iso(collector.now - 300),
            }
        }
        collector.save("pulls", 72, {"at_gate": True, "head": "a" * 40})
        checks = [
            {"name": "factory-review", "started_at": collect.iso(collector.now - 90)},
            {
                "name": "frontend",
                "status": "in_progress",
                "started_at": collect.iso(collector.now - 30),
            },
        ]
        sanitize_checks = collect.server.sanitize_check_result
        with (
            patch.object(collect, "closing_issues", return_value={71}),
            patch.object(collector, "issue"),
            patch.object(collector, "pages", side_effect=[checks, [], []]) as pages,
            patch.object(
                collect.server,
                "sanitize_check_result",
                wraps=sanitize_checks,
            ) as sanitize,
        ):

            def after_events(*args):
                self.assertEqual(pages.call_args_list[-1].args[0], "/issues/72/events")
                return sanitize_checks(*args)

            sanitize.side_effect = after_events
            collector.pull(72, {})
        saved = json.loads(table.get_entity("pulls", "72")["payload"])
        self.assertEqual(saved["validation_at"], collector.now - 30)
        self.assertLessEqual(sanitize.call_args.args[2], collector.deadline - 3)

    def test_inaccessible_private_binding_does_not_drop_an_ordinary_pull(self):
        table = Table()
        service = Mock()
        service.get_table_client.return_value = table
        github = Mock()
        collector = collect.Collector(service, github)
        head = "b" * 40
        collector.security_bindings = {72: [(80, head), (81, head), (82, head)]}
        collector.save("pulls", 72, {"head": head, "security_issues": [80, 82]})
        github.get.return_value = {
            "data": {
                "base": {"ref": "main", "repo": {"full_name": collect.REPO}},
                "head": {"ref": "maintainer/fix", "sha": head},
                "state": "open",
                "created_at": collect.iso(collector.now - 300),
            }
        }

        def issue(number, **kwargs):
            if number == 80:
                raise ValueError("Issue unavailable")

        with (
            patch.object(collect, "closing_issues", return_value={71}),
            patch.object(collector, "issue", side_effect=issue),
            patch.object(collector, "pages", return_value=[]),
            collector.private_binding_budget(),
        ):
            collector.security_checked_issues[82] = False
            collector.pull(72, {})
        saved = json.loads(table.get_entity("pulls", "72")["payload"])
        self.assertEqual(saved["issues"], [71])
        self.assertEqual(saved["security_issues"], [80, 81])
        self.assertTrue(collector.security_binding_failed)

    def test_unavailable_private_mapping_preserves_links_only_on_the_same_head(self):
        service = Mock()
        table = service.get_table_client.return_value = Table()
        collector = collect.Collector(service, Mock())
        head = "b" * 40
        pr = {
            "base": {"ref": "main", "repo": {"full_name": collect.REPO}},
            "head": {"ref": "maintainer/fix", "sha": head},
            "state": "open",
            "created_at": collect.iso(collector.now - 300),
        }
        collector.github.get.return_value = {"data": pr}
        for bindings, current_head, expected in (
            (None, head, [80]),
            (None, "c" * 40, None),
            ({}, head, None),
        ):
            with self.subTest(bindings=bindings, current_head=current_head):
                collector.save("pulls", 72, {"head": head, "security_issues": [71, 80]})
                collector.security_bindings = bindings
                pr["head"]["sha"] = current_head
                with (
                    patch.object(collect, "closing_issues", return_value={71}),
                    patch.object(collector, "issue"),
                    patch.object(collector, "pages", return_value=[]),
                ):
                    collector.pull(72, {})
                saved = json.loads(table.get_entity("pulls", "72")["payload"])
                self.assertEqual(saved["issues"], [71])
                self.assertEqual(saved.get("security_issues"), expected)

    def test_private_queue_rotates_ordinary_and_private_only_pulls_together(self):
        service = Mock()
        service.get_table_client.return_value = Table()
        collector = collect.Collector(service, Mock())
        collector.security_bindings = {
            pr: [(100 + pr, "a" * 40)] for pr in range(1, 14)
        }
        ordinary = set(range(1, 13))
        collector.state["private_pull_cursor"] = 9
        collector.security_binding_deadline = 0
        with (
            patch.object(collector, "pull") as pull,
            patch.object(collector, "bound_issue", return_value=True) as bound,
        ):
            collector.reconcile_bindings(ordinary, {})
        self.assertEqual(
            [call.args[0] for call in pull.call_args_list],
            [10, 11, 12, 13, 1, 2, 3, 4, 5, 6],
        )
        bound.assert_called_once_with(113)
        self.assertEqual(collector.state["private_pull_cursor"], 6)

    def test_private_only_timing_reads_stay_in_the_bounded_pass(self):
        service = Mock()
        table = service.get_table_client.return_value = Table()
        collector = collect.Collector(service, Mock())
        head = "a" * 40
        timing = {"at_gate": False, "validation_at": collector.now - 90}
        collector.security_bindings = {72: [(80, head)]}
        collector.save(
            "pulls",
            72,
            {"head": head, "open": True, "security_issues": [80], **timing},
        )
        collector.github.get.return_value = {
            "data": {
                "base": {"ref": "main", "repo": {"full_name": collect.REPO}},
                "head": {"ref": "maintainer/fix", "sha": head},
                "state": "open",
                "created_at": collect.iso(collector.now - 300),
            }
        }
        with (
            patch.object(collect, "closing_issues", return_value=set()),
            patch.object(collector, "bound_issue", return_value=True),
            patch.object(
                collector, "pages", side_effect=ValueError("Checks unavailable")
            ) as pages,
        ):
            collector.pull(72, {})
            pages.assert_not_called()
            collector.reconcile_bindings({72}, {})
            pages.assert_called_once_with(f"/commits/{head}/check-runs", "check_runs")
            self.assertTrue(collector.security_binding_failed)
        saved = json.loads(table.get_entity("pulls", "72")["payload"])
        self.assertEqual(saved["security_issues"], [80])
        self.assertEqual({key: saved[key] for key in timing}, timing)

    def test_unknown_provenance_preserves_confirmed_gate_for_new_head(self):
        table = Table()
        service = Mock()
        service.get_table_client.return_value = table
        github = Mock()
        collector = collect.Collector(service, github)
        head = "a" * 40
        pr = {
            "number": 72,
            "user": {"id": 1},
            "base": {"ref": "main", "repo": {"full_name": collect.REPO}},
            "head": {"ref": "factory/issue-71", "sha": head},
            "draft": False,
            "state": "open",
            "created_at": collect.iso(collector.now - 300),
        }
        checks = [
            {"name": name, "status": "completed", "conclusion": "success"}
            for name in ("frontend", "backend", "dashboard", "factory-policy")
        ]
        checks.extend(
            [
                {
                    "name": "factory-pr-integrity-gate",
                    "status": "completed",
                    "conclusion": "success",
                    "app": {"slug": "aw-test-review-app", "id": 6304265},
                    "output": {"title": "Factory PR integrity passed"},
                },
                {
                    "name": "Publish review decision",
                    "status": "in_progress",
                    "app": {"id": 15368},
                },
            ]
        )
        collector.save("pulls", 72, {"at_gate": True, "head": head})
        github.get.return_value = {"data": pr}
        with (
            patch.object(collect, "closing_issues", return_value={71}),
            patch.object(collector, "issue"),
            patch.object(collector, "pages", side_effect=[checks, [], []]),
        ):
            collector.pull(72, {})
        saved = json.loads(table.get_entity("pulls", "72")["payload"])
        self.assertTrue(saved["at_gate"])
        pr["head"]["sha"] = "b" * 40
        new_checks = [
            {
                "name": "frontend",
                "status": "in_progress",
                "started_at": collect.iso(collector.now - 30),
            }
        ]
        with (
            patch.object(collect, "closing_issues", return_value={71}),
            patch.object(collector, "issue"),
            patch.object(collector, "pages", side_effect=[new_checks, [], []]),
        ):
            collector.pull(72, {})
        saved = json.loads(table.get_entity("pulls", "72")["payload"])
        self.assertEqual(saved["validation_at"], collector.now - 30)

    def test_collector_budgets_for_all_distinct_check_workflows(self):
        table = Table()
        service = Mock()
        service.get_table_client.return_value = table
        github = Mock()
        collector = collect.Collector(service, github)
        head = "a" * 40
        pr = {
            "number": 72,
            "user": {"id": 1},
            "base": {"ref": "main", "repo": {"full_name": collect.REPO}},
            "head": {"ref": "topic", "sha": head},
            "draft": False,
            "state": "open",
            "created_at": collect.iso(collector.now - 300),
        }
        checks = [
            {"name": name, "status": "completed", "conclusion": "success"}
            for name in ("frontend", "backend", "dashboard", "factory-policy")
        ]
        checks.append(
            {
                "name": "factory-pr-integrity-gate",
                "status": "completed",
                "conclusion": "success",
                "app": {"slug": "aw-test-review-app", "id": 6304265},
                "output": {"title": "Factory PR integrity passed"},
            }
        )
        for number in range(1, 6):
            checks.append(
                {
                    "id": number,
                    "name": (
                        "copilot-pull-request-reviewer"
                        if number == 5
                        else "Publish review decision"
                    ),
                    "head_sha": head,
                    "status": "completed",
                    "conclusion": "failure",
                    "app": {"id": 15368},
                    "details_url": (
                        f"https://github.com/jplane/aw-test/actions/runs/{number}/job/{number}"
                    ),
                }
            )
        clock = [100.0]
        collector.deadline = 110

        def get(path, *, deadline=None):
            if path == "/pulls/72":
                return {"data": pr}
            number = int(path.rsplit("/", 1)[-1])
            if clock[0] + 0.29 > deadline:
                clock[0] = deadline
                return {"data": None, "error": "timeout"}
            clock[0] += 0.29
            return {
                "data": {
                    "id": number,
                    "head_sha": head,
                    "repository": {"full_name": collect.REPO},
                    "path": (
                        "dynamic/agents/copilot-pull-request-reviewer"
                        if number == 5
                        else ".github/workflows/factory-review-gate.yml"
                    ),
                }
            }

        github.get.side_effect = get
        with (
            patch.object(collect.time, "monotonic", side_effect=lambda: clock[0]),
            patch.object(collect, "closing_issues", return_value={71}),
            patch.object(collector, "issue"),
            patch.object(collector, "pages", side_effect=[checks, [], []]),
        ):
            collector.pull(72, {})
        saved = json.loads(table.get_entity("pulls", "72")["payload"])
        self.assertTrue(saved["at_gate"])
        self.assertGreater(clock[0], 101)

    def test_human_changes_request_returns_collected_pr_to_validation(self):
        table = Table()
        service = Mock()
        service.get_table_client.return_value = table
        github = Mock()
        collector = collect.Collector(service, github)
        head = "a" * 40
        pr = {
            "number": 72,
            "user": {"id": 1},
            "base": {"ref": "main", "repo": {"full_name": collect.REPO}},
            "head": {"ref": "factory/issue-71", "sha": head},
            "draft": False,
            "state": "open",
            "created_at": collect.iso(collector.now - 300),
        }
        checks = [
            {"name": name, "status": "completed", "conclusion": "success"}
            for name in ("frontend", "backend", "dashboard", "factory-policy")
        ]
        checks.append(
            {
                "name": "factory-pr-integrity-gate",
                "status": "completed",
                "conclusion": "success",
                "app": {"slug": "aw-test-review-app", "id": 6304265},
                "output": {"title": "Factory PR integrity passed"},
            }
        )
        review = {
            "id": 31,
            "user": {"type": "User", "id": 2},
            "commit_id": head,
            "state": "CHANGES_REQUESTED",
            "submitted_at": collect.iso(collector.now - 30),
        }
        collector.save("pulls", 72, {"at_gate": True, "head": head})
        github.get.return_value = {"data": pr}
        with (
            patch.object(collect, "closing_issues", return_value={71}),
            patch.object(collector, "issue"),
            patch.object(collector, "pages", side_effect=[checks, [review], []]),
        ):
            collector.pull(72, {})
        saved = json.loads(table.get_entity("pulls", "72")["payload"])
        self.assertFalse(saved["at_gate"])
        self.assertEqual(saved["validation_at"], collector.now - 30)

        # Both the clearance and a new request arrived between passes.
        for check in checks:
            check["completed_at"] = collect.iso(collector.now - 60)
        approval = {
            **review,
            "id": 32,
            "state": "APPROVED",
            "submitted_at": collect.iso(collector.now - 20),
        }
        renewed = {**review, "id": 33, "submitted_at": collect.iso(collector.now - 10)}
        with (
            patch.object(collect, "closing_issues", return_value={71}),
            patch.object(collector, "issue"),
            patch.object(
                collector,
                "pages",
                side_effect=[checks, [review, approval, renewed], []],
            ),
        ):
            collector.pull(72, {})
        saved = json.loads(table.get_entity("pulls", "72")["payload"])
        self.assertEqual(saved["validation_at"], collector.now - 10)

        # A dismissed request overlapped the one still blocking this PR.
        dismissed = {
            **review,
            "id": 30,
            "user": {"type": "User", "id": 3},
            "state": "DISMISSED",
            "submitted_at": collect.iso(collector.now - 50),
        }
        event = {
            "event": "review_dismissed",
            "dismissed_review": {"review_id": 30, "state": "changes_requested"},
            "created_at": collect.iso(collector.now - 10),
        }
        collector.save("pulls", 72, {"at_gate": True, "head": head})
        with (
            patch.object(collect, "closing_issues", return_value={71}),
            patch.object(collector, "issue"),
            patch.object(
                collector, "pages", side_effect=[checks, [review, dismissed], [event]]
            ),
        ):
            collector.pull(72, {})
        saved = json.loads(table.get_entity("pulls", "72")["payload"])
        self.assertEqual(saved["validation_at"], collector.now - 50)

    def test_retargeted_pr_releases_verified_cycle_only_after_confirmed_base_change(
        self,
    ):
        table = Table()
        service = Mock()
        service.get_table_client.return_value = table
        github = Mock()
        collector = collect.Collector(service, github)
        now = collector.now
        table.rows["control", "current"].update(
            cutover=now - 8 * collect.DAY, checked=now - 60, partial=False
        )
        collector.save("issues", 71, {"first": now - 900})
        collector.save(
            "merges",
            70,
            {
                "pr": 70,
                "issues": [71],
                "merged": now - 600,
                "complete": True,
                "parts": {"app": {"at": now - 300}},
            },
        )
        collector.save(
            "pulls", 72, {"pr": 72, "issues": [71], "head": "a" * 40, "open": True}
        )
        snap = {"generated_at": collect.iso(now)}
        self.assertIsNone(project(snap, read_lineage(table))["median"])

        # The PR was retargeted and closed before the incremental scan window.
        sources = {
            "/actions/runs": {"workflow_runs": []},
            "/issues": [],
            "/pulls": [],
            "/pulls/72": None,
        }
        github.get.side_effect = lambda path, **kwargs: {
            "data": sources[path.split("?")[0]],
            "truncated": False,
        }
        with self.assertRaisesRegex(ValueError, "Pull request evidence unavailable"):
            collect.Collector(service, github).reconcile()
        self.assertTrue(json.loads(table.get_entity("pulls", "72")["payload"])["open"])
        sources["/pulls/72"] = {
            "state": "closed",
            "base": {"ref": "release", "repo": {"full_name": collect.REPO}},
        }
        for _ in range(2):
            collect.Collector(service, github).reconcile()
            result = project(snap, read_lineage(table))
            self.assertFalse(result["cycle_partial"])
            self.assertEqual(result["median"], 600)
            self.assertEqual(result["cycles"][0]["prs"], [70])

    def test_reopening_restarts_collected_validation_even_if_closure_was_missed(self):
        service = Mock()
        table = Table()
        service.get_table_client.return_value = table
        github = Mock()
        collector = collect.Collector(service, github)
        now = collector.now
        head = "a" * 40
        github.get.return_value = {
            "data": {
                "state": "open",
                "draft": True,
                "head": {"ref": "topic", "sha": head},
                "base": {"ref": "main", "repo": {"full_name": collect.REPO}},
                "created_at": collect.iso(now - 900),
            }
        }
        events = [
            {"event": "closed", "created_at": collect.iso(now - 100)},
            {"event": "reopened", "created_at": collect.iso(now - 10)},
        ]

        def refresh(history):
            with (
                patch.object(collect, "closing_issues", return_value={71}),
                patch.object(collector, "issue"),
                patch.object(
                    collector,
                    "pages",
                    side_effect=lambda path, *args: (
                        history if path == "/issues/72/events" else []
                    ),
                ),
            ):
                collector.pull(72, {})
            return json.loads(table.get_entity("pulls", "72")["payload"])

        collector.save(
            "pulls", 72, {"pr": 72, "head": head, "open": False, "closed": now - 100}
        )
        self.assertIsNone(refresh([])["validation_at"])
        older = [{"event": "reopened", "created_at": collect.iso(now - 200)}]
        self.assertIsNone(refresh(older)["validation_at"])
        self.assertEqual(refresh(events)["validation_at"], now - 10)
        collector.save(
            "pulls",
            72,
            {"pr": 72, "head": head, "open": True, "validation_at": now - 400},
        )
        self.assertEqual(refresh(events)["validation_at"], now - 10)

    def test_open_pr_returning_to_main_refreshes_links_without_reusing_old_age(self):
        service = Mock()
        table = Table()
        service.get_table_client.return_value = table
        github = Mock()
        collector = collect.Collector(service, github)
        pr = {
            "state": "open",
            "head": {"ref": "topic", "sha": "a" * 40},
            "base": {"ref": "release", "repo": {"full_name": collect.REPO}},
            "created_at": collect.iso(collector.now - 900),
        }
        github.get.return_value = {"data": pr}
        collector.save("pulls", 72, {"pr": 72, "open": True, "issues": [71]})
        collector.pull(72, {})
        off_main = json.loads(table.get_entity("pulls", "72")["payload"])
        self.assertFalse(off_main["open"])
        self.assertNotIn("closed", off_main)
        pr["base"]["ref"] = "main"
        with (
            patch.object(collect, "closing_issues", return_value={73}),
            patch.object(collector, "issue"),
            patch.object(collector, "pages", return_value=[]),
        ):
            collector.pull(72, {})
        restored = json.loads(table.get_entity("pulls", "72")["payload"])
        self.assertTrue(restored["open"])
        self.assertEqual(restored["issues"], [73])
        self.assertIsNone(restored["validation_at"])

    def test_recovered_admission_revisits_a_closed_pr_with_missing_link(self):
        service = Mock()
        table = Table()
        service.get_table_client.return_value = table
        github = Mock()
        github.get.side_effect = lambda path, **kwargs: {
            "data": {"workflow_runs": []} if path.startswith("/actions/runs?") else [],
            "truncated": False,
        }
        collector = collect.Collector(service, github)
        collector.save("pulls", 72, {"pr": 72, "open": False, "issues": []})
        collector.save(
            "runs",
            "5:2",
            {
                "id": 5,
                "attempt": 2,
                "at": collector.start,
                "state": "created",
                "pr": 72,
                "issue": 71,
            },
        )
        with patch.object(collector, "pull") as revisit:
            collector.reconcile()
        revisit.assert_called_once_with(72, {72: 71})

    def test_attempt_scoped_worker_link_requires_a_successful_same_repo_output(self):
        now = 1735689600
        table = Table()
        service = Mock()
        service.get_table_client.return_value = table
        github = Mock()
        github.get.side_effect = lambda path, **kwargs: {
            "data": {"artifacts": []} if "/artifacts?" in path else [],
            "truncated": False,
        }
        run = {
            "id": 5,
            "workflow_id": 12,
            "path": collect.WORKER,
            "event": "issues",
            "status": "completed",
            "run_attempt": 1,
            "conclusion": "success",
            "created_at": collect.iso(now),
            "updated_at": collect.iso(now + 20),
        }
        collector = collect.Collector(service, github)
        valid = {
            "type": "create_pull_request",
            "status": "success",
            "staged": False,
            "url": "https://github.com/jplane/aw-test/pull/22",
        }
        with (
            patch.object(collect.server, "gh_aw_usage", return_value={"runs": []}),
            patch.object(collect, "admission", return_value=7),
            patch.object(collect, "artifact") as artifact,
        ):
            for item in (
                {**valid, "staged": True},
                {**valid, "url": "https://github.com/other/repo/pull/22"},
                {**valid, "status": "failure"},
            ):
                artifact.return_value = [item]
                self.assertEqual(collector.run_record(run)["state"], "unresolved")
            artifact.return_value = [valid]
            self.assertEqual(collector.run_record(run)["pr"], 22)
            artifact.return_value = [{**valid, "type": "report_incomplete"}]
            self.assertEqual(collector.run_record(run)["state"], "blocked")
            self.assertEqual(
                collector.run_record({**run, "run_attempt": 2})["state"], "unresolved"
            )

    def test_relabel_does_not_reset_first_ready_or_backfill_earlier_cycles(self):
        events = [labeled(300), labeled(200, "unlabeled"), labeled(100)]
        for order in (events, list(reversed(events))):
            self.assertEqual(collect.issue_times(order, 10, 50)["first"], 100)
            self.assertEqual(collect.issue_times(order, 10, 50)["ready"], 300)
            self.assertIsNone(collect.issue_times(order, 10, 150)["first"])

    def test_return_to_backlog_after_merge_excludes_old_delivery_until_rework_ships(
        self,
    ):
        now = 1735689600
        cutover = now - 8 * collect.DAY
        snap = {
            "generated_at": collect.iso(now),
            "issues": {"data": [{"number": 7, "title": "Rework", "labels": []}]},
        }
        first = {
            "issues": [7],
            "pr": 8,
            "merged": now - 600,
            "complete": True,
            "parts": {"app": {"at": now - 300}},
        }
        events = [labeled(now - 900), labeled(now - 400, "unlabeled")]
        for extra in ([], [labeled(now - 500, "unlabeled"), labeled(now - 450)]):
            info = collect.issue_times(events + extra, now - 1000, cutover)
            history = {"cutover": cutover, "issues": {"7": info}, "merges": [first]}
            result = project(snap, history)
            self.assertEqual(
                [(i["stage"], i["since"]) for i in result["items"]],
                [("backlog", now - 400)],
            )
            self.assertFalse(result["cycles"])
            self.assertIsNone(result["median"])
            self.assertFalse(result["cycle_partial"])
            history["merges"].append(
                {
                    **first,
                    "pr": 9,
                    "merged": now - 200,
                    "parts": {"app": {"at": now - 50}},
                }
            )
            shipped = project(snap, history)
            self.assertFalse(shipped["items"])
            self.assertEqual(shipped["median"], 850)

        # Removing a leftover label after closure does not reopen the work.
        closed = collect.issue_times(events, now - 1000, cutover)
        closed["closed"] = now - 600
        result = project(
            {"generated_at": collect.iso(now)},
            {"cutover": cutover, "issues": {"7": closed}, "merges": [first]},
        )
        self.assertEqual(result["median"], 600)

    def test_changed_inputs_and_first_verified_descendant(self):
        files = [
            {
                "filename": "src/app/frontend/src/page.tsx",
                "previous_filename": "src/factory/dashboard/app.js",
            }
        ]
        self.assertEqual(collect.components(files), {"app", "dashboard"})
        self.assertFalse(collect.components([{"filename": "docs/AZURE.md"}]))
        merge = {"merged": 10, "sha": "a", "parts": {"app": None, "dashboard": None}}
        releases = [
            {"at": 40, "sha": "b", "component": "app"},
            {"at": 30, "sha": "c", "component": "app"},
            {"at": 25, "sha": "d", "component": "app"},
            {"at": 9, "sha": "a", "component": "dashboard"},
        ]
        for rows in (releases, releases[::-1]):
            collect.confirm(
                merge, rows, lambda base, head: "diverged" if head == "d" else "ahead"
            )
            self.assertEqual(merge["parts"]["app"]["at"], 30)
            self.assertIsNone(merge["parts"]["dashboard"])

    def test_unchanged_disposition_is_ancestry_bound_and_survives_later_rollouts(self):
        merge = {"merged": 10, "sha": "a" * 40, "parts": {"app": None}}
        marker = {
            "RowKey": "unchanged:0000000000020000:12345678-1234-1234-1234-123456789abc",
            "verified_at": 20,
            "schema": 2,
            "receipt": json.dumps(
                {
                    "source_sha": "b" * 40,
                    "serving_sha": "c" * 40,
                    "manifest_digest": "sha256:" + "d" * 64,
                    "publication_run_id": 77,
                    "publication_run_attempt": 1,
                }
            ),
        }
        unchanged = collect.receipt(marker, "app")
        self.assertTrue(unchanged["unchanged"])
        self.assertFalse(collect.confirm(merge, [unchanged], lambda *_: "diverged"))
        self.assertIsNone(merge["parts"]["app"])
        deployed = {"at": 30, "sha": "e" * 40, "component": "app"}
        self.assertTrue(
            collect.confirm(merge, [deployed, unchanged], lambda *_: "ahead")
        )
        self.assertEqual(merge["parts"]["app"], unchanged)
        self.assertFalse(collect.confirm(merge, [deployed], lambda *_: "ahead"))
        self.assertEqual(merge["parts"]["app"], unchanged)

    def test_later_unchanged_pr_preserves_the_original_delivery_cycle(self):
        now = 1735689600
        first = {
            "issues": [7],
            "pr": 8,
            "sha": "a" * 40,
            "merged": now - 600,
            "complete": True,
            "parts": {"app": None},
        }
        later = {
            **first,
            "pr": 9,
            "sha": "b" * 40,
            "merged": now - 200,
            "parts": {"app": None},
        }
        history = {
            "cutover": now - 8 * collect.DAY,
            "issues": {"7": {"first": now - 900}},
            "merges": [first, later],
        }
        snapshot = {"generated_at": collect.iso(now)}
        deployed = {"component": "app", "sha": first["sha"], "at": now - 300}
        unchanged = {
            "component": "app",
            "sha": later["sha"],
            "at": now - 100,
            "unchanged": True,
        }
        unrelated = {"component": "app", "sha": "c" * 40, "at": now - 50}
        collect.confirm(first, [deployed], lambda *_: "ahead")
        self.assertIsNone(project(snapshot, history)["median"])
        for merge in history["merges"]:
            collect.confirm(merge, [unrelated, unchanged, deployed], lambda *_: "ahead")
            collect.confirm(merge, [unrelated], lambda *_: "ahead")
        result = project(snapshot, history)
        self.assertEqual(result["pending"], [])
        self.assertEqual(result["median"], 600)
        self.assertEqual(len(result["cycles"]), 1)
        self.assertEqual(result["cycles"][0]["releases"], [deployed])
        self.assertEqual(result["cycles"][0]["at"], deployed["at"])
        snapshot["generated_at"] = collect.iso(deployed["at"] + 7 * collect.DAY)
        self.assertFalse(project(snapshot, history)["cycles"])

    def test_reconciliation_replays_verified_rollout_once_with_no_configuration_leak(
        self,
    ):
        now = 1735689600
        tables = {
            name: Table()
            for name in (
                "factorylineage",
                "deploymentsapp",
                "deploymentsdashboard",
            )
        }
        table = tables["factorylineage"]
        table.create_entity(
            {
                "PartitionKey": "control",
                "RowKey": "current",
                "checked": now - 400,
                "cutover": now - 500,
                "partial": False,
            }
        )
        service = Mock()
        service.get_table_client.side_effect = tables.__getitem__
        sha = "a" * 40
        release = {
            "source_sha": sha,
            "publication_run_id": 77,
            "publication_run_attempt": 1,
            "manifest_digest": "sha256:" + "a" * 64,
            "revisions": {
                "dashboard": {
                    "name": "revision",
                    "image": "ghcr.io/jplane/aw-test-factory-dashboard@sha256:"
                    + "b" * 64,
                }
            },
        }
        tables["deploymentsdashboard"].create_entity(
            {
                "PartitionKey": "dashboard",
                "RowKey": "event:1",
                "schema": 2,
                "verified_at": now - 10,
                "receipt": json.dumps(release),
            }
        )

        def get(path, **kwargs):
            responses = {
                "/actions/runs": {"workflow_runs": []},
                "/issues": [{"number": 2, "pull_request": {}}],
                "/pulls": [],
                "/pulls/2": {
                    "base": {"ref": "main", "repo": {"full_name": collect.REPO}},
                    "head": {"sha": "b" * 40},
                    "state": "closed",
                    "created_at": collect.iso(now - 200),
                    "merged_at": collect.iso(now - 80),
                    "changed_files": 1,
                    "merge_commit_sha": sha,
                },
                "/pulls/2/files": [{"filename": "src/factory/factory_telemetry.py"}],
                "/pulls/2/reviews": [],
                "/commits/" + "b" * 40 + "/check-runs": {"check_runs": []},
                "/issues/1": {
                    "created_at": collect.iso(now - 400),
                    "closed_at": collect.iso(now - 80),
                },
                "/issues/1/events": [labeled(now - 300)],
            }
            return {"data": responses[path.split("?")[0]], "truncated": False}

        github = Mock()
        github.get.side_effect = get
        with (
            patch.object(collect, "closing_issues", return_value={1}),
            patch.object(collect.time, "time", return_value=now),
        ):
            for _ in range(2):
                collect.Collector(service, github).reconcile()
        history = read_lineage(table)
        result = project({"generated_at": collect.iso(now)}, history)
        self.assertEqual(result["median"], 290)
        self.assertEqual(len(result["cycles"]), 1)
        self.assertFalse(result["pending"])
        self.assertEqual(
            [r["component"] for r in result["cycles"][0]["releases"]], ["dashboard"]
        )
        self.assertEqual(result["cycles"][0]["releases"][0]["publication"], 77)
        self.assertNotIn("image", json.dumps(result))

        row = table.rows["merges", "2"]
        old = json.loads(row["payload"])
        old["parts"]["relay"] = None
        row["payload"] = json.dumps(old)
        with (
            patch.object(collect, "closing_issues", return_value={1}),
            patch.object(collect.time, "time", return_value=now),
        ):
            for _ in range(2):
                collect.Collector(service, github).reconcile()
        history = read_lineage(table)
        merge = history["merges"][0]
        self.assertNotIn("relay", merge["parts"])
        self.assertEqual(merge["retired_parts"], {"relay": None})
        self.assertEqual(merge["parts"]["dashboard"]["publication"], 77)
        result = project({"generated_at": collect.iso(now)}, history)
        self.assertFalse(result["pending"])
        self.assertFalse(result["cycles"])

    def test_retirement_preserves_unresolved_evidence_and_resolved_relay_receipts(self):
        merge = {"parts": {"app": None, "relay": None}}
        self.assertTrue(collect.retire_unresolved_relay(merge))
        self.assertEqual(
            merge, {"parts": {"app": None}, "retired_parts": {"relay": None}}
        )
        self.assertFalse(collect.retire_unresolved_relay(merge))
        resolved = {"parts": {"relay": {"at": 123}}}
        self.assertFalse(collect.retire_unresolved_relay(resolved))
        self.assertEqual(resolved["parts"]["relay"], {"at": 123})
