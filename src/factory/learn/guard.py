"""Recheck agent-requested issue effects against admitted evidence and history."""

import json
import re
from pathlib import Path

from findings import decide, issue_fingerprint, marker
from fixes import verified_fix
from history import OBSERVATION_PREFIX, evidence_marker, observation_marker
from issue_history import load_history


def validate_outputs(payload, evidence, github, backend_sha, main_sha):
    items = payload.get("items")
    candidates = evidence.get("candidates")
    if (
        not isinstance(items, list)
        or not isinstance(candidates, list)
        or len(items) > 10
        or not isinstance(evidence.get("collection_url"), str)
        or not re.fullmatch(
            r"https://github\.com/jplane/aw-test/actions/runs/[1-9][0-9]{0,19}",
            evidence["collection_url"],
        )
    ):
        raise ValueError("Invalid agent output")
    admitted = {item["fingerprint"]: item for item in candidates}
    if len(admitted) != len(candidates) or len(admitted) > 4:
        raise ValueError("Invalid admitted candidate set")
    processed = set()
    counts = {"create_issue": 0, "add_comment": 0}
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Invalid output item")
        kind = item.get("type")
        if kind in {
            "noop",
            "report_incomplete",
            "report_missing_data",
            "report_missing_tool",
        }:
            continue
        if kind not in counts:
            raise ValueError("Unexpected output action")
        output_id = item.get("output_id")
        if output_id is not None and (
            not isinstance(output_id, str)
            or not re.fullmatch(r"so_[A-Za-z0-9_-]{12}", output_id)
        ):
            raise ValueError("Invalid safe-output identifier")
        temporary_id = item.get("temporary_id")
        if temporary_id is not None and (
            not isinstance(temporary_id, str)
            or not re.fullmatch(r"#?aw_[A-Za-z0-9_]{3,12}", temporary_id, re.IGNORECASE)
        ):
            raise ValueError("Invalid temporary identifier")
        counts[kind] += 1
        if counts[kind] > 2:
            raise ValueError("Too many output actions")
        body = item.get("body")
        if not isinstance(body, str) or not 20 <= len(body) <= 12000:
            raise ValueError("Invalid output body")
        if evidence["collection_url"] not in body:
            raise ValueError("Missing collection evidence link")
        identifier = issue_fingerprint(body)
        if identifier in processed or identifier not in admitted:
            raise ValueError("Output does not match an admitted candidate")
        processed.add(identifier)
        candidate = admitted[identifier]
        if (
            body.count(f"`{marker(identifier)}`") != 1
            or body.count(f"`{evidence_marker(candidate.get('run_ids', []))}`") != 1
            or body.count(f"`{observation_marker(candidate)}`") != 1
            or body.count(OBSERVATION_PREFIX) != 1
            or body.count("Learn-Evidence-v1: ") != 1
        ):
            raise ValueError("Output evidence marker is missing")
        source = backend_sha if candidate["detector"].startswith("app-") else main_sha
        if candidate["detector"].startswith("app-") and (
            not isinstance(backend_sha, str)
            or not re.fullmatch(r"[a-f0-9]{40}", backend_sha)
            or candidate.get("service_version") != backend_sha
        ):
            raise ValueError("Application revision changed")
        history = load_history(
            github,
            identifier,
            lambda issue: verified_fix(issue, candidate, source, github),
        )
        current = decide(candidate, history, history_complete=True)
        if current != candidate["action"]:
            raise ValueError("Finding state changed")
        if kind == "create_issue":
            title = item.get("title")
            labels = item.get("labels", [])
            if (
                current["action"] != "create"
                or not isinstance(title, str)
                or not re.fullmatch(r"[^\r\n]{1,128}", title)
                or not isinstance(labels, list)
                or labels
                != [
                    "learn:app"
                    if candidate["detector"].startswith("app-")
                    else "learn:factory"
                ]
                or set(item)
                - {"type", "title", "body", "labels", "temporary_id", "output_id"}
            ):
                raise ValueError("Invalid issue creation")
            previous = current.get("previous_issue")
            if (
                previous
                and f"https://github.com/jplane/aw-test/issues/{previous}" not in body
            ):
                raise ValueError("Recurrence must link its previous issue")
        elif (
            current["action"] != "comment"
            or item.get("item_number") != current["issue"]
            or set(item) - {"type", "item_number", "body", "temporary_id", "output_id"}
        ):
            raise ValueError("Invalid issue comment")
    return True


def read_payload(path):
    target = Path(path)
    if not target.is_file() or target.stat().st_size > 128_000:
        raise ValueError("Agent output is unavailable or too large")
    value = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("Invalid agent output")
    return value
