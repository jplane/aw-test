"""Read-only projections from the factory's durable Azure state."""

import json
import math
import re
import time

from azure.core.exceptions import AzureError, ResourceNotFoundError
from azure.data.tables import TableServiceClient
from azure.identity import ManagedIdentityCredential

STATES = ("queued", "dispatching", "retrying", "failed", "accepted")
COMPONENTS = ("app", "dashboard", "relay")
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
    """Bound the read and never return a half-loaded merge graph as a cycle."""
    try:
        state = table.get_entity("control", "current")
    except ResourceNotFoundError:
        return {}
    partial = {
        "partial": True,
        "cutover": state["cutover"],
        "checked": state["checked"],
    }
    if state.get("writing"):
        return partial
    result = {
        "cutover": state["cutover"],
        "checked": state["checked"],
        "partial": state["partial"],
        "issues": {},
        "runs": [],
        "merges": [],
        "pulls": {},
    }
    deadline = time.monotonic() + 8
    for partition in ("issues", "pulls", "merges", "runs"):
        for index, (row, item) in enumerate(lineage_rows(table, partition, deadline)):
            if index >= 5000:
                return partial
            if partition in ("issues", "pulls"):
                result[partition][row["RowKey"]] = item
            else:
                result[partition].append(item)
    if (
        state.metadata["etag"]
        != table.get_entity("control", "current").metadata["etag"]
    ):
        return partial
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
            return {"partial": True}

    def relay(self):
        try:
            row = self.service.get_table_client("relaystatus").get_entity(
                "relay", "current"
            )
            age = time.time() - row["checked_at"]
            payload = json.loads(row["payload"])
            if not isinstance(payload, dict):
                raise ValueError("Invalid relay status")
            counts = payload.get("counts")
            if not isinstance(counts, dict) or any(
                type(counts.get(state)) is not int or counts[state] < 0
                for state in STATES
            ):
                raise ValueError("Invalid relay status")
            if not 0 <= age < 60:
                return {
                    "enabled": True,
                    "state": "stale",
                    "reason": "Relay heartbeat is stale.",
                }
            healthy = (
                payload.get("running") is True
                and not counts["failed"]
                and not counts["retrying"]
            )
            return {
                "enabled": True,
                "state": "up" if healthy else "error",
                "reason": (
                    "Relay worker responded; GitHub reviews remain authoritative."
                    if healthy
                    else "Worker stopped or deliveries need attention."
                ),
            }
        except (AzureError, ValueError, TypeError, KeyError):
            return {
                "enabled": True,
                "state": "unknown",
                "reason": "Relay status unavailable.",
            }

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
