import json
import unittest
from unittest.mock import patch

from azure.core.exceptions import AzureError
from cloud_status import CloudStatus


class CloudStatusTests(unittest.TestCase):
    def test_only_fresh_valid_heartbeat_can_report_up(self):
        counts = dict.fromkeys(
            ("queued", "dispatching", "retrying", "failed", "accepted"), 0
        )
        with patch("cloud_status.ManagedIdentityCredential"):
            status = CloudStatus("https://awtestvalidation.table.core.windows.net")
        try:
            with (
                patch.object(status.service, "get_table_client") as table,
                patch("cloud_status.time.time", return_value=100),
            ):
                entity = table.return_value.get_entity
                entity.return_value = {
                    "checked_at": 95,
                    "payload": json.dumps({"running": True, "counts": counts}),
                }
                self.assertEqual(status.relay()["state"], "up")
                entity.return_value["checked_at"] = 40
                self.assertEqual(status.relay()["state"], "unknown")
                entity.return_value["checked_at"] = 95
                entity.return_value["payload"] = json.dumps(
                    {
                        "running": True,
                        "counts": counts | {"failed": 1},
                    }
                )
                self.assertEqual(status.relay()["state"], "error")
                for payload in ("[]", "null", "invalid", "{}"):
                    entity.return_value["payload"] = payload
                    self.assertEqual(status.relay()["state"], "unknown")
                entity.side_effect = AzureError("service unavailable")
                self.assertEqual(status.relay()["state"], "unknown")
        finally:
            status.close()


if __name__ == "__main__":
    unittest.main()
