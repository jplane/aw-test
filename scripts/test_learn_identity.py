import unittest
from unittest.mock import patch

import learn_identity


class LearnIdentityTests(unittest.TestCase):
    def test_setup_uses_only_dedicated_identity_and_app_reader(self):
        config = {
            "prefix": "aw-test-dev",
            "identities": {
                "learn": {
                    "name": "aw-test-dev-learn",
                    "clientId": "client",
                    "principalId": "principal",
                }
            },
            "componentGroups": {"app": "aw-test-dev-app"},
            "subscriptionId": "subscription",
            "tenantId": "tenant",
            "metricsEndpoint": "https://metrics.example",
        }
        with (
            patch.object(learn_identity, "protect_environment") as protect,
            patch.object(learn_identity, "federate") as federate,
            patch.object(learn_identity, "assign") as assign,
            patch.object(learn_identity, "variable") as variable,
        ):
            learn_identity.configure(config)
        protect.assert_called_once_with("aw-test-dev-learn")
        federate.assert_called_once_with(
            config, "aw-test-dev-learn", config["identities"]["learn"]
        )
        assign.assert_called_once_with(
            "principal",
            "Reader",
            "/subscriptions/subscription/resourceGroups/aw-test-dev-app",
        )
        self.assertEqual(variable.call_count, 5)

    def test_setup_rejects_unexpected_identity_without_mutating(self):
        config = {
            "prefix": "aw-test-dev",
            "identities": {"learn": {"name": "other"}},
        }
        with patch.object(learn_identity, "protect_environment") as protect:
            with self.assertRaises(ValueError):
                learn_identity.configure(config)
        protect.assert_not_called()


if __name__ == "__main__":
    unittest.main()
