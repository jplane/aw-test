import io
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from relay_status import read_relay_status


class RelayStatusTests(unittest.TestCase):
    def status(self):
        return {
            "running": True,
            "counts": {
                "queued": 0,
                "dispatching": 0,
                "retrying": 0,
                "failed": 1,
                "accepted": 0,
            },
            "events": [
                {
                    "pull_number": 77,
                    "attempts": 1,
                    "status": "failed",
                    "error_code": "github_403",
                    "run_id": None,
                    "private": "private token or payload",
                }
            ],
            "private": "private token or payload",
        }

    def read(self, data):
        with patch("relay_status.build_opener") as opener:
            opener.return_value.open.return_value = io.BytesIO(
                json.dumps(data).encode()
            )
            result = read_relay_status(8768)
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(request.full_url, "http://127.0.0.1:8768/status")
            self.assertIsNone(request.get_header("Authorization"))
            return result

    def test_bridge_is_read_only_opt_in_and_sanitized(self):
        self.assertEqual(read_relay_status(None), {"enabled": False})
        result = self.read(self.status())
        self.assertEqual(result["events"][0]["error_code"], "github_403")
        self.assertNotIn("private", json.dumps(result))

    def test_invalid_or_unavailable_data_is_explicitly_unknown(self):
        for key, value in (("running", "true"), ("events", "bad"), ("counts", {})):
            data = self.status()
            data[key] = value
            self.assertIn("error", self.read(data))
        for value in (False, -1, "77"):
            data = self.status()
            data["events"][0]["pull_number"] = value
            self.assertIn("error", self.read(data))
        data = self.status()
        data["events"][0]["error_code"] = "secret text"
        self.assertIn("error", self.read(data))
        with patch("relay_status.build_opener") as opener:
            opener.return_value.open.side_effect = HTTPError(
                "url", 302, "redirect", {}, None
            )
            self.assertIn("error", read_relay_status(8768))
