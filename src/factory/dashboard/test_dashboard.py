import importlib.util
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import hosted
from fastapi.testclient import TestClient

spec = importlib.util.spec_from_file_location(
    "dashboard", Path(__file__).with_name("server.py")
)
dashboard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dashboard)

SHA = "a" * 40


class LauncherTests(unittest.TestCase):
    def test_preview_uses_asgi_bound_only_to_loopback_on_the_selected_port(self):
        with (
            patch("sys.argv", ["server.py", "--port", "8766"]),
            patch.object(hosted, "create_app") as create,
            patch("uvicorn.run") as run,
        ):
            dashboard.main()
        create.assert_called_once_with(preview_port=8766)
        run.assert_called_once_with(
            create.return_value, host="127.0.0.1", port=8766, access_log=False
        )


class FakeGitHub:
    def __init__(self, token=None):
        self.token = token
        self.paths = []
        self.responses = {
            "/actions/workflows?per_page=100": {
                "workflows": [
                    {
                        "id": 1,
                        "name": "Issue Researcher",
                        "path": ".github/workflows/research-issue.lock.yml",
                        "state": "active",
                    },
                ]
            },
            "/actions/runs?per_page=100": {
                "workflow_runs": [
                    {
                        "id": 2,
                        "workflow_id": 1,
                        "name": "Issue Researcher",
                        "status": "completed",
                        "conclusion": "failure",
                    },
                ]
            },
            "/issues?state=open&per_page=100": [
                {
                    "number": 3,
                    "title": "Issue",
                    "body": "private body",
                    "labels": [{"name": "research"}],
                },
            ],
            "/pulls?state=open&per_page=100": [
                {"number": 4, "title": "PR", "draft": False, "head": {"sha": SHA}},
            ],
            f"/commits/{SHA}/check-runs?per_page=100": {
                "check_runs": [
                    {
                        "status": "completed",
                        "conclusion": "failure",
                        "output": {"summary": "private output"},
                    },
                ]
            },
            "/actions/variables/FACTORY_CODING_WORKER_ENABLED": {"value": "true"},
        }

    def get(self, path):
        self.paths.append(path)
        return {
            "data": self.responses[path],
            "checked_at": "2026-01-01T00:00:00Z",
            "truncated": False,
        }


