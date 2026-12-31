"""Issue-first read model. All timestamps are source UTC seconds, never poll times."""

import io
import json
import statistics
import zipfile
from collections import defaultdict
from datetime import UTC, datetime

DAY = 86400
REPO = "jplane/aw-test"
WORKER = ".github/workflows/factory-coding-worker.lock.yml"
REQUIRED = {
    "frontend",
    "backend",
    "dashboard",
    "factory-policy",
    "factory-pr-integrity-gate",
}
ACTIVE = {"waiting", "pending", "in_progress", "queued", "requested"}
HANDOFFS = {
    "blocked": "Needs input",
    "failure": "Worker stopped",
    "cancelled": "Worker stopped",
    "startup_failure": "Worker failed to start",
    "timed_out": "Worker timed out",
    "noop": "No change",
    "unresolved": "Check worker result",
}


def timestamp(value):
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo:
            return int(dt.astimezone(UTC).timestamp())
    except (TypeError, ValueError, OverflowError):
        pass
    return None


def positive(value):
    return type(value) is int and 0 < value < 2**53


def artifact(github, items, name, member, deadline):
    """Only read the expected member of a unique, size-bounded GitHub artifact."""
    matches = [a for a in items if a["name"] == name and not a.get("expired")]
    if len(matches) != 1 or not positive(matches[0].get("id")):
        return []
    url = (
        f"https://api.github.com/repos/{REPO}/actions/artifacts/{matches[0]['id']}/zip"
    )
    result = github.download_artifact(url, deadline=deadline)
    if not result.get("data"):
        return []
    try:
        with zipfile.ZipFile(io.BytesIO(result["data"])) as archive:
            if (
                archive.namelist().count(member) != 1
                or archive.getinfo(member).file_size > 65536
            ):
                return []
            rows = [
                json.loads(line) for line in archive.read(member).splitlines() if line
            ]
            return [row for row in rows if isinstance(row, dict)]
    except (OSError, ValueError, zipfile.BadZipFile, RuntimeError, EOFError):
        return []


def admission(github, run, items, deadline):
    attempt = run["run_attempt"]
    rows = artifact(
        github, items, f"factory-admission-{attempt}", "admission.json", deadline
    )
    if (
        len(rows) == 1
        and rows[0].get("run") == run["id"]
        and rows[0].get("attempt") == attempt
        and positive(rows[0].get("issue"))
    ):
        return rows[0]["issue"]
    return None


def readiness_checks(result):
    return [
        c
        for c in ((result.get("data") or {}).get("check_runs") or [])
        if c.get("name") != "factory-review"
        and not c.get("optional_review")
        and not c.get("provenance_unknown")
    ]


def pr_state(pr, result):
    """Classify only the current head. Passing publisher jobs are not approvals."""
    checks = readiness_checks(result)
    # Partial evidence can establish a blocker, never readiness.
    failed = [
        c
        for c in checks
        if c.get("conclusion")
        in ("failure", "timed_out", "cancelled", "action_required", "startup_failure")
    ]
    if failed:
        return "validate", "CI failed", failed[0].get("id")
    if pr.get("changes_requested"):
        return "validate", "Changes requested", None
    if (
        result.get("error")
        or result.get("truncated")
        or not checks
        or any(
            c.get("provenance_unknown")
            and (c.get("status") != "completed" or c.get("conclusion") != "success")
            for c in ((result.get("data") or {}).get("check_runs") or [])
        )
    ):
        return "validate", "Checks unknown", None
    if pr.get("draft") is not False:
        return "validate", "Draft", None
    if any(c.get("status") != "completed" for c in checks):
        return "validate", "CI running", None
    required = [c for c in checks if c.get("name") in REQUIRED]
    if {c["name"] for c in required} != REQUIRED or len(required) != len(REQUIRED):
        return "validate", "Checks unknown", None
    gate = next(c for c in required if c["name"] == "factory-pr-integrity-gate")
    if any(c.get("conclusion") != "success" for c in required if c is not gate):
        return "validate", "Checks unknown", None
    if (
        gate.get("validation_outcome") != "accepted"
        or gate.get("conclusion") != "success"
    ):
        return "validate", "Checks unknown", None
    if pr.get("review_unknown"):
        return "validate", "Review status unknown", None
    if pr.get("review_required"):
        return "approve", "Review requested", None
    return "delivery", "Awaiting merge", None


