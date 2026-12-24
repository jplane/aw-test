"""Determine permitted finding actions from complete GitHub issue history."""

import re
from datetime import datetime

FINGERPRINT = re.compile(r"[a-f0-9]{64}\Z")
MARKER = re.compile(r"Learn-Fingerprint-v1: ([a-f0-9]{64})(?![a-f0-9])")
EXPECTED = {"learn:expected", "learn:rejected", "learn:duplicate"}
DISPOSITIONS = EXPECTED | {"learn:accepted", "learn:fixed"}


def marker(value):
    if not isinstance(value, str) or not FINGERPRINT.fullmatch(value):
        raise ValueError("Invalid finding fingerprint")
    return f"Learn-Fingerprint-v1: {value}"


def issue_fingerprint(body):
    if not isinstance(body, str):
        raise ValueError("Missing issue body")
    matches = MARKER.findall(body)
    if len(matches) != 1:
        raise ValueError("Missing or ambiguous issue fingerprint")
    return matches[0]


def decide(candidate, issues, history_complete):
    """Return a write action only when the complete prior state permits it."""
    identifier = candidate.get("fingerprint")
    marker(identifier)
    if not history_complete:
        return {"action": "incomplete"}
    matching = []
    for issue in issues:
        if issue_fingerprint(issue.get("body")) != identifier:
            continue
        if (
            type(issue.get("number")) is not int
            or issue["number"] < 1
            or issue.get("state") not in {"open", "closed"}
            or not isinstance(issue.get("labels"), list)
            or not all(isinstance(label, str) for label in issue["labels"])
        ):
            raise ValueError("Invalid issue state")
        matching.append(issue)
    if any(
        len(DISPOSITIONS.intersection(issue["labels"])) > 1
        or (issue["state"] == "open" and "learn:fixed" in issue["labels"])
        for issue in matching
    ):
        return {"action": "incomplete"}
    if "recheck_outcome" in candidate:
        target = candidate.get("recheck_issue")
        if type(target) is not int or target < 1:
            return {"action": "incomplete"}
        targets = [issue for issue in matching if issue["number"] == target]
        if len(targets) != 1 or any(issue["state"] == "open" for issue in matching):
            return {"action": "incomplete"}
        issue = targets[0]
        try:
            closed = [
                (
                    datetime.fromisoformat(item["closed_at"].replace("Z", "+00:00")),
                    item["number"],
                )
                for item in matching
            ]
            if any(date.tzinfo is None for date, _ in closed):
                return {"action": "incomplete"}
            latest = max(date for date, _ in closed)
            if [number for date, number in closed if date == latest] != [target]:
                return {"action": "incomplete"}
        except (AttributeError, KeyError, TypeError, ValueError):
            return {"action": "incomplete"}
        if EXPECTED.intersection(issue["labels"]):
            return {"action": "suppressed"}
        if (
            issue["state"] != "closed"
            or issue.get("state_reason") != "completed"
            or "learn:fixed" not in issue["labels"]
            or issue.get("fix_verified") is not True
            or issue.get("history_complete") is not True
        ):
            return {"action": "incomplete"}
        if issue.get("last_recheck") == candidate["recheck_outcome"]:
            return {"action": "noop"}
        return {"action": "comment", "issue": issue["number"]}
    open_issues = [issue for issue in matching if issue["state"] == "open"]
    if len(open_issues) > 1:
        return {"action": "incomplete"}
    if open_issues:
        current = open_issues[0]
        if EXPECTED.intersection(current["labels"]):
            return {"action": "suppressed"}
        if current.get("history_complete") is not True:
            return {"action": "incomplete"}
        new_run_ids = set(candidate.get("run_ids", [])) - set(
            current.get("run_ids", [])
        )
        version = candidate.get("service_version")
        new_version = version and version not in current.get("service_versions", [])
        if new_run_ids or new_version:
            return {"action": "comment", "issue": current["number"]}
        return {"action": "noop"}
    if not matching:
        return {"action": "create"}
    matching.sort(key=lambda issue: issue.get("closed_at") or "", reverse=True)
    latest = matching[0]
    if EXPECTED.intersection(latest["labels"]) or latest.get("state_reason") in {
        "not_planned",
        "duplicate",
    }:
        return {"action": "suppressed"}
    if (
        latest.get("state_reason") != "completed"
        or "learn:fixed" not in latest["labels"]
        or latest.get("fix_verified") is not True
        or latest.get("history_complete") is not True
    ):
        return {"action": "incomplete"}
    try:
        closed = datetime.fromisoformat(latest["closed_at"].replace("Z", "+00:00"))
        observed = datetime.fromisoformat(
            candidate["window_end"].replace("Z", "+00:00")
        )
    except (AttributeError, KeyError, TypeError, ValueError):
        return {"action": "incomplete"}
    if closed.tzinfo is None or observed.tzinfo is None:
        return {"action": "incomplete"}
    if observed <= closed:
        return {"action": "noop"}
    return {"action": "create", "previous_issue": latest["number"]}
