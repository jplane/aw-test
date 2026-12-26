"""Read-only projections from the factory's durable Azure state."""

import json
import math
import re
import time

from azure.core.exceptions import AzureError
from azure.data.tables import TableServiceClient
from azure.identity import ManagedIdentityCredential

STATES = ("queued", "dispatching", "retrying", "failed", "accepted")
COMPONENTS = ("app", "dashboard", "relay")
EVENT_LIMIT = 1000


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
        result = {"count": 0, "components": {}, "checked_at": now}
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
