"""Recheck findings and the exact agent artifacts before Safe Outputs."""

import json
import os
from pathlib import Path

from azure.identity import AzureCliCredential
from collect_run import CloudDeployments, backend_source
from evidence import GitHubEvidence
from guard import read_payload, validate_outputs


def main():
    root = Path(os.environ["RUNNER_TEMP"])
    agent_path = root / "learn-agent" / "agent_output.json"
    fallback_path = root / "learn-fallback" / "agent_output.json"
    agent = read_payload(agent_path)
    if read_payload(fallback_path) != agent:
        raise ValueError("Agent output artifacts do not agree")
    evidence = json.loads(os.environ["LEARN_EVIDENCE"])
    github = GitHubEvidence(os.environ["GH_TOKEN"])
    sha = os.environ["GITHUB_SHA"]
    if github.main_sha() != sha:
        raise ValueError("Main changed since collection")
    backend_sha = None
    if any(item["detector"].startswith("app-") for item in evidence["candidates"]):
        prefix = os.environ["AZURE_RESOURCE_PREFIX"]
        groups = {name: f"{prefix}-{name}" for name in ("app", "dashboard", "relay")}
        cloud = CloudDeployments(
            os.environ["AZURE_SUBSCRIPTION_ID"],
            prefix,
            groups,
            AzureCliCredential(process_timeout=15),
        )
        try:
            backend_sha = backend_source(cloud.read())
        finally:
            cloud.close()
    validate_outputs(agent, evidence, github, backend_sha, sha)
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
        print("admitted=true", file=output)


if __name__ == "__main__":
    main()
