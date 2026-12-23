"""Idempotently configure single-tenant app registrations and secret references."""

import argparse
import json
import os
import re
import shlex
import uuid
from pathlib import Path

from azure_common import (
    az,
    graph,
    read_configuration,
    store_secret,
    write_configuration,
)


def registration(name):
    matches = az("ad", "app", "list", "--filter", f"displayName eq '{name}'")
    if len(matches) > 1:
        raise ValueError("Ambiguous app registration name")
    return (
        matches[0]
        if matches
        else az(
            "ad",
            "app",
            "create",
            "--display-name",
            name,
            "--sign-in-audience",
            "AzureADMyOrg",
        )
    )


def assign(principal, role, scope, kind="ServicePrincipal"):
    az(
        "role",
        "assignment",
        "create",
        "--assignee-object-id",
        principal,
        "--assignee-principal-type",
        kind,
        "--role",
        role,
        "--scope",
        scope,
    )


def secret_exists(vault, name):
    return any(
        item["name"] == name
        for item in az(
            "keyvault",
            "secret",
            "list",
            "--vault-name",
            vault,
        )
    )


def configure(config, relay_config=None, dashboard_env=None):
    prefix = config["prefix"]
    domain = config["environmentDomain"]
    api = registration(prefix + "-api")
    spa = registration(prefix + "-spa")
    dashboard = registration(prefix + "-dashboard")
    scope_id = str(
        uuid.uuid5(uuid.NAMESPACE_URL, f"api://{api['appId']}/access_as_user")
    )
    graph(
        "PATCH",
        "/applications/" + api["id"],
        {
            "identifierUris": ["api://" + api["appId"]],
            "api": {
                "requestedAccessTokenVersion": 2,
                "oauth2PermissionScopes": [
                    {
                        "id": scope_id,
                        "value": "access_as_user",
                        "type": "User",
                        "isEnabled": True,
                        "adminConsentDisplayName": "Access aw-test API",
                        "adminConsentDescription": "Access projects as the signed-in user.",
                        "userConsentDisplayName": "Access aw-test API",
                        "userConsentDescription": "Access your projects.",
                    }
                ],
            },
        },
    )
    frontend_origin = f"https://{prefix}-frontend.{domain}"
    dashboard_origin = f"https://{prefix}-dashboard.{domain}"
    graph(
        "PATCH",
        "/applications/" + spa["id"],
        {
            "spa": {"redirectUris": [frontend_origin + "/auth-popup.html"]},
            "requiredResourceAccess": [
                {
                    "resourceAppId": api["appId"],
                    "resourceAccess": [{"id": scope_id, "type": "Scope"}],
                }
            ],
        },
    )
    graph(
        "PATCH",
        "/applications/" + dashboard["id"],
        {
            "web": {
                "redirectUris": [dashboard_origin + "/.auth/login/aad/callback"],
                "implicitGrantSettings": {"enableIdTokenIssuance": True},
            },
        },
    )
    for application in (api, spa, dashboard):
        existing = az(
            "ad", "sp", "list", "--filter", f"appId eq '{application['appId']}'"
        )
        if not existing:
            az("ad", "sp", "create", "--id", application["appId"])
    vault_id = (
        f"/subscriptions/{config['subscriptionId']}/resourceGroups/"
        f"{config['platformGroup']}/providers/Microsoft.KeyVault/vaults/{config['vaultName']}"
    )
    operator = az("ad", "signed-in-user", "show")["id"]
    assign(operator, "Key Vault Secrets Officer", vault_id, kind="User")
    if not secret_exists(config["vaultName"], "dashboard-auth"):
        credential = graph(
            "POST",
            "/applications/" + dashboard["id"] + "/addPassword",
            {
                "passwordCredential": {"displayName": prefix + "-container-auth"},
            },
        )
        store_secret(config["vaultName"], "dashboard-auth", credential["secretText"])
    secrets = {}
    if relay_config:
        existing = json.loads(Path(relay_config).read_text())
        secrets["relay-webhook"] = existing["webhook_secret"]
        secrets["relay-dispatch"] = os.getenv(
            "FACTORY_RELAY_DISPATCH_TOKEN"
        ) or existing.get("dispatch_token", "")
    if os.getenv("FACTORY_RELAY_WEBHOOK_SECRET"):
        secrets["relay-webhook"] = os.environ["FACTORY_RELAY_WEBHOOK_SECRET"]
    if os.getenv("FACTORY_RELAY_DISPATCH_TOKEN"):
        secrets["relay-dispatch"] = os.environ["FACTORY_RELAY_DISPATCH_TOKEN"]
    token = os.getenv("FACTORY_DASHBOARD_GITHUB_TOKEN")
    if dashboard_env and not token:
        for line in Path(dashboard_env).read_text().splitlines():
            line = line.removeprefix("export ").strip()
            if line.startswith("FACTORY_DASHBOARD_GITHUB_TOKEN="):
                values = shlex.split(line.split("=", 1)[1], comments=True)
                if len(values) == 1 and re.fullmatch(r"[A-Za-z0-9_]+", values[0]):
                    token = values[0]
    if token and token.startswith("REPLACE_WITH_"):
        token = None
    if token:
        secrets["dashboard-github"] = token
    for name, value in secrets.items():
        if value and not secret_exists(config["vaultName"], name):
            store_secret(config["vaultName"], name, value)
    for component, names in (
        ("dashboard", ["dashboard-auth", "dashboard-github"]),
        ("relay", ["relay-webhook", "relay-dispatch"]),
    ):
        for name in names:
            assign(
                config["identities"][component]["principalId"],
                "Key Vault Secrets User",
                vault_id + "/secrets/" + name,
            )
    config["entra"] = {
        "apiClientId": api["appId"],
        "spaClientId": spa["appId"],
        "dashboardClientId": dashboard["appId"],
        "apiScope": f"api://{api['appId']}/access_as_user",
    }
    config["origins"] = {
        "frontend": frontend_origin,
        "api": f"https://{prefix}-backend.{domain}",
        "dashboard": dashboard_origin,
        "relay": f"https://{prefix}-relay.{domain}",
    }
    config["missingSecrets"] = [
        name
        for name in ("relay-webhook", "relay-dispatch", "dashboard-github")
        if not secret_exists(config["vaultName"], name)
    ]
    return config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--configuration", required=True)
    parser.add_argument("--relay-config")
    parser.add_argument("--dashboard-env")
    args = parser.parse_args()
    config = configure(
        read_configuration(args.configuration),
        args.relay_config,
        args.dashboard_env,
    )
    write_configuration(args.configuration, config)
    print(json.dumps({"configured": True, "missingSecrets": config["missingSecrets"]}))


if __name__ == "__main__":
    main()
