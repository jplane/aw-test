"""Read fixed, bounded Azure and GitHub evidence for Learn."""

import json
import math
import re
from datetime import UTC, datetime, timedelta
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from azure.core.exceptions import AzureError
from detectors import (
    Window,
    error_candidates,
    fingerprint,
    latency_candidate,
    workflow_candidates,
)

REPOSITORY = "jplane/aw-test"
WORKFLOWS = {
    "backend-ci.yml": ("Backend CI", {"backend"}),
    "frontend-ci.yml": ("Frontend CI", {"frontend"}),
    "dashboard-ci.yml": (
        "Dashboard CI",
        {
            "factory-policy",
            "infrastructure",
            "dashboard",
            "container-build (src/app/frontend/Dockerfile)",
            "container-build (src/app/backend/Dockerfile)",
            "container-build (src/factory/dashboard/Dockerfile)",
        },
    ),
    "factory-coding-worker.lock.yml": (
        "Factory Coding Worker",
        {
            "activation",
            "admit_issue",
            "agent",
            "detection",
            "recheck_issue",
            "safe_outputs",
        },
    ),
}
SELECTOR = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")
METRICS_HOST = re.compile(r"[a-z0-9-]+\.[a-z0-9-]+\.prometheus\.monitor\.azure\.com\Z")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _read(url, headers, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    if data is not None:
        headers = {**headers, "Content-Type": "application/json"}
    with build_opener(NoRedirect()).open(
        Request(url, headers=headers, data=data), timeout=15
    ) as response:
        body = response.read(2_000_001)
        if len(body) > 2_000_000:
            raise ValueError("Evidence response is too large")
        return json.loads(body), response.headers.get("Link", "")


class AzureMetrics:
    def __init__(
        self,
        endpoint,
        credential,
        service="enterprise-api",
        environment="development",
        service_version=None,
    ):
        parsed = urlsplit(endpoint)
        if (
            parsed.scheme != "https"
            or not METRICS_HOST.fullmatch(parsed.hostname or "")
            or parsed.username
            or parsed.password
            or parsed.port
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
            or not SELECTOR.fullmatch(service)
            or not SELECTOR.fullmatch(environment)
            or (
                service_version is not None
                and not re.fullmatch(r"[a-f0-9]{40}", service_version)
            )
        ):
            raise ValueError("Invalid fixed metrics configuration")
        self.endpoint = endpoint.rstrip("/")
        self.credential = credential
        self.selector = (
            '{__name__="http.server.request.duration",'
            f'"service.name"="{service}",'
            f'"deployment.environment.name"="{environment}"'
        )
        if service_version is not None:
            self.selector += f',"service.version"="{service_version}"'
        self.service = service
        self.environment = environment
        self.service_version = service_version
        self.detector_status = {}

    def _query(self, expression, start, end, allow_no_data=False):
        token = self.credential.get_token(
            "https://prometheus.monitor.azure.com/.default"
        )
        parameters = urlencode(
            {
                "query": expression,
                "start": int(start.timestamp()),
                "end": int(end.timestamp()),
                "step": 900,
            }
        )
        payload, _ = _read(
            f"{self.endpoint}/api/v1/query_range?{parameters}",
            {"Authorization": f"Bearer {token.token}", "Accept": "application/json"},
        )
        if (
            payload.get("status") != "success"
            or payload.get("warnings")
            or payload.get("data", {}).get("resultType") != "matrix"
        ):
            raise ValueError("Metric query failed or was partial")
        series = payload["data"]["result"]
        if not isinstance(series, list) or len(series) > 1:
            raise ValueError("Unexpected metric series")
        if not series:
            return {}
        values = series[0].get("values")
        if not isinstance(values, list) or len(values) > 100:
            raise ValueError("Invalid metric samples")
        samples = {}
        for sample in values:
            if not isinstance(sample, list) or len(sample) != 2:
                raise ValueError("Invalid metric sample")
            timestamp, value = sample
            if isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)):
                raise ValueError("Invalid metric timestamp")
            value = float(value)
            if math.isnan(value) and allow_no_data:
                continue
            if (
                not math.isfinite(timestamp)
                or not start.timestamp() <= timestamp <= end.timestamp()
                or timestamp % 900
                or not math.isfinite(value)
                or value < 0
                or timestamp in samples
            ):
                raise ValueError("Invalid metric value")
            samples[timestamp] = value
        return samples

    def collect(self, now):
        if now.tzinfo is None:
            raise ValueError("Current time must have a timezone")
        aligned = int((now.timestamp() - 900) // 900) * 900
        end = datetime.fromtimestamp(aligned, UTC)
        start = end - timedelta(hours=6)
        normal = self.selector + "}"
        failures = self.selector + ',"http.response.status_code"=~"5.."}'
        self.detector_status = {}
        candidates = []
        failures_to_catch = (
            AzureError,
            URLError,
            OSError,
            ValueError,
            KeyError,
            TypeError,
            TimeoutError,
        )
        try:
            counts = self._query(
                f"sum(histogram_count(sum_over_time({normal}[15m])))", start, end
            )
            errors = self._query(
                f"sum(histogram_count(sum_over_time({failures}[15m]))) or vector(0)",
                start,
                end,
            )
            values = []
            for timestamp in sorted(counts):
                if timestamp not in errors:
                    continue
                values.append(
                    Window(
                        datetime.fromtimestamp(timestamp, UTC),
                        counts[timestamp],
                        errors[timestamp],
                    )
                )
            candidates.extend(error_candidates(values, self.service, self.environment))
            self.detector_status["errors"] = "available" if values else "no data"
        except failures_to_catch:
            self.detector_status["errors"] = "unavailable"
        try:
            current_counts = self._query(
                f"sum(histogram_count(sum_over_time({normal}[15m])))", end, end
            )
            current_p95 = self._query(
                f"histogram_quantile(0.95, sum(sum_over_time({normal}[15m]))) * 1000",
                end,
                end,
                allow_no_data=True,
            )
            baseline_counts = self._query(
                f"sum(histogram_count(sum_over_time({normal}[24h] offset 15m)))",
                end,
                end,
            )
            baseline_p95 = self._query(
                f"histogram_quantile(0.95, sum(sum_over_time({normal}[24h] offset 15m))) * 1000",
                end,
                end,
                allow_no_data=True,
            )
            point = end.timestamp()
            if all(
                point in series
                for series in (
                    current_counts,
                    current_p95,
                    baseline_counts,
                    baseline_p95,
                )
            ):
                current = Window(end, current_counts[point], 0, current_p95[point])
                baseline = Window(
                    end - timedelta(minutes=15),
                    baseline_counts[point],
                    0,
                    baseline_p95[point],
                )
                latency = latency_candidate(
                    current, baseline, self.service, self.environment
                )
                if latency is not None:
                    latency["window_start"] = (end - timedelta(minutes=15)).isoformat()
                    candidates.append(latency)
                self.detector_status["latency"] = (
                    "available"
                    if current.requests >= 100
                    and baseline.requests >= 100
                    and baseline.p95_ms > 0
                    else "insufficient"
                )
            else:
                self.detector_status["latency"] = "insufficient"
        except failures_to_catch:
            self.detector_status["latency"] = "unavailable"
        if self.service_version:
            for candidate in candidates:
                candidate["service_version"] = self.service_version
        return candidates


class GitHubEvidence:
    def __init__(self, token):
        if not token:
            raise ValueError("GitHub read token is required")
        self.headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        self.friction_status = "unknown"

    def _pages(self, path, key, limit=10):
        result = []
        for page in range(1, limit + 1):
            separator = "&" if "?" in path else "?"
            payload, link = _read(
                f"https://api.github.com/repos/{REPOSITORY}/{path}{separator}per_page=100&page={page}",
                self.headers,
            )
            items = payload if key is None else payload.get(key)
            if not isinstance(items, list):
                raise ValueError("Invalid GitHub response")
            result.extend(items)
            if 'rel="next"' not in link:
                return result
        raise ValueError("GitHub evidence is incomplete")

    def closed_by_pull_requests(self, number):
        if type(number) is not int or number < 1:
            raise ValueError("Invalid issue number")
        query = """
          query($number: Int!) {
            repository(owner: "jplane", name: "aw-test") {
              issue(number: $number) {
                closedByPullRequestsReferences(first: 50) {
                  nodes { merged mergedAt mergeCommit { oid } }
                  pageInfo { hasNextPage }
                }
              }
            }
          }
        """
        payload, _ = _read(
            "https://api.github.com/graphql",
            self.headers,
            {"query": query, "variables": {"number": number}},
        )
        if payload.get("errors"):
            raise ValueError("GitHub linked-fix query is incomplete")
        return payload["data"]["repository"]["issue"]["closedByPullRequestsReferences"]

    def is_ancestor(self, base, head):
        if not all(
            isinstance(value, str) and re.fullmatch(r"[a-f0-9]{40}", value)
            for value in (base, head)
        ):
            raise ValueError("Invalid source revision")
        payload, _ = _read(
            f"https://api.github.com/repos/{REPOSITORY}/compare/{base}...{head}",
            self.headers,
        )
        if payload.get("status") not in {"ahead", "identical", "behind", "diverged"}:
            raise ValueError("Invalid revision comparison")
        return payload["status"] in {"ahead", "identical"}

    def main_sha(self):
        payload, _ = _read(
            f"https://api.github.com/repos/{REPOSITORY}/git/ref/heads/main",
            self.headers,
        )
        obj = payload.get("object")
        if (
            not isinstance(obj, dict)
            or obj.get("type") != "commit"
            or not re.fullmatch(r"[a-f0-9]{40}", obj.get("sha") or "")
        ):
            raise ValueError("Invalid current main revision")
        return obj["sha"]

    def collect_friction(self, now):
        self.friction_status = "unavailable"
        for name in ("FACTORY_CODING_WORKER_ENABLED", "FACTORY_TIERED_SCOPE_ENABLED"):
            value, _ = _read(
                f"https://api.github.com/repos/{REPOSITORY}/actions/variables/{name}",
                self.headers,
            )
            if value.get("value") != "true":
                self.friction_status = "disabled or unconfigured"
                return []
        workflow, _ = _read(
            f"https://api.github.com/repos/{REPOSITORY}/actions/workflows/factory-coding-worker.lock.yml",
            self.headers,
        )
        if workflow.get("state") != "active":
            self.friction_status = "disabled or unconfigured"
            return []
        cutoff = now - timedelta(days=7)
        runs = self._pages(
            "actions/workflows/factory-coding-worker.lock.yml/runs?"
            + urlencode(
                {"created": ">=" + cutoff.date().isoformat(), "event": "issues"}
            ),
            "workflow_runs",
        )
        groups = {}
        for run in runs:
            title = run.get("display_title")
            match = re.fullmatch(
                r"Factory Coding Worker - Issue #([1-9][0-9]{0,15})", title or ""
            )
            if (
                not match
                or run.get("event") != "issues"
                or run.get("head_branch") != "main"
                or (run.get("head_repository") or {}).get("full_name") != REPOSITORY
                or type(run.get("id")) is not int
                or run["id"] < 1
            ):
                continue
            try:
                started = datetime.fromisoformat(
                    run["created_at"].replace("Z", "+00:00")
                )
                if started.tzinfo is None or not cutoff <= started <= now:
                    continue
            except (KeyError, TypeError, AttributeError, ValueError):
                raise ValueError("Invalid worker run time") from None
            issue = int(match.group(1))
            groups.setdefault(issue, []).append((run, started))
        if len(groups) > 20:
            raise ValueError("Worker issue history exceeds the bounded limit")
        candidates = []
        for number, attempts in sorted(groups.items()):
            eligible = {}
            active = []
            for run, started in attempts:
                if run.get("status") not in {"completed", "in_progress"}:
                    continue
                jobs = self._pages(
                    f"actions/runs/{run['id']}/jobs?filter=latest", "jobs"
                )
                if any(job.get("status") in {"waiting", "pending"} for job in jobs):
                    continue
                agent = [job for job in jobs if job.get("name") == "agent"]
                if len(agent) != 1:
                    continue
                if (
                    run["status"] == "completed"
                    and agent[0].get("status") == "completed"
                    and agent[0].get("conclusion") in {"success", "failure"}
                ):
                    eligible[run["id"]] = started
                elif (
                    run["status"] == "in_progress"
                    and agent[0].get("status") == "in_progress"
                ):
                    try:
                        agent_started = datetime.fromisoformat(
                            agent[0]["started_at"].replace("Z", "+00:00")
                        )
                        if (
                            agent_started.tzinfo is None
                            or not started <= agent_started <= now
                        ):
                            raise ValueError("Invalid active agent start")
                    except (KeyError, TypeError, AttributeError, ValueError):
                        raise ValueError("Invalid active agent start") from None
                    if now - agent_started >= timedelta(hours=2):
                        active.append((run["id"], agent_started))
            if len(eligible) < 3 and not active:
                continue
            issue, _ = _read(
                f"https://api.github.com/repos/{REPOSITORY}/issues/{number}",
                self.headers,
            )
            if issue.get("state") != "open" or not any(
                isinstance(label, dict) and label.get("name") == "factory:ready"
                for label in issue.get("labels", [])
            ):
                continue
            prs = self._pages(
                "pulls?"
                + urlencode({"state": "all", "head": f"jplane:factory/issue-{number}"}),
                None,
            )
            if prs:
                continue
            if len(eligible) >= 3:
                recent = sorted(
                    eligible.items(), key=lambda item: (item[1], item[0]), reverse=True
                )[:10]
                candidates.append(
                    {
                        "detector": "factory-attempts",
                        "fingerprint": fingerprint("factory-attempts", number),
                        "issue": number,
                        "run_ids": [run_id for run_id, _ in recent],
                        "run_count": len(eligible),
                        "window_start": min(
                            started for _, started in recent
                        ).isoformat(),
                        "window_end": now.isoformat(),
                    }
                )
            if active:
                run_id, started = max(active, key=lambda value: value[1])
                candidates.append(
                    {
                        "detector": "factory-dwell",
                        "fingerprint": fingerprint("factory-dwell", number),
                        "issue": number,
                        "run_ids": [run_id],
                        "window_start": started.isoformat(),
                        "window_end": now.isoformat(),
                    }
                )
        self.friction_status = "available"
        return candidates

    def collect(self, now):
        since = (now - timedelta(days=14)).date().isoformat()
        jobs = []
        for file, (name, allowed_jobs) in WORKFLOWS.items():
            runs = self._pages(
                f"actions/workflows/{file}/runs?{urlencode({'created': '>=' + since})}",
                "workflow_runs",
            )
            for run in runs:
                if (
                    run.get("status") != "completed"
                    or run.get("conclusion") != "failure"
                    or run.get("event")
                    != (
                        "issues" if file == "factory-coding-worker.lock.yml" else "push"
                    )
                    or run.get("head_branch") != "main"
                    or (run.get("head_repository") or {}).get("full_name") != REPOSITORY
                ):
                    continue
                run_id = run.get("id")
                if type(run_id) is not int or run_id < 1:
                    raise ValueError("Invalid run ID")
                try:
                    started = datetime.fromisoformat(
                        run["created_at"].replace("Z", "+00:00")
                    )
                    if started.tzinfo is None:
                        raise ValueError("Invalid run start")
                except (AttributeError, KeyError, TypeError, ValueError):
                    raise ValueError("Invalid run start") from None
                for job in self._pages(
                    f"actions/runs/{run_id}/jobs?filter=latest", "jobs"
                ):
                    if (
                        job.get("status") != "completed"
                        or job.get("conclusion") != "failure"
                        or job.get("name") not in allowed_jobs
                    ):
                        continue
                    try:
                        ended = datetime.fromisoformat(
                            job["completed_at"].replace("Z", "+00:00")
                        )
                    except (AttributeError, KeyError, TypeError, ValueError):
                        raise ValueError("Invalid job completion") from None
                    jobs.append(
                        {
                            "workflow": name,
                            "job": job.get("name"),
                            "run_id": run_id,
                            "status": "completed",
                            "conclusion": "failure",
                            "completed_at": ended,
                            "run_started_at": started,
                        }
                    )
        return workflow_candidates(jobs, now)


def collect(azure, github, now=None):
    now = now or datetime.now(UTC)
    result = {
        "version": 1,
        "checked_at": now.isoformat(),
        "sources": {},
        "candidates": [],
    }
    for name, source in (("app", azure), ("factory", github)):
        try:
            values = source.collect(now)
            result["sources"][name] = {"available": True}
            result["candidates"].extend(values)
        except (
            AzureError,
            HTTPError,
            URLError,
            OSError,
            ValueError,
            KeyError,
            TypeError,
            TimeoutError,
        ):
            result["sources"][name] = {"available": False}
    return result
