import importlib.util
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

spec = importlib.util.spec_from_file_location(
    "standard_deployment_evidence",
    Path(__file__).with_name("standard_deployment_evidence.py"),
)
evidence = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evidence)


class DeploymentEvidenceTest(unittest.TestCase):
    def test_reads_both_receipt_ranges_for_each_component(self):
        tables = {}
        service = Mock()

        def table(name):
            instance = Mock()
            component = name.removeprefix("deployments")
            instance.query_entities.return_value = [
                {
                    "PartitionKey": component,
                    "RowKey": "event:key",
                    "schema": 2,
                    "receipt": "{}",
                    "verified_at": 101.0,
                    "ignored": "extra",
                }
            ]
            tables[component] = instance
            return instance

        service.get_table_client.side_effect = table
        result = evidence.read_inventories(service, 100, now=200)
        self.assertEqual(set(result), set(evidence.COMPONENTS))
        self.assertTrue(all(value["complete"] for value in result.values()))
        self.assertNotIn("ignored", result["app"]["records"][0])
        options = tables["app"].query_entities.call_args.kwargs
        self.assertEqual(options["parameters"]["event"], "event:0000000000100000:")
        self.assertEqual(
            options["parameters"]["unchanged"], "unchanged:0000000000100000:"
        )
        self.assertIn("or", options["query_filter"])

    def test_incomplete_or_expired_inventory_is_never_returned(self):
        service = Mock()
        service.get_table_client.return_value.query_entities.return_value = [
            {
                "PartitionKey": "app",
                "RowKey": f"event:{number}",
                "schema": 2,
                "receipt": "{}",
                "verified_at": 101.0,
            }
            for number in range(evidence.LIMIT)
        ]
        with self.assertRaisesRegex(ValueError, "budget"):
            evidence.read_inventories(service, 100, now=200)
        for merged in (True, 0, float("nan"), 200, 200 - evidence.WINDOW):
            with self.subTest(merged=merged), self.assertRaises(ValueError):
                evidence.read_inventories(service, merged, now=200)
        with (
            patch.object(evidence.time, "monotonic", side_effect=[0, 16]),
            self.assertRaisesRegex(ValueError, "budget"),
        ):
            evidence.read_inventories(service, 100, now=200)


if __name__ == "__main__":
    unittest.main()
