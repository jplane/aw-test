"""Verify linked merged fixes against a trusted current source revision."""

import re
from datetime import datetime

SHA = re.compile(r"[a-f0-9]{40}\Z")


def verified_fix(issue, candidate, current_sha, github):
    if not isinstance(current_sha, str) or not SHA.fullmatch(current_sha):
        return False
    if (
        candidate["detector"].startswith("app-")
        and candidate.get("service_version") != current_sha
    ):
        return False
    try:
        start = datetime.fromisoformat(candidate["window_start"].replace("Z", "+00:00"))
        closed = datetime.fromisoformat(issue["closed_at"].replace("Z", "+00:00"))
        if start.tzinfo is None or closed.tzinfo is None or start <= closed:
            return False
        references = github.closed_by_pull_requests(issue["number"])
        if references["pageInfo"]["hasNextPage"]:
            return False
        nodes = references["nodes"]
        if not isinstance(nodes, list) or not nodes:
            return False
        for node in nodes:
            if node.get("merged") is False:
                continue
            if node.get("merged") is not True:
                return False
            merged = datetime.fromisoformat(node["mergedAt"].replace("Z", "+00:00"))
            commit = node["mergeCommit"]["oid"]
            if (
                merged.tzinfo is not None
                and merged < start
                and isinstance(commit, str)
                and SHA.fullmatch(commit)
                and github.is_ancestor(commit, current_sha)
            ):
                return True
    except (AttributeError, KeyError, TypeError, ValueError):
        return False
    return False
