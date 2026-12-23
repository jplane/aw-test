import copy
import unittest
from unittest.mock import Mock, patch

import azure_deploy as deploy
import azure_oidc as oidc


def configuration():
    value = {
        key: key
        for key in set(deploy.COMMON_CONFIG).union(*deploy.CONFIG_KEYS.values())
    }
    value.update(
        tenantId="tenant",
        componentGroups={name: name + "-group" for name in deploy.COMPONENTS},
        entra={
            "apiClientId": "api",
            "spaClientId": "spa",
            "apiScope": "scope",
            "dashboardClientId": "dashboard",
        },
        origins={
            name: "https://" + name + ".example"
            for name in ("api", "frontend", "dashboard", "relay")
        },
        identities={
            name: {"id": name, "name": name, "clientId": name}
            for name in ("api", "migration", "dashboard", "relay")
        },
    )
    return value


def release():
    return {
        "source_sha": "a" * 40,
        "manifest_digest": "sha256:" + "1" * 64,
        "publication_run_id": 123,
        "publication_run_attempt": 1,
        "images": {
            name: name + "@sha256:" + "2" * 64
            for images in deploy.COMPONENTS.values()
            for name in images.values()
        },
    }


class SelectionTests(unittest.TestCase):
    def test_docs_and_unrelated_components_do_not_restart_a_component(self):
        config, published = configuration(), release()
        original = {
            name: deploy.fingerprint(config, published, name)
            for name in deploy.COMPONENTS
        }
        published["source_sha"] = "b" * 40
        config["identities"]["dashboard"]["clientId"] = "rotated"
        published["images"]["factory-dashboard"] = "changed"
        self.assertEqual(original["app"], deploy.fingerprint(config, published, "app"))
        self.assertEqual(
            original["relay"], deploy.fingerprint(config, published, "relay")
        )
        self.assertNotEqual(
            original["dashboard"], deploy.fingerprint(config, published, "dashboard")
        )
        config["databaseHost"] = "changed"
        self.assertNotEqual(
            original["app"], deploy.fingerprint(config, published, "app")
        )

    def test_stale_and_diverged_publications_cannot_replace_newer_state(self):
        for status in ("behind", "diverged", "unknown"):
            with (
                self.subTest(status=status),
                patch.object(deploy, "github", return_value={"status": status}),
            ):
                if status == "behind":
                    self.assertFalse(
                        deploy.check_order(
                            {"watermark": "b" * 40}, release(), False, True
                        )
                    )
                else:
                    with self.assertRaises(ValueError):
                        deploy.check_order(
                            {"watermark": "b" * 40}, release(), False, True
                        )

    def test_rollback_requires_exact_previous_manifest_and_holds_automatic_reapplication(
        self,
    ):
        published = release()
        state = {"previous": copy.deepcopy(published)}
        self.assertTrue(deploy.check_order(state, published, True, False))
        state["previous"]["manifest_digest"] = "different"
        with self.assertRaises(ValueError):
            deploy.check_order(state, published, True, False)
        state = {
            "watermark": published["source_sha"],
            "rollback_hold": published["source_sha"],
        }
        self.assertFalse(deploy.check_order(state, published, False, True))
        self.assertTrue(deploy.check_order(state, published, False, False))


