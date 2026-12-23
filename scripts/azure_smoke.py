"""Read-only live checks; never migrate data, dispatch reviews or create Jobs."""

import argparse
import json
import math
import time
import uuid
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from azure_common import read_configuration, rest
from azure_deploy import COMPONENTS, NoRedirect, authentication, probe
from release_evidence import fetch_release


def verify_receipts(observed, states, resolve=fetch_release):
    releases = {}
    if not observed.get("enabled"):
        raise ValueError("Azure revision observation is not enabled")
    for component, names in COMPONENTS.items():
        actual = observed["components"][component]
        state = states[component]
        if (
            actual["state"] != "ready"
            or state.get("operation")
            or state.get("last_error")
        ):
            raise ValueError("Component is unready, changing or requires recovery")
        verified = state["verified"]
        digest = verified["manifest_digest"]
        if digest not in releases:
            releases[digest] = resolve(digest)
        published = releases[digest]
        if published["source_sha"] != verified["source_sha"]:
            raise ValueError("Stored release provenance does not match GHCR")
        if len(actual["revisions"]) != len(names):
            raise ValueError("Incomplete running component observation")
        for name, image_name in names.items():
            candidate = next(
                item
                for item in actual["revisions"]
                if item["application"].endswith("-" + name)
            )
            receipt = verified["revisions"][name]
            if (
                candidate["revision"] != receipt["name"]
                or candidate["source_sha"] != verified["source_sha"]
                or candidate["image"] != receipt["image"]
                or candidate["image"] != published["images"][image_name]
            ):
                raise ValueError(
                    "Traffic-selected revision differs from the verified immutable release"
                )


def verify_native(config, trace_id, timeout=600):
    trace_id = uuid.UUID(trace_id).hex
    deadline = time.monotonic() + timeout
    query = (
        "let spans = OTelSpans | where TimeGenerated > ago(30m)"
        f" | where TraceId == '{trace_id}' and ServiceName == 'enterprise-api' and Kind =~ 'Server'"
        " | where tostring(ResourceAttributes['deployment.environment.name']) == 'development'"
        " | project TraceId, SpanId, ServiceInstanceId;"
        " let logs = OTelLogs | where TimeGenerated > ago(30m)"
        f" | where TraceId == '{trace_id}' and ServiceName == 'enterprise-api'"
        " | project TraceId, SpanId;"
        " spans | join kind=inner logs on TraceId, SpanId"
        " | summarize Correlated=count(), Instance=take_any(ServiceInstanceId)"
    )
    while True:
        result = rest(
            "POST",
            f"https://api.loganalytics.azure.com/v1/workspaces/{config['workspaceId']}/query",
            {"query": query},
            resource="https://api.loganalytics.io",
        )
        if result.get("error"):
            raise ValueError("Native log/span query is partial")
        row = result["tables"][0]["rows"][0]
        if type(row[0]) is int and row[0] > 0:
            instance = str(uuid.UUID(row[1]))
            selector = (
                '{__name__="http.server.request.duration","service.name"="enterprise-api",'
                '"deployment.environment.name"="development",'
                f'"service.instance.id"="{instance}","http.route"="/api/v1/auth-mode"}}'
            )
            metrics = rest(
                "GET",
                config["metricsEndpoint"].rstrip("/")
                + "/api/v1/query?"
                + urlencode(
                    {
                        "query": f"sum(histogram_count(sum_over_time({selector}[15m])))",
                    }
                ),
                resource="https://prometheus.monitor.azure.com",
            )
            series = metrics.get("data", {}).get("result", [])
            count = float(series[0]["value"][1]) if len(series) == 1 else 0
            if (
                metrics.get("status") == "success"
                and not metrics.get("warnings")
                and math.isfinite(count)
                and count >= 1
            ):
                return {
                    "correlated": row[0],
                    "instance": instance,
                    "metric_requests_in_window": count,
                }
        if time.monotonic() >= deadline:
            raise TimeoutError(
                "Live application telemetry did not satisfy the all-signal gate"
            )
        time.sleep(15)


def run(config):
    from azure.data.tables import TableServiceClient
    from azure.identity import AzureCliCredential
    from cloud_deployments import CloudDeployments

    credential = AzureCliCredential(tenant_id=config["tenantId"], process_timeout=10)
    observed = CloudDeployments(
        config["subscriptionId"],
        config["prefix"],
        config["componentGroups"],
        credential,
    )
    service = TableServiceClient(
        config["storageEndpoint"],
        credential=credential,
        retry_total=0,
        connection_timeout=2,
        read_timeout=2,
    )
    try:
        deadline = time.monotonic() + 600
        while True:
            try:
                states = {
                    component: json.loads(
                        service.get_table_client("deployments" + component).get_entity(
                            component, "current"
                        )["payload"]
                    )
                    for component in COMPONENTS
                }
                observed.expires = 0
                actual = observed.read()
                verify_receipts(actual, states)
                break
            except (ValueError, KeyError, StopIteration):
                if time.monotonic() >= deadline:
                    raise TimeoutError("Component deployment did not settle") from None
                time.sleep(15)
        probe(config["origins"]["api"] + "/health/ready")
        probe(config["origins"]["api"] + "/api/v1/me", statuses=(401,))
        probe(config["origins"]["frontend"] + "/")
        probe(config["origins"]["dashboard"] + "/", statuses=(302, 401))
        probe(config["origins"]["relay"] + "/healthz")
        dashboard = {
            "id": f"/subscriptions/{config['subscriptionId']}/resourceGroups/{config['componentGroups']['dashboard']}"
            f"/providers/Microsoft.App/containerApps/{config['prefix']}-dashboard",
        }
        authentication(config, dashboard)
        heartbeat = service.get_table_client("relaystatus").get_entity(
            "relay", "current"
        )
        payload = json.loads(heartbeat["payload"])
        if (
            not 0 <= time.time() - heartbeat["checked_at"] < 60
            or payload.get("running") is not True
        ):
            raise ValueError("Relay heartbeat is stale or stopped")
        if any(payload["counts"][key] for key in ("failed", "retrying")):
            raise ValueError("Relay deliveries require attention")
        trace = uuid.uuid4().hex
        request = Request(
            config["origins"]["api"] + "/api/v1/auth-mode",
            headers={
                "traceparent": f"00-{trace}-{uuid.uuid4().hex[:16]}-01",
            },
        )
        with build_opener(NoRedirect()).open(request, timeout=10) as response:
            if response.status != 200 or json.loads(response.read(1024)) != {
                "auth_mode": "entra"
            }:
                raise ValueError("Live application is not in Entra mode")
        telemetry = verify_native(config, trace)
        print(
            json.dumps(
                {
                    "state": "verified",
                    "trace_id": trace,
                    "telemetry": telemetry,
                    "components": {
                        name: state["verified"]["source_sha"]
                        for name, state in states.items()
                    },
                }
            )
        )
    finally:
        service.close()
        observed.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--configuration", required=True)
    args = parser.parse_args()
    run(read_configuration(args.configuration))


if __name__ == "__main__":
    main()
