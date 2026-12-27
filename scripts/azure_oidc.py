"""Configure component deployers only after their main-only environments exist."""

import argparse
import json
import subprocess

from azure_common import az, read_configuration
from azure_identity import assign

COMPONENTS = ("app", "dashboard", "relay")
REPOSITORY = "jplane/aw-test"


def github(method, path, body=None, allow_missing=False):
    command = [
        "gh",
        "api",
        "--method",
        method,
        f"repos/{REPOSITORY}/{path}".rstrip("/"),
    ]
    if body is not None:
        command.extend(["--input", "-"])
    result = subprocess.run(
        command,
        input=json.dumps(body) if body is not None else None,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    value = json.loads(result.stdout) if result.stdout.strip() else {}
    if result.returncode:
        if allow_missing and value.get("status") in (404, "404"):
            return None
        raise RuntimeError("GitHub deployment-environment operation failed")
    return value


def protect_environment(name):
    path = "environments/" + name
    environment = github("GET", path, allow_missing=True)
    if environment is None:
        environment = github(
            "PUT",
            path,
            {
                "deployment_branch_policy": {
                    "protected_branches": False,
                    "custom_branch_policies": True,
                },
            },
        )
    policy = environment.get("deployment_branch_policy")
    if not isinstance(policy, dict) or (
        policy.get("protected_branches") is not False
        or policy.get("custom_branch_policies") is not True
    ):
        raise ValueError(
            "Existing environment needs an explicit main-only branch policy"
        )
    branches = github("GET", path + "/deployment-branch-policies")["branch_policies"]
    if not branches:
        github(
            "POST",
            path + "/deployment-branch-policies",
            {"name": "main", "type": "branch"},
        )
        branches = github("GET", path + "/deployment-branch-policies")[
            "branch_policies"
        ]
    if (
        len(branches) != 1
        or branches[0].get("name") != "main"
        or branches[0].get("type") != "branch"
    ):
        raise ValueError("Deployment environments must permit only the main branch")


def variable(environment, name, value):
    path = f"environments/{environment}/variables"
    existing = github("GET", path + "/" + name, allow_missing=True)
    if existing is None:
        github("POST", path, {"name": name, "value": value})
    else:
        github("PATCH", path + "/" + name, {"name": name, "value": value})


def subject_prefix():
    settings = github("GET", "actions/oidc/customization/sub")
    immutable = settings.get("use_immutable_subject", False)
    if settings.get("use_default") is not True or type(immutable) is not bool:
        raise ValueError("Deployment federation requires the default GitHub subject")
    prefix = f"repo:{REPOSITORY}"
    if immutable:
        repository = github("GET", "")
        owner_id = repository.get("owner", {}).get("id")
        repository_id = repository.get("id")
        if repository.get("full_name") != REPOSITORY or any(
            type(value) is not int or value <= 0 for value in (owner_id, repository_id)
        ):
            raise ValueError("Unexpected repository identity for OIDC federation")
        owner, name = REPOSITORY.split("/")
        prefix = f"repo:{owner}@{owner_id}/{name}@{repository_id}"
    if settings.get("sub_claim_prefix", prefix) != prefix:
        raise ValueError("GitHub subject prefix differs from the fixed repository")
    return prefix


def federate(config, environment, identity):
    federation = {
        "issuer": "https://token.actions.githubusercontent.com",
        "subject": f"{subject_prefix()}:environment:{environment}",
        "audiences": ["api://AzureADTokenExchange"],
    }
    existing = az(
        "identity",
        "federated-credential",
        "list",
        "--resource-group",
        config["platformGroup"],
        "--identity-name",
        identity["name"],
    )
    if existing:
        if len(existing) != 1 or any(
            existing[0].get(key) != value for key, value in federation.items()
        ):
            raise ValueError("Existing federation differs from main-only policy")
    else:
        az(
            "identity",
            "federated-credential",
            "create",
            "--resource-group",
            config["platformGroup"],
            "--identity-name",
            identity["name"],
            "--name",
            "github-main-environment",
            "--issuer",
            federation["issuer"],
            "--subject",
            federation["subject"],
            "--audiences",
            federation["audiences"][0],
        )


def variables(config, environment, identity, activation):
    for name, value in {
        "AZURE_CLIENT_ID": identity["clientId"],
        "AZURE_TENANT_ID": config["tenantId"],
        "AZURE_SUBSCRIPTION_ID": config["subscriptionId"],
        "AZURE_CONFIGURATION": json.dumps(config, separators=(",", ":")),
    }.items():
        variable(environment, name, value)
    if (
        github(
            "GET",
            f"environments/{environment}/variables/{activation}",
            allow_missing=True,
        )
        is None
    ):
        variable(environment, activation, "false")


def configure(config):
    for component in (*COMPONENTS, "validation"):
        protect_environment(config["prefix"] + "-" + component)
    if "lineage" in config["identities"]:
        environment = config["prefix"] + "-lineage"
        identity = config["identities"]["lineage"]
        if identity["name"] != environment:
            raise ValueError("Unexpected lineage identity")
        protect_environment(environment)
        federate(config, environment, identity)
        for name, value in {
            "AZURE_CLIENT_ID": identity["clientId"],
            "AZURE_TENANT_ID": config["tenantId"],
            "AZURE_SUBSCRIPTION_ID": config["subscriptionId"],
            "LINEAGE_ENDPOINT": config["storageEndpoint"],
        }.items():
            variable(environment, name, value)
    base = f"/subscriptions/{config['subscriptionId']}/resourceGroups/"
    validation = config["identities"]["validation"]
    if validation["name"] != config["prefix"] + "-validation":
        raise ValueError("Unexpected read-only validation identity")
    for component in COMPONENTS:
        environment = config["prefix"] + "-" + component
        identity = config["identities"]["deploy-" + component]
        if identity["name"] != config["prefix"] + "-deploy-" + component:
            raise ValueError("Unexpected deployment identity")
        federate(config, environment, identity)
        principal = identity["principalId"]
        assign(principal, "Contributor", base + config["componentGroups"][component])
        assign(principal, "Container Apps Contributor", config["environmentId"])
        targets = ("api", "migration") if component == "app" else (component,)
        for target in targets:
            assign(
                principal,
                "Managed Identity Operator",
                config["identities"][target]["id"],
            )
        assign(
            principal,
            "Storage Table Data Contributor",
            config["storageAccountId"]
            + "/tableServices/default/tables/deployments"
            + component,
        )
        assign(
            config["identities"]["dashboard"]["principalId"],
            "Reader",
            base + config["componentGroups"][component],
        )
        assign(
            validation["principalId"],
            "Reader",
            base + config["componentGroups"][component],
        )
        assign(
            validation["principalId"],
            "Storage Table Data Reader",
            config["storageAccountId"]
            + "/tableServices/default/tables/deployments"
            + component,
        )
        assign(
            config["identities"]["dashboard"]["principalId"],
            "Storage Table Data Reader",
            config["storageAccountId"]
            + "/tableServices/default/tables/deployments"
            + component,
        )
        variables(config, environment, identity, "AZURE_DEPLOY_ENABLED")
    assign(
        validation["principalId"],
        "Storage Table Data Reader",
        config["storageAccountId"] + "/tableServices/default/tables/relaystatus",
    )
    environment = config["prefix"] + "-validation"
    federate(config, environment, validation)
    variables(config, environment, validation, "AZURE_SMOKE_ENABLED")
    print(
        json.dumps(
            {
                "configured": list(COMPONENTS),
                "automatic_deployment": "unchanged; disabled initially",
                "validation": "read-only; disabled initially",
            }
        )
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--configuration", required=True)
    args = parser.parse_args()
    configure(read_configuration(args.configuration))


if __name__ == "__main__":
    main()
