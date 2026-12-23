"""Resolve only successful, main-only publications from the fixed repository."""

import io
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/factory/dashboard"))
from release_registry import fetch_release

REPOSITORY = "jplane/aw-test"


def github(path):
    result = subprocess.run(
        ["gh", "api", f"repos/{REPOSITORY}/{path}"],
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )
    if result.returncode:
        raise RuntimeError("Cannot verify GitHub publication evidence")
    return json.loads(result.stdout)


def validate_producer(run, run_id):
    if (
        not isinstance(run, dict)
        or type(run.get("id")) is not int
        or run["id"] != run_id
        or not isinstance(run.get("repository"), dict)
        or not isinstance(run.get("head_repository"), dict)
        or run.get("repository", {}).get("full_name") != REPOSITORY
        or run.get("head_repository", {}).get("full_name") != REPOSITORY
        or run.get("path") != ".github/workflows/publish-images.yml"
        or run.get("event") not in ("push", "workflow_dispatch")
        or run.get("head_branch") != "main"
        or run.get("status") != "completed"
        or run.get("conclusion") != "success"
        or not isinstance(run.get("head_sha"), str)
        or not re.fullmatch(r"[0-9a-f]{40}", run["head_sha"])
    ):
        raise ValueError("Not a successful trusted-main image publication")
    return run["head_sha"]


def receipt(run_id, attempt):
    name = f"release-receipt-{attempt}"
    listing = github(f"actions/runs/{run_id}/artifacts?name={name}&per_page=2")
    artifacts = listing.get("artifacts", [])
    if listing.get("total_count") != 1 or len(artifacts) != 1:
        raise ValueError("Publication needs exactly one immutable release receipt")
    artifact = artifacts[0]
    if (
        artifact.get("name") != name
        or artifact.get("expired") is not False
        or type(artifact.get("id")) is not int
        or type(artifact.get("size_in_bytes")) is not int
        or not 0 < artifact["size_in_bytes"] <= 65_536
    ):
        raise ValueError("Invalid or expired publication receipt")
    result = subprocess.run(
        [
            "gh",
            "api",
            f"repos/{REPOSITORY}/actions/artifacts/{artifact['id']}/zip",
        ],
        capture_output=True,
        check=False,
        timeout=30,
    )
    if result.returncode or len(result.stdout) > 65_536:
        raise RuntimeError("Cannot read the bounded publication receipt")
    with zipfile.ZipFile(io.BytesIO(result.stdout)) as archive:
        if archive.namelist() != ["release-receipt.json"]:
            raise ValueError("Unexpected publication receipt files")
        with archive.open("release-receipt.json") as content:
            data = content.read(4097)
    if len(data) > 4096:
        raise ValueError("Publication receipt is too large")
    return json.loads(data)


def publication(run_id, attempt=None, manifest_digest=None):
    if type(run_id) is not int or run_id <= 0:
        raise ValueError("Provide a publication workflow run ID")
    if attempt is not None and (type(attempt) is not int or attempt <= 0):
        raise ValueError("Provide a positive publication attempt")
    path = f"actions/runs/{run_id}"
    run = github(path + (f"/attempts/{attempt}" if attempt else ""))
    source = validate_producer(run, run_id)
    actual_attempt = run.get("run_attempt")
    if (
        type(actual_attempt) is not int
        or actual_attempt <= 0
        or (attempt is not None and attempt != actual_attempt)
    ):
        raise ValueError("Invalid publication attempt evidence")
    evidence = receipt(run_id, actual_attempt)
    if (
        not isinstance(evidence, dict)
        or type(evidence.get("schema")) is not int
        or evidence["schema"] != 1
        or type(evidence.get("publication_run_id")) is not int
        or evidence["publication_run_id"] != run_id
        or type(evidence.get("publication_run_attempt")) is not int
        or evidence["publication_run_attempt"] != actual_attempt
        or evidence.get("source_sha") != source
        or not isinstance(evidence.get("manifest_digest"), str)
        or not re.fullmatch(r"sha256:[0-9a-f]{64}", evidence["manifest_digest"])
        or (
            manifest_digest is not None
            and manifest_digest != evidence["manifest_digest"]
        )
    ):
        raise ValueError("Receipt does not match the successful publication")
    release = fetch_release(evidence["manifest_digest"])
    if release["source_sha"] != source:
        raise ValueError("Immutable release source differs from its producer")
    return {
        **release,
        "publication_run_id": run_id,
        "publication_run_attempt": actual_attempt,
    }
