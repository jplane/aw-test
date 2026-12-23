import base64
import json
import os
import unittest
from unittest.mock import Mock, call, patch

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
            with TestClient(self.app()) as client:
                self.assertEqual(client.get("/").status_code, 200)
                self.assertEqual(client.get("/api/snapshot").status_code, 200)
                self.assertEqual(client.get("/api/snapshot").status_code, 200)
                read.assert_called_once()
                self.assertEqual(
                    client.get("/api/snapshot?unexpected=1").status_code, 400
                )
                self.assertEqual(client.get("/api/runs?page=1").status_code, 400)
                self.assertEqual(client.get("/api/runs?page=2&page=3").status_code, 400)
                self.assertEqual(client.get("/missing").status_code, 404)
                self.assertEqual(client.get("/api/observe?window=all").status_code, 400)
                self.assertEqual(
                    client.get("/api/observe?url=https://other").status_code, 400
                )
                response = client.get("/api/observe")
                self.assertEqual(response.status_code, 200)
                self.assertFalse(response.json()["enabled"])
                self.assertEqual(response.json()["relay"], {"enabled": False})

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

    def test_transitional_local_relay_refreshes_independently_of_github_cache(self):
        states = [
            {"enabled": True, "state": state} for state in ("up", "down", "error")
        ]
        tunnel = "https://example.devtunnels.ms"
        with (
            patch.dict(
                os.environ,
                {
                    "DASHBOARD_RELAY_PORT": "8768",
                    "DASHBOARD_RELAY_HOST": "factory-relay",
                    "RELAY_TUNNEL_URL": tunnel,
                },
                clear=True,
            ),
            patch.object(
                hosted.server, "snapshot", return_value={"relay": {"enabled": False}}
            ) as snapshot,
            patch.object(hosted, "read_relay_status", side_effect=states) as relay,
            TestClient(hosted.create_app()) as client,
        ):
            for path, state in zip(
                ("/api/snapshot", "/api/snapshot", "/api/observe"), states
            ):
                self.assertEqual(client.get(path).json()["relay"], state)
            snapshot.assert_called_once()
            self.assertEqual(
                relay.call_args_list, [call(8768, "factory-relay", tunnel)] * 3
            )

    def test_cloud_relay_status_never_falls_back_to_local_settings(self):
        status = Mock()
        status.relay.return_value = {"enabled": True, "state": "stale"}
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
            patch.object(hosted.server, "snapshot", return_value={}),
            patch.object(hosted, "read_relay_status") as relay,
            TestClient(hosted.create_app(), base_url=ORIGIN) as client,
        ):
            for path in ("/api/snapshot", "/api/observe"):
                response = client.get(
                    path, headers={"x-ms-client-principal": principal()}
                )
                self.assertEqual(response.json()["relay"], status.relay.return_value)
            relay.assert_not_called()
        status.close.assert_called_once()

    def test_local_relay_configuration_cannot_target_arbitrary_hosts_or_ports(self):
        for environment in (
            {"DASHBOARD_RELAY_PORT": "0"},
            {"DASHBOARD_RELAY_PORT": "65536"},
            {"DASHBOARD_RELAY_PORT": "invalid"},
            {
                "DASHBOARD_RELAY_PORT": "8768",
                "DASHBOARD_RELAY_HOST": "attacker.example",
            },
        ):
            with (
                self.subTest(environment=environment),
                patch.dict(os.environ, environment, clear=True),
                self.assertRaises(ValueError),
            ):
                hosted.create_app()


if __name__ == "__main__":
    unittest.main()
