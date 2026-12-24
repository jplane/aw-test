"""Project authoritative issue history without exposing arbitrary issue text."""

import json
import re

from findings import issue_fingerprint, marker

EVIDENCE = re.compile(r"Learn-Evidence-v1: (\{[^\n]{1,2048}?\})")
BOT = "github-actions[bot]"
OBSERVATION_PREFIX = "Learn-Observation-v1: "


def observation_marker(candidate):
    allowed = (
        "detector",
        "service",
        "environment",
        "window_start",
        "window_end",
        "windows",
        "requests",
        "p95_ms",
        "baseline_requests",
        "baseline_p95_ms",
        "workflow",
        "job",
        "issue",
        "run_count",
        "failure_count",
        "service_version",
        "recheck_outcome",
        "recheck_issue",
    )
    value = {key: candidate[key] for key in allowed if key in candidate}
    text = json.dumps(value, separators=(",", ":"), sort_keys=True, allow_nan=False)
    if len(text) > 2048:
        raise ValueError("Observation exceeds the bounded limit")
    return f"{OBSERVATION_PREFIX}{text}"


def evidence_marker(run_ids):
    if (
        not isinstance(run_ids, list)
        or len(run_ids) > 10
        or any(type(value) is not int or value < 1 for value in run_ids)
        or len(set(run_ids)) != len(run_ids)
    ):
        raise ValueError("Invalid run IDs")
    data = json.dumps({"run_ids": sorted(run_ids)}, separators=(",", ":"))
    return f"Learn-Evidence-v1: {data}"


def project_issue(issue, comments, fix_verified=False):
    if (
        not isinstance(issue, dict)
        or (issue.get("user") or {}).get("login") != BOT
        or not isinstance(comments, list)
        or not all(isinstance(comment, dict) for comment in comments)
    ):
        raise ValueError("Untrusted or incomplete issue history")
    number = issue.get("number")
    if type(number) is not int or number < 1:
        raise ValueError("Invalid issue number")
    labels = issue.get("labels")
    if not isinstance(labels, list) or not all(
        isinstance(label, dict) and isinstance(label.get("name"), str)
        for label in labels
    ):
        raise ValueError("Invalid issue labels")
    body = issue.get("body")
    identifier = issue_fingerprint(body)
    run_ids = set()
    versions = set()
    rechecks = []
    found_evidence = False
    found_observation = False
    for text, author in [
        (body, (issue.get("user") or {}).get("login")),
        *(
            (comment.get("body"), (comment.get("user") or {}).get("login"))
            for comment in comments
        ),
    ]:
        if author != BOT:
            continue
        if not isinstance(text, str):
            raise ValueError("Invalid bot evidence")
        for raw in EVIDENCE.findall(text):
            found_evidence = True
            value = json.loads(raw)
            if not isinstance(value, dict) or set(value) != {"run_ids"}:
                raise ValueError("Invalid stored evidence")
            evidence_marker(value["run_ids"])
            run_ids.update(value["run_ids"])
        if OBSERVATION_PREFIX in text:
            if text.count(OBSERVATION_PREFIX) != 1:
                raise ValueError("Ambiguous observation")
            raw = text.split(OBSERVATION_PREFIX, 1)[1]
            value, _ = json.JSONDecoder().raw_decode(raw)
            if not isinstance(value, dict) or not isinstance(
                value.get("detector"), str
            ):
                raise ValueError("Invalid stored observation")
            found_observation = True
            outcome = value.get("recheck_outcome")
            if outcome is not None:
                if outcome not in {"improved", "persists", "insufficient"}:
                    raise ValueError("Invalid recheck outcome")
                rechecks.append(outcome)
            version = value.get("service_version") if isinstance(value, dict) else None
            if version is not None:
                if not isinstance(version, str) or not re.fullmatch(
                    r"[a-f0-9]{40}", version
                ):
                    raise ValueError("Invalid observed version")
                versions.add(version)
    return {
        "number": number,
        "body": marker(identifier),
        "state": issue.get("state"),
        "state_reason": issue.get("state_reason"),
        "closed_at": issue.get("closed_at"),
        "labels": [label["name"] for label in labels],
        "run_ids": sorted(run_ids),
        "service_versions": sorted(versions),
        "last_recheck": rechecks[-1] if rechecks else None,
        "history_complete": found_evidence and found_observation,
        "fix_verified": fix_verified,
    }
