"""Publish the release artifact and verify its registry digest."""

import json
import os
import re
import subprocess
import time
from pathlib import Path

ARTIFACT_TYPE = "application/vnd.aw-test.release.v1+json"
DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")


def wait_for_manifest(reference, expected, *, run, clock, sleep, timeout=300):
    deadline = clock() + timeout
    last_error = "manifest not yet available"
    while (remaining := deadline - clock()) > 0:
        try:
            result = run(
                ["oras", "resolve", reference],
                capture_output=True,
                text=True,
                check=True,
                timeout=min(20, remaining),
            )
            if result.stdout.strip() == expected:
                return
            last_error = "registry returned a different or invalid digest"
        except subprocess.CalledProcessError as error:
            last_error = (error.stderr or "registry lookup failed").strip()[:500]
        except subprocess.TimeoutExpired:
            last_error = "registry lookup timed out"
        remaining = deadline - clock()
        if remaining > 0:
            delay = min(10, remaining)
            print(
                f"GHCR readback not yet verified; retrying in {delay:g}s.", flush=True
            )
            sleep(delay)
    raise TimeoutError(f"Release manifest was not verified: {last_error}")


def main():
    sha = os.environ["RELEASE_SHA"]
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Invalid source commit.")
    repository = "ghcr.io/jplane/aw-test-release"
    reference = f"{repository}:{sha}"
    result = subprocess.run(
        [
            "oras",
            "push",
            reference,
            "--format",
            "json",
            "--artifact-type",
            ARTIFACT_TYPE,
            f"release.json:{ARTIFACT_TYPE}",
        ],
        stdout=subprocess.PIPE,
        text=True,
        check=True,
    )
    descriptor = json.loads(result.stdout)
    digest = descriptor.get("digest") if isinstance(descriptor, dict) else None
    if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
        raise ValueError("ORAS returned an invalid release digest.")
    print(f"Release pushed as {digest}; waiting for GHCR readback.", flush=True)
    wait_for_manifest(
        reference, digest, run=subprocess.run, clock=time.monotonic, sleep=time.sleep
    )
    Path("release-receipt.json").write_text(
        json.dumps(
            {
                "schema": 1,
                "source_sha": sha,
                "manifest_digest": digest,
                "publication_run_id": int(os.environ["GITHUB_RUN_ID"]),
                "publication_run_attempt": int(os.environ["GITHUB_RUN_ATTEMPT"]),
            }
        )
        + "\n"
    )
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a") as summary:
        summary.write(f"Release manifest: {repository}@{digest}\n")


if __name__ == "__main__":
    main()
