"""Read-only projections from the factory's durable Azure state."""

import json
import math
import re
import time
from collections import deque

from azure.core.exceptions import AzureError, ResourceNotFoundError
from azure.data.tables import TableServiceClient
from azure.identity import ManagedIdentityCredential

COMPONENTS = ("app", "dashboard")
EVENT_LIMIT = 1000


def receipt(row, component):
    if row.get("schema") != 2:
        return None
    value = json.loads(row["receipt"])
    source = value["source_sha"]
    targets = {"backend", "frontend"} if component == "app" else {component}
    if not re.fullmatch("[0-9a-f]{40}", source) or not re.fullmatch(
        "sha256:[0-9a-f]{64}", value["manifest_digest"]
    ):
        raise ValueError("Invalid deployment identity")
    for key in ("publication_run_id", "publication_run_attempt"):
        if type(value[key]) is not int or value[key] <= 0:
            raise ValueError("Invalid publication")
    result = {
        "component": component,
        "at": row["verified_at"],
        "sha": source,
        "publication": value["publication_run_id"],
        "attempt": value["publication_run_attempt"],
    }
    if row["RowKey"].startswith("unchanged:"):
        if not re.fullmatch("[0-9a-f]{40}", value["serving_sha"]):
            raise ValueError("Invalid serving source")
        return {**result, "unchanged": True}
    if set(value["revisions"]) != targets:
        raise ValueError("Invalid deployment targets")
    for name, rev in value["revisions"].items():
        image = ("app-" if component == "app" else "factory-") + name
        if not re.fullmatch(
            r"ghcr\.io/jplane/aw-test-" + image + r"@sha256:[a-f0-9]{64}", rev["image"]
        ) or not re.fullmatch("[a-z0-9-]{1,128}", rev["name"]):
            raise ValueError("Invalid revision")
    return result


def lineage_item(row):
    if row["schema"] != 1 or row["repo"] != "jplane/aw-test":
        raise ValueError("Unexpected lifecycle record")
    item = json.loads(row["payload"])
    if not isinstance(item, dict):
        raise ValueError("Invalid projection")
    return item


def lineage_rows(table, partition, deadline, *, before=None):
    """Iterate validated records one Table page at a time."""
    query = "PartitionKey eq @part"
    parameters = {"part": partition}
    if before is not None:
        query += " and ingested lt @before"
        parameters["before"] = before
    rows = table.query_entities(
        query_filter=query,
        parameters=parameters,
        results_per_page=250,
    )
    for row in rows:
        if time.monotonic() > deadline:
            raise TimeoutError("Lineage read budget exhausted")
        yield row, lineage_item(row)


def read_lineage(table):
    """Best-effort projection: return every row that loads within the bounds."""
    try:
        state = table.get_entity("control", "current")
    except ResourceNotFoundError:
        return {}
    result = {
        "cutover": state["cutover"],
        "checked": state["checked"],
        "partial": state["partial"],
        "issues": {},
        "runs": [],
        "merges": [],
        "pulls": {},
    }
    if state.get("security"):
        try:
            security = json.loads(state["security"])
            if not isinstance(security, dict):
                raise ValueError("Invalid security projection")
            waiting = security.get("waiting", {})
            if (
                not isinstance(waiting, dict)
                or len(waiting) > 500
                or not all(
                    re.fullmatch("[1-9][0-9]{0,9}", key) and type(at) is int
                    for key, at in waiting.items()
                )
            ):
                raise ValueError("Invalid security verification state")
            result["security"] = {
                "error": security.get("error") is True,
                "checked": security.get("checked")
                if type(security.get("checked")) is int
                else 0,
                "untracked": security.get("untracked")
                if type(security.get("untracked")) is int
                else 0,
                "waiting": waiting,
            }
        except (TypeError, ValueError):
            result["security"] = {"error": True}
    deadline = time.monotonic() + 8
    partitions = ("issues", "pulls", "merges", "runs")
    for index, partition in enumerate(partitions):
        # Azure cannot read newest first, so the time budget bounds acquisition.
        # Hold back a second for each later partition so none is starved.
        rows = deque(maxlen=5000)
        try:
            rows.extend(
                lineage_rows(table, partition, deadline - (len(partitions) - index - 1))
            )
        except (AzureError, TimeoutError, OSError):
            result["read_error"] = "Some collector history could not be loaded."
        for row, item in rows:
            if partition in ("issues", "pulls"):
                result[partition][row["RowKey"]] = item
            else:
                result[partition].append(item)
    return result