class SnapshotTests(unittest.TestCase):
    def test_azure_links_are_fixed_to_configured_resources(self):
        with patch.dict(
            "os.environ",
            {
                "DASHBOARD_AZURE_SUBSCRIPTION_ID": "sub-id",
                "DASHBOARD_AZURE_RESOURCE_PREFIX": "aw-test-dev",
                "DASHBOARD_AZURE_TENANT_ID": "tenant-id",
            },
            clear=False,
        ):
            result = dashboard.azure_portal_links()
        self.assertTrue(result["available"])
        self.assertIn("aw-test-dev-insights", result["links"]["application_insights"])
        self.assertIn("aw-test-dev-logs", result["links"]["log_analytics"])
        self.assertIn("tenant-id", result["links"]["container_apps"])

    def test_publication_metric_is_unknown_for_truncated_history(self):
        result = dashboard.factory_metrics(
            {
                "issues": {"data": []},
                "runs": {"data": {"workflow_runs": []}},
                "publication_runs": {
                    "data": {"workflow_runs": []},
                    "truncated": True,
                },
            }
        )
        self.assertIsNone(result["deploys_24h"])

    def test_feature_receives_sanitized_snapshot_and_trigger_lookup(self):
        github = FakeGitHub("not-a-real-token")
        github.responses["/actions/workflows?per_page=100"]["workflows"][0][
            "private"
        ] = "private workflow data"
        original = dashboard.enrich_snapshot

        def check_boundary(snapshot, lookup):
            workflows = snapshot["workflows"]["data"]["workflows"]
            self.assertEqual(
                set(workflows[0]), {"id", "name", "path", "state", "trigger"}
            )
            self.assertNotIn("not-a-real-token", json.dumps(snapshot))
            self.assertNotIn("private body", json.dumps(snapshot))
            self.assertNotIn("private output", json.dumps(snapshot))
            self.assertNotIn("private workflow data", json.dumps(snapshot))
            self.assertIs(lookup, dashboard.workflow_trigger)
            original(snapshot, lookup)

        with patch.object(
            dashboard, "enrich_snapshot", side_effect=check_boundary
        ) as feature:
            result = dashboard.snapshot(github)
        feature.assert_called_once()
        self.assertNotIn("private workflow data", json.dumps(result))

    def test_triggers_come_from_checkout_and_unknown_paths_are_not_read(self):
        trigger = dashboard.workflow_trigger(
            ".github/workflows/research-issue.lock.yml"
        )
        self.assertEqual(trigger["events"], ["workflow_dispatch"])
        self.assertEqual(trigger["crons"], [])
        self.assertIsNone(dashboard.workflow_trigger("../../etc/passwd"))
        self.assertIsNone(dashboard.workflow_trigger("dynamic/copilot"))

    def test_anonymous_snapshot_marks_switch_unknown_and_sanitizes(self):
        github = FakeGitHub()
        result = dashboard.snapshot(github)
        self.assertIsNone(result["worker_switch"]["data"])
        self.assertFalse(any("variables/" in path for path in github.paths))
        self.assertEqual(
            result["checks"]["4"]["data"]["check_runs"][0]["conclusion"], "failure"
        )
        self.assertNotIn("private body", json.dumps(result))
        self.assertNotIn("private output", json.dumps(result))
        self.assertIn(
            "workflow_dispatch",
            result["workflows"]["data"]["workflows"][0]["trigger"]["events"],
        )
        self.assertNotIn(
            "issues", result["workflows"]["data"]["workflows"][0]["trigger"]["events"]
        )

    def test_authenticated_switch_and_repeated_snapshot_do_not_mutate_cache(self):
        github = FakeGitHub("not-a-real-token")
        first = dashboard.snapshot(github)
        second = dashboard.snapshot(github)
        self.assertEqual(first["worker_switch"]["data"], {"enabled": True})
        self.assertIn("4", second["checks"])
        self.assertNotIn("not-a-real-token", json.dumps(first))
        self.assertEqual(
            github.responses["/pulls?state=open&per_page=100"][0]["head"]["sha"], SHA
        )

    def test_invalid_switch_value_is_unknown(self):
        github = FakeGitHub("token")
        github.responses["/actions/variables/FACTORY_CODING_WORKER_ENABLED"][
            "value"
        ] = "unexpected"
        result = dashboard.snapshot(github)
        self.assertIsNone(result["worker_switch"]["data"])
        self.assertIn("error", result["worker_switch"])

    def test_failed_or_truncated_sources_remain_visible(self):
        github = FakeGitHub()
        original = github.get

        def partial(path):
            if path.startswith("/actions/runs"):
                return {"data": None, "error": "HTTP 403", "checked_at": "now"}
            result = original(path)
            if path.startswith("/issues"):
                result["truncated"] = True
            return result

        github.get = partial
        result = dashboard.snapshot(github)
        self.assertIsNone(result["runs"]["data"])
        self.assertEqual(result["runs"]["error"], "HTTP 403")
        self.assertTrue(result["issues"]["truncated"])


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.module_patch = patch.object(hosted, "server", dashboard)
        self.module_patch.start()
        self.addCleanup(self.module_patch.stop)
        with patch.object(dashboard, "GitHub", return_value=FakeGitHub()):
            app = hosted.create_app(preview_port=8766)
        self.client = TestClient(app, base_url="http://127.0.0.1:8766")
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def request(self, path, headers=None, method="GET"):
        response = self.client.request(method, path, headers=headers or {})
        return response.status_code, response.headers, response.content

    def test_local_snapshot_and_static_page(self):
        with patch.object(dashboard, "checkout_revision", return_value="abc123"):
            status, headers, body = self.request("/api/snapshot")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["checkout_revision"], "abc123")
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(self.request("/")[0], 200)

    def test_rejects_dns_rebinding_and_cross_site_requests(self):
        self.assertEqual(
            self.request("/api/snapshot", {"Host": "attacker.example"})[0], 403
        )
        self.assertEqual(
            self.request("/api/snapshot", {"Origin": "https://attacker.example"})[0],
            403,
        )
        self.assertEqual(
            self.request("/api/snapshot", {"Sec-Fetch-Site": "cross-site"})[0], 403
        )

    def test_no_write_or_arbitrary_file_access(self):
        self.assertEqual(self.request("/api/snapshot", method="POST")[0], 405)
        self.assertEqual(self.request("/server.py")[0], 404)


if __name__ == "__main__":
    unittest.main()
