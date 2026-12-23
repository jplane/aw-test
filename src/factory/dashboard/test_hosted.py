import base64
import json
import os
import unittest
from unittest.mock import patch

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


if __name__ == "__main__":
    unittest.main()
