"""Durable, bounded delivery state with atomic same-partition updates."""

import json
import time
import uuid

from azure.core import MatchConditions
from azure.core.exceptions import AzureError, ResourceExistsError, ResourceNotFoundError
from queue_errors import DeliveryConflict, QueueFull, StorageError

PARTITION = "relay"
STATES = ("queued", "dispatching", "retrying", "failed", "accepted")
LEASE_SECONDS = 120


class TableQueue:
    def __init__(self, client, status_client, capacity=1000, history=2000):
        self.client = client
        self.status_client = status_client
        self.capacity = capacity
        self.history = history
        entity = {
            "PartitionKey": PARTITION,
            "RowKey": "meta",
            "sequence": 0,
            "recent": "[]",
            "duplicates": 0,
            "ignored_bots": 0,
            **dict.fromkeys(STATES, 0),
        }
        try:
            client.create_entity(entity)
        except ResourceExistsError:
            pass
        except AzureError as error:
            raise StorageError("Delivery store initialization failed") from error

    def _get(self, key):
        try:
            return self.client.get_entity(PARTITION, key)
        except ResourceNotFoundError:
            return None
        except AzureError as error:
            raise StorageError("Delivery store read failed") from error

    @staticmethod
    def _update(entity):
        return (
            "update",
            dict(entity),
            {
                "mode": "replace",
                "etag": entity.metadata["etag"],
                "match_condition": MatchConditions.IfNotModified,
            },
        )

    def _commit(self, operations):
        try:
            self.client.submit_transaction(operations)
            return True
        except AzureError as error:
            if getattr(error, "status_code", None) in (409, 412):
                return False
            raise StorageError("Delivery store transaction failed") from error

    def _deliveries(self, condition=""):
        query = (
            "PartitionKey eq 'relay' and RowKey ge 'delivery:' "
            "and RowKey lt 'delivery;'"
        )
        if condition:
            query += " and (" + condition + ")"
        try:
            entities = []
            for entity in self.client.query_entities(query, results_per_page=100):
                entities.append(entity)
                if len(entities) > self.capacity + self.history + 1:
                    raise StorageError("Delivery store exceeds its configured bound")
            return entities
        except AzureError as error:
            raise StorageError("Delivery store query failed") from error

    def _increment(self, name):
        for _ in range(8):
            meta = self._get("meta")
            meta[name] += 1
            if self._commit([self._update(meta)]):
                return
        raise StorageError("Delivery store contention")

    def ignored_bot(self):
        self._increment("ignored_bots")

    def enqueue(self, delivery, digest, number, action, head):
        for _ in range(8):
            meta = self._get("meta")
            existing = self._get("delivery:" + delivery)
            if existing and existing["digest"] != digest:
                raise DeliveryConflict
            if existing or self._get("digest:" + digest):
                meta["duplicates"] += 1
                if self._commit([self._update(meta)]):
                    return "duplicate"
                continue
            if (
                sum(meta[state] for state in STATES if state != "accepted")
                >= self.capacity
            ):
                raise QueueFull
            operations = []
            if meta["accepted"] > self.history:
                accepted = self._deliveries("status eq 'accepted'")
                if accepted:
                    oldest = min(accepted, key=lambda entity: entity["sequence"])
                    operations.extend(
                        [
                            (
                                "delete",
                                {"PartitionKey": PARTITION, "RowKey": oldest["RowKey"]},
                            ),
                            (
                                "delete",
                                {
                                    "PartitionKey": PARTITION,
                                    "RowKey": "digest:" + oldest["digest"],
                                },
                            ),
                        ]
                    )
                    meta["accepted"] -= 1
            meta["sequence"] += 1
            meta["queued"] += 1
            recent = json.loads(meta["recent"])
            meta["recent"] = json.dumps(([delivery] + recent)[:20])
            operations.extend(
                [
                    (
                        "create",
                        {
                            "PartitionKey": PARTITION,
                            "RowKey": "delivery:" + delivery,
                            "id": delivery,
                            "digest": digest,
                            "pull_number": number,
                            "action": action,
                            "head_sha": head,
                            "status": "queued",
                            "attempts": 0,
                            "next_attempt": 0.0,
                            "lease_until": 0.0,
                            "received_at": time.time(),
                            "sequence": meta["sequence"],
                            "claim": "",
                            "error_code": "",
                            "run_id": "",
                        },
                    ),
                    (
                        "create",
                        {
                            "PartitionKey": PARTITION,
                            "RowKey": "digest:" + digest,
                            "id": delivery,
                        },
                    ),
                ]
            )
            # Check the ETag before pruning rows another writer may have removed.
            if self._commit([self._update(meta), *operations]):
                return "queued"
        raise StorageError("Delivery store contention")

    def recover(self):
        # Expired claims are recovered conditionally by claim(), never globally.
        return None

    def claim(self, now=None):
        now = time.time() if now is None else now
        candidates = self._deliveries(
            "status eq 'queued' or status eq 'retrying' or status eq 'dispatching'"
        )
        candidates.sort(key=lambda entity: entity["sequence"])
        for candidate in candidates:
            for _ in range(8):
                meta = self._get("meta")
                row = self._get(candidate["RowKey"])
                if row is None:
                    break
                old = row["status"]
                if old not in ("queued", "retrying", "dispatching"):
                    break
                if (old == "dispatching" and row["lease_until"] > now) or row[
                    "next_attempt"
                ] > now:
                    break
                meta[old] -= 1
                meta["dispatching"] += 1
                row.update(
                    status="dispatching",
                    attempts=row["attempts"] + 1,
                    claim=str(uuid.uuid4()),
                    lease_until=now + LEASE_SECONDS,
                )
                if self._commit([self._update(row), self._update(meta)]):
                    return dict(row)
        return None

    def finish(self, delivery, status, run_id=None, error=None, delay=0, claim=None):
        if status not in ("accepted", "retrying", "failed"):
            raise ValueError("Invalid completion state")
        for _ in range(8):
            meta = self._get("meta")
            row = self._get("delivery:" + delivery)
            if not row or row["status"] != "dispatching" or row["claim"] != claim:
                raise StorageError("Delivery claim is no longer owned")
            meta["dispatching"] -= 1
            meta[status] += 1
            row.update(
                status=status,
                run_id=str(run_id or ""),
                error_code=error or "",
                next_attempt=time.time() + delay,
                lease_until=0.0,
            )
            if self._commit([self._update(row), self._update(meta)]):
                return
        raise StorageError("Delivery store contention")

    def retry(self, delivery):
        for _ in range(8):
            meta = self._get("meta")
            row = self._get("delivery:" + delivery)
            if not row or row["status"] != "failed":
                raise ValueError("No failed delivery with that ID")
            meta["failed"] -= 1
            meta["queued"] += 1
            row.update(status="queued", attempts=0, error_code="", next_attempt=0.0)
            if self._commit([self._update(row), self._update(meta)]):
                return
        raise StorageError("Delivery store contention")

    def status(self, running):
        meta = self._get("meta")
        events = []
        for delivery in json.loads(meta["recent"]):
            row = self._get("delivery:" + delivery)
            if row:
                events.append(
                    {
                        key: row.get(key) or None
                        for key in (
                            "id",
                            "pull_number",
                            "status",
                            "attempts",
                            "run_id",
                            "error_code",
                        )
                    }
                )
        return {
            "running": running,
            "counts": {name: meta[name] for name in STATES},
            "events": events,
            "ignored_bots": meta["ignored_bots"],
            "duplicates": meta["duplicates"],
        }

    def publish_status(self, running):
        snapshot = {
            "PartitionKey": PARTITION,
            "RowKey": "current",
            "checked_at": time.time(),
            "payload": json.dumps(self.status(running)),
        }
        try:
            self.status_client.upsert_entity(snapshot, mode="replace")
        except AzureError as error:
            raise StorageError("Status publication failed") from error
