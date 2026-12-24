"""Configure the separate, main-only read identity used by Learn."""

import argparse
import json

from azure_common import read_configuration
from azure_identity import assign
from azure_oidc import federate, protect_environment, variable


def configure(config):
    prefix = config["prefix"]
    identity = config["identities"]["learn"]
    environment = f"{prefix}-learn"
    if identity["name"] != environment:
        raise ValueError("Unexpected Learn identity")
    group = config["componentGroups"]["app"]
    if group != f"{prefix}-app":
        raise ValueError("Unexpected application resource group")
    protect_environment(environment)
    federate(config, environment, identity)
    scope = f"/subscriptions/{config['subscriptionId']}/resourceGroups/{group}"
    assign(identity["principalId"], "Reader", scope)
    for key, value in {
        "AZURE_CLIENT_ID": identity["clientId"],
        "AZURE_TENANT_ID": config["tenantId"],
        "AZURE_SUBSCRIPTION_ID": config["subscriptionId"],
        "AZURE_RESOURCE_PREFIX": prefix,
        "AZURE_METRICS_ENDPOINT": config["metricsEndpoint"],
    }.items():
        variable(environment, key, value)
    print(json.dumps({"configured": environment, "activation": "unchanged"}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--configuration", required=True)
    args = parser.parse_args()
    configure(read_configuration(args.configuration))


if __name__ == "__main__":
    main()