def pull_reopening(events, previous):
    """Bound an open PR's wait by its last confirmed return from closed."""
    closed = previous.get("closed") or previous.get("last_closed_at") or 0
    reopened = 0
    incomplete = events is None
    for event in events or ():
        kind = event.get("event")
        if kind not in ("closed", "reopened"):
            continue
        at = timestamp(event.get("created_at"))
        if at is None:
            incomplete = True
        elif kind == "closed":
            closed = max(closed, at)
        else:
            reopened = max(reopened, at)
    was_closed = previous.get("open") is False and not previous.get("off_main")
    if (
        not incomplete
        and not reopened
        and not closed
        and not was_closed
        and "reopened_at" not in previous
    ):
        return {}
    if (
        incomplete
        or reopened <= closed
        or reopened < (previous.get("reopened_at") or 0)
    ):
        # Preserve the closure across polls while GitHub's event feed catches up.
        return {"reopened_at": None, "last_closed_at": closed or None}
    return {"reopened_at": reopened}


def open_wait_start(since, pr):
    if "reopened_at" not in pr:
        return since
    reopened = pr["reopened_at"]
    return max(since, reopened) if since and reopened else None


def validation_start(pr, result, previous, status):
    """Recover a same-head return to Validate even if no poll saw the gate."""
    same_head = pr.get("head_sha") and previous.get("head") == pr["head_sha"]
    requested = (
        pr.get("changes_requested_at") if status == "Changes requested" else None
    )
    if previous.get("at_gate"):
        return requested if same_head else None

    since = previous.get("validation_at", timestamp(pr.get("created_at")))
    if "reopened_at" in previous and previous["reopened_at"] is None:
        # A delayed reopen event can resolve an earlier unknown wait.
        since = pr.get("reopened_at")
    if not same_head or not requested or (since and requested <= since):
        return since
    # A request did not restart validation if the PR was still waiting on CI.
    stage, _, _ = pr_state({**pr, "changes_requested": False}, result)
    if stage == "validate":
        return since
    for check in (result.get("data") or {}).get("check_runs") or []:
        if check.get("name") == "factory-review" or check.get("optional_review"):
            continue
        completed = timestamp(check.get("completed_at"))
        if completed is None or completed >= requested:
            return since
    return requested


def linked_issues(item):
    return set(item.get("issues", ())) | set(item.get("security_issues", ()))


def deliveries(history, open_links, workers, now, *, include_security=False):
    """One completion per issue, after the last required PR and component."""
    grouped = defaultdict(list)
    for item in history.get("merges", []):
        for number in linked_issues(item) if include_security else item["issues"]:
            grouped[number].append(item)
    pending, completed, merged = {}, [], set()
    for number, merges in grouped.items():
        # A later no-op must settle its own merge, not move the delivery clock.
        waiting = [
            m["pr"]
            for m in merges
            if not m.get("complete")
            or any(
                not part
                or type(part.get("at")) not in (int, float)
                or not m["merged"] <= part["at"] <= now
                for part in m["parts"].values()
            )
        ]
        if waiting:
            pending[number] = waiting
        if number in open_links:
            continue
        info = history.get("issues", {}).get(str(number), {})
        # An earlier rollout may still be pending when a new work interval starts.
        backlog = info.get("backlog") or 0
        if info.get("closed") and backlog >= info["closed"]:
            # Removing the label from a closed issue is not a return to Backlog.
            backlog = 0
        reentry = max(
            backlog,
            info.get("reopened") or 0,
            info.get("ready") or 0,
            workers.get(number, {}).get("at", 0),
        )
        if reentry <= max(m["merged"] for m in merges):
            merged.add(number)
        if waiting:
            continue
        if any("relay" in m.get("retired_parts", {}) for m in merges):
            continue
        # Unchanged components settle the wait but are not deployments.
        parts = [
            part
            for merge in merges
            for part in merge["parts"].values()
            if not part.get("unchanged")
        ]
        if not parts:
            continue
        end = max(p["at"] for p in parts)
        start = info.get("first")
        if (
            number in merged
            and start
            and history["cutover"] <= start <= min(m["merged"] for m in merges)
            and now - 7 * DAY < end <= now
        ):
            completed.append(
                {
                    "issue": number,
                    "start": start,
                    "at": end,
                    "seconds": end - start,
                    "prs": [m["pr"] for m in merges],
                    "releases": parts,
                }
            )
    return pending, sorted(completed, key=lambda row: row["at"], reverse=True), merged


