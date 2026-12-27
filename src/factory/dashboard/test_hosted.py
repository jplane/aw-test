import base64
import copy
import json
import os
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from unittest.mock import Mock, patch

import hosted
from fastapi.testclient import TestClient

TENANT = "11111111-1111-1111-1111-111111111111"
ORIGIN = "https://factory.example.test"


def principal(tenant=TENANT):
    return base64.b64encode(
        json.dumps(
            {
                "auth_typ": "aad",
                "claims": [{"typ": "tid", "val": tenant}],
            }
        ).encode()
    ).decode()


class HostedTests(unittest.TestCase):
    def app(self, cloud=False):
        environment = (
            {"DASHBOARD_ORIGIN": ORIGIN, "DASHBOARD_AZURE_TENANT_ID": TENANT}
            if cloud
            else {}
        )
        with patch.dict(os.environ, environment, clear=True):
            return hosted.create_app()

    def test_cloud_requires_platform_principal_and_the_configured_tenant(self):
        with TestClient(self.app(True), base_url=ORIGIN) as client:
            self.assertEqual(client.get("/").status_code, 401)
            for identity in ("invalid", principal("other")):
                self.assertEqual(
                    client.get(
                        "/",
                        headers={
                            "x-ms-client-principal": identity,
                        },
                    ).status_code,
                    401,
                )
            response = client.get("/", headers={"x-ms-client-principal": principal()})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertIn(
                "frame-ancestors 'none'", response.headers["content-security-policy"]
            )

    def test_host_origin_and_cross_site_checks_remain_independent_of_login(self):
        with TestClient(self.app(True), base_url=ORIGIN) as client:
            for headers in (
                {"Host": "attacker.example"},
                {"Origin": "https://attacker.example"},
                {"Sec-Fetch-Site": "cross-site"},
            ):
                response = client.get(
                    "/",
                    headers={
                        "x-ms-client-principal": principal(),
                        **headers,
                    },
                )
                self.assertEqual(response.status_code, 403)
            self.assertEqual(client.get("/health/live").json(), {"status": "ok"})

    def test_cross_site_top_level_document_navigation_still_requires_tenant_login(self):
        navigation = {
            "Sec-Fetch-Site": "cross-site",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Dest": "document",
        }
        with TestClient(self.app(True), base_url=ORIGIN) as client:
            response = client.get(
                "/",
                headers={**navigation, "x-ms-client-principal": principal()},
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["cache-control"], "no-store")
            for identity in (None, principal("other")):
                headers = dict(navigation)
                if identity:
                    headers["x-ms-client-principal"] = identity
                self.assertEqual(client.get("/", headers=headers).status_code, 401)

    def test_cross_site_navigation_does_not_bypass_other_request_boundaries(self):
        navigation = {
            "Sec-Fetch-Site": "cross-site",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Dest": "document",
            "x-ms-client-principal": principal(),
        }
        with TestClient(self.app(True), base_url=ORIGIN) as client:
            for method, path, headers in (
                ("GET", "/api/snapshot", {}),
                ("GET", "/api/observe", {}),
                ("GET", "/app.js", {}),
                ("GET", "/style.css", {}),
                ("POST", "/", {}),
                ("GET", "/", {"Sec-Fetch-Mode": "cors"}),
                ("GET", "/", {"Sec-Fetch-Dest": "iframe"}),
                ("GET", "/", {"Host": "attacker.example"}),
                ("GET", "/", {"Origin": "https://attacker.example"}),
            ):
                with self.subTest(method=method, path=path, headers=headers):
                    response = client.request(
                        method, path, headers={**navigation, **headers}
                    )
                    self.assertEqual(response.status_code, 403)

    def test_preview_serves_assets_and_shares_bounded_snapshot_cache(self):
        with patch.object(
            hosted.server, "snapshot", return_value={"relay": {"enabled": False}}
        ) as read:
            with TestClient(self.app(), base_url="http://127.0.0.1:8765") as client:
                self.assertEqual(client.get("/").status_code, 200)
                self.assertEqual(client.get("/api/snapshot").status_code, 200)
                self.assertEqual(client.get("/api/snapshot").status_code, 200)
                read.assert_called_once()
                self.assertEqual(
                    client.get("/api/snapshot?unexpected=1").status_code, 400
                )
                for path in ("runs", "publication-runs"):
                    self.assertEqual(client.get(f"/api/{path}?page=2").status_code, 404)
                self.assertEqual(
                    client.get("/api/observe?trace_id=" + "a" * 32).status_code, 400
                )
                self.assertEqual(client.get("/missing").status_code, 404)
                self.assertEqual(client.get("/api/observe?window=all").status_code, 400)
                self.assertEqual(
                    client.get("/api/observe?url=https://other").status_code, 400
                )
                self.assertEqual(
                    client.get("/api/observe?source=logs").status_code, 400
                )
                self.assertEqual(
                    client.get(
                        "/api/observe?source=metrics&source=metrics"
                    ).status_code,
                    400,
                )
                self.assertEqual(
                    client.get("/api/observe?source=metrics&trace_id=abc").status_code,
                    400,
                )
                self.assertEqual(
                    client.get("/api/observe?source=metrics").status_code, 200
                )
                response = client.get("/api/observe")
                self.assertEqual(response.status_code, 200)
                self.assertFalse(response.json()["enabled"])
                self.assertNotIn("logs", response.json()["sources"])

    def test_concurrent_github_reads_share_one_bounded_cache(self):
        github = hosted.server.GitHub()
        both_fetching = threading.Barrier(2, timeout=5)

        def respond(*args, **kwargs):
            both_fetching.wait()
            response = BytesIO(b"[]")
            response.headers = {}
            return response

        with (
            patch.object(github.opener, "open", side_effect=respond),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            for paths in (("/issues", "/pulls"), ("/issues", "/issues")):
                with self.subTest(paths=paths):
                    github.cache.clear()
                    github.cache.update((f"/old/{i}", {}) for i in range(512))
                    reader = copy.copy(github)
                    first = pool.submit(github.get, paths[0])
                    second = pool.submit(reader.get, paths[1])
                    self.assertEqual(first.result()["data"], [])
                    self.assertEqual(second.result()["data"], [])
                    self.assertEqual(len(github.cache), 512)
                    self.assertTrue(set(paths).issubset(github.cache))
                    self.assertIn(f"/old/{len(set(paths))}", github.cache)

    def test_snapshot_deadline_is_local_to_its_reader(self):
        github = hosted.server.GitHub()

        def snapshot(reader):
            self.assertIsNotNone(reader.deadline)
            self.assertIsNone(github.deadline)
            self.assertIs(reader.cache, github.cache)
            self.assertIs(reader._cache_lock, github._cache_lock)
            return {}

        with (
            patch.object(hosted.server, "GitHub", return_value=github),
            patch.object(hosted.server, "snapshot", side_effect=snapshot),
            TestClient(self.app(), base_url="http://127.0.0.1:8765") as client,
        ):
            self.assertEqual(client.get("/api/snapshot").status_code, 200)

    def test_metrics_only_request_passes_fixed_selection_to_observe(self):
        with patch.object(
            hosted.AzureObserve,
            "read",
            return_value={"enabled": True, "window": "15m", "sources": {}},
        ) as read:
            with TestClient(self.app(), base_url="http://127.0.0.1:8765") as client:
                self.assertEqual(
                    client.get("/api/observe?window=15m&source=metrics").status_code,
                    200,
                )
            read.assert_called_once_with(window="15m")

    def test_cloud_configuration_cannot_silently_use_an_http_or_arbitrary_origin(self):
        with patch.dict(
            os.environ,
            {
                "DASHBOARD_ORIGIN": "http://factory.example.test",
                "DASHBOARD_AZURE_TENANT_ID": TENANT,
            },
            clear=True,
        ):
            with self.assertRaises(ValueError):
                hosted.create_app()

    def test_preview_ignores_ambient_cloud_and_obsolete_local_integrations(self):
        with (
            patch.dict(
                os.environ,
                {
                    "DASHBOARD_ORIGIN": ORIGIN,
                    "DASHBOARD_AZURE_TENANT_ID": TENANT,
                    "AZURE_WORKSPACE_ID": "invalid",
                    "AZURE_METRICS_ENDPOINT": "https://attacker.example",
                    "AZURE_TABLE_ENDPOINT": "https://attacker.example",
                    "DASHBOARD_AZURE_COMPONENT_GROUPS": "invalid-json",
                    "DASHBOARD_RELAY_PORT": "invalid",
                    "DASHBOARD_RELAY_HOST": "attacker.example",
                    "RELAY_TUNNEL_URL": "https://attacker.example",
                },
                clear=True,
            ),
            patch.object(
                hosted.server, "snapshot", return_value={"relay": {"enabled": False}}
            ),
            patch.object(hosted.AzureObserve, "from_environment") as observe,
            patch.object(hosted.CloudDeployments, "from_environment") as deployments,
            patch("cloud_status.CloudStatus") as status,
            TestClient(
                hosted.create_app(preview_port=8876), base_url="http://127.0.0.1:8876"
            ) as client,
        ):
            snapshot = client.get("/api/snapshot").json()
            self.assertEqual(snapshot["relay"], {"enabled": False})
            self.assertFalse(snapshot["deployments"]["enabled"])
            self.assertFalse(client.get("/api/observe").json()["enabled"])
            observe.assert_not_called()
            deployments.assert_not_called()
            status.assert_not_called()
            for headers in (
                {"Host": "127.0.0.1:8765"},
                {"Host": "testserver"},
                {"Origin": "http://localhost:8765"},
                {
                    "Sec-Fetch-Site": "cross-site",
                    "Sec-Fetch-Mode": "navigate",
                    "Sec-Fetch-Dest": "document",
                },
            ):
                self.assertEqual(client.get("/", headers=headers).status_code, 403)

    def test_cloud_relay_status_never_falls_back_to_local_settings(self):
        status = Mock()
        states = [
            {"enabled": True, "state": state} for state in ("up", "stale", "error")
        ]
        status.relay.side_effect = states
        with (
            patch.dict(
                os.environ,
                {
                    "DASHBOARD_ORIGIN": ORIGIN,
                    "DASHBOARD_AZURE_TENANT_ID": TENANT,
                    "AZURE_TABLE_ENDPOINT": "https://example.table.core.windows.net",
                    "DASHBOARD_RELAY_PORT": "8768",
                    "DASHBOARD_RELAY_HOST": "factory-relay",
                },
                clear=True,
            ),
            patch("cloud_status.CloudStatus", return_value=status),
            patch.object(hosted.server, "snapshot", return_value={}) as snapshot,
            TestClient(hosted.create_app(), base_url=ORIGIN) as client,
        ):
            for path, state in zip(
                ("/api/snapshot", "/api/snapshot", "/api/snapshot"), states
            ):
                response = client.get(
                    path, headers={"x-ms-client-principal": principal()}
                )
                self.assertEqual(response.json()["relay"], state)
            snapshot.assert_called_once()
        status.close.assert_called_once()

    def test_preview_requires_a_valid_explicit_loopback_port(self):
        for port in (0, 65536, "8876", True):
            with (
                self.subTest(port=port),
                self.assertRaises(ValueError),
            ):
                hosted.create_app(preview_port=port)


if __name__ == "__main__":
    unittest.main()
