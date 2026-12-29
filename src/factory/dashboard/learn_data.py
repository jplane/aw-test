"""Bounded, read-only acquisition and projection of Learn activity."""

import re
import time
from datetime import UTC, datetime

FINGERPRINT = re.compile(r"Learn-Fingerprint-v1: [a-f0-9]{64}(?![a-f0-9])")
EVIDENCE = re.compile(r'Learn-Evidence-v1: \{"run_ids":\[[0-9,]*\]\}')
BOT = "github-actions[bot]"
MAX_ISSUES = 20
MAX_RUNS = 10
ACTIVE_STATES = (
    "queued",
    "requested",
    "pending",
    "waiting",
    "action_required",
    "in_progress",
)


def _evidence_time(issue, comments):
    observations = []
    for item in [issue, *comments]:
        if (
            (item.get("user") or {}).get("login") == BOT
            and isinstance(item.get("body"), str)
            and EVIDENCE.search(item["body"])
        ):
            timestamp = item.get("created_at")
            try:
                date = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
                if date.tzinfo:
                    observations.append((date, timestamp))
            except (AttributeError, TypeError, ValueError):
                pass
    return max(observations)[1] if observations else None


def _project_jobs(run, result):
    payload = result.get("data")
    if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
        return {
            "run_id": run["id"],
            "attempt": run["run_attempt"],
            "error": "Job data could not be loaded.",
        }
    projection = {
        "run_id": run["id"],
        "attempt": run["run_attempt"],
        "jobs": [
            {
                "id": (
                    job["id"]
                    if type(job.get("id")) is int and 0 < job["id"] <= 9007199254740991
                    else None
                ),
                **{
                    key: job[key][:256] if isinstance(job.get(key), str) else None
                    for key in (
                        "name",
                        "status",
                        "conclusion",
                        "started_at",
                        "completed_at",
                    )
                },
            }
            for job in payload["jobs"][:100]
            if isinstance(job, dict)
        ],
        "truncated": bool(result.get("truncated") or len(payload["jobs"]) > 100),
    }
    if result.get("error"):
        projection["error"] = "Job data could not be fully loaded."
    return projection


