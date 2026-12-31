"""Reconcile trusted GitHub / deployment evidence; never run code from a PR."""

import json
import os
import re
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from azure.core import MatchConditions
from azure.core.exceptions import ResourceNotFoundError
from azure.data.tables import TableServiceClient
from azure.identity import AzureCliCredential

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/factory/dashboard"))
import server
from build_release import COMMON_INPUTS, INPUTS
from cloud_status import COMPONENTS, lineage_item, lineage_rows, receipt
from lineage import (
    ACTIVE,
    DAY,
    REPO,
    WORKER,
    admission,
    artifact,
    linked_issues,
    open_wait_start,
    positive,
    pr_state,
    pull_reopening,
    readiness_checks,
    timestamp,
    validation_start,
)
from security_lineage import SECURITY_ERRORS, Security, SecurityLimit


def iso(seconds):
    return datetime.fromtimestamp(seconds, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def components(files):
    names = {
        path
        for file in files
        for path in (file["filename"], file.get("previous_filename"))
        if path
    }
    if names.intersection(COMMON_INPUTS):
        return set(COMPONENTS)
    affected = set()
    for name in names:
        for image, prefixes in INPUTS.items():
            if name.startswith(prefixes):
                affected.add(
                    "app"
                    if image.startswith("app-")
                    else image.removeprefix("factory-")
                )
        if name in ("infra/azure/application.bicep", "infra/azure/database-job.bicep"):
            affected.add("app")
        if name == "infra/azure/factory.bicep":
            affected.add("dashboard")
    return affected


def confirm(merge, releases, compare):
    changed = False
    for release in sorted(releases, key=lambda r: (r["at"], r.get("unchanged", False))):
        component = release["component"]
        if component not in merge["parts"] or release["at"] < merge["merged"]:
            continue
        old = merge["parts"][component]
        if old and old["at"] <= release["at"]:
            continue
        if (
            merge["sha"] == release["sha"]
            or compare(merge["sha"], release["sha"]) == "ahead"
        ):
            merge["parts"][component] = release
            changed = True
    return changed


def retire_unresolved_relay(merge):
    if "relay" not in merge["parts"] or merge["parts"]["relay"] is not None:
        return False
    merge.setdefault("retired_parts", {})["relay"] = merge["parts"].pop("relay")
    return True


def issue_times(events, created, cutover):
    fields = {
        "first": None,
        "ready": None,
        "backlog": created if created >= cutover else None,
        "reopened": None,
    }
    seen = False
    for event in sorted(
        events, key=lambda e: (e.get("created_at", ""), e.get("id", 0))
    ):
        at = timestamp(event.get("created_at"))
        if not at:
            continue
        kind = event["event"]
        if kind == "reopened":
            fields["reopened"] = at if at >= cutover else None
            fields["backlog"] = fields["reopened"]
        if (event.get("label") or {}).get("name") != "factory:ready":
            continue
        if kind == "labeled":
            fields["ready"] = at if at >= cutover else None
            if not seen and at >= cutover:
                fields["first"] = at
                fields["event"] = event["id"]
            seen = True
        elif kind == "unlabeled":
            fields["ready"] = None
            fields["backlog"] = at if at >= cutover else None
    return fields


def closing_issues(number, *, timeout=20):
    # Only GitHub's explicit links, not arbitrary references in titles or bodies.
    query = """query($n:Int!){repository(owner:"jplane",name:"aw-test"){
      pullRequest(number:$n){closingIssuesReferences(first:100){
      pageInfo{hasNextPage} nodes{number repository{nameWithOwner}}}}}}"""
    raw = subprocess.check_output(
        ["gh", "api", "graphql", "-f", "query=" + query, "-F", f"n={number}"],
        timeout=timeout,
    )
    links = json.loads(raw)["data"]["repository"]["pullRequest"][
        "closingIssuesReferences"
    ]
    if links["pageInfo"]["hasNextPage"]:
        raise ValueError("Incomplete PR links")
    return {
        i["number"] for i in links["nodes"] if i["repository"]["nameWithOwner"] == REPO
    }


class RunHistoryLimitError(ValueError):
    pass


class Collector:
    def __init__(self, service, github, *, read_only=False):
        self.service = service
        self.table = service.get_table_client("factorylineage")
        self.github = github
        self.workflow_sha = os.getenv("GITHUB_WORKFLOW_SHA")
        self.security_bindings = {}
        self.security_binding_failed = False
        self.security_binding_deadline = None
        self.security_binding_reads = 0
        self.security_private_read = False
        self.security_checked_issues = {}
        self.now = int(time.time())
        self.deadline = time.monotonic() + 480
        self.run_pages_left = 100
        try:
            state = self.table.get_entity("control", "current")
        except ResourceNotFoundError:
            if read_only:
                raise
            self.table.create_entity(
                {
                    "PartitionKey": "control",
                    "RowKey": "current",
                    "cutover": self.now,
                    "checked": 0,
                    "partial": True,
                }
            )
            state = self.table.get_entity("control", "current")
        self.start = state["cutover"]
        self.since = max(self.start, state["checked"] - 3600)
        self.state = state

    def rows(self, partition, *, before=None):
        return lineage_rows(self.table, partition, self.deadline, before=before)

    def save(self, part, key, item):
        payload = json.dumps(
            item, separators=(",", ":"), allow_nan=False, sort_keys=True
        )
        if len(payload.encode("utf-16-le")) > 60000:
            raise ValueError("Lineage record exceeds table limits")
        entity = {
            "PartitionKey": part,
            "RowKey": str(key),
            "schema": 1,
            "repo": REPO,
            "ingested": self.now,
            "payload": payload,
        }
        try:
            previous = self.table.get_entity(part, str(key))
        except ResourceNotFoundError:
            self.table.create_entity(entity)
        else:
            if previous["payload"] != payload:
                self.table.update_entity(
                    entity,
                    mode="replace",
                    etag=previous.metadata["etag"],
                    match_condition=MatchConditions.IfNotModified,
                )

    def pages(self, path, key=None):
        sep = "&" if "?" in path else "?"
        for page in range(1, 51):
            if self.security_private_read and page > 3:
                raise SecurityLimit("Private lineage page limit")
            if time.monotonic() >= self.deadline:
                raise TimeoutError("Lineage read budget exhausted; retain checkpoint")
            if key == "workflow_runs":
                if self.run_pages_left <= 0:
                    raise ValueError(
                        "GitHub run-history request budget exceeded; retain checkpoint"
                    )
                self.run_pages_left -= 1
            result = self.github.get(
                f"{path}{sep}per_page=100&page={page}", deadline=self.deadline
            )
            if result.get("data") is None:
                raise ValueError("GitHub source unavailable; retain checkpoint")
            if key == "workflow_runs" and result["data"].get("total_count", 0) > 1000:
                raise RunHistoryLimitError(
                    "Filtered GitHub run history exceeds GitHub's result limit"
                )
            yield from result["data"][key] if key else result["data"]
            if not result["truncated"]:
                return
        raise ValueError("GitHub pagination budget exceeded")

    def run_window(self, start, end):
        path = f"/actions/runs?branch=main&created={iso(start)}..{iso(end)}"
        try:
            # A later page can exceed the limit while new runs are being created.
            runs = list(self.pages(path, "workflow_runs"))
        except RunHistoryLimitError as error:
            if start == end:
                raise ValueError(
                    "GitHub run history exceeds the result limit in one second; "
                    "retain checkpoint"
                ) from error
            middle = (start + end) // 2
            yield from self.run_window(middle + 1, end)
            yield from self.run_window(start, middle)
        else:
            yield from runs

    def retry_pull(self, issue, start, end):
        """A retry's run-wide safe-output artifact cannot identify its PR."""
        if not positive(issue) or not start or not end or end < start:
            return None
        path = f"/pulls?state=all&base=main&head=jplane%3Afactory%2Fissue-{issue}"
        matches = {
            pr["number"]
            for pr in self.pages(path)
            if positive(pr.get("number"))
            and server.factory_issue(pr) == issue
            and start <= (timestamp(pr.get("created_at")) or 0) <= end
        }
        return matches.pop() if len(matches) == 1 else None

    def run_record(self, run, *, latest=True, known_issue=None):
        number = run["id"]
        attempt = run["run_attempt"]
        record = {
            "id": number,
            "attempt": attempt,
            "at": timestamp(run.get("run_started_at") or run["created_at"]),
            "state": run["conclusion"] or run["status"],
        }
        workflow = {
            "id": run["workflow_id"],
            "path": run["path"],
            "name": Path(run["path"]).name.removesuffix(".lock.yml"),
        }
        # These two artifacts are scoped to a run, not an attempt. After a
        # retry only the explicitly numbered admission can still be attributed.
        unambiguous = latest and attempt == 1
        if unambiguous:
            usage = server.gh_aw_usage(
                self.github,
                {"workflows": [workflow]},
                {"workflow_runs": [run]},
                cutoff=self.start,
            )
            if usage["runs"]:
                record["usage"] = usage["runs"][0]
            if usage.get("error") == "Could not load agent usage data.":
                record["usage_error"] = usage["error"]
        if run["path"] != WORKER or run["event"] != "issues":
            return record
        items = list(self.pages(f"/actions/runs/{number}/artifacts", "artifacts"))
        issue = known_issue or admission(self.github, run, items, self.deadline)
        if not issue:
            if any(
                a.get("name") == f"factory-admission-{attempt}" and not a.get("expired")
                for a in items
            ):
                record["admission_pending"] = True
            return record
        record["issue"] = issue
        if run["status"] == "completed":
            record["end"] = timestamp(run["updated_at"])
            executions = (
                artifact(
                    self.github,
                    items,
                    "safe-outputs-items",
                    "safe-output-executions.jsonl",
                    self.deadline,
                )
                if unambiguous
                else []
            )
            if record["state"] == "success":
                record["state"] = "unresolved"
                if not unambiguous:
                    pr = self.retry_pull(
                        issue, timestamp(run.get("run_started_at")), record["end"]
                    )
                    if pr:
                        record.update(pr=pr, state="created")
            for row in executions:
                if row.get("status") != "success" or row.get("staged"):
                    continue
                if row["type"] == "create_pull_request":
                    match = re.fullmatch(
                        r"https://github\.com/jplane/aw-test/pull/([1-9][0-9]*)",
                        row.get("url", ""),
                    )
                    if match:
                        record.update(pr=int(match[1]), state="created")
                        break
                if row["type"] in (
                    "report_incomplete",
                    "report_missing_data",
                    "report_missing_tool",
                    "noop",
                ):
                    record["state"] = "noop" if row["type"] == "noop" else "blocked"
        return record

    @staticmethod
    def trusted_run(run):
        return (
            (run.get("path") or "").endswith(".lock.yml")
            and run.get("head_branch") == "main"
            and (run.get("head_repository") or {}).get("full_name") == REPO
            and (run.get("repository") or {}).get("full_name") == REPO
            and positive(run.get("id"))
            and positive(run.get("run_attempt"))
        )

    def attempt(self, number, attempt):
        run = self.github.get(
            f"/actions/runs/{number}/attempts/{attempt}", deadline=self.deadline
        ).get("data")
        if (
            not run
            or not self.trusted_run(run)
            or run["id"] != number
            or run["run_attempt"] != attempt
        ):
            raise ValueError("Missing or mismatched run attempt; retain checkpoint")
        return run

    def runs(self, stored):
        # Keep looking for late artifacts during the reporting window, but
        # never move the recovery boundary forward past an older checkpoint.
        since = max(self.start, min(self.since, self.now - DAY))
        records = {}
        outside_window = set()
        for run in stored:
            key = run["id"], run["attempt"]
            if (
                run["at"] < since
                and run["state"] not in ACTIVE
                and not run.get("pr")
                and not run.get("admission_pending")
            ):
                # Retain the replay boundary, not the entire old usage payload.
                outside_window.add(key)
            else:
                records[key] = run
        unfinished = {
            key
            for key, r in records.items()
            if r["state"] in ACTIVE or r.get("admission_pending")
        }

        def observe(run, *, latest):
            key = (run["id"], run["run_attempt"])
            old = records.get(key, {})
            at = timestamp(run.get("run_started_at") or run.get("created_at"))
            if not at:
                raise ValueError("Missing run time; retain checkpoint")
            if at < self.start or (at < since and key not in unfinished):
                return False
            unfinished.discard(key)
            worker = run["path"] == WORKER and run["event"] == "issues"
            if (
                (not worker or old.get("issue"))
                and (
                    (old.get("usage") and not old.get("usage_error"))
                    or not latest
                    or key[1] > 1
                )
                and old.get("state")
                in (
                    "created",
                    "success",
                    "noop",
                    "blocked",
                    "failure",
                    "timed_out",
                    "startup_failure",
                )
            ):
                return True
            record = self.run_record(run, latest=latest, known_issue=old.get("issue"))
            records[key] = {**old, **record}
            if not record.get("usage_error"):
                records[key].pop("usage_error", None)
            if not record.get("admission_pending"):
                records[key].pop("admission_pending", None)
            self.save("runs", f"{key[0]}:{key[1]}", records[key])
            return True

        # GitHub filters on the original creation date, including for reruns.
        # Cover the 30-day retry horizon in bounded, nonoverlapping slices.
        end = self.now
        while end >= since - 30 * DAY:
            start = max(since - 30 * DAY, end - 7 * DAY + 1)
            for run in self.run_window(start, end):
                if not self.trusted_run(run) or not observe(run, latest=True):
                    continue
                number = run["id"]
                for attempt in range(run["run_attempt"] - 1, 0, -1):
                    # A failed pass may have saved newer attempts before a gap.
                    if (number, attempt) in outside_window:
                        break
                    stored_attempt = records.get((number, attempt))
                    if stored_attempt is not None:
                        if stored_attempt["at"] < since:
                            break
                        continue
                    if not observe(self.attempt(number, attempt), latest=False):
                        break
            end = start - 1

        # The listing only returns the newest attempt. Refresh superseded and
        # long-running attempts even when they no longer appear in that listing.
        for number, attempt in sorted(unfinished):
            observe(self.attempt(number, attempt), latest=False)
        return records.values()

    @contextmanager
    def private_binding_budget(self):
        if self.security_private_read:
            yield
            return
        if self.security_binding_deadline is None:
            self.security_binding_deadline = min(
                self.deadline - 60, time.monotonic() + 30
            )
        if time.monotonic() + 3 >= self.security_binding_deadline:
            raise TimeoutError("Private lineage deadline")
        if self.security_binding_reads >= 30:
            raise SecurityLimit("Private lineage request limit")
        self.security_binding_reads += 1
        deadline = self.deadline
        self.deadline = self.security_binding_deadline
        self.security_private_read = True
        try:
            yield
        finally:
            self.deadline = deadline
            self.security_private_read = False

    def bound_issue(self, number):
        if number in self.security_checked_issues:
            return self.security_checked_issues[number]
        with self.private_binding_budget():
            item = self.github.get(f"/issues/{number}", deadline=self.deadline)["data"]
            if not item or item.get("pull_request"):
                raise ValueError("Invalid private issue binding")
            closed = timestamp(item.get("closed_at"))
            if (
                item.get("state") == "closed"
                and closed
                and closed < self.now - 30 * DAY
            ):
                self.security_checked_issues[number] = False
                return False
            self.issue(number, item=item)
            self.security_checked_issues[number] = True
            return True

    def pull(self, number, worker_links):
        pr = self.github.get(f"/pulls/{number}", deadline=self.deadline)["data"]
        if not pr:
            raise ValueError("Pull request evidence unavailable")
        base = pr["base"]
        if (
            base["repo"]["full_name"] != REPO
            or not isinstance(base["ref"], str)
            or not base["ref"]
        ):
            raise ValueError("Invalid pull request base")
        try:
            previous = lineage_item(self.table.get_entity("pulls", str(number)))
        except ResourceNotFoundError:
            previous = {}
        if base["ref"] != "main":
            # Retargeting ends main's active link, not the PR itself. Do not
            # invent a close time or carry the old validation age back to main.
            if previous.get("open") or number in worker_links:
                self.save(
                    "pulls",
                    number,
                    {
                        "pr": number,
                        "issues": [],
                        "open": False,
                        "off_main": True,
                        "validation_at": None,
                    },
                )
            return
        ids = (
            closing_issues(
                number, timeout=min(20, max(1, self.deadline - time.monotonic()))
            )
            if self.security_private_read
            else closing_issues(number)
        )
        worker = worker_links.get(number)
        if (
            worker
            and pr["head"]["ref"] == f"factory/issue-{worker}"
            and (pr["head"].get("repo") or {}).get("full_name") == REPO
        ):
            ids.add(worker)
        head = pr["head"]["sha"]
        previous_ids = (
            set(previous.get("security_issues", [])) - ids
            if previous.get("head") == head
            else set()
        )
        bindings = {
            issue
            for issue, expected in (self.security_bindings or {}).get(number, [])
            if head == expected and issue not in ids
        }
        private_ids = (
            previous_ids if self.security_bindings is None else bindings & previous_ids
        )
        if self.security_private_read:
            for issue in sorted(bindings):
                try:
                    if self.bound_issue(issue):
                        private_ids.add(issue)
                    else:
                        private_ids.discard(issue)
                except SecurityLimit:
                    continue
                except SECURITY_ERRORS:
                    self.security_binding_failed = True
        item = {
            "pr": number,
            "issues": sorted(ids),
            "head": head,
            "open": pr["state"] == "open",
            "created": timestamp(pr["created_at"]),
        }
        if private_ids:
            item["security_issues"] = sorted(private_ids)
        if pr.get("closed_at"):
            item["closed"] = timestamp(pr["closed_at"])
        merged = timestamp(pr.get("merged_at"))
        if merged and merged >= self.start:
            files = list(self.pages(f"/pulls/{number}/files"))
            parts = components(files)
            new = {
                "pr": number,
                "issues": sorted(ids),
                "sha": pr["merge_commit_sha"],
                "merged": merged,
                "complete": len(files) == pr["changed_files"],
                "parts": dict.fromkeys(parts),
            }
            if private_ids:
                new["security_issues"] = sorted(private_ids)
                new["head"] = head
            try:
                old = json.loads(
                    self.table.get_entity("merges", str(number))["payload"]
                )
                if old["sha"] == new["sha"]:
                    new["parts"].update(old["parts"])
                    if "retired_parts" in old:
                        new["retired_parts"] = old["retired_parts"]
            except ResourceNotFoundError:
                pass
            self.save("merges", number, new)
        if (ids or (self.security_private_read and private_ids)) and (
            merged or item["open"]
        ):
            checks = list(self.pages(f"/commits/{head}/check-runs", "check_runs"))
            reviews = list(self.pages(f"/pulls/{number}/reviews"))
            events = []
            reopening = {}
            if item["open"]:
                events = list(self.pages(f"/issues/{number}/events"))
                reopening = pull_reopening(events, previous)
                item.update(reopening)
            check_state = server.sanitize_check_result(
                {"data": {"check_runs": checks}},
                self.github,
                min(
                    time.monotonic()
                    + max(
                        1,
                        0.25
                        + server.PROVENANCE_LOOKUP_SECONDS
                        * server.provenance_lookup_count(checks),
                    ),
                    self.deadline - 3,
                ),
            )
            decisions = server.review_decisions(pr, reviews, events)
            reviewed = {**pr, **decisions, **reopening, "head_sha": head}
            stage, status, _ = pr_state(reviewed, check_state)
            item["at_gate"] = stage in ("approve", "delivery")
            if (
                not item["at_gate"]
                and status == "Checks unknown"
                and previous.get("at_gate")
                and previous.get("head") == head
            ):
                known_state = {
                    **check_state,
                    "data": {"check_runs": readiness_checks(check_state)},
                }
                known_stage, _, _ = pr_state(reviewed, known_state)
                item["at_gate"] = known_stage in ("approve", "delivery")
            if not item["at_gate"]:
                # A changed head after review is a new validation interval. Only
                # use a source event; polling time would understate the wait.
                if previous.get("at_gate") and previous["head"] != head:
                    starts = [
                        timestamp(c.get("started_at"))
                        for c in readiness_checks(check_state)
                        if c.get("started_at")
                    ]
                    since = min(starts) if starts and all(starts) else None
                else:
                    since = validation_start(reviewed, check_state, previous, status)
                item["validation_at"] = open_wait_start(since, item)
            for kind, events, time_key in (
                ("check", checks, "completed_at"),
                ("review", reviews, "submitted_at"),
            ):
                for event in events:
                    at = timestamp(event.get(time_key))
                    if at and at >= self.start and event.get("commit_id", head) == head:
                        self.save(
                            "audit",
                            f"{kind}:{event['id']}",
                            {
                                "pr": number,
                                "head": head,
                                "at": at,
                                "result": event.get("conclusion") or event.get("state"),
                            },
                        )
        elif (
            private_ids
            and item["open"]
            and previous.get("open")
            and previous["head"] == head
        ):
            for key in ("at_gate", "validation_at", "reopened_at", "last_closed_at"):
                if key in previous:
                    item[key] = previous[key]
        self.save("pulls", number, item)
        for issue in ids:
            self.issue(issue)

    def issue(self, number, *, item=None):
        if number in self.seen:
            return
        if item is None:
            item = self.github.get(f"/issues/{number}", deadline=self.deadline)["data"]
        if not item or item.get("pull_request"):
            raise ValueError("Invalid issue evidence")
        events = list(self.pages(f"/issues/{number}/events"))
        for event in events:
            at = timestamp(event.get("created_at"))
            if not at or at < self.start:
                continue
            if event["event"] in ("closed", "reopened") or (
                event["event"] in ("labeled", "unlabeled")
                and (event.get("label") or {}).get("name") == "factory:ready"
            ):
                self.save(
                    "audit",
                    f"issue:{event['id']}",
                    {"issue": number, "at": at, "kind": event["event"]},
                )
        info = issue_times(events, timestamp(item["created_at"]), self.start)
        try:
            anchor = lineage_item(self.table.get_entity("anchors", str(number)))
        except ResourceNotFoundError:
            pass
        else:
            if not info["first"] or anchor["first"] < info["first"]:
                info["first"] = anchor["first"]
                info["event"] = anchor.get("event")
        info["closed"] = timestamp(item.get("closed_at"))
        self.save("issues", number, info)
        self.seen.add(number)

    def trim_security_links(self, item, head):
        if self.security_bindings is None or not item.get("security_issues"):
            return False
        allowed = {
            issue
            for issue, expected in self.security_bindings.get(item["pr"], ())
            if expected == head
        }
        remaining = sorted(allowed.intersection(item["security_issues"]))
        if remaining == item["security_issues"]:
            return False
        if remaining:
            item["security_issues"] = remaining
        else:
            item.pop("security_issues")
        return True

    def reconcile(self):
        self.seen = set()
        # A failed or overlapping pass must never expose only part of a release graph.
        self.state["writing"] = True
        self.table.update_entity(
            self.state,
            etag=self.state.metadata["etag"],
            match_condition=MatchConditions.IfNotModified,
        )
        self.state = self.table.get_entity("control", "current")
        security = None
        groups = []
        if os.getenv("FACTORY_SECURITY_COLLECT") == "true":
            previous = self.security_projection()
            self.security_bindings = None
            security = Security(self, security_dependency_reader(self.github))
            security.deadline = time.monotonic() + 10
            try:
                groups = security.link_maintainer_pulls(security.groups())
                self.security_bindings = security.bindings(groups)
                previous["tracked"] = sorted(
                    g["issue"] for _, g in groups if "issue" in g
                )
            except SecurityLimit:
                security = None
            except SECURITY_ERRORS:
                previous["error"] = True
                security = None
            self.state["security"] = json.dumps(previous)
        else:
            self.security_bindings = {}
            self.state["security"] = "{}"
        runs = self.runs(run for _, run in self.rows("runs"))
        worker_links = {r["pr"]: r["issue"] for r in runs if r.get("pr")}
        pulls = set(worker_links)
        saved_heads = {}
        for _, pull in self.rows("pulls"):
            number = pull["pr"]
            if number in (self.security_bindings or {}):
                saved_heads[number] = pull.get("head")
            if self.trim_security_links(pull, pull.get("head")):
                self.save("pulls", number, pull)
            # A previously open PR can leave both listings between passes.
            if pull["open"]:
                pulls.add(number)
            elif pull.get("off_main") or worker_links.get(number) in pull["issues"]:
                pulls.discard(number)
        for item in self.pages(f"/issues?state=all&since={iso(self.since)}"):
            if "pull_request" in item:
                pulls.add(item["number"])
            else:
                self.issue(item["number"])
        pulls.update(p["number"] for p in self.pages("/pulls?state=open&base=main"))
        for number in sorted(pulls):
            self.pull(number, worker_links)
        self.reconcile_bindings(pulls, worker_links)
        releases = []
        start_ms = max(self.start, self.now - 7 * DAY) * 1000
        for component in COMPONENTS:
            table = self.service.get_table_client("deployments" + component)
            rows = table.query_entities(
                query_filter=(
                    "PartitionKey eq @part and ((RowKey ge @start and RowKey lt 'event;') "
                    "or (RowKey ge @unchanged and RowKey lt 'unchanged;'))"
                ),
                parameters={
                    "part": component,
                    "start": f"event:{start_ms:016d}:",
                    "unchanged": f"unchanged:{start_ms:016d}:",
                },
                results_per_page=100,
            )
            for index, row in enumerate(rows):
                if index >= 1000:
                    raise ValueError("Deployment history budget exceeded")
                release = receipt(row, component)
                if release and self.start <= release["at"] <= self.now:
                    releases.append(release)

        def compare(base, head):
            if not all(re.fullmatch("[0-9a-f]{40}", x) for x in (base, head)):
                raise ValueError("Invalid commit")
            result = self.github.get(
                f"/compare/{base}...{head}?per_page=1", deadline=self.deadline
            )
            if not result["data"]:
                raise ValueError("Missing release comparison")
            return result["data"]["status"]

        for _, merge in self.rows("merges"):
            retired = retire_unresolved_relay(merge)
            trimmed = self.trim_security_links(
                merge, merge.get("head", saved_heads.get(merge["pr"]))
            )
            if trimmed and not merge.get("security_issues"):
                merge.pop("head", None)
            if confirm(merge, releases, compare) or retired or trimmed:
                self.save("merges", merge["pr"], merge)
        self.prune()
        if security and os.getenv("FACTORY_SECURITY_REFRESH") == "true":
            security.deadline = time.monotonic() + 90
            try:
                alerts = security.open_alerts()
                projection, _ = security.decisions(
                    groups, alerts=alerts, verify=False, plan_publication=False
                )
                projection["tracked"] = sorted(
                    g["issue"] for _, g in groups if "issue" in g
                )
                self.state["security"] = json.dumps(projection)
                try:
                    security.discover(groups, alerts)
                    groups = security.link_maintainer_pulls(security.groups())
                except SecurityLimit:
                    pass
                except SECURITY_ERRORS:
                    self.security_binding_failed = True
                verification, decisions = security.decisions(groups, alerts=alerts)
                if verification.get("error"):
                    self.security_failed()
                security.preview(decisions)
            except SecurityLimit:
                pass
            except SECURITY_ERRORS:
                self.security_failed()
        if self.security_binding_failed:
            self.security_failed()
        self.state.update(
            checked=self.now,
            writing=False,
            partial=self.state.get("gap", False) or self.now - self.since > 7 * DAY,
        )
        self.state["gap"] = self.state["partial"]
        self.table.update_entity(
            self.state,
            etag=self.state.metadata["etag"],
            match_condition=MatchConditions.IfNotModified,
        )

    def reconcile_bindings(self, ordinary_pulls, worker_links):
        if not self.security_bindings:
            return
        self.security_binding_deadline = None
        self.security_binding_reads = 0
        cursor = self.state.get("private_pull_cursor", 0)
        queue = sorted(
            self.security_bindings, key=lambda number: (number <= cursor, number)
        )
        for number in queue[:10]:
            try:
                with self.private_binding_budget():
                    self.state["private_pull_cursor"] = number
                    # Do not resurrect old, resolved lineage absent from the ordinary pass.
                    if number in ordinary_pulls or any(
                        self.bound_issue(issue)
                        for issue, _ in self.security_bindings[number]
                    ):
                        self.pull(number, worker_links)
            except SecurityLimit:
                if self.security_binding_reads >= 30:
                    break
            except SECURITY_ERRORS:
                self.security_binding_failed = True
                if time.monotonic() + 3 >= (self.security_binding_deadline or 0):
                    break

    def security_projection(self):
        try:
            previous = json.loads(self.state.get("security", "{}"))
        except (TypeError, ValueError, RecursionError):
            return {"error": True}
        return previous if isinstance(previous, dict) else {"error": True}

    def security_failed(self):
        self.state["security"] = json.dumps(
            {**self.security_projection(), "error": True}
        )

    def prune(self):
        before = self.now - 30 * DAY
        # A closed issue can still have another PR, worker or component in flight.
        # Only release its dependencies once the entire issue has aged out.
        resolved = {
            int(row["RowKey"])
            for row, issue in self.rows("issues")
            if issue.get("closed") and issue["closed"] < before
        }
        for _, run in self.rows("runs"):
            if run["state"] in ACTIVE:
                resolved.discard(run.get("issue"))
        for _, pull in self.rows("pulls"):
            if pull["open"]:
                resolved.difference_update(linked_issues(pull))
        for _, merge in self.rows("merges"):
            if not merge["complete"] or any(
                not part or part["at"] >= before for part in merge["parts"].values()
            ):
                resolved.difference_update(linked_issues(merge))

        # An issue remains hot until every dependent row has actually gone,
        # including rows deferred by this pass's deletion limit.
        unreferenced = resolved.copy()
        for part in ("runs", "pulls", "merges", "issues", "audit"):
            deleted = 0
            cutoff = before if part in ("issues", "audit") else None
            for row, item in self.rows(part, before=cutoff):
                linked = linked_issues(item)
                if part == "runs" and item.get("issue"):
                    linked = [item["issue"]]
                eligible = row["ingested"] < before and deleted < 100
                if part == "runs":
                    eligible &= item["state"] not in ACTIVE
                elif part == "pulls":
                    eligible &= not item["open"]
                elif part == "merges":
                    eligible &= item["complete"] and all(item["parts"].values())
                elif part == "issues":
                    eligible &= int(row["RowKey"]) in unreferenced
                if not eligible or not resolved.issuperset(linked):
                    unreferenced.difference_update(linked)
                    continue
                if part == "issues" and item.get("first"):
                    # Persist before deleting: a failed deletion can be replayed.
                    self.save(
                        "anchors",
                        row["RowKey"],
                        {"first": item["first"], "event": item.get("event")},
                    )
                self.table.delete_entity(
                    part,
                    row["RowKey"],
                    etag=row.metadata["etag"],
                    match_condition=MatchConditions.IfNotModified,
                )
                deleted += 1
                if deleted == 100 and part in ("issues", "audit"):
                    break


def security_dependency_reader(github):
    token = os.getenv("FACTORY_DEPENDABOT_READ_TOKEN")
    return server.GitHub(token) if token else github


if __name__ == "__main__":
    endpoint = os.environ["LINEAGE_ENDPOINT"]
    if not re.fullmatch(r"https://[a-z0-9]+\.table\.core\.windows\.net/?", endpoint):
        raise ValueError("Invalid Table service")
    with TableServiceClient(
        endpoint,
        credential=AzureCliCredential(),
        retry_total=1,
        connection_timeout=5,
        read_timeout=10,
    ) as service:
        github = server.GitHub(os.environ["GH_TOKEN"])
        writer = sys.argv[1:] == ["--security-write"]
        if writer:
            try:
                collector = Collector(service, github, read_only=True)
                Security(collector, security_dependency_reader(github)).write(
                    publish=os.getenv("FACTORY_SECURITY_PUBLISH") == "true",
                    close=os.getenv("FACTORY_SECURITY_CLOSE") == "true",
                )
            except SECURITY_ERRORS:
                sys.exit("Security issue reconciliation failed; inspect private state.")
        else:
            Collector(service, github).reconcile()
