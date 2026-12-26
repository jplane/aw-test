import json
import time
import unittest
from unittest.mock import Mock, patch

from azure.core.credentials import AccessToken
from azure_observe import (
    AzureObserve,
    ObserveConfig,
    project_metrics,
    project_records,
)

TRACE = "1" * 32
ATTRIBUTES = json.dumps(
    {
        "http.request.method": "GET",
        "http.route": "/validation",
        "http.response.status_code": 200,
    }
)


def table(columns, rows):
    return {
        "tables": [
            {
                "name": "PrimaryResult",
                "columns": [{"name": name} for name in columns],
                "rows": rows,
            }
        ]
    }


def fixture(source):
    if source == "traces":
        return table(
            ["TimeGenerated", "TraceId", "DurationMs", "StatusCode", "Attributes"],
            [["2026-12-23T17:34:34.9829772Z", TRACE, 26.13256, "", ATTRIBUTES]],
        )
    if source == "logs":
        return table(
            ["TimeGenerated", "TraceId", "SeverityText", "Body", "Attributes"],
            [
                [
                    "2026-12-23T17:34:34.9829772Z",
                    TRACE,
                    "INFO",
                    "HTTP request completed",
                    ATTRIBUTES,
                ]
            ],
        )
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
    def test_factory_metrics_are_fixed_separate_and_fail_independently(self):
        client = self.client()
        with patch.object(
            client, "_query", side_effect=[fixture("metrics"), TimeoutError()]
        ) as query:
            result = client.read_factory()
        self.assertTrue(result["services"]["dashboard"]["available"])
        self.assertEqual(result["services"]["dashboard"]["data"]["error_rate"], 0.1)
        self.assertFalse(result["services"]["relay"]["available"])
        self.assertIn('"aw-test-factory-dashboard"', query.call_args_list[0].args[1])
        self.assertIn('"aw-test-factory-relay"', query.call_args_list[1].args[1])

    def client(self):
        return AzureObserve(
            ObserveConfig(
                "11111111-1111-4111-8111-111111111111",
                "https://aw-test-metrics.centralus.prometheus.monitor.azure.com",
            ),
            credential=Mock(),
        )

    def test_verified_native_shapes_preserve_projection_and_trace_correlation(self):
        client = self.client()
        with patch.object(
            client, "_query", side_effect=lambda name, *args: fixture(name)
        ) as query:
            result = client.read(trace_id=TRACE)
            self.assertTrue(
                all(source["available"] for source in result["sources"].values())
            )
            trace = result["sources"]["traces"]["data"][0]
            log = result["sources"]["logs"]["data"][0]
            self.assertEqual(trace["trace_id"], log["trace_id"])
            self.assertEqual(trace["operation"], "GET /validation")
            self.assertAlmostEqual(
                result["sources"]["metrics"]["data"]["error_rate"], 0.1
            )
            result["sources"]["traces"]["data"].clear()
            self.assertEqual(
                len(client.read(trace_id=TRACE)["sources"]["traces"]["data"]), 1
            )
            self.assertEqual(query.call_count, 3)

    def test_partial_failures_and_empty_data_are_not_fabricated_health(self):
        client = self.client()

        def partial(name, *args):
            if name == "traces":
                raise TimeoutError
            if name == "metrics":
                return {
                    "status": "success",
                    "data": {"resultType": "vector", "result": []},
                }
            return table(
                ["TimeGenerated", "TraceId", "SeverityText", "Body", "Attributes"], []
            )

        with patch.object(client, "_query", side_effect=partial):
            result = client.read()
        self.assertFalse(result["sources"]["traces"]["available"])
        self.assertTrue(result["sources"]["metrics"]["available"])
        self.assertTrue(
            all(
                value is None for value in result["sources"]["metrics"]["data"].values()
            )
        )
        self.assertEqual(result["sources"]["logs"]["data"], [])

    def test_metrics_only_skips_logs_and_traces_and_has_separate_cache(self):
        client = self.client()
        with patch.object(
            client, "_query", side_effect=lambda name, *args: fixture(name)
        ) as query:
            result = client.read(metrics_only=True)
            self.assertEqual(list(result["sources"]), ["metrics"])
            client.read(metrics_only=True)
            self.assertEqual(query.call_count, 1)
            client.read()
            self.assertEqual(
                [call.args[0] for call in query.call_args_list],
                ["metrics", "traces", "metrics", "logs"],
            )

    def test_expired_budget_does_not_acquire_credentials(self):
        client = self.client()
        with patch("azure_observe.time.monotonic", return_value=10):
            with self.assertRaises(TimeoutError):
                client._query("metrics", "query", 10, time.time())
        client.credential.get_token.assert_not_called()

    def test_partial_or_malformed_native_payloads_are_rejected(self):
        value = fixture("traces")
        value["error"] = {"code": "PartialError"}
        with self.assertRaises(ValueError):
            project_records(value, "traces", None)
        value = fixture("metrics")
        value["data"]["result"][1]["value"][1] = "1.1"
        with self.assertRaises(ValueError):
            project_metrics(value)
        value = fixture("metrics")
        value["data"]["result"][0]["value"][1] = "NaN"
        self.assertIsNone(project_metrics(value)["request_rate"])
        value = fixture("logs")
        value["tables"][0]["rows"][0][3] = "Unapproved payload or exception text"
        self.assertEqual(
            project_records(value, "logs", None)[0][0]["message"], "Application event"
        )
        with self.assertRaises(ValueError):
            project_records(fixture("logs"), "logs", "2" * 32)

    def test_limit_is_explicit_and_never_exposes_unprojected_columns(self):
        value = fixture("logs")
        value["tables"][0]["rows"] *= 51
        rows, truncated = project_records(value, "logs", None)
        self.assertEqual(len(rows), 50)
        self.assertTrue(truncated)
        self.assertNotIn("Attributes", rows[0])

    def test_browser_inputs_and_unapproved_backend_hosts_never_reach_a_query(self):
        client = self.client()
        with patch.object(client, "_query") as query:
            for arguments in (
                {"window": "all"},
                {"trace_id": "bad"},
                {"trace_id": "0" * 32},
            ):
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
