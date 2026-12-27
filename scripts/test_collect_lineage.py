import json
import unittest
from unittest.mock import Mock, patch

import collect_lineage as collect
from azure.core.exceptions import ResourceNotFoundError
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

    def query_entities(self, *, parameters, **kwargs):
        return [
            r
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


class CollectorTests(unittest.TestCase):
    def test_interrupted_collection_never_returns_a_half_written_cycle(self):
        table = Table()
        service = Mock()
        service.get_table_client.return_value = table
        github = Mock()
        github.get.return_value = {"data": None}
        with self.assertRaisesRegex(ValueError, "retain checkpoint"):
            collect.Collector(service, github).reconcile()
        result = collect.read_lineage(table)
        self.assertTrue(result["partial"])
        self.assertNotIn("merges", result)
        self.assertEqual(result["checked"], 0)

    def test_attempt_scoped_worker_link_requires_a_successful_same_repo_output(self):
        now = 1735689600
        table = Table()
        service = Mock()
        service.get_table_client.return_value = table
        github = Mock()
        github.get.return_value = {"data": {"artifacts": []}, "truncated": False}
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
                "deploymentsrelay",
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
                "/pulls/2/files": [{"filename": "src/factory/dashboard/app.js"}],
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
        history = collect.read_lineage(table)
        result = project({"generated_at": collect.iso(now)}, history)
        self.assertEqual(result["median"], 290)
        self.assertEqual(len(result["cycles"]), 1)
        self.assertEqual(result["cycles"][0]["releases"][0]["publication"], 77)
        self.assertNotIn("image", json.dumps(result))
