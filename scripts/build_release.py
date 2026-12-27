"""Build four images and record the registry digests emitted by Buildx."""

import json
import os
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path

from release_evidence import github, publication, validate_producer

DOCKERFILES = {
    "app-frontend": "src/app/frontend/Dockerfile",
    "app-backend": "src/app/backend/Dockerfile",
    "factory-dashboard": "src/factory/dashboard/Dockerfile",
    "factory-relay": "src/factory/relay/Dockerfile",
}

INPUTS = {
    "app-frontend": ("src/app/frontend/",),
    "app-backend": ("src/app/backend/",),
    "factory-dashboard": (
        "src/factory/dashboard/",
        "src/factory/factory_telemetry.py",
        "src/factory/pyproject.toml",
        "src/factory/uv.lock",
        ".github/workflows/",
    ),
    "factory-relay": (
        "src/factory/relay/",
        "src/factory/factory_telemetry.py",
        "src/factory/pyproject.toml",
        "src/factory/uv.lock",
    ),
}
COMMON_INPUTS = (
    ".dockerignore",
    "scripts/build_release.py",
    "scripts/release_evidence.py",
    ".github/workflows/publish-images.yml",
)


def unaffected_images(images, files):
    paths = []
    for item in files:
        if not isinstance(item, dict) or not isinstance(item.get("filename"), str):
            raise TypeError("Invalid image change evidence")
        paths.append(item["filename"])
        if item.get("previous_filename"):
            paths.append(item["previous_filename"])
    if len(files) >= 300 or any(path in COMMON_INPUTS for path in paths):
        return {}
    return {
        name: images[name]
        for name, prefixes in INPUTS.items()
        if not any(path.startswith(prefixes) for path in paths)
    }


def reusable_images(sha):
    if os.getenv("RELEASE_REUSE_UNCHANGED") != "true":
        return {}
    runs = github(
        "actions/workflows/publish-images.yml/runs?branch=main&status=success&per_page=5"
    )["workflow_runs"]
    if not runs:
        return {}
    previous = runs[0]
    source = validate_producer(previous, previous["id"])
    try:
        release = publication(previous["id"])
    except (
        OSError,
        RuntimeError,
        ValueError,
        subprocess.SubprocessError,
        zipfile.BadZipFile,
    ):
        print("Previous release reuse unavailable; rebuilding all images", flush=True)
        return {}
    if source == sha:
        return release["images"]
    changes = github(f"compare/{source}...{sha}")
    if changes.get("status") != "ahead":
        raise ValueError("Publication must advance the previous trusted release")
    return unaffected_images(release["images"], changes["files"])


def main():
    sha = os.environ["GITHUB_SHA"]
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Invalid source commit.")
    images = reusable_images(sha)
    with tempfile.TemporaryDirectory(prefix="release-metadata-") as directory:
        for name, dockerfile in DOCKERFILES.items():
            if name in images:
                print(f"Reusing unchanged {name}: {images[name]}", flush=True)
                continue
            image = f"ghcr.io/jplane/aw-test-{name}"
            metadata = Path(directory) / f"{name}.json"
            subprocess.run(
                [
                    "docker",
                    "buildx",
                    "build",
                    "--push",
                    "--metadata-file",
                    str(metadata),
                    "--file",
                    dockerfile,
                    "--tag",
                    f"{image}:{sha}",
                    ".",
                ],
                check=True,
            )
            digest = json.loads(metadata.read_text())["containerimage.digest"]
            if not isinstance(digest, str) or not re.fullmatch(
                r"sha256:[0-9a-f]{64}", digest
            ):
                raise ValueError(f"Missing registry digest for {name}.")
            images[name] = f"{image}@{digest}"
    Path("release.json").write_text(
        json.dumps(
            {
                "schema": 1,
                "source_sha": sha,
                "images": images,
            },
            sort_keys=True,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
