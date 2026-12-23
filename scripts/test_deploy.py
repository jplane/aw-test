import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "src/app/frontend/container-server.py"
spec = importlib.util.spec_from_file_location("container_server", SERVER)
container_server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(container_server)
deploy_spec = importlib.util.spec_from_file_location(
    "deploy_local", ROOT / "scripts/deploy_local.py"
)
deploy = importlib.util.module_from_spec(deploy_spec)
deploy_spec.loader.exec_module(deploy)


class RuntimeConfigurationTest(unittest.TestCase):
    def test_only_public_runtime_settings_are_served_without_caching(self):
        with patch.dict(
            os.environ,
            {
                "VITE_ENTRA_TENANT_ID": 'tenant"\\value',
                "VITE_AUTH_MODE": "local",
                "FACTORY_DASHBOARD_GITHUB_TOKEN": "not-public",
            },
            clear=True,
        ):
            server = ThreadingHTTPServer(("127.0.0.1", 0), container_server.Handler)
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                with urlopen(
                    f"http://127.0.0.1:{server.server_port}/runtime-config.js"
                ) as response:
                    body = response.read().decode()
                    self.assertEqual(response.headers["Cache-Control"], "no-store")
                config = json.loads(
                    body.removeprefix("window.__APP_CONFIG__ = ")
                    .strip()
                    .removesuffix(";")
                )
                self.assertEqual(config["VITE_ENTRA_TENANT_ID"], 'tenant"\\value')
                self.assertEqual(config["VITE_AUTH_MODE"], "local")
                self.assertNotIn("not-public", body)
            finally:
                server.shutdown()
                thread.join()
                server.server_close()


class LauncherTest(unittest.TestCase):
    def release(self):
        return {
            "source_sha": "a" * 40,
            "manifest_digest": "sha256:" + "b" * 64,
            "images": {
                name: f"ghcr.io/jplane/aw-test-{name}@sha256:{'c' * 64}"
                for name in deploy.IMAGE_NAMES
            },
        }

    def test_factory_launch_uses_manifest_digests_and_only_factory_profile(self):
        calls = []

        def run(command, **kwargs):
            if command[:3] == ["docker", "network", "inspect"]:
                return Mock(returncode=0)
            env_path = Path(command[command.index("--env-file") + 1])
            if env_path.name != "images.env":
                env_path = Path(
                    command[
                        command.index("--env-file", command.index("--env-file") + 1) + 1
                    ]
                )
            calls.append((command, env_path.read_text(), kwargs["env"]))
            return Mock(returncode=0)

        with (
            patch.dict(
                os.environ, {"RELEASE_REF": "a" * 40, "APP_BACKEND_IMAGE": "bad"}
            ),
            patch.object(deploy, "fetch_release", return_value=self.release()),
            patch.object(deploy.subprocess, "run", side_effect=run),
        ):
            deploy.main(["factory"])
        self.assertEqual([call[0][-1] for call in calls], ["pull", "--wait"])
        self.assertIn(
            "FACTORY_DASHBOARD_IMAGE=ghcr.io/jplane/aw-test-factory-dashboard@sha256:",
            calls[0][1],
        )
        self.assertNotIn("APP_BACKEND_IMAGE", calls[0][2])
        self.assertNotIn("app", calls[0][0])

    def test_invalid_profiles_do_not_launch(self):
        result = subprocess.run(
            ["sh", str(ROOT / "scripts/deploy-local.sh"), "app", "--relay"],
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 2)

    def test_old_relay_flag_reports_migration(self):
        result = subprocess.run(
            ["sh", str(ROOT / "scripts/deploy-local.sh"), "factory", "--relay"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("relay-local.sh", result.stderr)

    def test_app_preflight_rejects_missing_entra_before_pull_or_migration(self):
        config = {
            "services": {
                "app-backend": {"environment": {}},
                "app-frontend": {"environment": {}},
            }
        }
        with (
            patch.dict(os.environ, {"RELEASE_REF": "a" * 40}),
            patch.object(deploy, "fetch_release", return_value=self.release()),
            patch.object(
                deploy.subprocess, "check_output", return_value=json.dumps(config)
            ),
            patch.object(deploy.subprocess, "run") as run,
        ):
            with self.assertRaisesRegex(ValueError, "ENTRA_TENANT_ID"):
                deploy.main(["app"])
            run.assert_not_called()

    def test_local_preflight_needs_no_entra_and_rejects_mode_mismatches(self):
        config = {
            "services": {
                "app-backend": {"environment": {"AUTH_MODE": "local"}},
                "app-frontend": {"environment": {"VITE_AUTH_MODE": "local"}},
            }
        }
        deploy.validate_app_config(config)
        config["services"]["app-frontend"]["environment"]["VITE_AUTH_MODE"] = "entra"
        with self.assertRaisesRegex(ValueError, "modes must match"):
            deploy.validate_app_config(config)
        config["services"]["app-backend"]["environment"]["AUTH_MODE"] = "invalid"
        config["services"]["app-frontend"]["environment"]["VITE_AUTH_MODE"] = "invalid"
        with self.assertRaisesRegex(ValueError, "modes must match"):
            deploy.validate_app_config(config)


@unittest.skipUnless(shutil.which("docker"), "Docker Compose is required")
class ComposeConfigurationTest(unittest.TestCase):
    def test_local_mode_reaches_both_app_containers(self):
        with tempfile.TemporaryDirectory() as directory:
            empty_env = Path(directory) / "empty.env"
            empty_env.write_text("")
            env = os.environ.copy()
            env.update(
                {
                    "AUTH_MODE": "local",
                    "ENTRA_TENANT_ID": "",
                    "ENTRA_API_CLIENT_ID": "",
                    "ENTRA_SPA_CLIENT_ID": "",
                    "ENTRA_API_SCOPE": "",
                }
            )
            config = json.loads(
                subprocess.check_output(
                    [
                        "docker",
                        "compose",
                        "--env-file",
                        str(empty_env),
                        "-f",
                        str(ROOT / "compose.yaml"),
                        "--profile",
                        "app",
                        "config",
                        "--format",
                        "json",
                    ],
                    cwd=ROOT,
                    env=env,
                    text=True,
                )
            )
        self.assertEqual(
            config["services"]["app-backend"]["environment"]["AUTH_MODE"], "local"
        )
        self.assertEqual(
            config["services"]["app-frontend"]["environment"]["VITE_AUTH_MODE"], "local"
        )
        deploy.validate_app_config(config)

    def test_relay_is_separate_and_only_intake_is_published_on_loopback(self):
        def config(file, *profiles):
            return json.loads(
                subprocess.check_output(
                    [
                        "docker",
                        "compose",
                        "-f",
                        str(ROOT / file),
                        *profiles,
                        "config",
                        "--format",
                        "json",
                    ],
                    cwd=ROOT,
                )
            )

        base = config("compose.yaml", "--profile", "factory")
        relay = config("compose.relay.yaml")
        self.assertNotIn("factory-relay", base["services"])
        self.assertEqual(set(relay["services"]), {"factory-relay"})
        ports = relay["services"]["factory-relay"]["ports"]
        self.assertEqual(
            [(p["host_ip"], p["published"]) for p in ports], [("127.0.0.1", "8767")]
        )


if __name__ == "__main__":
    unittest.main()
