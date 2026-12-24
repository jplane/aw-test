"""Reassess closed application findings without inferring recovery from gaps."""

import json
from datetime import UTC, datetime, timedelta

from detectors import Window, error_candidates, fingerprint, latency_candidate
from evidence import REPOSITORY, WORKFLOWS, _read
from findings import issue_fingerprint
from fixes import verified_fix
from history import BOT, OBSERVATION_PREFIX


def _target(issue):
    body = issue.get("body")
    if (
        (issue.get("user") or {}).get("login") != BOT
        or not isinstance(body, str)
        or body.count(OBSERVATION_PREFIX) != 1
    ):
        raise ValueError("Invalid fixed finding")
    value, _ = json.JSONDecoder().raw_decode(body.split(OBSERVATION_PREFIX, 1)[1])
    if not isinstance(value, dict):
        raise ValueError("Invalid fixed observation")
    detector = value.get("detector")
    service = value.get("service")
    environment = value.get("environment")
    if detector not in {"app-errors", "app-latency"}:
        return None
    if not isinstance(service, str) or not isinstance(environment, str):
        raise ValueError("Incomplete fixed observation")
    identifier = issue_fingerprint(body)
    if identifier != fingerprint(detector, service, environment):
        raise ValueError("Fixed finding identity mismatch")
    return detector, service, environment, identifier


