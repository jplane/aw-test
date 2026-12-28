import unittest
from unittest.mock import Mock, patch

from cloud_deployments import COMPONENTS, IMAGES, CloudDeployments

SUBSCRIPTION = "11111111-1111-1111-1111-111111111111"
SOURCE = "a" * 40


class CloudDeploymentTests(unittest.TestCase):
    def client(self):
        return CloudDeployments(
            SUBSCRIPTION,
            "aw-test-dev",
            {name: "aw-test-dev-" + name for name in COMPONENTS},
            credential=Mock(),
        )

    def query(self, path, deadline):
        if "/revisions/" not in path:
            component = next(
                name for name in COMPONENTS if "/aw-test-dev-" + name + "/" in path
            )
            return {
                "value": [
                    {
                        "name": "aw-test-dev-" + name,
                        "properties": {
                            "latestReadyRevisionName": "aw-test-dev-"
                            + name
                            + "--candidate",
                            "configuration": {
                                "ingress": {
                                    "traffic": [
                                        {
                                            "revisionName": "aw-test-dev-"
                                            + name
                                            + "--serving",
                                            "weight": 100,
                                        }
                                    ]
                                }
                            },
                        },
                    }
                    for name in COMPONENTS[component]
                ]
            }
        name = (
            path.split("/containerApps/")[1].split("/")[0].removeprefix("aw-test-dev-")
        )
        return {
            "name": "aw-test-dev-" + name + "--serving",
            "properties": {
                "active": True,
                "healthState": "Healthy",
                "template": {
                    "containers": [
                        {
                            "image": f"ghcr.io/jplane/aw-test-{IMAGES[name]}@sha256:"
                            + "b" * 64,
                            "env": [
                                {"name": "AW_TEST_SOURCE_SHA", "value": SOURCE},
                                {
                                    "name": "PRIVATE_VALUE",
                                    "value": "not-for-the-browser",
                                },
                            ],
                        }
                    ]
                },
            },
        }

    def test_selects_serving_revision_not_latest_ready_candidate_and_projects_only_provenance(
        self,
    ):
        client = self.client()
        with patch.object(client, "_query", side_effect=self.query) as query:
            result = client.read()
            self.assertTrue(
                all(item["state"] == "ready" for item in result["components"].values())
            )
            self.assertTrue(
                all(
                    "/revisions/" not in call.args[0]
                    or call.args[0].endswith("--serving")
                    for call in query.call_args_list
                )
            )
            self.assertNotIn("not-for-the-browser", str(result))
            self.assertEqual(
                result["components"]["app"]["revisions"][0]["source_sha"], SOURCE
            )
            result["components"].clear()
            self.assertTrue(client.read()["components"])
            self.assertEqual(query.call_count, 5)

    def test_split_traffic_and_partial_resource_reads_are_unknown_not_ready(self):
        client = self.client()

        def partial(path, deadline):
            value = self.query(path, deadline)
            if "/aw-test-dev-app/" in path:
                for app in value["value"]:
                    app["properties"]["configuration"]["ingress"]["traffic"][0][
                        "weight"
                    ] = 50
            if "/aw-test-dev-dashboard/" in path:
                raise TimeoutError()
            return value

        with patch.object(client, "_query", side_effect=partial):
            result = client.read()
        self.assertEqual(result["components"]["app"]["state"], "unknown")
        self.assertEqual(result["components"]["dashboard"]["state"], "unknown")

    def test_unready_revision_is_not_promoted_by_its_source_metadata(self):
        client = self.client()

        def unready(path, deadline):
            value = self.query(path, deadline)
            if "/revisions/" in path:
                value["properties"]["healthState"] = "Unhealthy"
            return value

        with patch.object(client, "_query", side_effect=unready):
            self.assertTrue(
                all(
                    item["state"] == "not_ready"
                    for item in client.read()["components"].values()
                )
            )

    def test_preview_is_disabled_and_resource_configuration_is_fixed(self):
        self.assertEqual(CloudDeployments().read(), {"enabled": False})
        groups = {name: "aw-test-dev-" + name for name in COMPONENTS}
        legacy = groups | {"relay": "aw-test-dev-relay"}
        self.assertEqual(
            CloudDeployments(
                SUBSCRIPTION, "aw-test-dev", legacy, credential=Mock()
            ).groups,
            groups,
        )
        with self.assertRaises(ValueError):
            CloudDeployments(SUBSCRIPTION, "aw-test-dev", legacy | {"relay": "other"})
        with self.assertRaises(ValueError):
            CloudDeployments(SUBSCRIPTION, "aw-test-dev", {"app": "../other"})


if __name__ == "__main__":
    unittest.main()
