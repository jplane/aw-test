#!/usr/bin/env python3
"""Local, read-only view of the repository's GitHub automation."""

import argparse
import copy
import io
import json
import math
import os
import re
import subprocess
import threading
import time
import zipfile
import zlib
from datetime import UTC, datetime
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from features.workflows import enrich_snapshot
from http_reads import DeadlineHTTPSHandler, read_bytes, remaining
from lineage import (
    ACTIVE,
    WORKER,
    admission,
    positive,
    project,
    pull_reopening,
    timestamp,
)
from lineage import REPO as FULL_REPO
from release_registry import SHA, fetch_release

ROOT = Path(__file__).resolve().parent
REPO_ROOT = ROOT.parents[2]
OWNER = "jplane"
REPO = "aw-test"
API = f"https://api.github.com/repos/{OWNER}/{REPO}"
WEB = f"https://github.com/{OWNER}/{REPO}"
VALIDATION_APP_ID = 6304265
PROVENANCE_LOOKUP_SECONDS = 0.3
PROVENANCE_ENRICHMENT_SECONDS = 2
PUBLICATION_HISTORY_SECONDS = 1
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}
USAGE_READ_SECONDS = 8
WORKER_JOBS_READ_SECONDS = 8
WORKER_JOB_PATHS = {
    ".github/workflows/research-issue.lock.yml",
    ".github/workflows/factory-coding-worker.lock.yml",
    ".github/workflows/backend-ci.yml",
    ".github/workflows/frontend-ci.yml",
    ".github/workflows/dashboard-ci.yml",
    ".github/workflows/factory-pr-integrity-gate.yml",
    ".github/workflows/publish-images.yml",
    ".github/workflows/deploy-azure.yml",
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
        self._cache_lock = threading.Lock()
        self._enrichment_cursor = {"next": 0}
        self._workflow_identities = {}
        self.usage_cache = {}
        self.deadline = None

    def _read_deadline(self, deadline):
        if deadline is None:
            return self.deadline
        return deadline if self.deadline is None else min(deadline, self.deadline)

    def get(self, path, *, deadline=None):
        deadline = self._read_deadline(deadline)
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "factory-dashboard",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        with self._cache_lock:
            cached = self.cache.get(path)
        if cached and cached.get("etag"):
            headers["If-None-Match"] = cached["etag"]
        request = Request(API + path, headers=headers, method="GET")
        try:
            opener = (
                self.opener
                if deadline is None
                else build_opener(NoRedirect(), DeadlineHTTPSHandler(deadline))
            )
            with opener.open(
                request, timeout=15 if deadline is None else remaining(deadline)
            ) as response:
                data = (
                    json.load(response)
                    if deadline is None
                    else json.loads(read_bytes(response, deadline, 4 * 1024 * 1024))
                )
                result = {
                    "data": data,
                    "checked_at": now(),
                    "truncated": 'rel="next"' in response.headers.get("Link", ""),
                    "etag": response.headers.get("ETag"),
                    "remaining": response.headers.get("X-RateLimit-Remaining"),
                }
                if path.startswith("/dependabot/alerts") and result["truncated"]:
                    link = re.search(
                        r'<([^>]+)>;\s*rel="next"', response.headers.get("Link", "")
                    )
                    cursor = (
                        parse_qs(urlsplit(link[1]).query).get("after") if link else None
                    )
                    if cursor and len(cursor) == 1 and len(cursor[0]) <= 1024:
                        result["next_cursor"] = urlencode(
                            {"per_page": 100, "after": cursor[0]}
                        )
                with self._cache_lock:
                    if path not in self.cache and len(self.cache) >= 512:
                        self.cache.pop(next(iter(self.cache)))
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
        except (HTTPException, URLError, TimeoutError, OSError, ValueError):
            return {
                "data": None,
                "checked_at": now(),
                "error": "Could not read GitHub data.",
            }

    def download_artifact(self, archive_url, *, deadline=None):
        deadline = self._read_deadline(deadline)
        if not isinstance(archive_url, str):
            return {"data": None, "error": "Artifact URL unavailable."}
        try:
            parsed = urlsplit(archive_url)
        except (AttributeError, ValueError):
            return {"data": None, "error": "Artifact URL unavailable."}
        if parsed.scheme != "https" or parsed.netloc != "api.github.com":
            return {"data": None, "error": "Artifact URL is not GitHub-hosted."}
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "factory-dashboard",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        request = Request(archive_url, headers=headers, method="GET")
        try:
            opener = (
                self.opener
                if deadline is None
                else build_opener(NoRedirect(), DeadlineHTTPSHandler(deadline))
            )
            with opener.open(
                request, timeout=15 if deadline is None else remaining(deadline)
            ) as response:
                data = (
                    response.read(1024 * 1024 + 1)
                    if deadline is None
                    else read_bytes(response, deadline)
                )
        except HTTPError as error:
            if error.code != 302:
                return {"data": None, "error": f"GitHub returned HTTP {error.code}."}
            location = error.headers.get("Location")
            if not isinstance(location, str):
                return {"data": None, "error": "Artifact redirect unavailable."}
            location_parsed = urlsplit(location)
            if location_parsed.scheme != "https" or not (
                location_parsed.netloc.endswith(".blob.core.windows.net")
                or location_parsed.netloc.endswith(".actions.githubusercontent.com")
                or location_parsed.netloc.endswith(".githubusercontent.com")
            ):
                return {
                    "data": None,
                    "error": "Artifact redirect is not GitHub-hosted.",
                }
            try:
                redirect_opener = (
                    build_opener()
                    if deadline is None
                    else build_opener(NoRedirect(), DeadlineHTTPSHandler(deadline))
                )
                with redirect_opener.open(
                    Request(location, headers={"User-Agent": "factory-dashboard"}),
                    timeout=15 if deadline is None else remaining(deadline),
                ) as response:
                    data = (
                        response.read(1024 * 1024 + 1)
                        if deadline is None
                        else read_bytes(response, deadline)
                    )
            except (HTTPException, URLError, TimeoutError, OSError, ValueError):
                return {"data": None, "error": "Could not download usage artifact."}
        except (HTTPException, URLError, TimeoutError, OSError, ValueError):
            return {"data": None, "error": "Could not download usage artifact."}
        if len(data) > 1024 * 1024:
            return {"data": None, "error": "Usage artifact exceeds read budget."}
        return {"data": data, "checked_at": now(), "truncated": False}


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


def targets_main(pull):
    base = pull.get("base") or {}
    return (
        base.get("ref") == "main"
        and (base.get("repo") or {}).get("full_name") == FULL_REPO
    )


def factory_issue(pull):
    """Recognize the fixed same-repository branch contract, never PR text."""
    head = pull.get("head") or {}
    author = pull.get("user") or {}
    if (
        not _validated_head_sha(pull)
        or (head.get("repo") or {}).get("full_name") != FULL_REPO
        or not targets_main(pull)
        or not (
            author.get("login") == "github-actions[bot]"
            or (author.get("login") == "jplane" and author.get("id") == 3279259)
        )
    ):
        return None
    branch = re.fullmatch(r"factory/issue-([1-9][0-9]{0,14})", head.get("ref") or "")
    return int(branch[1]) if branch else None


def provenance_run(check):
    if not isinstance(check, dict) or check.get("name") not in (
        "Publish review decision",
        "copilot-pull-request-reviewer",
        "evaluate",
    ):
        return None
    app = check.get("app")
    if not isinstance(app, dict) or app.get("id") != 15368:
        return None
    details_url = check.get("details_url")
    if not isinstance(details_url, str) or not positive(check.get("id")):
        return None
    match = re.fullmatch(
        r"https://github\.com/jplane/aw-test/actions/runs/([1-9][0-9]*)/job/([1-9][0-9]*)",
        details_url,
    )
    if not match or int(match[2]) != check.get("id"):
        return None
    head = _validated_head_sha({"head": {"sha": check.get("head_sha")}})
    if not head:
        return None
    return int(match[1]), head


def provenance_lookup_count(checks):
    return len({run for check in checks if (run := provenance_run(check))})


def check_workflow(github, check, deadline=None):
    key = provenance_run(check)
    if not github or not key:
        return None
    identities = getattr(github, "_workflow_identities", None)
    if isinstance(identities, dict):
        with github._cache_lock:
            cached = identities.get(key)
        if cached is not None:
            return cached
    if deadline is not None and time.monotonic() >= deadline:
        return None
    lookup_deadline = time.monotonic() + PROVENANCE_LOOKUP_SECONDS
    if deadline is not None:
        lookup_deadline = min(deadline, lookup_deadline)
    result = github.get(f"/actions/runs/{key[0]}", deadline=lookup_deadline)
    run = result.get("data") or {}
    repository = run.get("repository") if isinstance(run, dict) else None
    if (
        result.get("error")
        or result.get("truncated")
        or not isinstance(run, dict)
        or run.get("id") != key[0]
        or not isinstance(repository, dict)
        or repository.get("full_name") != FULL_REPO
        or run.get("head_sha") != key[1]
    ):
        return None
    path = run.get("path")
    if isinstance(path, str) and isinstance(identities, dict):
        with github._cache_lock:
            if key not in identities and len(identities) >= 512:
                identities.pop(next(iter(identities)))
            identities[key] = path
    return path


def sanitize_check_result(result, github=None, deadline=None):
    check_data = result.get("data")
    if check_data is None:
        return result
    sanitized_checks = []
    gates = {}
    workflows = {}
    for check in check_data.get("check_runs", []):
        if not isinstance(check, dict):
            continue
        app = check.get("app")
        output = check.get("output")
        sha = _validated_head_sha({"head": {"sha": check.get("head_sha")}})
        url = check.get("details_url")
        started = timestamp(check.get("started_at"))
        run_match = (
            re.fullmatch(
                r"https://github\.com/jplane/aw-test/actions/runs/([1-9][0-9]*)",
                url,
            )
            if isinstance(url, str)
            else None
        )
        if (
            check.get("name") == "factory-pr-integrity-gate"
            and isinstance(app, dict)
            and app.get("id") == VALIDATION_APP_ID
            and app.get("slug") == "aw-test-review-app"
            and isinstance(output, dict)
            and output.get("title") == "Factory PR integrity passed"
            and check.get("status") == "completed"
            and check.get("conclusion") == "success"
            and sha
            and started
            and run_match
        ):
            gates[sha] = max(gates.get(sha, (0, 0)), (started, int(run_match[1])))
    for check in check_data.get("check_runs", []):
        if not isinstance(check, dict):
            continue
        app = check.get("app")
        completed = timestamp(check.get("completed_at"))
        started = timestamp(check.get("started_at"))
        superseded_candidate = (
            check.get("name") == "evaluate"
            and check.get("status") == "completed"
            and completed
            and completed < gates.get(check.get("head_sha"), (0, 0))[0]
        )
        details_url = check.get("details_url")
        job_match = (
            re.fullmatch(
                r"https://github\.com/jplane/aw-test/actions/runs/([1-9][0-9]*)/job/([1-9][0-9]*)",
                details_url,
            )
            if isinstance(details_url, str)
            else None
        )
        # Reruns reuse run IDs; equal timestamps cannot establish attempt ordering.
        current_candidate = (
            check.get("name") == "evaluate"
            and (
                check.get("status") == "in_progress"
                or (
                    check.get("status") == "completed"
                    and check.get("conclusion") == "success"
                )
            )
            and job_match
            and positive(check.get("id"))
            and int(job_match[2]) == check["id"]
            and int(job_match[1]) == gates.get(check.get("head_sha"), (0, 0))[1]
            and started
            and started < gates.get(check.get("head_sha"), (0, 0))[0]
        )
        workflow = None
        if check.get("name") != "evaluate" or superseded_candidate or current_candidate:
            run = provenance_run(check)
            if run:
                if run not in workflows:
                    workflows[run] = check_workflow(github, check, deadline)
                workflow = workflows[run]
        if check.get("name") == "factory-review" or (
            check.get("name") == "Publish review decision"
            and workflow == ".github/workflows/factory-review-gate.yml"
        ):
            continue
        if (
            check.get("name") == "factory-validation"
            and isinstance(app, dict)
            and app.get("id") == VALIDATION_APP_ID
            and app.get("slug") == "aw-test-review-app"
            and check.get("head_sha") in gates
        ):
            continue
        if (superseded_candidate or current_candidate) and workflow in (
            ".github/workflows/factory-pr-integrity-gate.yml",
            ".github/workflows/factory-validation-gate.yml",
        ):
            continue
        if check.get("name") == "factory-pr-integrity-gate" and (
            not isinstance(app, dict)
            or app.get("id") != VALIDATION_APP_ID
            or app.get("slug") != "aw-test-review-app"
        ):
            continue
        sanitized = {key: check.get(key) for key in ("name", "status", "conclusion")}
        if (
            workflow is None
            and isinstance(app, dict)
            and app.get("id") == 15368
            and (
                check.get("name")
                in ("Publish review decision", "copilot-pull-request-reviewer")
                or superseded_candidate
                or current_candidate
            )
        ):
            sanitized["provenance_unknown"] = True
        if (
            check.get("name") == "copilot-pull-request-reviewer"
            and workflow == "dynamic/agents/copilot-pull-request-reviewer"
        ):
            sanitized["optional_review"] = True
        if positive(check.get("id")):
            sanitized["id"] = check["id"]
        for field in ("started_at", "completed_at"):
            if timestamp(check.get(field)):
                sanitized[field] = check[field]
        output = check.get("output")
        title = output.get("title") if isinstance(output, dict) else None
        if (
            check.get("name") == "factory-pr-integrity-gate"
            and isinstance(app, dict)
            and app.get("id") == VALIDATION_APP_ID
            and app.get("slug") == "aw-test-review-app"
            and title == "Factory PR integrity passed"
        ):
            sanitized["validation_outcome"] = "accepted"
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
                        "updated_at",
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


def _usage_number(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            return value if math.isfinite(value) and value >= 0 else None
        except OverflowError:
            return None
    if isinstance(value, str):
        try:
            parsed = float(value)
        except ValueError:
            return None
        return parsed if math.isfinite(parsed) and parsed >= 0 else None
    return None


def _usage_record(payload):
    if not isinstance(payload, dict):
        return None
    ai_credits = payload.get("ai_credits_this_response")
    if ai_credits is None:
        ai_credits = payload.get("ai_credits")
    if ai_credits is None:
        ai_credits = payload.get("aic")
    result = {
        "aic": _usage_number(ai_credits),
        "input_tokens": _usage_number(
            payload.get("input_tokens", payload.get("input"))
        ),
        "output_tokens": _usage_number(
            payload.get("output_tokens", payload.get("output"))
        ),
        "cache_read_tokens": _usage_number(
            payload.get("cache_read_tokens", payload.get("cache_read"))
        ),
        "cache_write_tokens": _usage_number(
            payload.get("cache_write_tokens", payload.get("cache_write"))
        ),
    }
    return result if any(value is not None for value in result.values()) else None


def _parse_usage_archive(archive):
    totals = {
        "aic": None,
        "input_tokens": None,
        "output_tokens": None,
        "cache_read_tokens": None,
        "cache_write_tokens": None,
    }
    complete = {key: True for key in totals}
    found = False
    missing_producers = False
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
            entries = [
                info
                for info in bundle.infolist()
                if info.filename
                and not info.is_dir()
                and info.filename.endswith((".json", ".jsonl"))
            ]
            if len(entries) > 100:
                return None
            normalized = [
                (info.filename.replace("\\", "/").lstrip("./"), info)
                for info in entries
            ]
            if len({name for name, _ in normalized}) != len(normalized):
                return None
            if any(
                name.rsplit("/", 1)[-1] == "token_usage.jsonl"
                and len({"agent", "detection", "evals"} & set(name.split("/")[:-1])) > 1
                for name, _ in normalized
            ):
                return None
            expanded = 0

            def read_records(name, info):
                nonlocal expanded
                if (
                    info.file_size > 512 * 1024
                    or expanded + info.file_size > 1024 * 1024
                ):
                    return None
                expanded += info.file_size
                text = bundle.read(info).decode("utf-8")
                return (
                    [json.loads(text)]
                    if name.endswith(".json")
                    else [
                        json.loads(line) for line in text.splitlines() if line.strip()
                    ]
                )

            for producer in ("agent", "detection", "evals"):
                canonical = [
                    (name, info)
                    for name, info in normalized
                    if f"/{producer}/" in f"/{name}"
                    and name.rsplit("/", 1)[-1] == "token_usage.jsonl"
                ]
                if len(canonical) > 1:
                    return None
                fallback_names = {
                    "agent": ("agent_usage.json", "agent_usage.jsonl"),
                    "detection": ("detection_usage.jsonl",),
                    "evals": ("evals_token_usage.jsonl",),
                }[producer]
                fallback = [
                    (name, info)
                    for name, info in normalized
                    if name.rsplit("/", 1)[-1] in fallback_names
                    and all(
                        part not in ("agent", "detection", "evals") or part == producer
                        for part in name.split("/")[:-1]
                    )
                ]
                if (
                    producer == "detection"
                    and canonical
                    and not any(info.file_size for _, info in canonical)
                    and fallback
                ):
                    selected = fallback
                elif canonical:
                    selected = canonical
                else:
                    summaries = {name for name, _ in fallback if name.endswith(".json")}
                    selected = [
                        (name, info)
                        for name, info in fallback
                        if not (name.endswith(".jsonl") and name[:-1] in summaries)
                    ]
                if len(selected) > 1:
                    return None
                if producer == "agent" and not selected:
                    complete = dict.fromkeys(totals, False)
                elif not selected:
                    missing_producers = True
                for name, info in selected:
                    records = read_records(name, info)
                    if records is None:
                        return None
                    if producer == "agent" and not records:
                        complete = dict.fromkeys(totals, False)
                    elif not records:
                        missing_producers = True
                    canonical_records = name.rsplit("/", 1)[-1] == "token_usage.jsonl"
                    seen_requests = {}
                    selected_aic = 0
                    selected_aic_complete = bool(records)
                    reported_credits = []
                    for index, payload in enumerate(records):
                        record = _usage_record(payload)
                        if canonical_records and isinstance(payload, dict):
                            request_id = payload.get("request_id")
                            request_id = (
                                request_id.strip()
                                if isinstance(request_id, str)
                                else ""
                            )
                            event = payload.get("event")
                            event = (
                                event
                                if isinstance(event, str) and event
                                else "token_usage"
                            )
                            if request_id:
                                request_key = (event, request_id)
                                identity = (
                                    record,
                                    "ai_credits_total" in payload,
                                    _usage_number(payload.get("ai_credits_total")),
                                )
                                if request_key in seen_requests:
                                    if seen_requests[request_key] != identity:
                                        return None
                                    continue
                                seen_requests[request_key] = identity
                            cumulative = _usage_number(payload.get("ai_credits_total"))
                            if "ai_credits_total" in payload and cumulative is None:
                                complete["aic"] = False
                            timestamp = payload.get("timestamp")
                            try:
                                parsed_timestamp = datetime.fromisoformat(
                                    timestamp.replace("Z", "+00:00")
                                )
                                if parsed_timestamp.tzinfo is None:
                                    parsed_timestamp = parsed_timestamp.replace(
                                        tzinfo=UTC
                                    )
                                timestamp = parsed_timestamp.timestamp()
                            except (AttributeError, ValueError, OverflowError, OSError):
                                timestamp = None
                            reported_credits.append(
                                (timestamp, index, record, cumulative)
                            )
                        if record is None:
                            selected_aic_complete = False
                            complete = dict.fromkeys(totals, False)
                            continue
                        if record["aic"] is None:
                            selected_aic_complete = False
                        else:
                            selected_aic += record["aic"]
                        found = True
                        for key, value in record.items():
                            if value is None:
                                complete[key] = False
                            else:
                                total = (totals[key] or 0.0) + value
                                if math.isfinite(total):
                                    totals[key] = total
                                else:
                                    complete[key] = False
                                    totals[key] = None
                    if (
                        canonical_records
                        and selected_aic_complete
                        and any(item[3] is not None for item in reported_credits)
                    ):
                        running = 0
                        for count, (_, _, record, cumulative) in enumerate(
                            sorted(
                                reported_credits,
                                key=lambda item: (
                                    item[0] is None,
                                    item[0] if item[0] is not None else 0,
                                    item[1],
                                ),
                            ),
                            1,
                        ):
                            running += record["aic"]
                            running_value = _usage_number(running)
                            if running_value is None or (
                                cumulative is not None
                                and not math.isclose(
                                    running_value,
                                    cumulative,
                                    rel_tol=1e-6,
                                    abs_tol=(count + 1) * 0.0000005 + 1e-12,
                                )
                            ):
                                complete["aic"] = False
                                break
                    for other_name, other_info in fallback:
                        if (other_name, other_info) in selected:
                            continue
                        alternative = read_records(other_name, other_info)
                        if alternative is None:
                            return None
                        alternative_records = [
                            _usage_record(item) for item in alternative
                        ]
                        if (
                            selected_aic_complete
                            and alternative_records
                            and all(
                                item is not None and item["aic"] is not None
                                for item in alternative_records
                            )
                        ):
                            selected_aic_value = _usage_number(selected_aic)
                            alternative_aic = _usage_number(
                                sum(item["aic"] for item in alternative_records)
                            )
                            # GH-AW summaries can round credits to three decimals.
                            if (
                                selected_aic_value is None
                                or alternative_aic is None
                                or not math.isclose(
                                    selected_aic_value,
                                    alternative_aic,
                                    rel_tol=0,
                                    abs_tol=0.000501,
                                )
                            ):
                                complete["aic"] = False
    except (
        zipfile.BadZipFile,
        UnicodeDecodeError,
        ValueError,
        OSError,
        RuntimeError,
        zlib.error,
    ):
        return None
    if not found:
        return None
    totals["_complete"] = complete
    totals["_incomplete"] = missing_producers
    return totals


def gh_aw_usage(github, workflows, runs, *, cutoff=None):
    result = {
        "available": False,
        "incomplete": True,
        "window": "24h" if cutoff is None else "since_cutover",
        "aic": None,
        "input_tokens": None,
        "output_tokens": None,
        "cache_read_tokens": None,
        "cache_write_tokens": None,
        "by_workflow": [],
        "runs": [],
    }
    if not hasattr(github, "download_artifact"):
        result["error"] = "Usage artifact reads are unavailable."
        return result
    workflows_result = (
        workflows if isinstance(workflows, dict) and "data" in workflows else None
    )
    workflows_data = (
        workflows_result.get("data") if workflows_result is not None else workflows
    )
    workflow_items = (
        workflows_data.get("workflows") if isinstance(workflows_data, dict) else None
    )
    if not isinstance(workflow_items, list):
        result["error"] = "GH-AW workflow mapping is unavailable."
        return result
    workflow_incomplete = bool(
        workflows_result
        and (workflows_result.get("error") or workflows_result.get("truncated"))
    )
    runs_result = runs if isinstance(runs, dict) and "data" in runs else None
    runs_error = runs_result.get("error") if runs_result else None
    fetch_failed = bool(
        runs_error or (workflows_result and workflows_result.get("error"))
    )
    runs_truncated = bool(runs_result and runs_result.get("truncated"))
    runs_data = runs_result.get("data") if runs_result else runs
    source_complete = (
        not workflow_incomplete
        and not runs_error
        and not runs_truncated
        and isinstance(runs_data, dict)
    )
    gh_aw_ids = {
        workflow["id"]
        for workflow in workflow_items
        if isinstance(workflow, dict)
        and type(workflow.get("id")) is int
        and isinstance(workflow.get("path"), str)
        and workflow["path"].endswith(".lock.yml")
    }
    run_items = (
        runs_data.get("workflow_runs", []) if isinstance(runs_data, dict) else []
    )
    now_time = datetime.now(UTC)
    if cutoff is None:
        cutoff = now_time.timestamp() - 24 * 60 * 60
    eligible = []
    ambiguous_runs = False

    def timestamp(value):
        if not isinstance(value, str):
            return None
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.utcoffset() is None or parsed > now_time:
                return None
            return parsed.timestamp()
        except (ValueError, OverflowError, OSError):
            return None

    for run in run_items:
        if not isinstance(run, dict) or run.get("workflow_id") not in gh_aw_ids:
            continue
        start = timestamp(run.get("run_started_at") or run.get("created_at"))
        attempt = run.get("run_attempt")
        if type(attempt) is not int or attempt != 1:
            updated = timestamp(run.get("updated_at"))
            if (
                run.get("status") == "completed"
                and updated is not None
                and updated < cutoff
                and start is not None
                and start <= updated
            ):
                continue
            source_complete = False
            ambiguous_runs = True
            continue
        if start is None:
            source_complete = False
            ambiguous_runs = True
            continue
        if start >= cutoff:
            eligible.append(run)
    eligible.sort(
        key=lambda run: run.get("run_started_at") or run.get("created_at") or "",
        reverse=True,
    )
    checked = 0
    found_count = 0
    totals = {
        "aic": None,
        "input_tokens": None,
        "output_tokens": None,
        "cache_read_tokens": None,
        "cache_write_tokens": None,
    }
    counter_complete = {key: True for key in totals}
    producer_incomplete = False
    workflow_totals = {}
    workflow_complete = {}
    workflow_names = {
        workflow["id"]: workflow.get("name") or workflow.get("path")
        for workflow in workflow_items
        if isinstance(workflow, dict) and type(workflow.get("id")) is int
    }
    eligible_count = len(eligible)
    capped = eligible_count > 20
    deadline = time.monotonic() + USAGE_READ_SECONDS
    budget_exhausted = False
    for run in eligible[:20]:
        if time.monotonic() >= deadline:
            budget_exhausted = True
            break
        run_id = run.get("id")
        if type(run_id) is not int or run_id <= 0:
            source_complete = False
            continue
        checked += 1
        artifact_path = f"/actions/runs/{run_id}/artifacts?per_page=100"
        artifacts = github.get(artifact_path, deadline=deadline)
        payload = artifacts.get("data")
        fetch_failed |= bool(artifacts.get("error"))
        if artifacts.get("error") or artifacts.get("truncated"):
            continue
        usage_artifacts = [
            artifact
            for artifact in (
                payload.get("artifacts", []) if isinstance(payload, dict) else []
            )
            if isinstance(artifact, dict) and artifact.get("name") == "usage"
        ]
        if len(usage_artifacts) != 1:
            continue
        usage_artifact = usage_artifacts[0]
        archive_url = usage_artifact.get("archive_download_url")
        artifact_id = usage_artifact.get("id")
        cache = getattr(github, "usage_cache", None)
        cache_key = (
            f"{run_id}:{artifact_id}"
            if type(artifact_id) is int
            else str(archive_url or "")
        )
        usage = cache.get(cache_key) if isinstance(cache, dict) else None
        if usage is None:
            if time.monotonic() >= deadline:
                budget_exhausted = True
                break
            archive = github.download_artifact(archive_url, deadline=deadline)
            fetch_failed |= bool(archive.get("error"))
            if not isinstance(archive.get("data"), bytes):
                continue
            usage = _parse_usage_archive(archive["data"])
            if isinstance(cache, dict) and usage is not None:
                cache[cache_key] = copy.deepcopy(usage)
        if usage is None:
            continue
        producer_incomplete |= usage.get("_incomplete", False)
        found_count += 1
        workflow_id = run.get("workflow_id")
        name = workflow_names.get(workflow_id, "GH-AW workflow")
        if name not in workflow_totals:
            workflow_totals[name] = {
                "aic": None,
                "input_tokens": None,
                "output_tokens": None,
                "cache_read_tokens": None,
                "cache_write_tokens": None,
            }
            workflow_complete[name] = dict.fromkeys(totals, True)
        entry = {
            "run_id": run_id,
            "attempt": run["run_attempt"],
            "workflow": name,
            "incomplete": usage.get("_incomplete", False)
            or not all(usage.get("_complete", {}).values()),
            "aic": (
                round(usage["aic"], 3)
                if usage["aic"] is not None
                and usage.get("_complete", {}).get("aic", True)
                else None
            ),
            "input_tokens": (
                int(usage["input_tokens"])
                if usage["input_tokens"] is not None
                and usage.get("_complete", {}).get("input_tokens", True)
                else None
            ),
            "output_tokens": (
                int(usage["output_tokens"])
                if usage["output_tokens"] is not None
                and usage.get("_complete", {}).get("output_tokens", True)
                else None
            ),
            "cache_read_tokens": (
                int(usage["cache_read_tokens"])
                if usage["cache_read_tokens"] is not None
                and usage.get("_complete", {}).get("cache_read_tokens", True)
                else None
            ),
            "cache_write_tokens": (
                int(usage["cache_write_tokens"])
                if usage["cache_write_tokens"] is not None
                and usage.get("_complete", {}).get("cache_write_tokens", True)
                else None
            ),
        }
        result["runs"].append(entry)
        for key, value in usage.items():
            if key in ("_complete", "_incomplete"):
                continue
            if not usage["_complete"].get(key, True):
                counter_complete[key] = False
                totals[key] = None
                workflow_complete[name][key] = False
                workflow_totals[name][key] = None
            elif value is not None:
                if counter_complete[key]:
                    total = (totals[key] or 0.0) + value
                    if math.isfinite(total):
                        totals[key] = total
                    else:
                        totals[key] = None
                        counter_complete[key] = False
                if workflow_complete[name][key]:
                    total = (workflow_totals[name][key] or 0.0) + value
                    if math.isfinite(total):
                        workflow_totals[name][key] = total
                    else:
                        workflow_totals[name][key] = None
                        workflow_complete[name][key] = False
    if found_count:
        result["available"] = True
        for key, value in totals.items():
            if value is not None:
                result[key] = round(value, 3) if key == "aic" else int(value)
        result["by_workflow"] = [
            {
                "workflow": name,
                "aic": round(values["aic"], 3) if values["aic"] is not None else None,
                "input_tokens": (
                    int(values["input_tokens"])
                    if values["input_tokens"] is not None
                    else None
                ),
                "output_tokens": (
                    int(values["output_tokens"])
                    if values["output_tokens"] is not None
                    else None
                ),
                "cache_read_tokens": (
                    int(values["cache_read_tokens"])
                    if values["cache_read_tokens"] is not None
                    else None
                ),
                "cache_write_tokens": (
                    int(values["cache_write_tokens"])
                    if values["cache_write_tokens"] is not None
                    else None
                ),
            }
            for name, values in workflow_totals.items()
        ]
    result["incomplete"] = (
        not source_complete
        or capped
        or budget_exhausted
        or checked > found_count
        or producer_incomplete
        or not all(counter_complete.values())
    )
    if fetch_failed:
        result["error"] = "Could not load agent usage data."
    elif not isinstance(runs_data, dict):
        result["error"] = "GH-AW run history is unavailable."
    elif eligible_count == 0 and ambiguous_runs:
        result["error"] = "Usage could not be attributed to an observed run attempt."
    elif eligible_count == 0 and workflow_incomplete:
        result["error"] = "GH-AW workflow mapping is incomplete."
    elif eligible_count == 0:
        result["error"] = "No GH-AW runs were observed in the selected window."
    elif found_count == 0:
        result["error"] = "Usage artifacts were unavailable for observed GH-AW runs."
    return result


def worker_jobs(github, workflows, runs):
    """Fetch a bounded, display-only view of mapped workflow job attempts."""
    ids = {
        workflow["id"]
        for workflow in (workflows or {}).get("workflows", [])
        if isinstance(workflow, dict)
        and type(workflow.get("id")) is int
        and workflow.get("path") in WORKER_JOB_PATHS
    }
    if not ids or runs is None:
        return {"runs": [], "omitted": 0, "error": "Workflow activity is unknown."}
    candidates = [
        run
        for run in runs.get("workflow_runs", [])
        if isinstance(run, dict)
        and run.get("workflow_id") in ids
        and run.get("conclusion") != "skipped"
    ]
    active_states = ("queued", "in_progress", "requested", "pending", "waiting")
    candidates.sort(key=lambda run: run.get("status") not in active_states)
    projected = []
    deadline = time.monotonic() + WORKER_JOBS_READ_SECONDS
    for run in candidates[:5]:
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
        elif time.monotonic() >= deadline:
            entry["error"] = "Job read budget exhausted."
        else:
            result = copy.deepcopy(
                github.get(
                    f"/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100",
                    deadline=deadline,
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
                        "id": (
                            job["id"]
                            if type(job.get("id")) is int
                            and 0 < job["id"] <= 9007199254740991
                            else None
                        ),
                        **{
                            key: job[key][:256]
                            if isinstance(job.get(key), str)
                            else None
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
                ]
                entry["truncated"] = bool(
                    result.get("truncated") or len(payload["jobs"]) > 100
                )
                entry["checked_at"] = result.get("checked_at")
        projected.append(entry)
    return {"runs": projected, "omitted": max(0, len(candidates) - 5)}


def azure_portal_links():
    subscription = os.getenv("DASHBOARD_AZURE_SUBSCRIPTION_ID")
    prefix = os.getenv("DASHBOARD_AZURE_RESOURCE_PREFIX")
    tenant = os.getenv("DASHBOARD_AZURE_TENANT_ID")
    if not all(
        re.fullmatch("[a-zA-Z0-9-]+", value or "")
        for value in (subscription, prefix, tenant or "default")
    ):
        return {
            "available": False,
            "error": "Azure Portal links are not configured.",
        }
    tenant_fragment = f"@{tenant}/" if tenant else ""
    platform_group = f"{prefix}-platform"
    links = {
        "container_apps": (
            f"https://portal.azure.com/#{tenant_fragment}blade/"
            f"Microsoft_Azure_ContainerApps/ContainerAppsMenuBlade/"
        ),
        "application_insights": (
            f"https://portal.azure.com/#{tenant_fragment}resource/"
            f"subscriptions/{subscription}/resourceGroups/{platform_group}/"
            f"providers/microsoft.insights/components/{prefix}-insights"
        ),
        "log_analytics": (
            f"https://portal.azure.com/#{tenant_fragment}resource/"
            f"subscriptions/{subscription}/resourceGroups/{platform_group}/"
            f"providers/microsoft.operationalinsights/workspaces/{prefix}-logs"
        ),
    }
    root = f"https://portal.azure.com/#{tenant_fragment}resource/subscriptions/{subscription}/resourceGroups/"
    links["monitor"] = (
        root + f"{platform_group}/providers/Microsoft.Monitor/accounts/{prefix}-metrics"
    )
    database = os.getenv("DASHBOARD_DATABASE_RESOURCE", "")
    if re.fullmatch(re.escape(prefix) + r"-[a-z0-9-]+", database):
        links["postgresql"] = (
            root
            + f"{prefix}-data/providers/Microsoft.DBforPostgreSQL/flexibleServers/{database}"
        )
    for name in ("backend", "frontend", "dashboard"):
        group = "app" if name in ("backend", "frontend") else name
        links[name] = (
            root
            + f"{prefix}-{group}/providers/Microsoft.App/containerApps/{prefix}-{name}"
        )
    return {"available": True, "links": links}


def factory_metrics(snapshot):
    """Only verified component events count, never a publication run."""
    history = snapshot.get("deployment_history") or {}
    return {"deploys_24h": history.get("count")}


def pages(github, path, key=None):
    result = copy.deepcopy(github.get(path))
    if not result.get("data") or not result.get("truncated"):
        return result
    items = result["data"][key] if key else result["data"]
    for page in range(2, 11):
        if len(items) < (page - 1) * 100:
            break
        more = github.get(f"{path}&page={page}")
        if more.get("error") or more.get("data") is None:
            result["error"] = more.get("error") or "A later page could not be loaded."
            break
        items.extend(more["data"][key] if key else more["data"])
        if not more.get("truncated"):
            result["truncated"] = False
            break
    return result


def review_request_time(events, requested, reviews):
    """Find the earliest still-outstanding request, not an earlier review round."""
    if not requested or any(not positive(target) for _, target in requested):
        return None
    latest = {}
    for event in events:
        if event.get("event") not in ("review_requested", "review_request_removed"):
            continue
        for field in ("requested_reviewer", "requested_team"):
            target = (field, (event.get(field) or {}).get("id"))
            if target not in requested:
                continue
            at = timestamp(event.get("created_at"))
            if at is None:
                return None
            order = (at, event.get("id") or 0)
            if target not in latest or order > latest[target][0]:
                latest[target] = (order, event["event"])
    if latest.keys() != requested or any(
        kind != "review_requested" for _, kind in latest.values()
    ):
        return None
    request_times = {target: order[0] for target, (order, _) in latest.items()}
    # The events feed can lag the current reviewer list after a re-request.
    for review in reviews:
        target = ("requested_reviewer", (review.get("user") or {}).get("id"))
        if target not in requested or review.get("state") == "PENDING":
            continue
        submitted = timestamp(review.get("submitted_at"))
        if submitted is None or submitted >= request_times[target]:
            return None
    return min(request_times.values())


def review_timing(reviews, events):
    """Find the last continuous block across all reviewers, in submission order."""
    # GitHub rewrites the original review in place. Only the event identifies
    # its former state and when the dismissal actually happened.
    dismissals = {}
    for event in events:
        if event.get("event") != "review_dismissed":
            continue
        detail = event.get("dismissed_review") or {}
        review_id = str(detail.get("review_id"))
        if review_id.isdecimal():
            dismissals[review_id] = (
                detail.get("state"),
                timestamp(event.get("created_at")),
            )
    # A later decision by the same reviewer supersedes the request even if
    # GitHub records its dismissal much later.
    next_decision = {}
    intervals = []
    unknown = {"changes_requested_at": None, "review_resumed_at": None}
    for review in reversed(reviews):
        user = review["user"]["id"]
        submitted = timestamp(review.get("submitted_at"))
        if submitted is None:
            return unknown
        state = review["state"].lower()
        end = next_decision.get(user)
        if state == "dismissed":
            state, at = dismissals.get(str(review.get("id")), (None, None))
            if state == "commented":
                continue
            if (
                state not in ("changes_requested", "approved")
                or at is None
                or at < submitted
            ):
                return unknown
            end = min(end, at) if end is not None else at
        next_decision[user] = submitted
        if state == "changes_requested":
            intervals.append((submitted, end))

    if not intervals:
        return {}
    # Merge in chronological order. Only a gap starts a new validation wait.
    start, end = intervals.pop()
    for since, until in reversed(intervals):
        if end is None:
            break
        if since > end:
            start = since
        end = max(end, until) if until is not None else None
    if end is None:
        return {"changes_requested_at": start}
    return {"review_resumed_at": end}


def review_decisions(pr, reviews, events=()):
    """Apply the same human review decisions to live and collected PRs."""
    latest = {}
    decisions = []
    author = (pr.get("user") or {}).get("id")
    for review in sorted(
        reviews,
        key=lambda r: (r.get("submitted_at") or "", r.get("id", 0)),
    ):
        user = review.get("user") or {}
        if (
            user.get("type") == "User"
            and positive(user.get("id"))
            and user["id"] != author
            and review.get("state") in ("CHANGES_REQUESTED", "APPROVED", "DISMISSED")
        ):
            latest[user["id"]] = review
            decisions.append(review)
    return {
        **review_timing(decisions, events),
        "changes_requested": any(
            r["state"] == "CHANGES_REQUESTED" for r in latest.values()
        ),
        "review_required": False,
    }


def review_status(github, pr, previous=None):
    number = pr["number"]
    data = pages(github, f"/pulls/{number}/reviews?per_page=100")
    reviews = data.get("data") or []
    requested = {
        ("requested_reviewer", user.get("id"))
        for user in pr.get("requested_reviewers") or []
        if user.get("type") == "User"
    }
    requested.update(
        ("requested_team", team.get("id")) for team in pr.get("requested_teams") or []
    )
    source = pages(github, f"/issues/{number}/events?per_page=100")
    events = (
        None if source.get("error") or source.get("truncated") else source.get("data")
    )
    decisions = review_decisions(pr, reviews, events or [])
    decisions.update(pull_reopening(events, previous or {}))
    decisions["review_unknown"] = (
        data.get("data") is None
        or bool(data.get("error"))
        or bool(data.get("truncated"))
    )
    if requested:
        decisions["review_required"] = True
        decisions["review_requested_at"] = review_request_time(
            events or [], requested, reviews
        )
    return decisions


def enrichment_order(github, checks, linked, private_linked):
    priority = [number for number in checks if number in linked]
    private = [
        number for number in checks if number in private_linked and number not in linked
    ]
    other = [
        number
        for number in checks
        if number not in linked and number not in private_linked
    ]
    cursor = getattr(github, "_enrichment_cursor", None)
    if priority and isinstance(cursor, dict):
        with github._cache_lock:
            offset = cursor["next"] % len(priority)
            cursor["next"] = (offset + 1) % len(priority)
        priority = priority[offset:] + priority[:offset]
    return priority + private + other


def snapshot(github, history=None):
    history = history or {}
    enrichment_reader = github
    snapshot_deadline = getattr(github, "deadline", None)
    if type(snapshot_deadline) in (int, float):
        github = copy.copy(github)
        github.deadline = (
            snapshot_deadline
            - PROVENANCE_ENRICHMENT_SECONDS
            - PUBLICATION_HISTORY_SECONDS
        )
    paths = {
        "workflows": "/actions/workflows?per_page=100",
        "runs": "/actions/runs?per_page=100",
        "issues": "/issues?state=open&per_page=100",
        "pulls": "/pulls?state=open&per_page=100",
    }
    results = {"workflows": copy.deepcopy(github.get(paths["workflows"]))}
    workflows = results["workflows"].get("data")
    publication_workflow = workflows is not None and any(
        workflow.get("path") == ".github/workflows/publish-images.yml"
        for workflow in workflows.get("workflows", [])
    )
    if type(snapshot_deadline) in (int, float) and not publication_workflow:
        github.deadline = snapshot_deadline - PROVENANCE_ENRICHMENT_SECONDS
    for name in ("runs", "issues", "pulls"):
        results[name] = (
            pages(github, paths[name])
            if name in ("issues", "pulls")
            else copy.deepcopy(github.get(paths[name]))
        )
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

    pulls = results["pulls"].get("data")
    checks = {}
    if pulls is not None:
        pulls = [
            pull
            for pull in pulls
            if (pull.get("base") or {}).get("ref") in (None, "main")
        ]
        for pull in pulls:
            sha = _validated_head_sha(pull)
            if sha is not None:
                checks[str(pull["number"])] = pages(
                    github, f"/commits/{sha}/check-runs?per_page=100", "check_runs"
                )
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
    results["admitted"] = []
    deadline = time.monotonic() + 4
    collected = {
        (r["id"], r["attempt"]) for r in history.get("runs", []) if r.get("issue")
    }
    for run in (results["runs"].get("data") or {}).get("workflow_runs", []):
        if (
            run.get("path") != WORKER
            or run.get("event") != "issues"
            or run.get("head_branch") != "main"
            or (run.get("head_repository") or {}).get("full_name") != FULL_REPO
            or (run.get("repository") or {}).get("full_name") != FULL_REPO
            or not positive(run.get("run_attempt"))
            or not positive(run.get("id"))
        ):
            continue
        at = timestamp(run.get("run_started_at"))
        completed = run.get("status") == "completed"
        if completed:
            # Short workers can start and finish entirely between collector passes.
            if (
                not history.get("cutover")
                or not at
                or at < max(history["cutover"], history.get("checked", 0))
                or run.get("conclusion") == "skipped"
                or (run["id"], run["run_attempt"]) in collected
            ):
                continue
        elif run.get("status") not in ACTIVE:
            continue
        listing = github.get(
            f"/actions/runs/{run['id']}/artifacts?per_page=100", deadline=deadline
        )
        number = admission(
            github, run, (listing.get("data") or {}).get("artifacts", []), deadline
        )
        if number and at and not listing.get("truncated"):
            results["admitted"].append(
                {
                    "id": run["id"],
                    "attempt": run["run_attempt"],
                    "issue": number,
                    "state": run.get("conclusion") or run["status"],
                    "end": timestamp(run.get("updated_at")) if completed else None,
                    "at": at,
                }
            )
        elif not listing.get("truncated"):
            results["admission_incomplete"] = True
    results["runs"] = sanitize_runs(results["runs"])
    issues = results["issues"].get("data")
    if issues is not None:
        results["issues"]["data"] = [
            {
                "number": issue.get("number"),
                "title": issue.get("title"),
                "created_at": issue.get("created_at"),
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
            link = history.get("pulls", {}).get(str(pull["number"]), {})
            link_matches = (
                targets_main(pull)
                and _validated_head_sha(pull)
                and link.get("head") == _validated_head_sha(pull)
                and link.get("open")
            )
            issue_numbers = set(link.get("issues", ())) if link_matches else set()
            private = set(link.get("security_issues", ())) if link_matches else set()
            worker_issue = factory_issue(pull)
            if worker_issue:
                issue_numbers.add(worker_issue)
            sanitized_pulls.append(
                {
                    "number": pull.get("number"),
                    "title": title,
                    "draft": pull.get("draft"),
                    "head_sha": _validated_head_sha(pull),
                    "issue_numbers": sorted(issue_numbers),
                    **(
                        {"security_issue_numbers": sorted(private - issue_numbers)}
                        if private - issue_numbers
                        else {}
                    ),
                    "created_at": pull.get("created_at"),
                    **(
                        review_status(github, pull, link)
                        if issue_numbers or private
                        else {}
                    ),
                }
            )
        results["pulls"]["data"] = sanitized_pulls
    github = enrichment_reader
    enrichment_deadline = time.monotonic() + PROVENANCE_ENRICHMENT_SECONDS
    if type(snapshot_deadline) in (int, float) and publication_workflow:
        enrichment_deadline = min(
            enrichment_deadline, snapshot_deadline - PUBLICATION_HISTORY_SECONDS
        )
    linked = {
        str(pull["number"])
        for pull in (results["pulls"].get("data") or [])
        if pull.get("issue_numbers")
    }
    private_linked = {
        str(pull["number"])
        for pull in (results["pulls"].get("data") or [])
        if pull.get("security_issue_numbers")
    }
    for key in enrichment_order(github, checks, linked, private_linked):
        check_result = checks[key]
        checks[key] = sanitize_check_result(check_result, github, enrichment_deadline)
    results["checks"] = checks
    results["release"] = {"data": None, "error": "No successful publication observed."}
    if publication_workflow:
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
    results["checks_limit_reached"] = any(
        value.get("truncated") or value.get("error") for value in checks.values()
    )
    results["checkout_revision"] = checkout_revision()
    results["authenticated"] = bool(github.token)
    results["repo_url"] = WEB
    results["generated_at"] = now()
    results["ai_usage"] = (
        {}
        if history.get("cutover")
        else gh_aw_usage(
            github,
            results["workflows"],
            results["runs"],
        )
    )
    results["flow"] = project(results, history)
    del results["admitted"]
    results["azure_links"] = azure_portal_links()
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
