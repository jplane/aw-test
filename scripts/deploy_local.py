"""Launch selected local profiles from a validated public GHCR release."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from urllib.error import URLError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src/factory/dashboard"))
from release_registry import IMAGE_NAMES, fetch_release  # noqa: E402

IMAGE_VARS = {name: name.upper().replace("-", "_") + "_IMAGE" for name in IMAGE_NAMES}


def validate_app_config(config):
    services = config["services"]
    api = services["app-backend"]["environment"]
    frontend = services["app-frontend"]["environment"]
    api_mode = api.get("AUTH_MODE") or "entra"
    frontend_mode = frontend.get("VITE_AUTH_MODE") or "entra"
    if api_mode not in ("entra", "local") or frontend_mode != api_mode:
        raise ValueError("Backend and frontend authentication modes must match.")
    if api_mode == "local":
        return
    for label, value in (
        ("ENTRA_TENANT_ID", api.get("ENTRA_TENANT_ID")),
        ("ENTRA_API_CLIENT_ID", api.get("ENTRA_API_CLIENT_ID")),
        ("ENTRA_SPA_CLIENT_ID", frontend.get("VITE_ENTRA_SPA_CLIENT_ID")),
    ):
        try:
            uuid.UUID(value)
        except (ValueError, TypeError, AttributeError) as error:
            raise ValueError(
                f"{label} must be a valid UUID in .env or the environment."
            ) from error
    if not frontend.get("VITE_ENTRA_API_SCOPE"):
        raise ValueError(
            "ENTRA_API_SCOPE must be configured in .env or the environment."
        )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=("app", "factory", "all"))
    parser.add_argument("--relay", action="store_true")
    args = parser.parse_args(argv)
    if args.relay and args.target == "app":
        parser.error("--relay requires factory or all")
    os.chdir(ROOT)
    if args.relay and not (ROOT / ".factory-relay/config.json").is_file():
        raise ValueError(
            "Initialize .factory-relay/config.json as described in the relay guide."
        )
    reference = os.getenv("RELEASE_REF")
    if not reference:
        reference = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True
        ).strip()
        if subprocess.run(
            ["git", "diff", "--quiet", "HEAD", "--"], check=False
        ).returncode:
            print(
                "Warning: local changes are not included in the published release.",
                file=sys.stderr,
            )
    try:
        release = fetch_release(reference)
    except (OSError, URLError) as error:
        raise RuntimeError(
            "Cannot read the GHCR release. Verify that it exists and the release package is public."
        ) from error
    print(
        f"Release {release['source_sha']} · manifest {release['manifest_digest']}",
        flush=True,
    )

    env = os.environ.copy()
    for variable in IMAGE_VARS.values():
        env.pop(variable, None)
    env["DASHBOARD_RELAY_ENABLED"] = "true" if args.relay else "false"
    if args.relay:
        env["LOCAL_UID"] = str(os.getuid())
        env["LOCAL_GID"] = str(os.getgid())
    with tempfile.TemporaryDirectory(prefix="aw-release-") as directory:
        env_file = Path(directory) / "images.env"
        env_file.write_text(
            "".join(
                f"{IMAGE_VARS[name]}={release['images'][name]}\n"
                for name in IMAGE_NAMES
            )
        )
        command = ["docker", "compose"]
        if (ROOT / ".env").is_file():
            command.extend(["--env-file", str(ROOT / ".env")])
        command.extend(["--env-file", str(env_file), "-f", "compose.yaml"])
        if args.relay:
            command.extend(["-f", "compose.relay.yaml"])
        if args.target in ("app", "all"):
            command.extend(["--profile", "app"])
        if args.target in ("factory", "all"):
            command.extend(["--profile", "factory"])
        if args.relay:
            command.extend(["--profile", "relay"])
        if args.target in ("app", "all"):
            config = json.loads(
                subprocess.check_output(
                    command + ["config", "--format", "json"], env=env, text=True
                )
            )
            validate_app_config(config)
        try:
            subprocess.run(command + ["pull"], check=True, env=env)
        except subprocess.CalledProcessError as error:
            raise RuntimeError(
                "Image pull failed. Check that the release images are public or Docker is logged in to GHCR."
            ) from error
        if not args.relay and args.target != "app":
            subprocess.run(
                command + ["--profile", "relay", "stop", "factory-relay"],
                check=True,
                env=env,
            )
        subprocess.run(command + ["up", "-d", "--wait"], check=True, env=env)


if __name__ == "__main__":
    try:
        main()
    except (
        ValueError,
        RuntimeError,
        OSError,
        URLError,
        subprocess.CalledProcessError,
    ) as error:
        print(f"Local deployment failed: {error}", file=sys.stderr)
        sys.exit(1)