class OidcTests(unittest.TestCase):
    def test_validation_identity_receives_no_deployment_or_table_write_authority(self):
        config = configuration()
        config.update(
            prefix="aw-test-dev",
            platformGroup="platform",
            subscriptionId="subscription",
            storageAccountId="storage",
        )
        for key in (
            "dashboard",
            "validation",
            "deploy-app",
            "deploy-dashboard",
            "deploy-relay",
        ):
            config["identities"][key] = {
                "name": "aw-test-dev-" + key,
                "principalId": key,
                "clientId": key,
                "id": key,
            }
        order = []
        with (
            patch.object(
                oidc,
                "protect_environment",
                side_effect=lambda name: order.append("protect"),
            ),
            patch.object(
                oidc, "federate", side_effect=lambda *args: order.append("federate")
            ),
            patch.object(oidc, "variables"),
            patch.object(oidc, "assign") as assign,
        ):
            oidc.configure(config)
        self.assertEqual(order[:4], ["protect"] * 4)
        validation = [
            call.args for call in assign.call_args_list if call.args[0] == "validation"
        ]
        self.assertEqual(
            {call[1] for call in validation}, {"Reader", "Storage Table Data Reader"}
        )
        for component in oidc.COMPONENTS:
            scope = next(
                call.args[2]
                for call in assign.call_args_list
                if call.args[:2]
                == ("deploy-" + component, "Storage Table Data Contributor")
            )
            self.assertTrue(scope.endswith("/tables/deployments" + component))

    def test_existing_reviewer_protections_are_not_overwritten(self):
        environment = {
            "protection_rules": [{"type": "required_reviewers"}],
            "deployment_branch_policy": {
                "protected_branches": False,
                "custom_branch_policies": True,
            },
        }
        with patch.object(
            oidc,
            "github",
            side_effect=[
                environment,
                {"branch_policies": [{"name": "main", "type": "branch"}]},
            ],
        ) as github:
            oidc.protect_environment("aw-test-dev-app")
        self.assertTrue(all(call.args[0] == "GET" for call in github.call_args_list))

    def test_all_environments_must_be_protected_before_any_azure_authority(self):
        with (
            patch.object(
                oidc, "protect_environment", side_effect=[None, ValueError("policy")]
            ),
            patch.object(oidc, "az") as azure,
            patch.object(oidc, "assign") as assign,
        ):
            with self.assertRaises(ValueError):
                oidc.configure({"prefix": "aw-test-dev"})
            azure.assert_not_called()
            assign.assert_not_called()

    def test_branch_patterns_and_main_tags_are_rejected(self):
        for branch in (
            {"name": "main*", "type": "branch"},
            {"name": "main", "type": "tag"},
        ):
            with (
                patch.object(
                    oidc,
                    "github",
                    side_effect=[
                        {
                            "deployment_branch_policy": {
                                "protected_branches": False,
                                "custom_branch_policies": True,
                            }
                        },
                        {"branch_policies": [branch]},
                    ],
                ),
                self.assertRaises(ValueError),
            ):
                oidc.protect_environment("aw-test-dev-app")


