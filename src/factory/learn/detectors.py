"""Bounded detectors operating only on validated, aggregated evidence."""

import hashlib
import json
import math
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._()/:-]{0,127}\Z")


def fingerprint(detector, *parts):
    """Keep release identifiers out of the stable problem identity."""
    data = json.dumps([1, detector, *parts], separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(data.encode("ascii")).hexdigest()


def _number(value):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
    )


@dataclass(frozen=True)
class Window:
    end: datetime
    requests: float
    errors: float
    p95_ms: float | None = None

    def valid(self):
        return (
            self.end.tzinfo is not None
            and _number(self.requests)
            and _number(self.errors)
            and self.errors <= self.requests
            and (self.p95_ms is None or _number(self.p95_ms))
        )


def error_candidates(
    windows, service, environment, minimum_requests=100, minimum_errors=5, rate=0.01
):
    """Return one candidate per adjacent pair of qualifying 15-minute bins."""
    if not SAFE_NAME.fullmatch(service) or not SAFE_NAME.fullmatch(environment):
        raise ValueError("Invalid service or environment")
    ordered = sorted(windows, key=lambda window: window.end)
    if any(not window.valid() for window in ordered):
        raise ValueError("Invalid metric window")
    if len({window.end for window in ordered}) != len(ordered):
        raise ValueError("Duplicate metric window")
    pairs = []
    for first, second in zip(ordered, ordered[1:]):
        if second.end - first.end != timedelta(minutes=15):
            continue
        if all(
            item.requests >= minimum_requests
            and item.errors >= minimum_errors
            and item.errors / item.requests >= rate
            for item in (first, second)
        ):
            pairs.append((first, second))
    if not pairs:
        return []
    first, second = pairs[-1]
    return [
        {
            "detector": "app-errors",
            "fingerprint": fingerprint("app-errors", service, environment),
            "service": service,
            "environment": environment,
            "window_start": (first.end - timedelta(minutes=15)).isoformat(),
            "window_end": second.end.isoformat(),
            "windows": [
                {"requests": item.requests, "errors": item.errors}
                for item in (first, second)
            ],
        }
    ]


def latency_candidate(
    current,
    baseline,
    service,
    environment,
    minimum_requests=100,
    minimum_p95_ms=1000,
    multiplier=2,
):
    """Compare independently computed histogram quantiles, not trace samples."""
    if not current.valid() or not baseline.valid():
        raise ValueError("Invalid metric window")
    if not SAFE_NAME.fullmatch(service) or not SAFE_NAME.fullmatch(environment):
        raise ValueError("Invalid service or environment")
    if (
        current.requests < minimum_requests
        or baseline.requests < minimum_requests
        or current.p95_ms is None
        or baseline.p95_ms is None
        or baseline.p95_ms <= 0
        or current.p95_ms < minimum_p95_ms
        or current.p95_ms < multiplier * baseline.p95_ms
    ):
        return None
    return {
        "detector": "app-latency",
        "fingerprint": fingerprint("app-latency", service, environment),
        "service": service,
        "environment": environment,
        "window_end": current.end.isoformat(),
        "requests": current.requests,
        "p95_ms": current.p95_ms,
        "baseline_requests": baseline.requests,
        "baseline_p95_ms": baseline.p95_ms,
    }


def workflow_candidates(jobs, now, minimum_runs=3):
    """Group failed jobs by workflow and job, counting each run only once."""
    if now.tzinfo is None:
        raise ValueError("Current time must have a timezone")
    cutoff = now - timedelta(days=7)
    groups = defaultdict(dict)
    for job in jobs:
        workflow, name, run_id = job["workflow"], job["job"], job["run_id"]
        ended = job["completed_at"]
        if (
            not isinstance(workflow, str)
            or not SAFE_NAME.fullmatch(workflow)
            or not isinstance(name, str)
            or not SAFE_NAME.fullmatch(name)
            or type(run_id) is not int
            or run_id < 1
            or not isinstance(ended, datetime)
            or ended.tzinfo is None
        ):
            raise ValueError("Invalid workflow evidence")
        if (
            workflow == "factory-learn"
            or job.get("status") != "completed"
            or job.get("conclusion") != "failure"
            or not cutoff <= ended <= now
        ):
            continue
        started = job.get("run_started_at")
        if started is not None and (
            not isinstance(started, datetime)
            or started.tzinfo is None
            or started > ended
        ):
            raise ValueError("Invalid workflow start time")
        groups[(workflow, name)][run_id] = (
            ended.astimezone(UTC),
            started.astimezone(UTC) if started else None,
        )
    candidates = []
    for (workflow, name), runs in sorted(groups.items()):
        if len(runs) < minimum_runs:
            continue
        recent = sorted(
            runs.items(), key=lambda item: (item[1][0], item[0]), reverse=True
        )
        selected = recent[:minimum_runs]
        starts = [value[1] for _, value in selected]
        candidates.append(
            {
                "detector": "factory-failures",
                "fingerprint": fingerprint("factory-failures", workflow, name),
                "workflow": workflow,
                "job": name,
                "run_ids": [run_id for run_id, _ in selected],
                "run_count": len(selected),
                "window_start": (min(starts) if all(starts) else cutoff).isoformat(),
                "window_end": now.isoformat(),
            }
        )
    return candidates
