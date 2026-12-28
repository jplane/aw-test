import copy
import unittest
from unittest.mock import Mock, patch

import azure_common
import azure_deploy
import azure_smoke
import azure_validate
from azure.core.exceptions import AzureError
from test_azure_deploy import configuration, release


class LiveGateTests(unittest.TestCase):
    def setUp(self):
        self.release = release()
        self.states, self.components = {}, {}
        for component, names in azure_deploy.COMPONENTS.items():
            revisions = {}
            observed = []
            for name, image in names.items():
                revisions[name] = {
                    "name": name + "--serving",
                    "image": self.release["images"][image],
                }
                observed.append(
                    {
                        "application": "aw-test-dev-" + name,
                        "revision": name + "--serving",
                        "image": self.release["images"][image],
                        "source_sha": self.release["source_sha"],
                    }
                )
            self.states[component] = {
                "verified": {
                    "manifest_digest": self.release["manifest_digest"],
                    "source_sha": self.release["source_sha"],
                    "revisions": revisions,
                }
            }
            self.components[component] = {"state": "ready", "revisions": observed}
        self.observed = {"enabled": True, "components": self.components}

    def test_reads_immutable_receipt_not_a_moving_source_tag(self):
        with patch("azure_smoke.fetch_release", return_value=self.release) as fetch:
            azure_smoke.verify_receipts(self.observed, self.states, resolve=fetch)
        fetch.assert_called_once_with(self.release["manifest_digest"])

    def test_table_contract_requires_a_rejected_stale_update_and_preserved_value(self):
        row = Mock()
        row.metadata = {"etag": "old"}
        stale = AzureError("stale")
        stale.status_code = 412
        table = Mock()
        table.get_entity.side_effect = [row, {"value": 2}]
        table.update_entity.side_effect = [None, stale]
        azure_validate.verify_table(table)
        self.assertEqual(table.update_entity.call_count, 2)

        table = Mock()
        table.get_entity.return_value = row
        with self.assertRaisesRegex(ValueError, "stale Table update"):
            azure_validate.verify_table(table)

        table = Mock()
        table.get_entity.side_effect = [row, {"value": 3}]
        table.update_entity.side_effect = [None, stale]
        with self.assertRaisesRegex(ValueError, "not preserved"):
            azure_validate.verify_table(table)

    def test_healthy_candidate_changed_image_or_unfinished_operation_cannot_pass(self):
        for field in ("revision", "image", "source_sha", "operation", "last_error"):
            with self.subTest(field=field):
                observed, states = (
                    copy.deepcopy(self.observed),
                    copy.deepcopy(self.states),
                )
                if field == "operation":
                    states["dashboard"]["operation"] = {"claim": "in-flight"}
                elif field == "last_error":
                    states["dashboard"]["last_error"] = "mutation failed"
                else:
                    observed["components"]["dashboard"]["revisions"][0][field] = (
                        "changed"
                    )
                with self.assertRaises(ValueError):
                    azure_smoke.verify_receipts(
                        observed, states, resolve=lambda reference: self.release
                    )

    def test_cleanup_retries_without_deleting_unrelated_jobs(self):
        with (
            patch.object(
                azure_common,
                "az",
                side_effect=[
                    [{"name": "temporary"}, {"name": "unrelated"}],
                    RuntimeError("transient cleanup failure"),
                    [{"name": "unrelated"}],
                ],
            ) as azure,
            patch.object(azure_common.time, "sleep"),
        ):
            azure_common.delete_job("isolated-group", "temporary")
        deletes = [
            call
            for call in azure.call_args_list
            if call.args[:3] == ("containerapp", "job", "delete")
        ]
        self.assertEqual(len(deletes), 1)
        self.assertIn("temporary", deletes[0].args)
        self.assertNotIn("unrelated", deletes[0].args)

    def test_partial_bootstrap_deployment_is_cleaned_up_but_migration_job_is_retained(
        self,
    ):
        config = configuration() | {"platformGroup": "platform-group"}
        for operation in ("bootstrap", "migration"):
            with (
                self.subTest(operation=operation),
                patch.object(
                    azure_deploy,
                    "deploy_template",
                    side_effect=RuntimeError("ARM failed"),
                ),
                patch.object(azure_deploy, "delete_job") as cleanup,
                patch.object(azure_deploy, "az") as azure,
                self.assertRaises(RuntimeError),
            ):
                azure_deploy.database_job(config, self.release, operation)
            azure.assert_not_called()
            if operation == "bootstrap":
                cleanup.assert_called_once_with("platform-group", "prefix-bootstrap")
            else:
                cleanup.assert_not_called()

    def test_partial_telemetry_deployment_is_cleaned_up_without_starting_job(self):
        with (
            patch.object(azure_validate, "publication", return_value=self.release),
            patch.object(
                azure_validate,
                "deploy_template",
                side_effect=RuntimeError("ARM failed"),
            ),
            patch.object(azure_validate, "delete_job") as cleanup,
            patch.object(azure_validate, "az") as azure,
            self.assertRaises(RuntimeError),
        ):
            azure_validate.telemetry(
                {"platformGroup": "platform-group", "prefix": "isolated"}, 123
            )
        cleanup.assert_called_once_with(
            "platform-group", "isolated-telemetry-validation"
        )
        azure.assert_not_called()


if __name__ == "__main__":
    unittest.main()
