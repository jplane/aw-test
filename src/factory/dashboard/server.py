#!/usr/bin/env python3
"""Local, read-only view of the repository's GitHub automation."""

import argparse
import copy
import json
import os
import re
import subprocess
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from features.workflows import enrich_snapshot
from observe_status import ObserveConfig, read_observe
from relay_status import read_relay_status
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
    return datetime.now(timezone.utc).isoformat()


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
        sanitized = {
            key: check.get(key) for key in ("name", "status", "conclusion")
        }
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
    result = copy.deepcopy(
        github.get(f"{base}{separator}per_page=100&page={page}")
    )
    result["page"] = page
    return sanitize_runs(result)


def snapshot(github, relay_port=None, relay_host="127.0.0.1"):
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
            text = "\n".join(
                value for value in (title, body) if isinstance(value, str)
            )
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
    results["relay"] = read_relay_status(relay_port, relay_host, os.getenv("RELAY_TUNNEL_URL"))
    enrich_snapshot(results, workflow_trigger)
    return results


class DashboardServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self, address, github, relay_port=None, observe_config=None, relay_host="127.0.0.1"
    ):
        super().__init__(address, Handler)
        self.github = github
        self.relay_port = relay_port
        self.observe_config = observe_config or ObserveConfig()
        self.relay_host = relay_host
        self.snapshot_lock = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        host = self.headers.get("Host", "")
        port = self.server.server_port
        if host not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            self.send_error(403, "Invalid host")
            return
        origin = self.headers.get("Origin")
        if origin and origin not in (
            f"http://127.0.0.1:{port}",
            f"http://localhost:{port}",
        ):
            self.send_error(403, "Invalid origin")
            return
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            self.send_error(403, "Cross-site request denied")
            return
        request = urlsplit(self.path)
        if request.path == "/api/observe":
            query = parse_qs(request.query, keep_blank_values=True)
            if (
                set(query) - {"window", "trace_id"}
                or any(len(values) != 1 for values in query.values())
            ):
                self.send_error(400, "Invalid Observe query")
                return
            try:
                result = read_observe(
                    self.server.observe_config,
                    window=query.get("window", ["15m"])[0],
                    trace_id=query.get("trace_id", [None])[0],
                )
                result["relay"] = read_relay_status(
                    self.server.relay_port, self.server.relay_host, os.getenv("RELAY_TUNNEL_URL")
                )
                content = json.dumps(result, allow_nan=False).encode()
            except ValueError:
                self.send_error(400, "Invalid Observe query")
                return
            self.respond(content, "application/json; charset=utf-8")
        elif request.path == "/api/snapshot" and not request.query:
            with self.server.snapshot_lock:
                content = json.dumps(
                    snapshot(self.server.github, self.server.relay_port, self.server.relay_host)
                ).encode()
            self.respond(content, "application/json; charset=utf-8")
        elif request.path in ("/api/runs", "/api/publication-runs"):
            query = parse_qs(request.query)
            pages = query.get("page", [])
            if (
                set(query) != {"page"}
                or len(pages) != 1
                or not re.fullmatch(r"[0-9]{1,5}", pages[0])
            ):
                self.send_error(400, "Invalid page")
                return
            page = int(pages[0])
            if not 2 <= page <= 10000:
                self.send_error(400, "Invalid page")
                return
            with self.server.snapshot_lock:
                content = json.dumps(
                    run_page(
                        self.server.github,
                        page,
                        publication=request.path == "/api/publication-runs",
                    )
                ).encode()
            self.respond(content, "application/json; charset=utf-8")
        elif request.path in STATIC and not request.query:
            filename, content_type = STATIC[request.path]
            self.respond((ROOT / filename).read_bytes(), content_type)
        else:
            self.send_error(404)

    def respond(self, content, content_type):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'",
        )
        self.end_headers()
        self.wfile.write(content)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--relay-port", type=int, help="Optional local relay status port")
    parser.add_argument("--relay-host", choices=("127.0.0.1", "factory-relay"), default="127.0.0.1")
    parser.add_argument("--observe-jaeger-port", type=int, help="Local Jaeger query port")
    parser.add_argument("--observe-prometheus-port", type=int, help="Local Prometheus port")
    parser.add_argument("--observe-loki-port", type=int, help="Local Loki query port")
    parser.add_argument("--observe-service", default="enterprise-api")
    parser.add_argument("--observe-environment", default="development")
    args = parser.parse_args()
    try:
        observe_config = ObserveConfig(
            args.observe_jaeger_port, args.observe_prometheus_port,
            args.observe_loki_port, args.observe_service, args.observe_environment,
        )
    except ValueError as error:
        parser.error(str(error))
    server = DashboardServer(
        ("127.0.0.1", args.port), GitHub(os.getenv("FACTORY_DASHBOARD_GITHUB_TOKEN")),
        relay_port=args.relay_port, observe_config=observe_config,
        relay_host=args.relay_host,
    )
    print(f"Factory dashboard: http://127.0.0.1:{server.server_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
