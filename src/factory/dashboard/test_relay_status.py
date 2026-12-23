import io
import json
import unittest
from http.client import IncompleteRead
from unittest.mock import MagicMock, patch
from urllib.error import URLError

from relay_status import read_relay_status, tunnel_health


class RelayStatusTests(unittest.TestCase):
    def status(self, **changes):
        data = {
            "running": True,
            "counts": dict.fromkeys(
                ("queued", "dispatching", "retrying", "failed", "accepted"), 0
            ),
            "events": [{"private": "must not appear"}],
        }
        data.update(changes)
        return data

    def read(self, data, tunnel=True):
        with (
            patch("relay_status.build_opener") as opener,
            patch("relay_status.tunnel_health", return_value=tunnel),
        ):
            opener.return_value.open.return_value = io.BytesIO(
                json.dumps(data).encode()
            )
            result = read_relay_status(8768, "factory-relay", "https://x.devtunnels.ms")
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(request.full_url, "http://factory-relay:8768/status")
            self.assertEqual(request.get_header("Host"), "127.0.0.1:8768")
            self.assertIsNone(request.get_header("Authorization"))
            return result

    def test_operational_states_and_sanitization(self):
        self.assertEqual(read_relay_status(None), {"enabled": False})
        self.assertEqual(self.read(self.status())["state"], "up")
        self.assertEqual(self.read(self.status(), tunnel=False)["state"], "error")
        self.assertEqual(self.read(self.status(), tunnel=None)["state"], "unknown")
        self.assertEqual(self.read(self.status(running=False))["state"], "error")
        for field in ("failed", "retrying"):
            data = self.status()
            data["counts"][field] = 1
            result = self.read(data)
            self.assertEqual(result["state"], "error")
            self.assertNotIn("private", json.dumps(result))

    def test_invalid_and_unreachable_status(self):
        for data in (self.status(running="true"), self.status(counts={})):
            self.assertEqual(self.read(data)["state"], "error")
        with patch("relay_status.build_opener") as opener:
            opener.return_value.open.side_effect = URLError("unreachable")
            self.assertEqual(read_relay_status(8768)["state"], "down")

    def test_tunnel_url_is_restricted_and_does_not_redirect(self):
        for url in (
            "http://x.devtunnels.ms",
            "https://x.devtunnels.ms.evil.test",
            "https://user@x.devtunnels.ms",
            "https://x.devtunnels.ms/path",
        ):
            self.assertFalse(tunnel_health(url))
        with patch("relay_status.build_opener") as opener:
            opener.return_value.open.return_value = io.BytesIO(b'{"running":true}')
            self.assertTrue(tunnel_health("https://x.devtunnels.ms/"))
            self.assertEqual(
                opener.return_value.open.call_args.args[0].full_url,
                "https://x.devtunnels.ms/healthz",
            )

    def test_incomplete_responses_report_error_instead_of_aborting_snapshot(self):
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.side_effect = IncompleteRead(b"partial")
        with patch("relay_status.build_opener") as opener:
            opener.return_value.open.return_value = response
            self.assertFalse(tunnel_health("https://x.devtunnels.ms"))
            self.assertEqual(read_relay_status(8768)["state"], "error")
            opener.return_value.open.side_effect = [
                io.BytesIO(json.dumps(self.status()).encode()),
                response,
            ]
            self.assertEqual(
                read_relay_status(8768, tunnel_url="https://x.devtunnels.ms")["state"],
                "error",
            )
