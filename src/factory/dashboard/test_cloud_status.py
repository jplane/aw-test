import json
import unittest
from unittest.mock import Mock, patch

from azure.core.exceptions import AzureError
from cloud_status import CloudStatus, read_lineage


class CloudStatusTests(unittest.TestCase):
    def test_lineage_keeps_loaded_rows_when_a_partition_read_fails(self):
        table = Mock()
        table.get_entity.return_value = {"cutover": 1, "checked": 2, "partial": False}

        def rows(_table, partition, _deadline):
            yield {"RowKey": "1"}, partition
            if partition == "merges":
                raise TimeoutError

        with patch("cloud_status.lineage_rows", side_effect=rows):
            result = read_lineage(table)
        self.assertIn("could not be loaded", result["read_error"])
        self.assertEqual(result["merges"], ["merges"])
        self.assertEqual(result["runs"], ["runs"])

    def test_lineage_returns_loaded_history_during_writes_gaps_and_overflow(self):
        table = Mock()
        table.get_entity.return_value = {
            "cutover": 1,
            "checked": 2,
            "partial": True,
            "writing": True,
        }
        rows = [({"RowKey": str(index)}, index) for index in range(5001)]
        with patch("cloud_status.lineage_rows", return_value=rows):
            result = read_lineage(table)
        self.assertIn("could not be loaded", result["read_error"])
        self.assertEqual(len(result["issues"]), 5000)
        self.assertEqual(result["runs"][-1], 5000)

    @staticmethod
    def event(timestamp):
        return {
            "RowKey": f"event:{int(timestamp * 1000):016d}:12345678-1234-1234-1234-123456789abc",
            "verified_at": timestamp,
        }

    def test_lineage_read_failure_reports_error_without_exposing_exception(self):
        with patch("cloud_status.ManagedIdentityCredential"):
            status = CloudStatus("https://awtestvalidation.table.core.windows.net")
        try:
            with patch("cloud_status.read_lineage", side_effect=AzureError("details")):
                result = status.lineage()
            self.assertTrue(result["partial"])
            self.assertEqual(result["error"], "Collector data could not be read.")
        finally:
            status.close()

    def test_deployment_history_counts_verified_events_and_reports_missing_coverage(
        self,
    ):
        with patch("cloud_status.ManagedIdentityCredential"):
            status = CloudStatus("https://awtestvalidation.table.core.windows.net")
        try:
            with (
                patch.object(status.service, "get_table_client") as table,
                patch("cloud_status.time.time", return_value=200000),
            ):
                table.return_value.get_entity.return_value = {
                    "payload": json.dumps({"deployment_history_started_at": 180000})
                }
                table.return_value.query_entities.return_value = [
                    {
                        "RowKey": "event:0000000190000000:12345678-1234-1234-1234-123456789abc",
                        "verified_at": 190000,
                    }
                ]
                result = status.deployment_history()
                self.assertEqual(result["count"], 2)
                self.assertEqual(result["components"]["app"]["started_at"], 180000)
                table.return_value.get_entity.return_value = {"payload": "{}"}
                result = status.deployment_history()
                self.assertEqual(result["count"], 0)
                self.assertIn("not started", result["components"]["app"]["error"])
        finally:
            status.close()

    def test_deployment_history_window_boundaries_and_limits(self):
        with patch("cloud_status.ManagedIdentityCredential"):
            status = CloudStatus("https://awtestvalidation.table.core.windows.net")
        try:
            table = Mock()
            table.get_entity.return_value = {
                "payload": json.dumps({"deployment_history_started_at": 100000})
            }
            table.query_entities.return_value = [
                self.event(113599.999),
                self.event(113600),
                self.event(200000),
                self.event(200000.001),
            ]
            with (
                patch.object(status.service, "get_table_client", return_value=table),
                patch("cloud_status.time.time", return_value=200000),
            ):
                result = status.deployment_history()
                self.assertEqual(result["count"], 4)
                self.assertEqual(result["components"]["app"]["count"], 2)
                params = table.query_entities.call_args.kwargs["parameters"]
                self.assertEqual(params["first"], "event:0000000113600000:")
                self.assertEqual(params["last"], "event:0000000200000001:")
                with patch("cloud_status.EVENT_LIMIT", 2):
                    limited = status.deployment_history()
                self.assertTrue(limited["components"]["app"]["limit_reached"])
                self.assertEqual(limited["components"]["app"]["count"], 1)
        finally:
            status.close()

    def test_deployment_history_errors_are_isolated_and_never_reported_as_counts(self):
        with patch("cloud_status.ManagedIdentityCredential"):
            status = CloudStatus("https://awtestvalidation.table.core.windows.net")
        try:
            table = Mock()
            table.get_entity.return_value = {
                "payload": json.dumps({"deployment_history_started_at": 180000})
            }
            with (
                patch.object(status.service, "get_table_client", return_value=table),
                patch("cloud_status.time.time", return_value=200000),
            ):
                for bad in (
                    None,
                    [],
                    {"RowKey": "bad", "verified_at": 190000},
                    {**self.event(190000), "verified_at": 190001},
                    {**self.event(190000), "verified_at": float("inf")},
                ):
                    table.query_entities.return_value = [bad]
                    result = status.deployment_history()
                    self.assertIn(
                        "could not be read", result["components"]["app"]["error"]
                    )
                    self.assertNotIn("count", result["components"]["app"])
                table.get_entity.side_effect = [
                    AzureError("denied"),
                    table.get_entity.return_value,
                ]
                table.query_entities.return_value = [self.event(190000)]
                result = status.deployment_history()
                self.assertIn("error", result["components"]["app"])
                self.assertEqual(result["count"], 1)
            with (
                patch("cloud_status.time.time", return_value=200000),
                patch("cloud_status.time.monotonic", side_effect=[0, 9, 9, 9]),
            ):
                result = status.deployment_history()
                self.assertTrue(
                    all(
                        "error" in component
                        for component in result["components"].values()
                    )
                )
        finally:
            status.close()

    def test_non_object_deployment_states_are_isolated(self):
        with patch("cloud_status.ManagedIdentityCredential"):
            status = CloudStatus("https://awtestvalidation.table.core.windows.net")
        try:
            table = Mock()
            valid = {"payload": json.dumps({"deployment_history_started_at": 180000})}
            table.query_entities.return_value = [self.event(190000)]
            with (
                patch.object(status.service, "get_table_client", return_value=table),
                patch("cloud_status.time.time", return_value=200000),
            ):
                for payload in ("null", "[]", '"text"', "1"):
                    table.get_entity.side_effect = [{"payload": payload}, valid]
                    result = status.deployment_history()
                    self.assertIn(
                        "could not be read", result["components"]["app"]["error"]
                    )
                    self.assertEqual(result["count"], 1)
                    self.assertEqual(result["components"]["dashboard"]["count"], 1)
        finally:
            status.close()


if __name__ == "__main__":
    unittest.main()
