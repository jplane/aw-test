#!/usr/bin/env python3
"""Local, read-only view of the repository's GitHub automation."""

import argparse
import copy
import json
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from features.workflows import enrich_snapshot
from release_registry import SHA, fetch_release

ROOT = Path(__file__).resolve().parent
REPO_ROOT = ROOT.parents[2]
OWNER = "jplane"
REPO = "aw-test"
API = f"https://api.github.com/repos/{OWNER}/{REPO}"
WEB = f"https://github.com/{OWNER}/{REPO}"
REVIEW_GATE_TITLES = {
    "Factory review satisfied": "accepted",
    "Awaiting current-head owner approval": "approval_required",
    "PR head changed; rerun review": "head_changed",
    "Factory review evaluation failed": "evaluation_error",
}
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}


def now():
    return datetime.now(UTC).isoformat()


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class GitHub:
    def __init__(self, token=None):
        self.token = token
        self.opener = build_opener(NoRedirect())
        self.cache = {}

    def get(self, path):
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "factory-dashboard",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        cached = self.cache.get(path)
        if cached and cached.get("etag"):
            headers["If-None-Match"] = cached["etag"]
        request = Request(API + path, headers=headers, method="GET")
        try:
            with self.opener.open(request, timeout=15) as response:
                data = json.load(response)
                result = {
                    "data": data,
                    "checked_at": now(),
                    "truncated": 'rel="next"' in response.headers.get("Link", ""),
                    "etag": response.headers.get("ETag"),
                    "remaining": response.headers.get("X-RateLimit-Remaining"),
                }
                self.cache[path] = result
                return result
        except HTTPError as error:
            if error.code == 304 and cached:
                return {**cached, "checked_at": now()}
            if error.code in (401, 403, 404):
                message = f"GitHub returned HTTP {error.code}; access or rate limit may prevent this read."
            else:
                message = f"GitHub returned HTTP {error.code}."
            return {"data": None, "checked_at": now(), "error": message}
        except (URLError, TimeoutError, OSError, ValueError):
            return {
                "data": None,
                "checked_at": now(),
                "error": "Could not read GitHub data.",
            }


