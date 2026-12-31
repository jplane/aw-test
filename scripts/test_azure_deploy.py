import copy
import json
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
            for name in ("api", "frontend", "dashboard")
        },
        identities={
            name: {"id": name, "name": name, "clientId": name}
            for name in ("api", "migration", "dashboard")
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


def dashboard_policy(config, action="RedirectToLoginPage"):
    client = config["entra"]["dashboardClientId"]
    return {
        "platform": {"enabled": True},
        "globalValidation": {
            "unauthenticatedClientAction": action,
            "excludedPaths": ["/health/live"],
        },
        "httpSettings": {"requireHttps": True},
        "identityProviders": {
            "azureActiveDirectory": {
                "enabled": True,
                "registration": {
                    "clientId": client,
                    "openIdIssuer": f"https://login.microsoftonline.com/{config['tenantId']}/v2.0",
                },
                "validation": {"allowedAudiences": [client]},
            }
        },
    }


class SelectionTests(unittest.TestCase):
    def test_verified_event_and_state_are_written_atomically(self):
        state = deploy.State.__new__(deploy.State)
        state.component = "dashboard"
        state.claim = "12345678-1234-1234-1234-123456789abc"
        state.table = Mock()
        row = Mock()
        row.metadata = {"etag": "etag"}
        state.read = Mock(return_value=(row, {"operation": {"claim": state.claim}}))
        value = {
            "operation": {"claim": state.claim},
            "verified": {
                "source_sha": "a" * 40,
                "publication_run_id": 23,
                "publication_run_attempt": 2,
                "verified_at": 123456.0,
                "manifest_digest": "sha256:" + "b" * 64,
                "configuration": {"private": True},
                "revisions": {
                    "dashboard": {"name": "ready", "image": "image", "fqdn": "private"}
                },
            },
        }
        state.save(value, event_at=123456.0)
        operations = state.table.submit_transaction.call_args.args[0]
        self.assertEqual([item[0] for item in operations], ["update", "create"])
        self.assertEqual(operations[0][1]["PartitionKey"], "dashboard")
        self.assertEqual(operations[1][1]["PartitionKey"], "dashboard")
        self.assertEqual(operations[1][1]["verified_at"], 123456.0)
        event = json.loads(operations[1][1]["receipt"])
        self.assertEqual(event["publication_run_attempt"], 2)
        self.assertEqual(event["source_sha"], "a" * 40)
        self.assertEqual(
            event["revisions"]["dashboard"], {"name": "ready", "image": "image"}
        )
        self.assertNotIn("configuration", event)
        self.assertEqual(operations[0][2]["etag"], "etag")

    def test_verified_noop_is_atomic_but_outside_deployment_history(self):
        state = deploy.State.__new__(deploy.State)
        state.component = "dashboard"
        state.claim = "12345678-1234-1234-1234-123456789abc"
        state.table = Mock()
        row = Mock()
        row.metadata = {"etag": "etag"}
        state.read = Mock(return_value=(row, {"operation": {"claim": state.claim}}))
        value = {
            "operation": {"claim": state.claim},
            "verified": {
                "source_sha": "a" * 40,
                "fingerprint": "same",
                "configuration": {"private": True},
            },
            "desired": {
                "source_sha": "b" * 40,
                "manifest_digest": "sha256:" + "c" * 64,
                "fingerprint": "same",
                "outcome": "unchanged",
            },
            "watermark_publication": {
                "source_sha": "b" * 40,
                "publication_run_id": 23,
                "publication_run_attempt": 2,
            },
        }
        state.save(value, finish=True, unchanged_at=123456.0)
        operations = state.table.submit_transaction.call_args.args[0]
        self.assertEqual([op[0] for op in operations], ["update", "create"])
        self.assertEqual(operations[0][2]["etag"], "etag")
        saved = json.loads(operations[0][1]["payload"])
        self.assertNotIn("operation", saved)
        self.assertEqual(saved["verified"], value["verified"])
        marker = operations[1][1]
        self.assertTrue(marker["RowKey"].startswith("unchanged:"))
        self.assertEqual(marker["verified_at"], 123456.0)
        self.assertNotIn("private", marker["receipt"])
        receipt = json.loads(marker["receipt"])
        self.assertEqual(receipt["source_sha"], "b" * 40)
        self.assertEqual(receipt["serving_sha"], "a" * 40)
        value["desired"]["fingerprint"] = "changed"
        with self.assertRaises(ValueError):
            state.save(value, finish=True, unchanged_at=123456.0)
        state.table.submit_transaction.assert_called_once()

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
        self.assertNotEqual(
            original["dashboard"], deploy.fingerprint(config, published, "dashboard")
        )
        config["databaseHost"] = "changed"
        self.assertNotEqual(
            original["app"], deploy.fingerprint(config, published, "app")
        )

    def test_commit_ancestry_takes_precedence_over_publication_generation(self):
        state = {
            "watermark": "b" * 40,
            "watermark_publication": {
                "source_sha": "b" * 40,
                "publication_run_id": 999,
                "publication_run_attempt": 9,
            },
        }
        for status in ("ahead", "behind", "diverged", "unknown"):
            with (
                self.subTest(status=status),
                patch.object(deploy, "github", return_value={"status": status}),
            ):
                if status in ("ahead", "behind"):
                    self.assertEqual(
                        deploy.check_order(state, release(), False, True),
                        status == "ahead",
                    )
                else:
                    with self.assertRaises(ValueError):
                        deploy.check_order(state, release(), False, True)

    def test_rollback_requires_exact_previous_manifest_and_holds_automatic_reapplication(
        self,
    ):
        published = release()
        state = {
            "previous": copy.deepcopy(published),
            "watermark": published["source_sha"],
            "watermark_publication": published | {"publication_run_attempt": 2},
        }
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

    def test_same_source_publications_are_ordered_by_run_then_attempt(self):
        for field in ("watermark_publication", "verified", "previous"):
            state = {
                "watermark": release()["source_sha"],
                field: release() | {"publication_run_attempt": 2},
            }
            for run_id, attempt, allowed in (
                (123, 1, False),
                (123, 2, True),
                (123, 3, True),
                (122, 9, False),
                (124, 1, True),
            ):
                with self.subTest(field=field, run_id=run_id, attempt=attempt):
                    candidate = release() | {
                        "publication_run_id": run_id,
                        "publication_run_attempt": attempt,
                    }
                    for automatic in (False, True):
                        self.assertEqual(
                            deploy.check_order(state, candidate, False, automatic),
                            allowed,
                        )


class OidcTests(unittest.TestCase):
    def test_subject_prefix_matches_github_legacy_and_immutable_defaults(self):
        for immutable, prefix in (
            (False, "repo:jplane/aw-test"),
            (True, "repo:jplane@3279259/aw-test@1497104379"),
        ):
            with (
                self.subTest(immutable=immutable),
                patch.object(
                    oidc,
                    "github",
                    side_effect=[
                        {
                            "use_default": True,
                            "use_immutable_subject": immutable,
                            "sub_claim_prefix": prefix,
                        },
                        {
                            "full_name": "jplane/aw-test",
                            "id": 1497104379,
                            "owner": {"id": 3279259},
                        },
                    ],
                ),
                patch.object(oidc, "az", return_value=[]) as azure,
            ):
                oidc.federate(
                    {"platformGroup": "platform"},
                    "aw-test-dev-dashboard",
                    {"name": "aw-test-dev-deploy-dashboard"},
                )
                self.assertIn(
                    prefix + ":environment:aw-test-dev-dashboard", azure.call_args.args
                )

    def test_custom_or_inconsistent_subject_claims_cannot_create_federation(self):
        for settings in (
            {"use_default": False},
            {"use_default": True, "use_immutable_subject": "true"},
            {
                "use_default": True,
                "use_immutable_subject": True,
                "sub_claim_prefix": "repo:other@3279259/aw-test@1497104379",
            },
        ):
            with (
                self.subTest(settings=settings),
                patch.object(
                    oidc,
                    "github",
                    side_effect=[
                        settings,
                        {
                            "full_name": "jplane/aw-test",
                            "id": 1497104379,
                            "owner": {"id": 3279259},
                        },
                    ],
                ),
                patch.object(oidc, "az") as azure,
                self.assertRaises(ValueError),
            ):
                oidc.federate(
                    {"platformGroup": "platform"},
                    "aw-test-dev-dashboard",
                    {"name": "aw-test-dev-deploy-dashboard"},
                )
            azure.assert_not_called()

    def test_immutable_subject_rejects_unexpected_repository_identity(self):
        repository = {
            "full_name": "jplane/aw-test",
            "id": 1497104379,
            "owner": {"id": 3279259},
        }
        for change in (
            {"full_name": "other/aw-test"},
            {"id": True},
            {"owner": {"id": 0}},
        ):
            with (
                self.subTest(change=change),
                patch.object(
                    oidc,
                    "github",
                    side_effect=[
                        {"use_default": True, "use_immutable_subject": True},
                        repository | change,
                    ],
                ),
                self.assertRaises(ValueError),
            ):
                oidc.subject_prefix()

    def test_legacy_federation_drift_requires_explicit_operator_migration(self):
        with (
            patch.object(
                oidc,
                "subject_prefix",
                return_value="repo:jplane@3279259/aw-test@1497104379",
            ),
            patch.object(
                oidc,
                "az",
                return_value=[
                    {
                        "issuer": "https://token.actions.githubusercontent.com",
                        "subject": "repo:jplane/aw-test:environment:aw-test-dev-dashboard",
                        "audiences": ["api://AzureADTokenExchange"],
                    }
                ],
            ) as azure,
            self.assertRaises(ValueError),
        ):
            oidc.federate(
                {"platformGroup": "platform"},
                "aw-test-dev-dashboard",
                {"name": "aw-test-dev-deploy-dashboard"},
            )
        self.assertEqual(azure.call_count, 1)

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
        self.assertEqual(order[:3], ["protect"] * 3)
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
        if self._testMethodName not in (
            "test_dashboard_authentication_precedes_first_public_exposure",
            "test_rejected_dashboard_authentication_never_enables_public_ingress",
        ):
            self.enterContext(patch.object(deploy, "authentication"))
        self.azure.return_value = []

    @staticmethod
    def dashboard_app(name):
        return {
            "dashboard": {
                "properties": {
                    "latestRevisionName": name,
                    "provisioningState": "Succeeded",
                    "configuration": {
                        "ingress": {
                            "external": True,
                            "traffic": [{"revisionName": name, "weight": 100}],
                        }
                    },
                }
            }
        }

    def test_candidate_health_can_lag_provisioning_but_readiness_wait_is_bounded(self):
        args = (
            self.config,
            "dashboard",
            "dashboard",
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

    def test_failed_initial_save_preserves_history_and_rollback_before_mutation(self):
        target = {
            **self.release,
            "configuration": self.config,
            "fingerprint": deploy.fingerprint(self.config, self.release, "dashboard"),
        }
        newer = copy.deepcopy(self.release)
        newer.update(source_sha="b" * 40, manifest_digest="sha256:" + "3" * 64)
        newer["images"]["factory-dashboard"] = "factory-dashboard@sha256:" + "4" * 64
        verified = {
            **newer,
            "configuration": self.config,
            "fingerprint": deploy.fingerprint(self.config, newer, "dashboard"),
        }
        candidate = copy.deepcopy(newer)
        candidate.update(source_sha="c" * 40, manifest_digest="sha256:" + "5" * 64)
        candidate["images"]["factory-dashboard"] = (
            "factory-dashboard@sha256:" + "6" * 64
        )
        for rollback in (False, True):
            for committed in (False, True):
                with self.subTest(rollback=rollback, committed=committed):
                    initial = {
                        "operation": {"claim": self.store.claim},
                        "previous": copy.deepcopy(target),
                        "verified": copy.deepcopy(verified),
                        "desired": {"source_sha": newer["source_sha"]},
                        "watermark": newer["source_sha"],
                        "watermark_publication": {
                            "source_sha": newer["source_sha"],
                            "publication_run_id": newer["publication_run_id"],
                            "publication_run_attempt": newer["publication_run_attempt"],
                        },
                        "last_error": "earlier mutation requires recovery",
                    }
                    if not rollback:
                        initial["rollback_hold"] = newer["source_sha"]
                    persisted = copy.deepcopy(initial)
                    self.store.acquire.return_value = copy.deepcopy(initial)
                    self.apps.return_value = self.dashboard_app("serving")

                    def save(state, finish=False):
                        if not finish:
                            if committed:
                                persisted.clear()
                                persisted.update(copy.deepcopy(state))
                            raise RuntimeError("initial save failed")
                        persisted.clear()
                        persisted.update(copy.deepcopy(state))
                        persisted.pop("operation", None)

                    self.store.save.side_effect = save
                    with (
                        patch.object(
                            deploy, "github", return_value={"status": "ahead"}
                        ),
                        self.assertRaisesRegex(RuntimeError, "initial save failed"),
                    ):
                        deploy.deploy(
                            self.config,
                            self.release if rollback else candidate,
                            "dashboard",
                            rollback=rollback,
                        )
                    expected = copy.deepcopy(initial)
                    expected.pop("operation")
                    self.assertEqual(persisted, expected)
                    self.assertTrue(
                        deploy.check_order(persisted, self.release, True, False)
                    )
                    self.assertTrue(self.store.save.call_args.kwargs["finish"])
                    self.template.assert_not_called()
                    self.database.assert_not_called()
                    self.azure.assert_not_called()
                    self.revision.assert_not_called()
                    self.probe.assert_not_called()

    def test_readiness_is_not_verified_deployment_until_public_smoke_and_active_revision_match(
        self,
    ):
        app = {
            "properties": {
                "latestRevisionName": "new",
                "latestReadyRevisionName": "new",
                "configuration": {"ingress": {"external": True}},
            }
        }
        self.apps.side_effect = [{}, {"dashboard": app}, {"dashboard": app}]
        self.revision.return_value = {"name": "new", "fqdn": "dashboard.example"}
        self.probe.side_effect = [None, RuntimeError("public smoke failed")]
        with self.assertRaises(RuntimeError):
            deploy.deploy(self.config, self.release, "dashboard")
        self.assertIn("applied", self.saved[-1][0])
        self.assertNotIn("verified", self.saved[-1][0])
        self.assertFalse(self.saved[-1][1]["finish"])
        self.assertFalse(any(item[1].get("event_at") for item in self.saved))

    def test_uncertain_event_commit_does_not_overwrite_a_possible_verified_receipt(
        self,
    ):
        self.apps.side_effect = [
            self.dashboard_app("original"),
            self.dashboard_app("candidate"),
            self.dashboard_app("candidate"),
        ]
        self.revision.return_value = {"name": "candidate", "fqdn": "dashboard.example"}
        record = self.store.save.side_effect

        def save(state, **kwargs):
            if kwargs.get("event_at") is not None:
                raise TimeoutError("transaction outcome unknown")
            record(state, **kwargs)

        self.store.save.side_effect = save
        with self.assertRaises(TimeoutError):
            deploy.deploy(self.config, self.release, "dashboard")
        self.assertIn("applied", self.saved[-1][0])
        self.assertNotIn("verified", self.saved[-1][0])
        self.assertNotIn("finish", self.saved[-1][1])
        self.store.prune_history.assert_not_called()
        self.store.close.assert_called_once()

    def test_unchanged_release_checks_running_provenance_without_restarting_it(self):
        old_source = "b" * 40
        self.store.acquire.return_value = {
            "verified": {
                "source_sha": old_source,
                "fingerprint": deploy.fingerprint(
                    self.config, self.release, "dashboard"
                ),
                "revisions": {"dashboard": {"name": "old"}},
            }
        }
        self.apps.return_value = {
            "dashboard": {
                "properties": {
                    "configuration": {
                        "ingress": {
                            "traffic": [{"revisionName": "old", "weight": 100}],
                        }
                    }
                }
            }
        }
        deploy.deploy(self.config, self.release, "dashboard")
        self.template.assert_not_called()
        self.database.assert_not_called()
        self.revision.assert_called_once_with(
            self.config,
            "dashboard",
            "dashboard",
            "old",
            self.release["images"]["factory-dashboard"],
            old_source,
        )
        self.assertTrue(self.saved[-1][1]["finish"])
        self.assertEqual(self.saved[-1][0]["watermark"], self.release["source_sha"])
        self.assertFalse(any(item[1].get("event_at") for item in self.saved))
        self.assertGreater(self.saved[-1][1]["unchanged_at"], 0)

    def test_failed_smoke_never_settles_an_unchanged_release(self):
        self.store.acquire.return_value = {
            "verified": {
                "source_sha": "b" * 40,
                "fingerprint": deploy.fingerprint(
                    self.config, self.release, "dashboard"
                ),
                "revisions": {"dashboard": {"name": "old"}},
            }
        }
        self.apps.return_value = self.dashboard_app("old")
        with patch.object(
            deploy, "public_smoke", side_effect=RuntimeError("failed smoke")
        ):
            with self.assertRaisesRegex(RuntimeError, "failed smoke"):
                deploy.deploy(self.config, self.release, "dashboard")
        self.assertFalse(
            any(
                opts.get("unchanged_at") or opts.get("event_at")
                for _, opts in self.saved
            )
        )

    def test_recovery_restages_verified_configuration_instead_of_accepting_same_image(
        self,
    ):
        original = {
            **self.release,
            "configuration": self.config,
            "fingerprint": deploy.fingerprint(self.config, self.release, "dashboard"),
            "revisions": {"dashboard": {"name": "original"}},
        }
        changed = copy.deepcopy(self.config)
        changed["identities"]["dashboard"]["clientId"] = "rotated"
        self.store.acquire.return_value = {
            "verified": copy.deepcopy(original),
            "watermark": self.release["source_sha"],
        }
        self.apps.side_effect = [
            self.dashboard_app("original"),
            self.dashboard_app("candidate"),
        ]
        self.revision.return_value = {"name": "candidate", "fqdn": "dashboard.example"}
        with (
            patch.object(
                deploy, "public_smoke", side_effect=RuntimeError("public smoke failed")
            ) as smoke,
            patch.object(deploy, "deactivate_unrouted") as cleanup,
        ):
            with self.assertRaisesRegex(RuntimeError, "public smoke failed"):
                deploy.deploy(changed, self.release, "dashboard")
            failed = self.saved[-1][0]
            self.assertEqual(failed["verified"], original)
            self.assertEqual(
                failed["applied"]["revisions"]["dashboard"]["name"], "candidate"
            )
            self.assertIn("last_error", failed)
            self.assertFalse(self.saved[-1][1]["finish"])
            cleanup.assert_not_called()

            failed["operation"] = {"claim": "failed-configuration"}
            self.store.read.return_value = (Mock(), failed)
            self.apps.side_effect = None
            self.apps.return_value = self.dashboard_app("candidate")
            deploy.recover(self.config, "dashboard", "failed-configuration")
            recovered = self.store.write.call_args.args[1]
            self.assertNotIn("operation", recovered)
            self.assertIn("last_error", recovered)
            self.store.acquire.return_value = copy.deepcopy(recovered)
            self.apps.side_effect = [
                self.dashboard_app("candidate"),
                self.dashboard_app("restored"),
                self.dashboard_app("restored"),
            ]
            ready = {"name": "restored", "fqdn": "dashboard.example"}
            self.revision.return_value = ready
            self.template.reset_mock()

            def public_smoke(*args):
                self.assertIn("last_error", self.saved[-1][0])
                self.assertEqual(self.saved[-1][0]["verified"], original)

            smoke.side_effect = public_smoke
            deploy.deploy(self.config, self.release, "dashboard")
            completed = self.saved[-1][0]
            events = [
                kwargs["event_at"] for _, kwargs in self.saved if kwargs.get("event_at")
            ]
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0], completed["verified"]["verified_at"])
            self.assertEqual(completed["verified"]["revisions"]["dashboard"], ready)
            self.assertEqual(completed["verified"]["configuration"], self.config)
            self.assertNotIn("last_error", completed)
            self.assertTrue(self.saved[-1][1]["finish"])
            self.template.assert_called_once()
            parameters = self.template.call_args.args[-1]
            self.assertEqual(parameters["configuration"], self.config)
            self.assertEqual(parameters["previousRevision"], "candidate")
            cleanup.assert_called_once_with(
                self.config, "dashboard", {"dashboard": ready}
            )

    def test_missing_verified_revision_receipt_does_not_skip_redeployment(self):
        self.store.acquire.return_value = {
            "verified": {
                **self.release,
                "fingerprint": deploy.fingerprint(
                    self.config, self.release, "dashboard"
                ),
            }
        }
        self.apps.side_effect = [
            self.dashboard_app("serving"),
            self.dashboard_app("restored"),
            self.dashboard_app("restored"),
        ]
        ready = {"name": "restored", "fqdn": "dashboard.example"}
        self.revision.return_value = ready
        deploy.deploy(self.config, self.release, "dashboard")
        self.template.assert_called_once()
        self.assertEqual(self.saved[-1][0]["verified"]["revisions"]["dashboard"], ready)

    def test_unchanged_output_failure_does_not_retain_a_claim_or_health_error(self):
        verified = {
            **self.release,
            "fingerprint": deploy.fingerprint(self.config, self.release, "dashboard"),
            "revisions": {"dashboard": {"name": "old"}},
        }
        self.store.acquire.return_value = {
            "verified": verified,
            "last_error": "earlier mutation requires recovery",
        }
        self.apps.return_value = self.dashboard_app("old")
        with (
            patch("builtins.print", side_effect=BrokenPipeError("closed output")),
            self.assertRaises(BrokenPipeError),
        ):
            deploy.deploy(self.config, self.release, "dashboard")
        committed = self.saved[-1][0]
        self.assertEqual(committed["verified"], verified)
        self.assertEqual(committed["desired"]["outcome"], "unchanged")
        self.assertNotIn("last_error", committed)
        self.assertTrue(self.saved[-1][1]["finish"])
        self.store.close.assert_called_once()
        self.template.assert_not_called()
        self.database.assert_not_called()

    def test_generation_watermark_blocks_delayed_attempt_after_each_forward_outcome(
        self,
    ):
        original = {
            **self.release,
            "configuration": self.config,
            "fingerprint": deploy.fingerprint(self.config, self.release, "dashboard"),
            "revisions": {"dashboard": {"name": "original"}},
        }
        for outcome in ("verified", "failed", "unchanged"):
            with (
                self.subTest(outcome=outcome),
                patch.object(deploy, "public_smoke") as smoke,
            ):
                candidate = copy.deepcopy(self.release)
                candidate["publication_run_attempt"] = 2
                if outcome != "unchanged":
                    candidate["manifest_digest"] = "sha256:" + "3" * 64
                    candidate["images"]["factory-dashboard"] = (
                        "factory-dashboard@sha256:" + "4" * 64
                    )
                self.store.acquire.return_value = {
                    "verified": copy.deepcopy(original),
                    "watermark": original["source_sha"],
                }
                self.apps.side_effect = (
                    [self.dashboard_app("original")]
                    if outcome == "unchanged"
                    else [
                        self.dashboard_app("original"),
                        self.dashboard_app("candidate"),
                        self.dashboard_app("candidate"),
                    ]
                )
                self.revision.return_value = {
                    "name": "candidate",
                    "fqdn": "dashboard.example",
                }
                if outcome == "failed":
                    smoke.side_effect = RuntimeError("public smoke failed")
                    with self.assertRaises(RuntimeError):
                        deploy.deploy(
                            self.config, candidate, "dashboard", automatic=True
                        )
                else:
                    deploy.deploy(self.config, candidate, "dashboard", automatic=True)
                accepted = self.saved[-1][0]
                self.assertEqual(
                    accepted["watermark_publication"],
                    {
                        "source_sha": candidate["source_sha"],
                        "publication_run_id": 123,
                        "publication_run_attempt": 2,
                    },
                )
                if outcome == "failed":
                    accepted["operation"] = {"claim": "failed-attempt"}
                    self.store.read.return_value = (Mock(), accepted)
                    self.apps.side_effect = None
                    self.apps.return_value = self.dashboard_app("candidate")
                    deploy.recover(self.config, "dashboard", "failed-attempt")
                    accepted = self.store.write.call_args.args[1]
                self.store.acquire.return_value = copy.deepcopy(accepted)
                self.apps.reset_mock(side_effect=True)
                self.template.reset_mock()
                self.database.reset_mock()
                self.revision.reset_mock()
                self.azure.reset_mock()
                smoke.reset_mock(side_effect=True)
                deploy.deploy(self.config, self.release, "dashboard", automatic=True)
                self.apps.assert_not_called()
                self.template.assert_not_called()
                self.database.assert_not_called()
                self.revision.assert_not_called()
                self.azure.assert_not_called()
                smoke.assert_not_called()
                self.assertEqual(self.saved[-1][0], accepted)
                self.assertTrue(self.saved[-1][1]["finish"])

    def test_failed_public_smoke_preserves_verified_release_and_rollback_restages_it(
        self,
    ):
        original = {
            **self.release,
            "configuration": self.config,
            "fingerprint": deploy.fingerprint(self.config, self.release, "dashboard"),
        }
        candidate = copy.deepcopy(self.release)
        candidate.update(source_sha="b" * 40, manifest_digest="sha256:" + "3" * 64)
        candidate["images"]["factory-dashboard"] = (
            "factory-dashboard@sha256:" + "4" * 64
        )
        self.store.acquire.return_value = {
            "verified": original,
            "previous": {"source_sha": "c" * 40},
            "watermark": original["source_sha"],
        }

        self.apps.side_effect = [
            self.dashboard_app("original"),
            self.dashboard_app("candidate"),
        ]
        self.revision.return_value = {"name": "candidate", "fqdn": "dashboard.example"}
        self.probe.side_effect = [None, RuntimeError("public smoke failed")]
        with (
            patch.object(deploy, "github", return_value={"status": "ahead"}),
            self.assertRaises(RuntimeError),
        ):
            deploy.deploy(self.config, candidate, "dashboard")
        failed = self.saved[-1][0]
        self.assertEqual(self.saved[0][0]["previous"], original)
        self.assertEqual(failed["previous"], original)
        self.assertEqual(failed["verified"], original)
        self.assertEqual(failed["watermark"], candidate["source_sha"])
        self.assertFalse(self.saved[-1][1]["finish"])

        failed["operation"] = {"claim": "failed-claim"}
        self.store.read.return_value = (Mock(), failed)
        self.apps.side_effect = None
        self.apps.return_value = {}
        deploy.recover(self.config, "dashboard", "failed-claim")
        recovered = self.store.write.call_args.args[1]
        self.assertNotIn("operation", recovered)
        self.store.acquire.return_value = recovered
        self.apps.side_effect = [
            self.dashboard_app("candidate"),
            self.dashboard_app("restored"),
            self.dashboard_app("restored"),
        ]
        self.revision.return_value = {"name": "restored", "fqdn": "dashboard.example"}
        self.probe.side_effect = None
        self.template.reset_mock()
        deploy.deploy(self.config, self.release, "dashboard", rollback=True)
        self.template.assert_called_once()
        self.database.assert_not_called()
        self.assertEqual(
            self.template.call_args.args[-1]["previousRevision"], "candidate"
        )
        self.assertEqual(
            self.saved[-1][0]["verified"]["revisions"]["dashboard"]["name"], "restored"
        )
        self.assertEqual(self.saved[-1][0]["watermark"], candidate["source_sha"])
        self.assertEqual(self.saved[-1][0]["rollback_hold"], candidate["source_sha"])
        self.assertTrue(self.saved[-1][1]["finish"])
        self.assertFalse(any(item[1].get("event_at") for item in self.saved))

    def test_failed_rollback_retains_target_through_recovery_and_retry(self):
        target = {
            **self.release,
            "configuration": self.config,
            "fingerprint": deploy.fingerprint(self.config, self.release, "dashboard"),
        }
        newer = copy.deepcopy(self.release)
        newer.update(source_sha="b" * 40, manifest_digest="sha256:" + "3" * 64)
        newer["publication_run_attempt"] = 2
        newer["images"]["factory-dashboard"] = "factory-dashboard@sha256:" + "4" * 64
        verified = {
            **newer,
            "configuration": self.config,
            "fingerprint": deploy.fingerprint(self.config, newer, "dashboard"),
        }
        generation = {
            "source_sha": newer["source_sha"],
            "publication_run_id": newer["publication_run_id"],
            "publication_run_attempt": newer["publication_run_attempt"],
        }
        record = self.store.save.side_effect
        for stage in (
            "deployment",
            "readiness",
            "smoke",
            "cleanup",
            "receipt",
            "receipt_response",
        ):
            with (
                self.subTest(stage=stage),
                patch.object(
                    deploy,
                    "wait_revision",
                    return_value={"name": "restored", "fqdn": "dashboard.example"},
                ) as ready,
                patch.object(deploy, "public_smoke") as smoke,
                patch.object(deploy, "deactivate_unrouted") as cleanup,
            ):
                self.saved.clear()
                self.store.acquire.return_value = {
                    "previous": copy.deepcopy(target),
                    "verified": copy.deepcopy(verified),
                    "watermark": newer["source_sha"],
                    "watermark_publication": copy.deepcopy(generation),
                }
                self.apps.side_effect = [
                    self.dashboard_app("current"),
                    self.dashboard_app("restored"),
                    self.dashboard_app("restored"),
                ]
                self.template.side_effect = (
                    RuntimeError("deployment failed") if stage == "deployment" else None
                )
                ready.side_effect = (
                    TimeoutError("readiness failed") if stage == "readiness" else None
                )
                smoke.side_effect = (
                    RuntimeError("smoke failed") if stage == "smoke" else None
                )
                cleanup.side_effect = (
                    RuntimeError("cleanup failed") if stage == "cleanup" else None
                )
                fail_receipt = stage in ("receipt", "receipt_response")

                def save(state, **kwargs):
                    nonlocal fail_receipt
                    if (
                        fail_receipt
                        and state.get("verified", {}).get("source_sha")
                        == target["source_sha"]
                    ):
                        fail_receipt = False
                        if stage == "receipt_response":
                            record(state, **kwargs)
                        raise RuntimeError("receipt save failed")
                    record(state, **kwargs)

                self.store.save.side_effect = save
                with self.assertRaises((RuntimeError, TimeoutError)):
                    deploy.deploy(self.config, self.release, "dashboard", rollback=True)
                failed = self.saved[-1][0]
                self.assertEqual(self.saved[0][0]["previous"], target)
                self.assertEqual(failed["previous"], target)
                self.assertEqual(failed["verified"], verified)
                self.assertEqual(failed["watermark_publication"], generation)
                self.assertIn("last_error", failed)
                self.assertFalse(self.saved[-1][1]["finish"])
                self.assertTrue(deploy.check_order(failed, self.release, True, False))

                failed["operation"] = {"claim": "failed-rollback"}
                self.store.read.return_value = (Mock(), failed)
                self.apps.side_effect = None
                serving = (
                    "current" if stage in ("deployment", "readiness") else "restored"
                )
                self.apps.return_value = self.dashboard_app(serving)
                deploy.recover(self.config, "dashboard", "failed-rollback")
                self.store.acquire.return_value = self.store.write.call_args.args[1]
                self.template.side_effect = ready.side_effect = smoke.side_effect = None
                cleanup.side_effect = None
                self.apps.side_effect = [
                    self.dashboard_app(serving),
                    self.dashboard_app("restored"),
                    self.dashboard_app("restored"),
                ]
                deploy.deploy(self.config, self.release, "dashboard", rollback=True)
                completed = self.saved[-1][0]
                self.assertEqual(
                    completed["verified"]["source_sha"], target["source_sha"]
                )
                self.assertEqual(completed["previous"], verified)
                self.assertEqual(completed["watermark"], newer["source_sha"])
                self.assertEqual(completed["watermark_publication"], generation)
                self.assertEqual(completed["rollback_hold"], newer["source_sha"])
                self.assertNotIn("last_error", completed)
                self.assertTrue(self.saved[-1][1]["finish"])

    def test_dashboard_authentication_precedes_first_public_exposure(self):
        app = self.dashboard_app("staged")["dashboard"] | {"id": "/test/dashboard"}
        app["properties"]["configuration"]["ingress"]["external"] = False
        for action in ("RedirectToLoginPage", "Return401"):
            with (
                self.subTest(action=action),
                patch.object(
                    deploy,
                    "rest",
                    return_value={"properties": dashboard_policy(self.config, action)},
                ) as policy,
            ):
                self.store.acquire.return_value = {}
                self.apps.side_effect = [
                    {},
                    {"dashboard": app},
                    {"dashboard": app},
                ]
                self.revision.return_value = {
                    "name": "staged",
                    "fqdn": "dashboard.example",
                }
                self.azure.reset_mock()

                def azure(*arguments):
                    if arguments[:3] == ("containerapp", "ingress", "enable"):
                        self.assertTrue(policy.called)
                    return []

                self.azure.side_effect = azure
                deploy.deploy(self.config, self.release, "dashboard")
                self.assertFalse(self.template.call_args.args[-1]["dashboardPublic"])
                enables = [
                    call
                    for call in self.azure.call_args_list
                    if call.args[:3] == ("containerapp", "ingress", "enable")
                ]
                self.assertEqual(len(enables), 1)
                self.assertEqual(
                    self.saved[-1][0]["verified"]["source_sha"],
                    self.release["source_sha"],
                )
                self.assertTrue(self.saved[-1][1]["finish"])

    def test_rejected_dashboard_authentication_never_enables_public_ingress(self):
        provider = ("identityProviders", "azureActiveDirectory")
        cases = (
            (("platform", "enabled"), False),
            (("globalValidation", "unauthenticatedClientAction"), "AllowAnonymous"),
            (("globalValidation", "excludedPaths"), ["/health/live", "/"]),
            (("httpSettings", "requireHttps"), False),
            ((*provider, "enabled"), False),
            ((*provider, "registration", "clientId"), "wrong-client"),
            (
                (*provider, "registration", "openIdIssuer"),
                "https://login.microsoftonline.com/other/v2.0",
            ),
            ((*provider, "validation", "allowedAudiences"), ["other"]),
        )
        app = {
            "id": "/test/dashboard",
            "properties": {"configuration": {"ingress": {"external": False}}},
        }
        for path, value in cases:
            policy = dashboard_policy(self.config)
            entry = policy
            for key in path[:-1]:
                entry = entry[key]
            entry[path[-1]] = value
            with (
                self.subTest(path=path),
                patch.object(deploy, "rest", return_value={"properties": policy}),
                patch.object(deploy, "wait_revision") as ready,
                patch.object(deploy, "public_smoke") as smoke,
            ):
                self.store.acquire.return_value = {}
                self.apps.side_effect = [{}, {"dashboard": app}]
                with self.assertRaisesRegex(ValueError, "ingress authentication"):
                    deploy.deploy(self.config, self.release, "dashboard")
                self.assertFalse(self.template.call_args.args[-1]["dashboardPublic"])
                self.azure.assert_not_called()
                ready.assert_not_called()
                smoke.assert_not_called()
                self.assertNotIn("verified", self.saved[-1][0])
                self.assertFalse(self.saved[-1][1]["finish"])

    def test_configuration_only_rollout_cannot_verify_or_deactivate_stale_traffic(self):
        verified = {
            **self.release,
            "configuration": self.config,
            "fingerprint": deploy.fingerprint(self.config, self.release, "dashboard"),
        }
        self.store.acquire.return_value = {
            "verified": verified,
            "watermark": self.release["source_sha"],
        }
        updated = copy.deepcopy(self.config)
        updated["identities"]["dashboard"]["clientId"] = "rotated"
        self.apps.side_effect = [
            self.dashboard_app("serving"),
            self.dashboard_app("candidate"),
            self.dashboard_app("serving"),
        ]
        self.revision.side_effect = (
            lambda config, component, name, revision_name, image, source: {
                "name": revision_name,
                "fqdn": "dashboard.example",
            }
        )
        with (
            patch.object(deploy, "deactivate_unrouted") as cleanup,
            self.assertRaisesRegex(ValueError, "ready candidate revision"),
        ):
            deploy.deploy(updated, self.release, "dashboard")
        cleanup.assert_not_called()
        self.assertEqual(self.saved[-1][0]["verified"], verified)
        self.assertIn("last_error", self.saved[-1][0])
        self.assertFalse(self.saved[-1][1]["finish"])

    def test_rejected_rollback_preserves_state_and_does_not_create_a_recovery_error(
        self,
    ):
        for prior_error in (None, "earlier mutation requires recovery"):
            with self.subTest(prior_error=prior_error):
                initial = {
                    "verified": {"source_sha": self.release["source_sha"]},
                    "previous": {"source_sha": "b" * 40},
                    "watermark": self.release["source_sha"],
                }
                if prior_error:
                    initial["last_error"] = prior_error
                self.store.acquire.return_value = copy.deepcopy(initial)
                with self.assertRaisesRegex(ValueError, "recorded immutable previous"):
                    deploy.deploy(self.config, self.release, "dashboard", rollback=True)
                self.assertEqual(self.saved[-1][0], initial)
                self.assertTrue(self.saved[-1][1]["finish"])
        self.apps.assert_not_called()
        self.template.assert_not_called()
        self.database.assert_not_called()
        self.azure.assert_not_called()

    def test_app_rollback_requires_schema_confirmation_before_acquiring_authority(self):
        with self.assertRaises(ValueError):
            deploy.deploy(self.config, self.release, "app", rollback=True)
        self.state.assert_not_called()

    def test_recovery_cannot_clear_a_different_claim_or_an_in_flight_deployment(self):
        self.store.read.return_value = (Mock(), {"operation": {"claim": "expected"}})
        with self.assertRaises(ValueError):
            deploy.recover(self.config, "dashboard", "other")
        self.store.write.assert_not_called()
        self.azure.return_value = [{"properties": {"provisioningState": "Running"}}]
        with self.assertRaises(ValueError):
            deploy.recover(self.config, "dashboard", "expected")
        self.store.write.assert_not_called()

    def test_success_records_verified_only_after_smoke_and_active_revision_checks(self):
        app = {
            "properties": {
                "latestRevisionName": "new",
                "latestReadyRevisionName": "new",
                "configuration": {
                    "ingress": {
                        "external": True,
                        "traffic": [{"revisionName": "new", "weight": 100}],
                    }
                },
            }
        }
        self.apps.side_effect = [{}, {"dashboard": app}, {"dashboard": app}]
        self.revision.return_value = {"name": "new", "fqdn": "dashboard.example"}
        deploy.deploy(self.config, self.release, "dashboard")
        self.assertNotIn("applied", self.saved[0][0])
        self.assertIn("applied", self.saved[1][0])
        self.assertNotIn("verified", self.saved[1][0])
        self.assertEqual(
            self.saved[-1][0]["verified"]["source_sha"], self.release["source_sha"]
        )
        self.assertTrue(self.saved[-1][1]["finish"])
        self.assertEqual(self.probe.call_count, 2)

    def test_output_failure_does_not_poison_a_committed_deployment(self):
        self.apps.side_effect = [
            {},
            self.dashboard_app("new"),
            self.dashboard_app("new"),
        ]
        self.revision.return_value = {"name": "new", "fqdn": "dashboard.example"}
        with (
            patch("builtins.print", side_effect=BrokenPipeError("closed output")),
            self.assertRaises(BrokenPipeError),
        ):
            deploy.deploy(self.config, self.release, "dashboard")
        committed = self.saved[-1][0]
        self.assertEqual(
            committed["verified"]["source_sha"], self.release["source_sha"]
        )
        self.assertNotIn("last_error", committed)
        self.assertTrue(self.saved[-1][1]["finish"])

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
    def test_deploy_retries_a_security_claim_won_during_acquisition(self):
        from azure.core.exceptions import ResourceModifiedError

        store = deploy.State.__new__(deploy.State)
        store.claim = "deploy"
        store.read = Mock(
            side_effect=[
                ("stale", {}),
                (
                    "claimed",
                    {"operation": {"claim": "writer", "kind": "security-close"}},
                ),
                ("released", {}),
            ]
        )
        store.write = Mock(side_effect=[ResourceModifiedError("claim changed"), None])
        with patch.object(deploy.time, "sleep") as pause:
            state = store.acquire()
        pause.assert_called_once_with(2)
        self.assertEqual(store.write.call_args.args[0], "released")
        self.assertEqual(state["operation"]["claim"], "deploy")

    def test_deploy_wait_is_bounded_and_does_not_take_over_other_claims(self):
        store = deploy.State.__new__(deploy.State)
        store.write = Mock()
        with patch.object(deploy.time, "sleep") as pause:
            store.read = Mock(return_value=("row", {"operation": {"claim": "deploy"}}))
            with self.assertRaisesRegex(ValueError, "requires operator recovery"):
                store.acquire()
            store.read.return_value = (
                "row",
                {
                    "operation": {
                        "claim": "writer",
                        "kind": "security-close",
                    }
                },
            )
            with (
                patch.object(deploy.time, "monotonic", side_effect=[0, 120]),
                self.assertRaisesRegex(ValueError, "Security closure still holds"),
            ):
                store.acquire()
        pause.assert_not_called()
        store.write.assert_not_called()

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