def read(github):
    checked_at = datetime.now(UTC).isoformat()
    deadline = time.monotonic() + 12
    result = {"checked_at": checked_at, "issues": [], "incomplete": False}
    page = github.get(
        "/issues?state=all&labels=learn&sort=updated&direction=desc&per_page=100&page=1",
        deadline=deadline,
    )
    if not isinstance(page.get("data"), list):
        result.update(issues=None, incomplete=True)
    else:
        issues = [
            item
            for item in page["data"]
            if isinstance(item, dict) and not item.get("pull_request")
        ]
        result["incomplete"] = bool(page.get("error"))
        for issue in issues[:MAX_ISSUES]:
            number = issue.get("number")
            labels = issue.get("labels")
            if (
                type(number) is not int
                or number < 1
                or (issue.get("user") or {}).get("login") != BOT
                or not isinstance(issue.get("body"), str)
                or len(FINGERPRINT.findall(issue["body"])) != 1
                or not isinstance(labels, list)
            ):
                result["incomplete"] = True
                continue
            comments = (
                github.get(
                    f"/issues/{number}/comments?per_page=100&page=1",
                    deadline=deadline,
                )
                if time.monotonic() < deadline
                else {"data": None}
            )
            values = comments.get("data")
            last_evidence_at = _evidence_time(
                issue,
                [value for value in (values or []) if isinstance(value, dict)],
            )
            complete = (
                isinstance(values, list)
                and not comments.get("truncated")
                and last_evidence_at is not None
            )
            failed = comments.get("error")
            if failed or (not complete and not comments.get("truncated")):
                result["incomplete"] = True
            names = [
                label.get("name")
                for label in labels
                if isinstance(label, dict) and isinstance(label.get("name"), str)
            ]
            result["issues"].append(
                {
                    "number": number,
                    "title": issue.get("title")
                    if isinstance(issue.get("title"), str)
                    else "",
                    "state": issue.get("state"),
                    "labels": [name for name in names if name.startswith("learn:")],
                    "last_evidence_at": last_evidence_at,
                    "evidence_complete": complete,
                }
            )
    runs = (
        github.get(
            "/actions/workflows/factory-learn.lock.yml/runs?branch=main&per_page=10&page=1",
            deadline=deadline,
        )
        if time.monotonic() < deadline
        else {"data": None}
    )
    run_data = runs.get("data")
    if not isinstance(run_data, dict) or not isinstance(
        run_data.get("workflow_runs"), list
    ):
        result["runs"] = None
    else:
        result["runs"] = [
            {
                **{
                    key: run.get(key)
                    for key in (
                        "id",
                        "status",
                        "conclusion",
                        "created_at",
                        "run_started_at",
                    )
                },
                "run_attempt": (
                    run["run_attempt"]
                    if type(run.get("run_attempt")) is int
                    and 0 < run["run_attempt"] <= 9007199254740991
                    else None
                ),
            }
            for run in run_data["workflow_runs"][:MAX_RUNS]
            if isinstance(run, dict)
            and type(run.get("id")) is int
            and 0 < run["id"] <= 9007199254740991
            and run.get("head_branch") == "main"
        ]
    result["collection"] = {"state": "unknown", "completed_at": None}
    result["worker_job"] = None
    result["worker_jobs"] = {"runs": []}
    latest_jobs = None
    if result["runs"] and time.monotonic() < deadline:
        run = result["runs"][0]
        run_id, attempt = run["id"], run["run_attempt"]
        path = (
            f"/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100&page=1"
            if attempt is not None
            else f"/actions/runs/{run_id}/jobs?filter=latest&per_page=100&page=1"
        )
        jobs = github.get(path, deadline=deadline)
        latest_jobs = jobs
        payload = jobs.get("data")
        if (
            attempt is not None
            and isinstance(payload, dict)
            and isinstance(payload.get("jobs"), list)
        ):
            result["worker_job"] = _project_jobs(run, jobs)
        if (
            isinstance(payload, dict)
            and isinstance(payload.get("jobs"), list)
            and not jobs.get("error")
            and not jobs.get("truncated")
            and len(payload["jobs"]) <= 100
        ):
            matches = [
                job
                for job in payload["jobs"]
                if isinstance(job, dict) and job.get("name") == "collect"
            ]
            if len(matches) == 1 and isinstance(matches[0].get("steps"), list):
                steps = [
                    step
                    for step in matches[0]["steps"]
                    if isinstance(step, dict)
                    and step.get("name") == "Gather and admit evidence"
                ]
                if len(steps) == 1:
                    step = steps[0]
                    status, conclusion = step.get("status"), step.get("conclusion")
                    state = (
                        "executed"
                        if status == "completed" and conclusion == "success"
                        else "not_executed"
                        if status == "completed" and conclusion == "skipped"
                        else "failed"
                        if status == "completed" and conclusion == "failure"
                        else "in_progress"
                        if status == "in_progress"
                        else "unknown"
                    )
                    result["collection"] = {
                        "state": state,
                        "completed_at": step.get("completed_at")
                        if state == "executed"
                        else None,
                    }
    for index, run in enumerate(result["runs"] or []):
        if run["status"] not in ACTIVE_STATES:
            continue
        if run["run_attempt"] is None:
            projection = {
                "run_id": run["id"],
                "attempt": None,
                "error": "Run attempt was not provided.",
            }
        elif index == 0 and latest_jobs is not None:
            projection = _project_jobs(run, latest_jobs)
        elif time.monotonic() >= deadline:
            projection = {
                "run_id": run["id"],
                "attempt": run["run_attempt"],
                "error": "Job read budget exhausted.",
            }
        else:
            path = f"/actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs?per_page=100&page=1"
            projection = _project_jobs(run, github.get(path, deadline=deadline))
        result["worker_jobs"]["runs"].append(projection)
    return result