class RolloutTests(unittest.TestCase):
    def setUp(self):
        self.config, self.release = configuration(), release()
        self.store = Mock(claim="operation")
        self.store.acquire.return_value = {}
        self.saved = []
        self.store.save.side_effect = lambda state, **kwargs: self.saved.append(
            (copy.deepcopy(state), kwargs)
        )
        self.patches = [
            patch.object(deploy, "State", return_value=self.store),
            patch.object(deploy, "deploy_template"),
            patch.object(deploy, "database_job"),
            patch.object(deploy, "applications"),
            patch.object(deploy, "probe"),
            patch.object(deploy, "revision"),
            patch.object(deploy, "az"),
        ]
        (
            self.state,
            self.template,
            self.database,
            self.apps,
            self.probe,
            self.revision,
            self.azure,
        ) = [self.enterContext(item) for item in self.patches]
        self.azure.return_value = []

    def test_candidate_health_can_lag_provisioning_but_readiness_wait_is_bounded(self):
        args = (
            self.config,
            "relay",
            "relay",
            "new",
            "image",
            self.release["source_sha"],
        )
        self.revision.side_effect = [ValueError("not healthy yet"), {"name": "new"}]
        with patch.object(deploy.time, "sleep"):
            self.assertEqual(deploy.wait_revision(*args), {"name": "new"})
        self.revision.side_effect = ValueError("still unhealthy")
        with (
            patch.object(deploy.time, "monotonic", side_effect=[0, 181]),
            patch.object(deploy.time, "sleep") as sleep,
            self.assertRaises(TimeoutError),
        ):
            deploy.wait_revision(*args)
        sleep.assert_not_called()
        self.azure.assert_not_called()

    def test_failed_migration_never_stages_or_switches_traffic_and_retains_lock(self):
        self.apps.return_value = {}
        self.database.side_effect = RuntimeError("migration failed")
        with self.assertRaises(RuntimeError):
            deploy.deploy(self.config, self.release, "app")
        self.template.assert_not_called()
        self.azure.assert_not_called()
        self.assertFalse(self.saved[-1][1]["finish"])
        self.assertNotIn("verified", self.saved[-1][0])

    def test_readiness_is_not_verified_deployment_until_public_smoke_and_active_revision_match(
        self,
    ):
        app = {
            "properties": {
                "latestRevisionName": "new",
                "latestReadyRevisionName": "new",
            }
        }
        self.apps.side_effect = [{}, {"relay": app}, {"relay": app}]
        self.revision.return_value = {"name": "new", "fqdn": "relay.example"}
        self.probe.side_effect = [None, RuntimeError("public smoke failed")]
        with self.assertRaises(RuntimeError):
            deploy.deploy(self.config, self.release, "relay")
        self.assertIn("applied", self.saved[-1][0])
        self.assertNotIn("verified", self.saved[-1][0])
        self.assertFalse(self.saved[-1][1]["finish"])

    def test_unchanged_release_checks_running_provenance_without_restarting_it(self):
        old_source = "b" * 40
        self.store.acquire.return_value = {
            "verified": {
                "source_sha": old_source,
                "fingerprint": deploy.fingerprint(self.config, self.release, "relay"),
            }
        }
        self.apps.return_value = {
            "relay": {
                "properties": {
                    "configuration": {
                        "ingress": {
                            "traffic": [{"revisionName": "old", "weight": 100}],
                        }
                    }
                }
            }
        }
        deploy.deploy(self.config, self.release, "relay")
        self.template.assert_not_called()
        self.database.assert_not_called()
        self.revision.assert_called_once_with(
            self.config,
            "relay",
            "relay",
            "old",
            self.release["images"]["factory-relay"],
            old_source,
        )
        self.assertTrue(self.saved[-1][1]["finish"])
        self.assertEqual(self.saved[-1][0]["watermark"], self.release["source_sha"])

    def test_app_rollback_requires_schema_confirmation_before_acquiring_authority(self):
        with self.assertRaises(ValueError):
            deploy.deploy(self.config, self.release, "app", rollback=True)
        self.state.assert_not_called()

    def test_recovery_cannot_clear_a_different_claim_or_an_in_flight_deployment(self):
        self.store.read.return_value = (Mock(), {"operation": {"claim": "expected"}})
        with self.assertRaises(ValueError):
            deploy.recover(self.config, "relay", "other")
        self.store.write.assert_not_called()
        self.azure.return_value = [{"properties": {"provisioningState": "Running"}}]
        with self.assertRaises(ValueError):
            deploy.recover(self.config, "relay", "expected")
        self.store.write.assert_not_called()

    def test_success_records_verified_only_after_smoke_and_active_revision_checks(self):
        app = {
            "properties": {
                "latestRevisionName": "new",
                "latestReadyRevisionName": "new",
                "configuration": {
                    "ingress": {"traffic": [{"revisionName": "new", "weight": 100}]}
                },
            }
        }
        self.apps.side_effect = [{}, {"relay": app}, {"relay": app}]
        self.revision.return_value = {"name": "new", "fqdn": "relay.example"}
        deploy.deploy(self.config, self.release, "relay")
        self.assertNotIn("applied", self.saved[0][0])
        self.assertIn("applied", self.saved[1][0])
        self.assertNotIn("verified", self.saved[1][0])
        self.assertEqual(
            self.saved[-1][0]["verified"]["source_sha"], self.release["source_sha"]
        )
        self.assertTrue(self.saved[-1][1]["finish"])
        self.assertEqual(self.probe.call_count, 2)

    def test_app_rollback_restores_previous_configuration_without_running_migrations(
        self,
    ):
        previous = {
            "source_sha": self.release["source_sha"],
            "manifest_digest": self.release["manifest_digest"],
            "configuration": self.config,
            "fingerprint": deploy.fingerprint(self.config, self.release, "app"),
        }
        self.store.acquire.return_value = {
            "previous": previous,
            "watermark": "b" * 40,
            "verified": {"source_sha": "b" * 40, "fingerprint": "newer"},
        }
        app = {
            "properties": {
                "latestRevisionName": "restored",
                "latestReadyRevisionName": "restored",
                "configuration": {
                    "ingress": {
                        "traffic": [{"revisionName": "restored", "weight": 100}]
                    }
                },
            }
        }
        self.apps.side_effect = [
            {},
            {"backend": app, "frontend": app},
            {"backend": app, "frontend": app},
        ]
        self.revision.return_value = {"name": "restored", "fqdn": "application.example"}
        deploy.deploy(
            self.config, self.release, "app", rollback=True, schema_compatible=True
        )
        self.database.assert_not_called()
        self.assertEqual(self.template.call_args.args[-1]["configuration"], self.config)
        self.assertEqual(self.saved[-1][0]["watermark"], "b" * 40)
        self.assertEqual(self.saved[-1][0]["rollback_hold"], "b" * 40)


class StateTests(unittest.TestCase):
    def test_completion_cannot_overwrite_a_newer_operation_claim(self):
        store = deploy.State.__new__(deploy.State)
        store.claim = "old"
        store.read = Mock(return_value=(Mock(), {"operation": {"claim": "new"}}))
        store.write = Mock()
        with self.assertRaises(ValueError):
            store.save({"verified": {"source_sha": "a" * 40}}, finish=True)
        store.write.assert_not_called()


if __name__ == "__main__":
    unittest.main()
