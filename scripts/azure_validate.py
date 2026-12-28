"""Run isolated cloud validation without changing app releases or the webhook."""

import argparse
import json
import time
import uuid
from pathlib import Path
from urllib.parse import urlencode

from azure_common import (
    az,
    delete_job,
    deploy_template,
    read_configuration,
    rest,
    write_configuration,
)
from release_evidence import publication

ROOT = Path(__file__).resolve().parents[1]


def wait_execution(group, job, execution, timeout=240):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = az(
            "containerapp",
            "job",
            "execution",
            "show",
            "--resource-group",
            group,
            "--name",
            job,
            "--job-execution-name",
            execution,
        )
        status = result.get("properties", {}).get("status")
        if status == "Succeeded":
            return
        if status in ("Failed", "Stopped", "Degraded"):
            raise RuntimeError(f"Azure Job did not succeed: {status}")
        time.sleep(5)
    raise TimeoutError("Azure Job exceeded its validation deadline")


def verify_ingestion(config, validation_id, timeout=600):
    validation_id = str(uuid.UUID(validation_id))
    selector = (
        '{__name__="http.server.request.duration",'
        '"service.name"="aw-test-validation",'
        f'"service.instance.id"="{validation_id}",'
        '"deployment.environment.name"="development"}'
    )
    query = (
        "let spans = OTelSpans | where TimeGenerated > ago(1h)"
        f" | where ServiceInstanceId == '{validation_id}' | project TraceId, SpanId;"
        " let logs = OTelLogs | where TimeGenerated > ago(1h)"
        f" | where ServiceInstanceId == '{validation_id}' | project TraceId, SpanId;"
        " union (spans | summarize Records=count() | extend Signal='traces'),"
        " (logs | summarize Records=count() | extend Signal='logs'),"
        " (logs | join kind=inner spans on TraceId, SpanId"
        " | summarize Records=count() | extend Signal='correlated')"
        " | project Signal, Records"
    )
    metric = f"sum(histogram_count(sum_over_time({selector}[1h])))"
    deadline = time.monotonic() + timeout
    while True:
        rows = rest(
            "POST",
            f"https://api.loganalytics.azure.com/v1/workspaces/{config['workspaceId']}/query",
            {"query": query},
            resource="https://api.loganalytics.io",
        )
        if rows.get("error"):
            raise RuntimeError("Azure returned partial signal verification results")
        counts = dict(rows["tables"][0]["rows"])
        metrics = rest(
            "GET",
            config["metricsEndpoint"].rstrip("/")
            + "/api/v1/query?"
            + urlencode({"query": metric}),
            resource="https://prometheus.monitor.azure.com",
        )
        series = metrics.get("data", {}).get("result", [])
        count = float(series[0]["value"][1]) if len(series) == 1 else None
        if counts == {"traces": 30, "logs": 30, "correlated": 30} and count == 30:
            return {**counts, "metric_requests": 30}
        if time.monotonic() >= deadline:
            raise TimeoutError(
                "Native signal ingestion did not satisfy the all-signal gate"
            )
        print("Waiting for native signal indexing; cutover remains blocked", flush=True)
        time.sleep(15)


def telemetry(config, run_id, evidence_file=None):
    release = publication(run_id)
    validation_id = str(uuid.uuid4())
    group = config["platformGroup"]
    job = config["prefix"] + "-telemetry-validation"
    try:
        deploy_template(
            group,
            "telemetry-contract",
            ROOT / "infra/azure/validation-job.bicep",
            {
                "configuration": config,
                "image": release["images"]["app-backend"],
                "runId": validation_id,
            },
        )
        result = az("containerapp", "job", "start", "-g", group, "-n", job)
        wait_execution(group, job, result["name"])
        counts = verify_ingestion(config, validation_id)
        evidence = {
            "job": job,
            "execution": result["name"],
            "state": "Succeeded",
            "service": "aw-test-validation",
            "image_source_sha": release["source_sha"],
            "validation_id": validation_id,
            "ingestion_verified": True,
            "counts": counts,
        }
    finally:
        delete_job(group, job)
    evidence["cleanup_verified"] = True
    if evidence_file:
        write_configuration(evidence_file, evidence)
    print(json.dumps(evidence))