def usage_window(history, now):
    rows = [r for r in history.get("runs", []) if now - DAY < r["at"] <= now]
    found = [r for r in rows if r.get("usage")]
    result = {
        "window": "24h",
        "available": bool(found),
        "runs": [],
        "by_workflow": [],
        "incomplete": history["cutover"] > now - DAY
        or history.get("partial", False)
        or len(rows) != len(found),
    }
    if history.get("error"):
        result["error"] = history["error"]
    elif any(row.get("usage_error") for row in rows):
        result["error"] = "Could not load agent usage data."
    groups = {}
    for row in found:
        entry = row["usage"]
        result["runs"].append({**entry, "at": row["at"], "issue": row.get("issue")})
        group = groups.setdefault(entry["workflow"], {"workflow": entry["workflow"]})
        result["incomplete"] |= bool(entry.get("incomplete"))
        for key in (
            "aic",
            "input_tokens",
            "output_tokens",
            "cache_read_tokens",
            "cache_write_tokens",
        ):
            value = entry.get(key)
            if value is None:
                if key in ("aic", "input_tokens", "output_tokens"):
                    result["incomplete"] = True
                continue
            for target in (result, group):
                target[key] = target.get(key, 0) + value
    result["by_workflow"] = list(groups.values())
    return result


def project(snapshot, history=None):
    history = history or {}
    now = timestamp(snapshot["generated_at"])
    start = history.get("cutover")
    if start:
        snapshot["ai_usage"] = usage_window(history, now)

    def data(key):
        return (snapshot.get(key) or {}).get("data") or []

    checks = snapshot.get("checks", {})
    links = defaultdict(list)
    pr_states = {}
    live_links, ordinary_live_links = set(), set()
    alerts = []
    security = history.get("security", {})
    security_tracked = set(security.get("tracked", []))
    security_checked = security.get("checked", 0)
    security_fresh = 0 < security_checked <= now <= security_checked + 12 * 3600
    security_error = bool(
        security.get("error") or (security_checked and not security_fresh)
    )
    if security_fresh and security.get("untracked", 0) > 0:
        alerts.append(
            {
                "security": True,
                "action": "Security alerts need triage",
                "reason": f"{security['untracked']} untracked",
            }
        )
    # One flag for anything that failed to load. usage_window reports usage.
    load_error = bool(
        history.get("error")
        or security_error
        or history.get("read_error")
        or snapshot.get("admission_incomplete")
        or any(run.get("admission_pending") for run in history.get("runs", []))
    )
    partial = any(
        (snapshot.get(key) or {}).get(flag)
        for key in ("issues", "pulls")
        for flag in ("error", "truncated")
    )
    for pr in data("pulls"):
        result = checks.get(str(pr["number"]), {})
        pr_states[pr["number"]] = pr_state(pr, result)
        if (
            pr.get("review_unknown")
            or not result.get("data")
            or result.get("error")
            or any(
                c.get("provenance_unknown")
                for c in ((result.get("data") or {}).get("check_runs") or [])
            )
        ):
            load_error = True
        ordinary_live_links.update(
            (pr["number"], number) for number in pr["issue_numbers"]
        )
        numbers = set(pr["issue_numbers"]) | set(pr.get("security_issue_numbers", ()))
        for number in sorted(numbers):
            if (pr["number"], number) in live_links:
                continue
            links[number].append(pr)
            live_links.add((pr["number"], number))
        if not numbers:
            partial = True
            alerts.append({"pr": pr["number"], "action": "Link issue"})
    # A PR disappearing from the live list does not tell us whether it merged.
    awaiting_sync = {
        number
        for pull in history.get("pulls", {}).values()
        if pull.get("open")
        for number in linked_issues(pull)
        if (pull["pr"], number) not in live_links
    }
    # The open-issues read can lead the collector by a close/reopen or label
    # transition. Keep the live lane, but not the old age or completion.
    issues = [issue for issue in data("issues") if not issue.get("pull_request")]
    ready_issues = {
        issue["number"]
        for issue in issues
        if any(label["name"] == "factory:ready" for label in issue["labels"])
    }
    stale_issues = set()
    for issue in issues:
        number = issue["number"]
        info = history.get("issues", {}).get(str(number), {})
        if info.get("closed") or (
            "ready" in info
            and (info.get("ready") or info.get("first"))
            and bool(info["ready"]) != (number in ready_issues)
        ):
            stale_issues.add(number)
    awaiting_sync.update(stale_issues)
    workers = {}
    superseded = set()
    live = {r["id"]: r for r in (data("runs") or {}).get("workflow_runs", [])}
    for run in sorted(
        history.get("runs", []) + snapshot.get("admitted", []),
        key=lambda r: (r["at"], r["id"], r["attempt"]),
    ):
        if not run.get("issue"):
            continue
        # Choose the newest admission before refreshing its outcome. A completed
        # retry must not expose a failed predecessor as the current handoff.
        prior = workers.get(run["issue"])
        if (
            prior
            and prior["id"] != run["id"]
            and live.get(prior["id"], {}).get("run_attempt") == prior["attempt"]
        ):
            superseded.add(prior["id"])
        workers[run["issue"]] = run
    for number, run in list(workers.items()):
        current = live.get(run["id"])
        if current and current.get("run_attempt") != run["attempt"]:
            del workers[number]
            continue
        if current and run["state"] in ACTIVE and current["status"] == "completed":
            conclusion = current.get("conclusion")
            workers[number] = {
                **run,
                "state": conclusion or "completed",
                "end": timestamp(current.get("updated_at")),
            }
    ordinary_awaiting = {
        number
        for pull in history.get("pulls", {}).values()
        if pull.get("open")
        for number in pull["issues"]
        if (pull["pr"], number) not in ordinary_live_links
    } | stale_issues
    pending, cycles, _ = deliveries(
        history,
        {number for _, number in ordinary_live_links} | ordinary_awaiting,
        workers,
        now,
    )
    lane_pending, _, merged = deliveries(
        history, links.keys() | awaiting_sync, workers, now, include_security=True
    )
    # The open-issues page can omit a closed issue that still has an open PR.
    for number, prs in links.items():
        for pr in prs:
            stage, status, job = pr_states[pr["number"]]
            if (
                stage in ("delivery", "approve")
                and (pr["number"], number) in ordinary_live_links
            ):
                waiting = pending.setdefault(number, [])
                if pr["number"] not in waiting:
                    waiting.append(pr["number"])
            if stage == "approve" or status in ("CI failed", "Changes requested"):
                alert = {
                    "issue": number,
                    "action": status,
                    "pr": pr["number"],
                    "check": job,
                }
                if status == "CI failed" and pr.get("changes_requested"):
                    alert["reason"] = "Changes requested"
                alerts.append(alert)
    known_issues = {issue["number"] for issue in issues}
    for number in lane_pending.keys() | pending.keys():
        if number not in known_issues:
            issues.append(
                {
                    "number": number,
                    "title": f"Issue #{number}",
                    "labels": [],
                }
            )
    rows = []
    for issue in issues:
        number = issue["number"]
        info = history.get("issues", {}).get(str(number), {})
        prs = links.get(number, [])
        worker = workers.get(number)
        ready = number in ready_issues
        details = {
            "number": number,
            "title": issue["title"],
            "prs": [pr["number"] for pr in prs],
        }
        if any(label.get("name") == "security" for label in issue["labels"]):
            details["security"] = True
        if worker:
            details["run"] = worker["id"]
            details["attempt"] = worker["attempt"]
        details["merged"] = [
            m["pr"] for m in history.get("merges", []) if number in linked_issues(m)
        ]
        if prs:
            choices = []
            for pr in prs:
                result = checks.get(str(pr["number"]), {})
                stage, status, _ = pr_states[pr["number"]]
                if stage in ("approve", "delivery"):
                    completed = [
                        timestamp(c.get("completed_at"))
                        for c in result["data"]["check_runs"]
                        if c["name"] in REQUIRED
                    ]
                    if "review_resumed_at" in pr:
                        completed.append(pr["review_resumed_at"])
                    since = max(completed) if all(completed) else None
                    stage = "approve"
                else:
                    previous = history.get("pulls", {}).get(str(pr["number"]), {})
                    since = validation_start(pr, result, previous, status)
                choices.append(
                    (stage, status, open_wait_start(since, pr), pr["number"])
                )
            if not choices:
                continue
            stage, status, since, details["pr"] = min(
                choices,
                key=lambda c: (
                    ("validate", "approve").index(c[0]),
                    c[1] != "Review requested",
                    c[2] or now,
                    c[3],
                ),
            )
        elif number in merged and number not in stale_issues:
            if number not in lane_pending:
                if (
                    number not in security_tracked
                    or number not in known_issues
                    or not details.get("security")
                ):
                    continue
                since = max(
                    at
                    for merge in history["merges"]
                    if number in linked_issues(merge)
                    for at in (
                        merge["merged"],
                        *(p["at"] for p in merge["parts"].values()),
                    )
                )
                stage, status = "approve", "Awaiting security verification"
                if now - since >= DAY:
                    alerts.append(
                        {"issue": number, "action": "Review security verification"}
                    )
            else:
                stage, status = "approve", "Awaiting deployment"
                since = max(
                    (
                        merge["merged"]
                        for merge in history.get("merges", [])
                        if merge["pr"] in lane_pending[number]
                    ),
                    default=None,
                )
        elif number not in known_issues and number in lane_pending:
            stage, status, since = "approve", "Awaiting deployment", None
        elif (
            worker
            and worker["state"] in ACTIVE
            and worker["state"] != "queued"
            and ready
        ):
            stage, status, since = "build", "Worker active", worker["at"]
        elif ready:
            stage, status, since = "triage", "Ready", info.get("ready")
            if worker and worker["at"] >= (since or 0):
                outcome = worker["state"]
                if outcome in ("success", "completed"):
                    status, since = "Awaiting sync", worker.get("end")
                elif outcome in HANDOFFS:
                    status, since = HANDOFFS[outcome], worker.get("end")
                    alerts.append(
                        {"issue": number, "run": worker["id"], "action": status}
                    )
        else:
            stage, status, since = (
                "backlog",
                "Untriaged",
                info.get("backlog") or timestamp(issue.get("created_at")),
            )
        if stage in ("backlog", "triage"):
            last_exit = max(
                (
                    p.get("closed") or 0
                    for p in history.get("pulls", {}).values()
                    if number in linked_issues(p) and not p["open"]
                ),
                default=0,
            )
            since = (
                None
                if number in stale_issues
                else max(since or 0, last_exit, info.get("reopened") or 0)
            )
        details.update(
            stage=stage,
            status=status,
            since=since if start and since and start <= since <= now else None,
        )
        rows.append(details)
    rows.sort(key=lambda r: (r["since"] or now + 1, r["number"]))
    return {
        "schema": 1,
        "cutover": start,
        "checked": history.get("checked"),
        "partial": bool(
            partial or history.get("partial") or snapshot.get("checks_limit_reached")
        ),
        "stale": bool(start and now - history.get("checked", 0) > 3600),
        "items": rows,
        "attention": alerts,
        "superseded_runs": sorted(superseded),
        "load_error": load_error,
        "pending": [{"issue": k, "prs": v} for k, v in pending.items()],
        "cycles": cycles,
        "median": statistics.median(row["seconds"] for row in cycles)
        if cycles
        else None,
        "cycle_partial": not start
        or start > now - 7 * DAY
        or bool(history.get("partial") or partial or ordinary_awaiting),
    }
