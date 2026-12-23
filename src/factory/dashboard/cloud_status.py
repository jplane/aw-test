"""Read-only projections from the factory's durable Azure state."""

import json
import re
import time

from azure.core.exceptions import AzureError
from azure.data.tables import TableServiceClient
from azure.identity import ManagedIdentityCredential

STATES = ("queued", "dispatching", "retrying", "failed", "accepted")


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
                    "state": "unknown",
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

    def close(self):
        self.service.close()
        self.credential.close()
