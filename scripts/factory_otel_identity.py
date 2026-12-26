"""Configure the main-only GH-AW Azure Monitor telemetry identity."""

import argparse
import re
from urllib.parse import urlsplit

from azure_common import read_configuration
from azure_oidc import federate, github, protect_environment


def endpoint(value, stream, signal):
    if not isinstance(value, str):
        raise ValueError("Missing Azure Monitor ingestion endpoint")
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or not parsed.hostname.endswith(".ingest.monitor.azure.com")
        or parsed.port is not None
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or not re.fullmatch(
            rf"/datacollectionRules/dcr-[a-f0-9]+/streams/{stream}/otlp/v1/{signal}",
            parsed.path,
        )
    ):
        raise ValueError("Unexpected Azure Monitor ingestion endpoint")
    return value


def repository_variable(name, value):
    path = "actions/variables"
    if github("GET", f"{path}/{name}", allow_missing=True) is None:
        github("POST", path, {"name": name, "value": value})
    else:
        github("PATCH", f"{path}/{name}", {"name": name, "value": value})


def configure(config):
    environment = f"{config['prefix']}-otel"
    identity = config["identities"]["otel"]
    if identity["name"] != environment:
        raise ValueError("Unexpected factory telemetry identity")
    collector = config["collector"]
    traces = endpoint(collector["tracesEndpoint"], "Microsoft-OTLP-Traces", "traces")
    metrics = endpoint(collector["metricsEndpoint"], "Custom-Metrics-Otel", "metrics")
    if urlsplit(traces).path.split("/")[2] != urlsplit(metrics).path.split("/")[2]:
        raise ValueError("Telemetry endpoints must use the same data collection rule")
    protect_environment(environment)
    federate(config, environment, identity)
    for key, value in {
        "FACTORY_OTEL_CLIENT_ID": identity["clientId"],
        "FACTORY_OTEL_TENANT_ID": config["tenantId"],
        "FACTORY_OTLP_TRACES_ENDPOINT": traces,
        "FACTORY_OTLP_METRICS_ENDPOINT": metrics,
    }.items():
        repository_variable(key, value)
    print("Configured main-only factory telemetry identity.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--configuration", required=True)
    args = parser.parse_args()
    configure(read_configuration(args.configuration))


if __name__ == "__main__":
    main()