def verify_table(table):
    from azure.core import MatchConditions
    from azure.core.exceptions import AzureError

    table.create_entity({"PartitionKey": "contract", "RowKey": "one", "value": 1})
    row = table.get_entity("contract", "one")
    etag = row.metadata["etag"]
    table.update_entity(
        {"PartitionKey": "contract", "RowKey": "one", "value": 2},
        etag=etag,
        match_condition=MatchConditions.IfNotModified,
    )
    try:
        table.update_entity(
            {"PartitionKey": "contract", "RowKey": "one", "value": 3},
            etag=etag,
            match_condition=MatchConditions.IfNotModified,
        )
    except AzureError as error:
        if getattr(error, "status_code", None) != 412:
            raise
    else:
        raise ValueError("A stale Table update unexpectedly succeeded")
    if table.get_entity("contract", "one")["value"] != 2:
        raise ValueError("Conditional Table update was not preserved")


def table_contract(config):
    from azure.core.exceptions import AzureError
    from azure.data.tables import TableServiceClient
    from azure.identity import AzureCliCredential

    principal = az("ad", "signed-in-user", "show")["id"]
    names = ["awtestvalidation" + uuid.uuid4().hex[:12]]
    scopes = []
    roles = []
    try:
        for name in names:
            scope = config["storageAccountId"] + "/tableServices/default/tables/" + name
            rest(
                "PUT",
                "https://management.azure.com" + scope + "?api-version=2023-05-01",
                {},
            )
            scopes.append(scope)
            role = (
                scope
                + "/providers/Microsoft.Authorization/roleAssignments/"
                + str(uuid.uuid5(uuid.NAMESPACE_URL, scope + principal))
            )
            rest(
                "PUT",
                "https://management.azure.com" + role + "?api-version=2022-04-01",
                {
                    "properties": {
                        "roleDefinitionId": (
                            f"/subscriptions/{config['subscriptionId']}/providers/"
                            "Microsoft.Authorization/roleDefinitions/0a9a7e1f-b9d0-4cc4-a60d-0319b160aaa3"
                        ),
                        "principalId": principal,
                        "principalType": "User",
                    },
                },
            )
            roles.append(role)
        with (
            AzureCliCredential(tenant_id=config["tenantId"]) as credential,
            TableServiceClient(
                config["storageEndpoint"],
                credential=credential,
                retry_total=0,
                connection_timeout=5,
                read_timeout=5,
            ) as service,
        ):
            deadline = time.monotonic() + 180
            for name in names:
                while True:
                    try:
                        list(service.get_table_client(name).list_entities())
                        break
                    except AzureError:
                        if time.monotonic() >= deadline:
                            raise RuntimeError(
                                "Disposable Table role propagation timed out"
                            ) from None
                        time.sleep(10)
            verify_table(service.get_table_client(names[0]))
    finally:
        failures = []
        for scope, version in [(role, "2022-04-01") for role in reversed(roles)] + [
            (scope, "2023-05-01") for scope in reversed(scopes)
        ]:
            try:
                rest(
                    "DELETE",
                    "https://management.azure.com" + scope + "?api-version=" + version,
                )
            except RuntimeError:
                failures.append(scope)
        if failures:
            raise RuntimeError(
                "Disposable Azure resources need cleanup: " + ", ".join(failures)
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("telemetry", "tables"))
    parser.add_argument("--configuration", required=True)
    parser.add_argument("--publication-run", type=int)
    parser.add_argument("--evidence-file")
    args = parser.parse_args()
    config = read_configuration(args.configuration)
    if args.operation == "telemetry":
        telemetry(config, args.publication_run, args.evidence_file)
    else:
        table_contract(config)


if __name__ == "__main__":
    main()
