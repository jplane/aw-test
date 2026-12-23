import copy
import unittest
from unittest.mock import patch

import azure_common
import azure_deploy
import azure_smoke
from test_azure_deploy import release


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

    def test_healthy_candidate_changed_image_or_unfinished_operation_cannot_pass(self):
        for field in ("revision", "image", "source_sha", "operation"):
            with self.subTest(field=field):
                observed, states = (
                    copy.deepcopy(self.observed),
                    copy.deepcopy(self.states),
                )
                if field == "operation":
                    states["relay"]["operation"] = {"claim": "in-flight"}
                else:
                    observed["components"]["relay"]["revisions"][0][field] = "changed"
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


if __name__ == "__main__":
    unittest.main()