def checkout_revision():
    try:
        return subprocess.run(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--short", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
            timeout=3,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None


def workflow_trigger(path):
    """Extract trigger names and cron strings from the checked-out workflow."""
    relative = Path(path)
    if relative.parent != Path(".github/workflows") or relative.suffix not in (
        ".yml",
        ".yaml",
    ):
        return None
    try:
        workflow_dir = (REPO_ROOT / ".github/workflows").resolve()
        workflow_file = (REPO_ROOT / relative).resolve()
        if workflow_file.parent != workflow_dir:
            return None
        text = workflow_file.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    inline = re.search(
        r"(?m)^on:[ \t]*(\[[^\n]*\]|[A-Za-z_][A-Za-z_0-9]*)[ \t]*(?:#.*)?$",
        text,
    )
    if inline:
        events = re.findall(r"[A-Za-z_][A-Za-z_0-9]*", inline.group(1))
        return {"events": events, "crons": []}
    match = re.search(r"(?m)^on:\s*(?:\[[^\n]*\])?\s*\n((?:[ \t].*\n|\s*\n)*)", text)
    if not match:
        return None
    block = match.group(1)
    events = re.findall(r"(?m)^  ([A-Za-z_][A-Za-z_0-9]*):", block)
    crons = re.findall(r"""(?m)^\s*-\s*cron:\s*["']([^"']+)["']""", block)
    return {"events": events, "crons": crons}


def _validated_head_sha(pull):
    head = pull.get("head")
    sha = head.get("sha") if isinstance(head, dict) else None
    if isinstance(sha, str) and re.fullmatch(r"[a-fA-F0-9]{40}", sha):
        return sha
    return None


def sanitize_check_result(result):
    check_data = result.get("data")
    if check_data is None:
        return result
    sanitized_checks = []
    for check in check_data.get("check_runs", []):
        if not isinstance(check, dict):
            continue
        sanitized = {key: check.get(key) for key in ("name", "status", "conclusion")}
        app = check.get("app")
        output = check.get("output")
        title = output.get("title") if isinstance(output, dict) else None
        if (
            check.get("name") == "factory-review"
            and isinstance(app, dict)
            and app.get("slug") == "aw-test-review-app"
            and title in REVIEW_GATE_TITLES
        ):
            sanitized["review_outcome"] = REVIEW_GATE_TITLES[title]
        sanitized_checks.append(sanitized)
    result["data"] = {"check_runs": sanitized_checks}
    return result


def sanitize_runs(result):
    runs = result.get("data")
    if runs is not None:
        result["data"] = {
            "workflow_runs": [
                {
                    key: run.get(key)
                    for key in (
                        "id",
                        "name",
                        "display_title",
                        "workflow_id",
                        "status",
                        "conclusion",
                        "created_at",
                        "run_started_at",
                        "html_url",
                        "head_branch",
                        "head_sha",
                        "run_attempt",
                    )
                }
                for run in runs.get("workflow_runs", [])
            ]
        }
    return result


def run_page(github, page, publication=False):
    base = (
        "/actions/workflows/publish-images.yml/runs?branch=main"
        if publication
        else "/actions/runs?"
    )
    separator = "&" if publication else ""
    result = copy.deepcopy(github.get(f"{base}{separator}per_page=100&page={page}"))
    result["page"] = page
    return sanitize_runs(result)


def worker_jobs(github, workflows, runs):
    """Fetch a bounded, display-only view of active worker job attempts."""
    worker = next(
        (
            workflow
            for workflow in (workflows or {}).get("workflows", [])
            if workflow.get("path")
            == ".github/workflows/factory-coding-worker.lock.yml"
        ),
        None,
    )
    if not worker or type(worker.get("id")) is not int or runs is None:
        return {"runs": [], "omitted": 0, "error": "Worker activity is unknown."}
    active = [
        run
        for run in runs.get("workflow_runs", [])
        if run.get("workflow_id") == worker.get("id")
        and run.get("status")
        in ("queued", "in_progress", "requested", "pending", "waiting")
    ]
    projected = []
    for run in active[:5]:
        run_id, attempt = run.get("id"), run.get("run_attempt")
        entry = {
            "run_id": run_id if type(run_id) is int else None,
            "attempt": attempt if type(attempt) is int else None,
        }
        if not (
            type(run_id) is int
            and 0 < run_id <= 9007199254740991
            and type(attempt) is int
            and 0 < attempt <= 9007199254740991
        ):
            entry["error"] = "Run ID or attempt unavailable."
        else:
            result = copy.deepcopy(
                github.get(
                    f"/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100"
                )
            )
            payload = result.get("data")
            if not isinstance(payload, dict) or not isinstance(
                payload.get("jobs"), list
            ):
                entry["error"] = result.get("error") or "Jobs unavailable."
            else:
                entry["jobs"] = [
                    {
                        key: job[key][:256] if isinstance(job.get(key), str) else None
                        for key in (
                            "name",
                            "status",
                            "conclusion",
                            "started_at",
                            "completed_at",
                        )
                    }
                    for job in payload["jobs"][:100]
                    if isinstance(job, dict)
                ]
                entry["truncated"] = bool(
                    result.get("truncated") or len(payload["jobs"]) > 100
                )
                entry["checked_at"] = result.get("checked_at")
        projected.append(entry)
    return {"runs": projected, "omitted": max(0, len(active) - 5)}


def snapshot(github):
    paths = {
        "workflows": "/actions/workflows?per_page=100",
        "runs": "/actions/runs?per_page=100",
        "issues": "/issues?state=open&per_page=100",
        "pulls": "/pulls?state=open&per_page=100",
    }
    results = {name: copy.deepcopy(github.get(path)) for name, path in paths.items()}
    if github.token:
        results["worker_switch"] = copy.deepcopy(
            github.get("/actions/variables/FACTORY_CODING_WORKER_ENABLED")
        )
    else:
        results["worker_switch"] = {
            "data": None,
            "checked_at": now(),
            "error": "Requires authenticated repository variable access.",
        }

    workflows = results["workflows"].get("data")
    pulls = results["pulls"].get("data")
    results["worker_jobs"] = worker_jobs(github, workflows, results["runs"].get("data"))
    checks = {}
    if pulls is not None:
        for pull in pulls[:20]:
            sha = _validated_head_sha(pull)
            if sha is not None:
                checks[str(pull["number"])] = copy.deepcopy(
                    github.get(f"/commits/{sha}/check-runs?per_page=100")
                )
    for key, check_result in checks.items():
        checks[key] = sanitize_check_result(check_result)
    results["checks"] = checks
    if workflows is not None:
        results["workflows"]["data"] = {
            "workflows": [
                {
                    key: workflow.get(key)
                    for key in ("id", "name", "path", "state", "trigger")
                }
                for workflow in workflows.get("workflows", [])
            ]
        }
    results["runs"] = sanitize_runs(results["runs"])
    results["runs"]["page"] = 1
    results["publication_runs"] = {
        "data": None,
        "error": "Publication workflow not observed.",
    }
    results["release"] = {"data": None, "error": "No successful publication observed."}
    if workflows is not None and any(
        workflow.get("path") == ".github/workflows/publish-images.yml"
        for workflow in workflows.get("workflows", [])
    ):
        results["publication_runs"] = run_page(github, 1, publication=True)
        successes = sanitize_runs(
            copy.deepcopy(
                github.get(
                    "/actions/workflows/publish-images.yml/runs?branch=main&status=success&per_page=100"
                )
            )
        )
        success_data = successes.get("data")
        observed = [
            run
            for run in (success_data or {}).get("workflow_runs", [])
            if run.get("head_branch") == "main"
            and run.get("status") == "completed"
            and run.get("conclusion") == "success"
        ]
        observed.sort(
            key=lambda run: run.get("run_started_at") or run.get("created_at") or "",
            reverse=True,
        )
        if successes.get("error") or success_data is None:
            results["release"] = {
                "data": None,
                "error": "Successful publication history unavailable.",
            }
        elif observed:
            sha = observed[0].get("head_sha")
            if isinstance(sha, str) and SHA.fullmatch(sha):
                try:
                    results["release"] = {
                        "data": fetch_release(sha),
                        "checked_at": now(),
                        "truncated": bool(successes.get("truncated")),
                        "run_started_at": observed[0].get("run_started_at")
                        or observed[0].get("created_at"),
                    }
                except (HTTPError, URLError, TimeoutError, OSError, ValueError):
                    results["release"] = {
                        "data": None,
                        "error": "Release manifest unavailable or invalid.",
                    }
            else:
                results["release"] = {
                    "data": None,
                    "error": "Successful publication has an invalid commit SHA.",
                }
    issues = results["issues"].get("data")
    if issues is not None:
        results["issues"]["data"] = [
            {
                "number": issue.get("number"),
                "title": issue.get("title"),
                "pull_request": bool(issue.get("pull_request")),
                "labels": [
                    {"name": label.get("name")}
                    for label in issue.get("labels", [])
                    if isinstance(label, dict)
                ],
            }
            for issue in issues
        ]
    if pulls is not None:
        sanitized_pulls = []
        for pull in pulls:
            title = pull.get("title")
            body = pull.get("body")
            head = pull.get("head")
            branch = head.get("ref") if isinstance(head, dict) else None
            issue_numbers = set()
            text = "\n".join(value for value in (title, body) if isinstance(value, str))
            for match in re.finditer(
                r"(?i)\b(?:refs?|issues?|fix(?:es|ed)?|close(?:s|d)?|resolve(?:s|d)?)[\s:]*#(\d+)\b",
                text,
            ):
                digits = match.group(1)
                if len(digits) <= 16:
                    number = int(digits)
                    if 0 < number <= 9007199254740991:
                        issue_numbers.add(number)
            if isinstance(branch, str):
                branch_match = re.fullmatch(r"factory/issue-(\d+)", branch)
                if branch_match:
                    issue_numbers.add(int(branch_match.group(1)))
            sanitized_pulls.append(
                {
                    "number": pull.get("number"),
                    "title": title,
                    "draft": pull.get("draft"),
                    "head_sha": _validated_head_sha(pull),
                    "issue_numbers": sorted(issue_numbers),
                }
            )
        results["pulls"]["data"] = sanitized_pulls
    switch = results["worker_switch"].get("data")
    if switch is not None:
        value = switch.get("value")
        results["worker_switch"]["data"] = (
            {"enabled": value == "true"} if value in ("true", "false") else None
        )
        if value not in ("true", "false"):
            results["worker_switch"]["error"] = (
                "Worker activation variable is not true or false."
            )
    results["checks_limit_reached"] = pulls is not None and len(pulls) > 20
    results["checkout_revision"] = checkout_revision()
    results["authenticated"] = bool(github.token)
    results["repo_url"] = WEB
    results["generated_at"] = now()
    results["relay"] = {"enabled": False}
    enrich_snapshot(results, workflow_trigger)
    return results


def main():
    import uvicorn
    from hosted import create_app

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Preview port must be between 1 and 65535")
    uvicorn.run(
        create_app(preview_port=args.port),
        host="127.0.0.1",
        port=args.port,
        access_log=False,
    )


if __name__ == "__main__":
    main()
