"""Collect and admit compact candidates for a trusted Learn run."""

import json
import os
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import URLError

from azure.core.exceptions import AzureError
from azure.identity import AzureCliCredential

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dashboard"))

from cloud_deployments import CloudDeployments  # noqa: E402
from evidence import AzureMetrics, GitHubEvidence  # noqa: E402
from findings import decide  # noqa: E402
from fixes import verified_fix  # noqa: E402
from history import evidence_marker, observation_marker  # noqa: E402
from issue_history import load_history  # noqa: E402
from provenance import backend_source  # noqa: E402
from rechecks import app_rechecks, factory_rechecks, friction_rechecks  # noqa: E402


def collect_candidates(github, azure, now, backend_sha, main_sha):
    results = {
        "version": 1,
        "checked_at": now.isoformat(),
        "sources": {},
        "candidates": [],
    }
    for source, client in (
        ("app", azure),
        ("factory", github),
        ("friction", github),
        ("app_rechecks", azure),
        ("factory_rechecks", github),
        ("friction_rechecks", github),
    ):
        try:
            if client is None:
                raise ValueError("Source unavailable")
            if source == "friction":
                candidates = client.collect_friction(now)
            elif source == "app_rechecks":
                candidates = app_rechecks(github, azure, now, backend_sha)
            elif source == "factory_rechecks":
                candidates = factory_rechecks(github, now, main_sha)
            elif source == "friction_rechecks":
                candidates = friction_rechecks(github, now, main_sha)
            else:
                candidates = client.collect(now)
            results["sources"][source] = {"available": True}
            if source == "app" and isinstance(
                getattr(client, "detector_status", None), dict
            ):
                results["sources"][source]["detectors"] = client.detector_status.copy()
                if client.detector_status and all(
                    status == "unavailable"
                    for status in client.detector_status.values()
                ):
                    results["sources"][source]["available"] = False
            if source == "friction" and isinstance(
                getattr(client, "friction_status", None), str
            ):
                results["sources"][source]["status"] = client.friction_status
            admitted = []
            for candidate in candidates:
                current = backend_sha if source in {"app", "app_rechecks"} else main_sha
                history = load_history(
                    github,
                    candidate["fingerprint"],
                    lambda issue: verified_fix(issue, candidate, current, github),
                )
                action = decide(candidate, history, history_complete=True)
                if action["action"] not in {"create", "comment"}:
                    continue
                candidate["action"] = action
                candidate["evidence_marker"] = evidence_marker(
                    candidate.get("run_ids", [])
                )
                candidate["observation_marker"] = observation_marker(candidate)
                admitted.append(candidate)
            results["candidates"].extend(admitted)
        except (
            AzureError,
            URLError,
            OSError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            TimeoutError,
        ):
            results["sources"][source] = {"available": False}
    creates = comments = 0
    selected = []
    selected_ids = set()
    for candidate in results["candidates"]:
        if candidate["fingerprint"] in selected_ids:
            continue
        action = candidate["action"]["action"]
        if action == "create":
            creates += 1
            if creates > 2:
                continue
        else:
            comments += 1
            if comments > 2:
                continue
        selected.append(candidate)
        selected_ids.add(candidate["fingerprint"])
    results["candidates"] = selected
    return results


def main():
    prefix = os.environ["AZURE_RESOURCE_PREFIX"]
    if not re.fullmatch(r"aw-test-[a-z0-9-]{1,9}", prefix):
        raise ValueError("Invalid resource prefix")
    credential = AzureCliCredential(process_timeout=15)
    groups = {name: f"{prefix}-{name}" for name in ("app", "dashboard", "relay")}
    cloud = CloudDeployments(
        os.environ["AZURE_SUBSCRIPTION_ID"], prefix, groups, credential
    )
    try:
        try:
            source = backend_source(cloud.read())
            azure = AzureMetrics(
                os.environ["AZURE_METRICS_ENDPOINT"], credential, service_version=source
            )
        except (AzureError, OSError, ValueError, KeyError, TypeError):
            source, azure = None, None
        github = GitHubEvidence(
            os.environ["GH_TOKEN"],
            worker_enabled=os.getenv("FACTORY_CODING_WORKER_ENABLED") == "true",
            tiered_scope_enabled=os.getenv("FACTORY_TIERED_SCOPE_ENABLED") == "true",
        )
        sha = os.environ["GITHUB_SHA"]
        if not re.fullmatch(r"[a-f0-9]{40}", sha):
            raise ValueError("Invalid main workflow source")
        result = collect_candidates(github, azure, datetime.now(UTC), source, sha)
        run_id = os.environ["GITHUB_RUN_ID"]
        if not re.fullmatch(r"[1-9][0-9]{0,19}", run_id):
            raise ValueError("Invalid collection run")
        result["collection_url"] = (
            f"https://github.com/jplane/aw-test/actions/runs/{run_id}"
        )
        payload = json.dumps(result, separators=(",", ":"), allow_nan=False)
        if len(payload.encode()) > 64_000:
            raise ValueError("Candidate evidence is too large")
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
            print(f"evidence={payload}", file=output)
            print(
                f"has_candidates={str(bool(result['candidates'])).lower()}", file=output
            )
        if os.getenv("GITHUB_STEP_SUMMARY"):
            with Path(os.environ["GITHUB_STEP_SUMMARY"]).open(
                "a", encoding="utf-8"
            ) as summary:
                for name, state in result["sources"].items():
                    status = state.get("status") or (
                        "available"
                        if state["available"]
                        else "unavailable or incomplete"
                    )
                    print(f"- {name} evidence: {status}", file=summary)
                    for detector, detail in state.get("detectors", {}).items():
                        print(f"  - {detector}: {detail}", file=summary)
                print(
                    f"- Eligible candidates: {len(result['candidates'])}", file=summary
                )
    finally:
        cloud.close()


if __name__ == "__main__":
    main()
