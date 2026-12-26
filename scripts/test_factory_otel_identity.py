import unittest
from unittest.mock import patch

import factory_otel_identity


class FactoryOtelIdentityTests(unittest.TestCase):
    def setUp(self):
        self.config = {
            "prefix": "aw-test-dev",
            "tenantId": "tenant",
            "identities": {"otel": {"name": "aw-test-dev-otel", "clientId": "client"}},
            "collector": {
                "tracesEndpoint": "https://example.ingest.monitor.azure.com/datacollectionRules/dcr-ab12/streams/Microsoft-OTLP-Traces/otlp/v1/traces",
                "metricsEndpoint": "https://example.metrics.ingest.monitor.azure.com/datacollectionRules/dcr-ab12/streams/Custom-Metrics-Otel/otlp/v1/metrics",
            },
        }

    def test_setup_uses_dedicated_main_only_identity(self):
        with (
            patch.object(factory_otel_identity, "protect_environment") as protect,
            patch.object(factory_otel_identity, "federate") as federate,
            patch.object(factory_otel_identity, "repository_variable") as variable,
        ):
            factory_otel_identity.configure(self.config)
        protect.assert_called_once_with("aw-test-dev-otel")
        federate.assert_called_once_with(
            self.config, "aw-test-dev-otel", self.config["identities"]["otel"]
        )
        self.assertEqual(variable.call_count, 4)

    def test_untrusted_or_mismatched_configuration_is_rejected_before_mutation(self):
        for field, value in (
            ("tracesEndpoint", "https://example.com/v1/traces"),
            (
                "metricsEndpoint",
                "https://example.ingest.monitor.azure.com/datacollectionRules/dcr-ab13/streams/Custom-Metrics-Otel/otlp/v1/metrics",
            ),
        ):
            with self.subTest(field=field):
                old = self.config["collector"][field]
                self.config["collector"][field] = value
                with patch.object(
                    factory_otel_identity, "protect_environment"
                ) as protect:
                    with self.assertRaises(ValueError):
                        factory_otel_identity.configure(self.config)
                    protect.assert_not_called()
                self.config["collector"][field] = old
        self.config["identities"]["otel"]["name"] = "other"
        with patch.object(factory_otel_identity, "protect_environment") as protect:
            with self.assertRaises(ValueError):
                factory_otel_identity.configure(self.config)
            protect.assert_not_called()

    def test_repository_variable_is_created_or_updated(self):
        for existing, method in ((None, "POST"), ({"name": "FACTORY_VAR"}, "PATCH")):
            with (
                self.subTest(method=method),
                patch.object(
                    factory_otel_identity, "github", return_value=existing
                ) as api,
            ):
                factory_otel_identity.repository_variable("FACTORY_VAR", "value")
            self.assertEqual(api.call_args_list[1].args[0], method)


if __name__ == "__main__":
    unittest.main()
