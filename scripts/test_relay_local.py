import importlib.util
import io
import json
import os
import tempfile
import unittest
from http.client import IncompleteRead
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "relay_local", ROOT / "scripts/relay_local.py"
)
relay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(relay)


class RelayManagerTests(unittest.TestCase):
    def metadata(self, hosts=0):
        return json.dumps(
            {
                "tunnel": {
                    "hostConnections": hosts,
                    "ports": [
                        {"portNumber": 8767, "portUri": "https://x.devtunnels.ms/"}
                    ],
                }
            }
        )

    def hooks(self, url="https://x.devtunnels.ms/webhooks/github"):
        return json.dumps(
            [
                [
                    {
                        "active": True,
                        "events": ["pull_request_review"],
                        "config": {"url": url},
                    }
                ]
            ]
        )

    def test_manager_rejects_unsupported_hosts_before_side_effects(self):
        for platform, start_time, action in (
            ("darwin", "123", "start"),
            ("darwin", "123", "stop"),
            ("linux", None, "start"),
        ):
            with self.subTest(platform=platform, action=action):
                with (
                    patch.object(relay.sys, "platform", platform),
                    patch.object(
                        relay.sys,
                        "argv",
                        ["relay-local", action, "--tunnel-id", "test"],
                    ),
                    patch.object(relay, "process_start", return_value=start_time),
                    patch.object(relay, "tunnel_info") as tunnel_info,
                    patch.object(relay, "compose") as compose,
                    self.assertRaisesRegex(
                        RuntimeError, "Linux with accessible procfs"
                    ),
                ):
                    relay.main()
                tunnel_info.assert_not_called()
                compose.assert_not_called()

    def test_manager_accepts_accessible_linux_procfs(self):
        if relay.sys.platform != "linux":
            self.skipTest("requires Linux procfs")
        relay.require_process_tracking()

    def test_manager_rejects_unreadable_process_command_line(self):
        with (
            patch.object(relay.sys, "platform", "linux"),
            patch.object(relay, "process_start", return_value="123"),
            patch.object(Path, "read_bytes", side_effect=PermissionError),
            self.assertRaisesRegex(RuntimeError, "Linux with accessible procfs"),
        ):
            relay.require_process_tracking()

    def test_existing_tunnel_and_webhook_are_checked_without_creation(self):
        with patch.object(
            relay, "output", side_effect=[self.metadata(), self.hooks()]
        ) as output:
            self.assertEqual(
                relay.tunnel_info("existing.use2"), ("https://x.devtunnels.ms", 0)
            )
        self.assertEqual(output.call_count, 2)
        with (
            patch.object(
                relay,
                "output",
                side_effect=[self.metadata(), self.hooks("https://other/")],
            ),
            self.assertRaisesRegex(ValueError, "webhook"),
        ):
            relay.tunnel_info("existing.use2")

    def test_tunnel_rejects_extra_or_missing_ports_before_webhook_lookup(self):
        for ports in (
            [],
            [{"portNumber": 8765}],
            [{"portNumber": 8767}, {"portNumber": 8765}],
            [{"portNumber": 8767}, {"portNumber": 8767}],
            [None],
            None,
        ):
            with self.subTest(ports=ports):
                data = json.dumps({"tunnel": {"ports": ports}})
                with (
                    patch.object(relay, "output", return_value=data) as output,
                    self.assertRaisesRegex(ValueError, "only port 8767"),
                ):
                    relay.tunnel_info("existing.use2")
                output.assert_called_once()

    def test_stale_process_record_does_not_kill_unrelated_process(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / "tunnel-process.json").write_text(
                json.dumps(
                    {
                        "pid": os.getpid(),
                        "start": "wrong",
                        "tunnel_id": "test",
                    }
                )
            )
            with (
                patch.object(relay, "STATE", state),
                patch.object(relay.os, "kill") as kill,
            ):
                relay.stop_tunnel()
                kill.assert_not_called()
                self.assertFalse((state / "tunnel-process.json").exists())

    def test_foreign_tunnel_host_is_not_stopped_or_duplicated(self):
        with (
            patch.object(
                relay, "tunnel_info", return_value=("https://x.devtunnels.ms", 1)
            ),
            patch.object(relay, "owned_tunnel", return_value=None),
            tempfile.TemporaryDirectory() as directory,
        ):
            state = Path(directory)
            (state / "config.json").write_text("{}")
            with (
                patch.object(relay, "STATE", state),
                patch.object(relay, "compose") as compose,
            ):
                with self.assertRaisesRegex(ValueError, "already has a host"):
                    relay.start("test")
                compose.assert_not_called()

    def test_failed_start_rolls_back_only_new_resources(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / "config.json").write_text("{}")
            release = {
                "source_sha": "a",
                "manifest_digest": "b",
                "images": {"factory-relay": "image@sha256:abc"},
            }
            with (
                patch.object(relay, "STATE", state),
                patch.object(
                    relay, "tunnel_info", return_value=("https://x.devtunnels.ms", 0)
                ),
                patch.object(relay, "owned_tunnel", return_value=None),
                patch.object(relay, "fetch_release", return_value=release),
                patch.object(relay, "ensure_project_owner"),
                patch.dict(os.environ, {"RELEASE_REF": "a"}),
                patch.object(relay, "output", return_value=""),
                patch.object(relay.subprocess, "run", return_value=Mock(returncode=0)),
                patch.object(
                    relay.subprocess, "Popen", side_effect=OSError("cannot start")
                ),
                patch.object(relay, "compose") as compose,
            ):
                with self.assertRaises(OSError):
                    relay.start("test")
                self.assertEqual(
                    [call.args[1:] for call in compose.call_args_list],
                    [("pull",), ("up", "-d", "--wait"), ("stop",)],
                )

    def test_interrupted_health_wait_rolls_back_only_new_resources(self):
        release = {
            "source_sha": "a",
            "manifest_digest": "b",
            "images": {"factory-relay": "image@sha256:abc"},
        }
        for existing_tunnel in (False, True):
            for existing_relay in (False, True):
                with (
                    self.subTest(tunnel=existing_tunnel, relay=existing_relay),
                    tempfile.TemporaryDirectory() as directory,
                ):
                    state = Path(directory)
                    (state / "config.json").write_text("{}")
                    if existing_tunnel:
                        (state / "tunnel-process.json").write_text(
                            json.dumps({"tunnel_id": "test"})
                        )
                    ownership = [123, 123] if existing_tunnel else [None, 123, 123]
                    with (
                        patch.object(relay, "STATE", state),
                        patch.object(
                            relay,
                            "tunnel_info",
                            return_value=("https://x.devtunnels.ms", 0),
                        ),
                        patch.object(relay, "owned_tunnel", side_effect=ownership),
                        patch.object(relay, "process_start", return_value="1"),
                        patch.object(relay, "fetch_release", return_value=release),
                        patch.object(relay, "ensure_project_owner"),
                        patch.dict(os.environ, {"RELEASE_REF": "a"}),
                        patch.object(
                            relay,
                            "output",
                            return_value="running" if existing_relay else "",
                        ),
                        patch.object(
                            relay.subprocess, "run", return_value=Mock(returncode=0)
                        ),
                        patch.object(
                            relay.subprocess, "Popen", return_value=Mock(pid=123)
                        ),
                        patch.object(relay, "healthy", return_value=False),
                        patch.object(
                            relay.time, "sleep", side_effect=KeyboardInterrupt
                        ),
                        patch.object(relay, "stop_tunnel") as stop_tunnel,
                        patch.object(relay, "compose") as compose,
                        self.assertRaises(KeyboardInterrupt),
                    ):
                        relay.start("test")
                    self.assertEqual(
                        stop_tunnel.call_count, 0 if existing_tunnel else 1
                    )
                    stops = [
                        call
                        for call in compose.call_args_list
                        if call.args[1:] == ("stop",)
                    ]
                    self.assertEqual(len(stops), 0 if existing_relay else 1)

    def test_existing_managed_tunnel_is_reused_and_existing_relay_is_not_stopped(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / "config.json").write_text("{}")
            (state / "tunnel-process.json").write_text(
                json.dumps({"tunnel_id": "test"})
            )
            release = {
                "source_sha": "a",
                "manifest_digest": "b",
                "images": {"factory-relay": "image@sha256:abc"},
            }
            with (
                patch.object(relay, "STATE", state),
                patch.object(
                    relay, "tunnel_info", return_value=("https://x.devtunnels.ms", 1)
                ),
                patch.object(relay, "owned_tunnel", return_value=123),
                patch.object(relay, "fetch_release", return_value=release),
                patch.object(relay, "ensure_project_owner"),
                patch.dict(os.environ, {"RELEASE_REF": "a"}),
                patch.object(relay, "output", return_value="existing-container"),
                patch.object(relay.subprocess, "run", return_value=Mock(returncode=0)),
                patch.object(relay.subprocess, "Popen") as popen,
                patch.object(relay, "healthy", return_value=True),
                patch.object(relay, "compose") as compose,
            ):
                relay.start("test")
                popen.assert_not_called()
                self.assertEqual(
                    [call.args[1:] for call in compose.call_args_list],
                    [("pull",), ("up", "-d", "--wait")],
                )

    def test_incomplete_health_response_retries_before_succeeding(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / "config.json").write_text("{}")
            (state / "tunnel-process.json").write_text(
                json.dumps({"tunnel_id": "test"})
            )
            release = {
                "source_sha": "a",
                "manifest_digest": "b",
                "images": {"factory-relay": "image@sha256:abc"},
            }
            response = MagicMock()
            response.__enter__.return_value = response
            response.read.side_effect = IncompleteRead(b"partial")
            with (
                patch.object(relay, "STATE", state),
                patch.object(
                    relay, "tunnel_info", return_value=("https://x.devtunnels.ms", 1)
                ),
                patch.object(relay, "owned_tunnel", return_value=123),
                patch.object(relay, "fetch_release", return_value=release),
                patch.object(relay, "ensure_project_owner"),
                patch.dict(os.environ, {"RELEASE_REF": "a"}),
                patch.object(relay, "output", return_value="existing-container"),
                patch.object(relay.subprocess, "run", return_value=Mock(returncode=0)),
                patch.object(relay, "build_opener") as opener,
                patch.object(relay.time, "sleep"),
                patch.object(relay, "compose") as compose,
            ):
                opener.return_value.open.side_effect = [
                    response,
                    io.BytesIO(b'{"running":true}'),
                ]
                relay.start("test")
                self.assertEqual(opener.return_value.open.call_count, 2)
                self.assertNotIn(
                    ("stop",), [call.args[1:] for call in compose.call_args_list]
                )

    def test_existing_relay_is_preserved_if_tunnel_cannot_start(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / "config.json").write_text("{}")
            release = {
                "source_sha": "a",
                "manifest_digest": "b",
                "images": {"factory-relay": "image@sha256:abc"},
            }
            with (
                patch.object(relay, "STATE", state),
                patch.object(
                    relay, "tunnel_info", return_value=("https://x.devtunnels.ms", 0)
                ),
                patch.object(relay, "owned_tunnel", return_value=None),
                patch.object(relay, "fetch_release", return_value=release),
                patch.object(relay, "ensure_project_owner"),
                patch.dict(os.environ, {"RELEASE_REF": "a"}),
                patch.object(relay, "output", return_value="existing-container"),
                patch.object(relay.subprocess, "run", return_value=Mock(returncode=0)),
                patch.object(
                    relay.subprocess, "Popen", side_effect=OSError("cannot start")
                ),
                patch.object(relay, "compose") as compose,
            ):
                with self.assertRaises(OSError):
                    relay.start("test")
                self.assertNotIn(
                    ("stop",), [call.args[1:] for call in compose.call_args_list]
                )

    def test_project_from_another_checkout_is_not_managed(self):
        labels = [
            {
                "Config": {
                    "Labels": {
                        "com.docker.compose.project.working_dir": "/another/checkout"
                    }
                }
            }
        ]
        with (
            patch.object(
                relay, "output", side_effect=["container-id", json.dumps(labels)]
            ),
            self.assertRaisesRegex(ValueError, "another checkout"),
        ):
            relay.ensure_project_owner()

    def test_tunnel_process_is_stopped_if_record_cannot_be_written(self):
        for error in (OSError("cannot write"), KeyboardInterrupt()):
            with (
                self.subTest(error=type(error).__name__),
                tempfile.TemporaryDirectory() as directory,
            ):
                self.check_failed_record_write(Path(directory), error)

    def check_failed_record_write(self, state, error):
        (state / "config.json").write_text("{}")
        release = {
            "source_sha": "a",
            "manifest_digest": "b",
            "images": {"factory-relay": "image@sha256:abc"},
        }
        proc = Mock(pid=123)
        proc.poll.return_value = None
        with (
            patch.object(relay, "STATE", state),
            patch.object(
                relay, "tunnel_info", return_value=("https://x.devtunnels.ms", 0)
            ),
            patch.object(relay, "owned_tunnel", return_value=None),
            patch.object(relay, "process_start", return_value="1"),
            patch.object(relay, "ensure_project_owner"),
            patch.object(relay, "fetch_release", return_value=release),
            patch.dict(os.environ, {"RELEASE_REF": "a"}),
            patch.object(relay, "output", return_value=""),
            patch.object(relay.subprocess, "run", return_value=Mock(returncode=0)),
            patch.object(relay.subprocess, "Popen", return_value=proc),
            patch.object(relay, "compose"),
            patch.object(Path, "write_text", side_effect=error),
            self.assertRaises(type(error)),
        ):
            relay.start("test")
        proc.terminate.assert_called_once()
        proc.wait.assert_called_once()


if __name__ == "__main__":
    unittest.main()
