"""Build four images and record the registry digests emitted by Buildx."""

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

DOCKERFILES = {
    "app-frontend": "src/app/frontend/Dockerfile",
    "app-backend": "src/app/backend/Dockerfile",
    "factory-dashboard": "src/factory/dashboard/Dockerfile",
    "factory-relay": "src/factory/relay/Dockerfile",
}


def main():
    sha = os.environ["GITHUB_SHA"]
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Invalid source commit.")
    images = {}
    with tempfile.TemporaryDirectory(prefix="release-metadata-") as directory:
        for name, dockerfile in DOCKERFILES.items():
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