def app_rechecks(github, azure, now, backend_sha):
    if azure is None or not backend_sha:
        raise ValueError("Application evidence unavailable")
    issues = github._pages("issues?state=closed&labels=learn,learn%3Afixed", None)
    if len(issues) > 20:
        raise ValueError("Fixed finding history exceeds the bounded limit")
    end = datetime.fromtimestamp(int((now.timestamp() - 900) // 900) * 900, UTC)
    start = end - timedelta(minutes=30)
    counts = errors = current_p95 = baseline_counts = baseline_p95 = None
    results = []
    for issue in issues:
        if not isinstance(issue, dict) or issue.get("pull_request"):
            continue
        target = _target(issue)
        if target is None:
            continue
        detector, service, environment, identifier = target
        if service != azure.service or environment != azure.environment:
            raise ValueError("Fixed finding does not match configured service")
        candidate = {
            "detector": detector,
            "service": service,
            "environment": environment,
            "fingerprint": identifier,
            "service_version": backend_sha,
            "window_start": start.isoformat(),
            "window_end": end.isoformat(),
            "run_ids": [],
        }
        if not verified_fix(issue, candidate, backend_sha, github):
            continue
        normal = azure.selector + "}"
        if counts is None:
            counts = azure._query(
                f"sum(histogram_count(sum_over_time({normal}[15m])))",
                end - timedelta(minutes=15),
                end,
            )
        current_times = [(end - timedelta(minutes=15)).timestamp(), end.timestamp()]
        if detector == "app-errors":
            if errors is None:
                failures = azure.selector + ',"http.response.status_code"=~"5.."}'
                errors = azure._query(
                    f"sum(histogram_count(sum_over_time({failures}[15m]))) or vector(0)",
                    end - timedelta(minutes=15),
                    end,
                )
            if not all(
                t in counts and t in errors and counts[t] >= 100 for t in current_times
            ):
                outcome = "insufficient"
            else:
                windows = [
                    Window(datetime.fromtimestamp(t, UTC), counts[t], errors[t])
                    for t in current_times
                ]
                outcome = (
                    "persists"
                    if error_candidates(windows, service, environment)
                    else "improved"
                )
                candidate["windows"] = [
                    {"requests": w.requests, "errors": w.errors} for w in windows
                ]
        else:
            if current_p95 is None:
                current_p95 = azure._query(
                    f"histogram_quantile(0.95, sum(sum_over_time({normal}[15m]))) * 1000",
                    end,
                    end,
                    allow_no_data=True,
                )
                baseline_counts = azure._query(
                    f"sum(histogram_count(sum_over_time({normal}[24h] offset 15m)))",
                    end,
                    end,
                )
                baseline_p95 = azure._query(
                    f"histogram_quantile(0.95, sum(sum_over_time({normal}[24h] offset 15m))) * 1000",
                    end,
                    end,
                    allow_no_data=True,
                )
            point = end.timestamp()
            if (
                not all(
                    point in series
                    for series in (counts, current_p95, baseline_counts, baseline_p95)
                )
                or counts[point] < 100
                or baseline_counts[point] < 100
                or baseline_p95[point] <= 0
            ):
                outcome = "insufficient"
            else:
                current = Window(end, counts[point], 0, current_p95[point])
                baseline = Window(start, baseline_counts[point], 0, baseline_p95[point])
                outcome = (
                    "persists"
                    if latency_candidate(current, baseline, service, environment)
                    else "improved"
                )
                candidate.update(
                    requests=current.requests,
                    p95_ms=current.p95_ms,
                    baseline_requests=baseline.requests,
                    baseline_p95_ms=baseline.p95_ms,
                )
        candidate["recheck_outcome"] = outcome
        results.append(candidate)
    return results


def factory_rechecks(github, now, main_sha):
    issues = github._pages("issues?state=closed&labels=learn,learn%3Afixed", None)
    if len(issues) > 20:
        raise ValueError("Fixed finding history exceeds the bounded limit")
    results = []
    for issue in issues:
        if not isinstance(issue, dict) or issue.get("pull_request"):
            continue
        body = issue.get("body")
        if (
            (issue.get("user") or {}).get("login") != BOT
            or not isinstance(body, str)
            or body.count(OBSERVATION_PREFIX) != 1
        ):
            raise ValueError("Invalid fixed finding")
        target, _ = json.JSONDecoder().raw_decode(body.split(OBSERVATION_PREFIX, 1)[1])
        if not isinstance(target, dict):
            raise ValueError("Invalid fixed observation")
        if target.get("detector") != "factory-failures":
            continue
        workflow, name = target.get("workflow"), target.get("job")
        matching = [
            file
            for file, (label, jobs) in WORKFLOWS.items()
            if label == workflow and name in jobs
        ]
        if len(matching) != 1:
            raise ValueError("Fixed workflow is not allowlisted")
        identifier = issue_fingerprint(body)
        if identifier != fingerprint("factory-failures", workflow, name):
            raise ValueError("Fixed finding identity mismatch")
        closed = datetime.fromisoformat(issue["closed_at"].replace("Z", "+00:00"))
        if closed.tzinfo is None:
            raise ValueError("Invalid closure time")
        start = now - timedelta(minutes=15)
        if start <= closed:
            continue
        cutoff = max(closed, now - timedelta(days=7))
        runs = github._pages(
            f"actions/workflows/{matching[0]}/runs?branch=main&created=%3E%3D{cutoff.date().isoformat()}",
            "workflow_runs",
        )
        observed = {}
        for run in runs:
            if (
                run.get("status") != "completed"
                or run.get("event")
                != (
                    "issues"
                    if matching[0] == "factory-coding-worker.lock.yml"
                    else "push"
                )
                or run.get("head_branch") != "main"
                or (run.get("head_repository") or {}).get("full_name") != REPOSITORY
                or type(run.get("id")) is not int
                or run["id"] < 1
            ):
                continue
            created = datetime.fromisoformat(run["created_at"].replace("Z", "+00:00"))
            if created.tzinfo is None or not cutoff < created <= start:
                continue
            jobs = github._pages(f"actions/runs/{run['id']}/jobs?filter=latest", "jobs")
            matching_jobs = [
                job
                for job in jobs
                if job.get("name") == name
                and job.get("status") == "completed"
                and job.get("conclusion") in {"success", "failure"}
            ]
            if len(matching_jobs) == 1:
                observed[run["id"]] = (created, matching_jobs[0]["conclusion"])
        latest = sorted(observed.items(), key=lambda item: item[1][0], reverse=True)
        if len(latest) >= 3:
            start = min(value[0] for _, value in latest)
        failures = sum(value[1] == "failure" for _, value in latest)
        candidate = {
            "detector": "factory-failures",
            "fingerprint": identifier,
            "workflow": workflow,
            "job": name,
            "window_start": start.isoformat(),
            "window_end": now.isoformat(),
            "run_ids": [run_id for run_id, _ in latest[:10]],
            "run_count": len(latest),
            "failure_count": failures,
        }
        if not verified_fix(issue, candidate, main_sha, github):
            continue
        if len(latest) < 3:
            candidate["recheck_outcome"] = "insufficient"
        elif failures >= 3:
            candidate["recheck_outcome"] = "persists"
        else:
            candidate["recheck_outcome"] = "improved"
        results.append(candidate)
    return results


def friction_rechecks(github, now, main_sha):
    issues = github._pages("issues?state=closed&labels=learn,learn%3Afixed", None)
    if len(issues) > 20:
        raise ValueError("Fixed finding history exceeds the bounded limit")
    results = []
    for issue in issues:
        if not isinstance(issue, dict) or issue.get("pull_request"):
            continue
        body = issue.get("body")
        if (
            (issue.get("user") or {}).get("login") != BOT
            or not isinstance(body, str)
            or body.count(OBSERVATION_PREFIX) != 1
        ):
            raise ValueError("Invalid fixed finding")
        target, _ = json.JSONDecoder().raw_decode(body.split(OBSERVATION_PREFIX, 1)[1])
        if not isinstance(target, dict):
            raise ValueError("Invalid fixed observation")
        detector, number = target.get("detector"), target.get("issue")
        if detector not in {"factory-attempts", "factory-dwell"}:
            continue
        if type(number) is not int or number < 1:
            raise ValueError("Invalid original issue")
        identifier = issue_fingerprint(body)
        if identifier != fingerprint(detector, number):
            raise ValueError("Fixed finding identity mismatch")
        closed = datetime.fromisoformat(issue["closed_at"].replace("Z", "+00:00"))
        start = now - timedelta(minutes=15)
        if closed.tzinfo is None or start <= closed:
            continue
        enabled = True
        for name in ("FACTORY_CODING_WORKER_ENABLED", "FACTORY_TIERED_SCOPE_ENABLED"):
            value, _ = _read(
                f"https://api.github.com/repos/{REPOSITORY}/actions/variables/{name}",
                github.headers,
            )
            enabled = enabled and value.get("value") == "true"
        workflow, _ = _read(
            f"https://api.github.com/repos/{REPOSITORY}/actions/workflows/factory-coding-worker.lock.yml",
            github.headers,
        )
        enabled = enabled and workflow.get("state") == "active"
        original, _ = _read(
            f"https://api.github.com/repos/{REPOSITORY}/issues/{number}", github.headers
        )
        enabled = (
            enabled
            and original.get("state") == "open"
            and any(
                isinstance(label, dict) and label.get("name") == "factory:ready"
                for label in original.get("labels", [])
            )
        )
        observed = {}
        inflight = False
        if enabled:
            cutoff = max(closed, now - timedelta(days=7))
            runs = github._pages(
                "actions/workflows/factory-coding-worker.lock.yml/runs?"
                f"event=issues&created=%3E%3D{cutoff.date().isoformat()}",
                "workflow_runs",
            )
            for run in runs:
                if (
                    run.get("event") != "issues"
                    or run.get("display_title")
                    != f"Factory Coding Worker - Issue #{number}"
                    or run.get("head_branch") != "main"
                    or (run.get("head_repository") or {}).get("full_name") != REPOSITORY
                    or type(run.get("id")) is not int
                    or run["id"] < 1
                ):
                    continue
                created = datetime.fromisoformat(
                    run["created_at"].replace("Z", "+00:00")
                )
                if created.tzinfo is None or not cutoff < created <= now:
                    continue
                if run.get("status") != "completed":
                    inflight = True
                    continue
                if created > start:
                    continue
                jobs = github._pages(
                    f"actions/runs/{run['id']}/jobs?filter=latest", "jobs"
                )
                if any(job.get("status") in {"waiting", "pending"} for job in jobs):
                    continue
                agents = [
                    job
                    for job in jobs
                    if job.get("name") == "agent"
                    and job.get("status") == "completed"
                    and job.get("conclusion") in {"success", "failure"}
                ]
                if len(agents) != 1:
                    continue
                begun = datetime.fromisoformat(
                    agents[0]["started_at"].replace("Z", "+00:00")
                )
                ended = datetime.fromisoformat(
                    agents[0]["completed_at"].replace("Z", "+00:00")
                )
                if begun.tzinfo is None or ended.tzinfo is None or ended < begun:
                    raise ValueError("Invalid worker timing")
                observed[run["id"]] = (created, ended - begun)
        latest = sorted(observed.items(), key=lambda item: item[1][0], reverse=True)[:3]
        outcome = "insufficient"
        if len(latest) == 3 and not inflight:
            start = min(value[0] for _, value in latest)
            if detector == "factory-dwell":
                outcome = (
                    "persists"
                    if any(value[1] >= timedelta(hours=2) for _, value in latest)
                    else "improved"
                )
            else:
                prs = github._pages(
                    f"pulls?state=all&head=jplane%3Afactory%2Fissue-{number}", None
                )
                if prs:
                    created = [
                        datetime.fromisoformat(pr["created_at"].replace("Z", "+00:00"))
                        for pr in prs
                    ]
                    if any(value.tzinfo is None for value in created):
                        raise ValueError("Invalid worker pull request timing")
                    start = min(start, min(created))
                    outcome = "improved"
                else:
                    outcome = "persists"
        candidate = {
            "detector": detector,
            "fingerprint": identifier,
            "issue": number,
            "window_start": start.isoformat(),
            "window_end": now.isoformat(),
            "run_ids": [run_id for run_id, _ in latest],
            "recheck_outcome": outcome,
        }
        if verified_fix(issue, candidate, main_sha, github):
            results.append(candidate)
    return results
