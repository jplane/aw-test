"""Wait for the required push CI workflows on the exact release commit."""

import json
import os
import re
import sys
import time
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

WORKFLOWS = ("backend-ci.yml", "frontend-ci.yml", "dashboard-ci.yml")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def ci_ready(sha, get):
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Invalid release commit.")
    pending = []
    for workflow in WORKFLOWS:
        result = get(workflow, sha)
        runs = result.get("workflow_runs")
        if not isinstance(runs, list) or type(result.get("total_count")) is not int:
            raise ValueError("Invalid CI workflow response.")
        if result["total_count"] > len(runs):
            raise ValueError("CI history exceeds the checked page.")
        matches = [
            run
            for run in runs
            if run.get("head_sha") == sha
            and run.get("head_branch") == "main"
            and run.get("event") == "push"
        ]
        latest = max(
            matches,
            key=lambda run: (run.get("created_at") or "", run.get("id") or 0),
            default=None,
        )
        if (
            not latest
            or latest.get("status") != "completed"
            or latest.get("conclusion") != "success"
        ):
            pending.append(workflow)
    return pending


def github_runs(workflow, sha):
    token = os.environ["GH_TOKEN"]
    query = urlencode(
        {"branch": "main", "event": "push", "head_sha": sha, "per_page": 100}
    )
    url = f"https://api.github.com/repos/jplane/aw-test/actions/workflows/{workflow}/runs?{query}"
    request = Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "aw-test-release-gate",
        },
    )
    with build_opener(NoRedirect()).open(request, timeout=20) as response:
        body = response.read(2_000_001)
    if len(body) > 2_000_000:
        raise ValueError("CI response is too large.")
    return json.loads(body)


def main():
    sha = os.environ["GITHUB_SHA"]
    seconds = int(os.environ.get("RELEASE_GATE_TIMEOUT", "1800"))
    deadline = time.monotonic() + seconds
    while True:
        pending = ci_ready(sha, github_runs)
        if not pending:
            print(f"Required push CI passed for {sha}.")
            return
        if time.monotonic() >= deadline:
            raise RuntimeError(
                f"Required CI did not pass for {sha}: {', '.join(pending)}"
            )
        print(f"Waiting for required CI: {', '.join(pending)}", flush=True)
        time.sleep(min(20, max(0, deadline - time.monotonic())))


if __name__ == "__main__":
    try:
        main()
    except (KeyError, OSError, ValueError, RuntimeError) as error:
        print(f"Release gate failed: {error}", file=sys.stderr)
        sys.exit(1)
