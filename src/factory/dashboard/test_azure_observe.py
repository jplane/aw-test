import time
import unittest
from unittest.mock import Mock, patch

from azure.core.credentials import AccessToken
from azure_observe import (
    AzureObserve,
    ObserveConfig,
    project_metrics,
)


def fixture(source):
    return {
        "status": "success",
        "data": {
            "resultType": "vector",
            "result": [
                {"metric": {"observe_stat": name}, "value": [1798046847, value]}
                for name, value in (
                    ("request_rate", "0.03333333333333333"),
                    ("error_rate", "0.1"),
                    ("p50_ms", "59.85020504366086"),
                    ("p95_ms", "99.57138445889169"),
                )
            ],
        },
    }


class AzureObserveTests(unittest.TestCase):
    def test_factory_metrics_are_fixed_and_fail_closed(self):
        client = self.client()
        with patch.object(client, "_query", return_value=fixture("metrics")) as query:
            result = client.read_factory()
        self.assertTrue(result["services"]["dashboard"]["available"])
        self.assertEqual(result["services"]["dashboard"]["data"]["error_rate"], 0.1)
        self.assertIn('"aw-test-factory-dashboard"', query.call_args_list[0].args[1])
        client = self.client()
        with patch.object(client, "_query", side_effect=TimeoutError()):
            self.assertFalse(
                client.read_factory()["services"]["dashboard"]["available"]
            )

    def client(self):
        return AzureObserve(
            ObserveConfig(
                "https://aw-test-metrics.centralus.prometheus.monitor.azure.com",
            ),
            credential=Mock(),
        )

    def test_expired_budget_does_not_acquire_credentials(self):
        client = self.client()
        with patch("azure_observe.time.monotonic", return_value=10):
            with self.assertRaises(TimeoutError):
                client._query("metrics", "query", 10, time.time())
        client.credential.get_token.assert_not_called()

    def test_window_is_part_of_both_cache_keys_and_empty_metrics_stay_unknown(self):
        client = self.client()
        empty = fixture("metrics")
        empty["data"]["result"] = []
        with patch.object(client, "_query", return_value=empty) as query:
            for window in ("15m", "1h", "24h"):
                self.assertIsNone(
                    client.read(window)["sources"]["metrics"]["data"]["request_rate"]
                )
                client.read_factory(window)
                self.assertIn("[" + window + "]", query.call_args.args[1])
                client.read(window)
                client.read_factory(window)
            self.assertEqual(query.call_count, 6)
            with self.assertRaises(ValueError):
                client.read_factory("all")

    def test_partial_or_malformed_native_payloads_are_rejected(self):
        value = fixture("metrics")
        value["data"]["result"][1]["value"][1] = "1.1"
        with self.assertRaises(ValueError):
            project_metrics(value)
        value = fixture("metrics")
        value["data"]["result"][0]["value"][1] = "NaN"
        self.assertIsNone(project_metrics(value)["request_rate"])

    def test_browser_inputs_and_unapproved_backend_hosts_never_reach_a_query(self):
        client = self.client()
        with patch.object(client, "_query") as query:
            for arguments in ({"window": "all"},):
                with self.assertRaises(ValueError):
                    client.read(**arguments)
            query.assert_not_called()
        for endpoint in (
            "http://localhost",
            "https://attacker.example",
            "https://x.centralus.prometheus.monitor.azure.com/override",
        ):
            with self.assertRaises(ValueError):
                ObserveConfig(metrics_endpoint=endpoint)
        with self.assertRaises(ValueError):
            ObserveConfig(service="service' | union *")
        self.assertFalse(AzureObserve().read()["enabled"])

    def test_cold_credentials_use_the_overall_budget_not_the_source_query_budget(self):
        for overall, expected, timeout in ((20, 6, 4), (3, 3, 1)):
            with self.subTest(overall=overall):
                client = self.client()
                with (
                    patch("azure_observe.time.monotonic", return_value=0) as clock,
                    patch("azure_observe.DeadlineHTTPSConnection") as connection,
                ):

                    def acquire(scope):
                        clock.return_value = 2
                        return AccessToken("not-a-real-token", int(time.time()) + 3600)

                    client.credential.get_token.side_effect = acquire
                    connection.return_value.getresponse.return_value.status = 302
                    with self.assertRaises(ValueError):
                        client._query("metrics", "query", overall, time.time())
                    self.assertEqual(connection.call_args.kwargs["deadline"], expected)
                    self.assertEqual(connection.call_args.kwargs["timeout"], timeout)

    def test_redirects_do_not_forward_credentials_and_tokens_are_reused(self):
        client = self.client()
        client.credential.get_token.return_value = AccessToken(
            "not-a-real-token", int(time.time()) + 3600
        )
        with patch("azure_observe.DeadlineHTTPSConnection") as connection:
            connection.return_value.getresponse.return_value.status = 302
            for _ in range(2):
                with self.assertRaises(ValueError):
                    client._query("metrics", "query", time.monotonic() + 4, time.time())
            self.assertEqual(client.credential.get_token.call_count, 1)
            self.assertEqual(connection.return_value.close.call_count, 2)


if __name__ == "__main__":
    unittest.main()