class CloudStatus:
    def __init__(self, endpoint, client_id=None):
        if not re.fullmatch(
            r"https://[a-z0-9]+\.table\.core\.windows\.net/?", endpoint
        ):
            raise ValueError("Configure an Azure Storage Table endpoint")
        self.credential = ManagedIdentityCredential(client_id=client_id)
        self.service = TableServiceClient(
            endpoint,
            credential=self.credential,
            retry_total=1,
            connection_timeout=2,
            read_timeout=2,
        )

    def lineage(self):
        try:
            return read_lineage(self.service.get_table_client("factorylineage"))
        except (AzureError, ValueError, TypeError, KeyError, OSError):
            return {"partial": True, "error": "Collector data could not be read."}

    def deployment_history(self):
        now = time.time()
        start = now - 24 * 60 * 60
        deadline = time.monotonic() + 8
        result = {"count": 0, "components": {}, "checked_at": now, "events": []}
        for component in COMPONENTS:
            try:
                if time.monotonic() >= deadline:
                    raise TimeoutError("Deployment history read budget exhausted")
                table = self.service.get_table_client("deployments" + component)
                state = json.loads(table.get_entity(component, "current")["payload"])
                if not isinstance(state, dict):
                    raise ValueError("Invalid deployment state")
                began = state.get("deployment_history_started_at")
                if (
                    isinstance(began, bool)
                    or not isinstance(began, (int, float))
                    or not math.isfinite(began)
                    or began > now
                ):
                    result["components"][component] = {
                        "error": "Recording has not started."
                    }
                    continue
                rows = table.query_entities(
                    query_filter=(
                        "PartitionKey eq @component and RowKey ge @first "
                        "and RowKey lt @last"
                    ),
                    parameters={
                        "component": component,
                        "first": f"event:{int(start * 1000):016d}:",
                        "last": f"event:{int(now * 1000) + 1:016d}:",
                    },
                    results_per_page=100,
                )
                events = []
                for event in rows:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Deployment history read budget exhausted")
                    events.append(event)
                    if len(events) > EVENT_LIMIT:
                        break
                count = 0
                verified = []
                for event in events[:EVENT_LIMIT]:
                    if not isinstance(event, dict):
                        raise ValueError("Invalid deployment event")
                    timestamp = event.get("verified_at")
                    key = event.get("RowKey")
                    if (
                        isinstance(timestamp, bool)
                        or not isinstance(timestamp, (int, float))
                        or not math.isfinite(timestamp)
                        or not isinstance(key, str)
                        or not re.fullmatch(r"event:[0-9]{16}:[0-9a-f-]{36}", key)
                        or int(key[6:22]) != int(timestamp * 1000)
                    ):
                        raise ValueError("Invalid deployment event")
                    if start <= timestamp <= now:
                        count += 1
                        verified.append(
                            receipt(event, component)
                            or {"component": component, "at": timestamp}
                        )
                result["events"].extend(verified)
                result["count"] += count
                result["components"][component] = {
                    "count": count,
                    "started_at": began,
                    "limit_reached": len(events) > EVENT_LIMIT,
                }
            except (
                AzureError,
                OSError,
                ValueError,
                TypeError,
                KeyError,
                OverflowError,
            ):
                result["components"][component] = {
                    "error": "Deployment history could not be read."
                }
        return result

    def close(self):
        self.service.close()
        self.credential.close()
