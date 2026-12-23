import copy
import json
import unittest

from azure.core.exceptions import (
    HttpResponseError,
    ResourceExistsError,
    ResourceNotFoundError,
)
from queue_errors import DeliveryConflict, QueueFull, StorageError
from table_queue import LEASE_SECONDS, TableQueue


class Entity(dict):
    def __init__(self, value, version):
        super().__init__(value)
        self.metadata = {"etag": str(version)}


class MemoryTable:
    def __init__(self):
        self.rows = {}
        self.version = 0

    def create_entity(self, entity):
        key = entity["RowKey"]
        if key in self.rows:
            raise ResourceExistsError()
        self.version += 1
        self.rows[key] = Entity(entity, self.version)

    def get_entity(self, partition, key):
        if key not in self.rows:
            raise ResourceNotFoundError()
        return copy.deepcopy(self.rows[key])

    def submit_transaction(self, operations):
        original = copy.deepcopy(self.rows)
        try:
            for operation in operations:
                action, entity, *options = operation
                key = entity["RowKey"]
                if action == "create":
                    self.create_entity(entity)
                elif action == "delete":
                    if key not in self.rows:
                        error = ResourceNotFoundError()
                        error.status_code = 404
                        raise error
                    del self.rows[key]
                else:
                    if self.rows[key].metadata["etag"] != options[0]["etag"]:
                        error = HttpResponseError()
                        error.status_code = 412
                        raise error
                    self.version += 1
                    self.rows[key] = Entity(entity, self.version)
        except Exception:
            self.rows = original
            raise

    def query_entities(self, query, **kwargs):
        rows = [
            copy.deepcopy(value)
            for key, value in self.rows.items()
            if key.startswith("delivery:")
        ]
        if "status eq 'accepted'" in query:
            return [row for row in rows if row["status"] == "accepted"]
        if "status eq 'queued'" in query:
            return [
                row
                for row in rows
                if row["status"] in ("queued", "retrying", "dispatching")
            ]
        return rows

    def upsert_entity(self, entity, **kwargs):
        self.rows[entity["RowKey"]] = dict(entity)


class TableQueueTests(unittest.TestCase):
    def setUp(self):
        self.client = MemoryTable()
        self.status = MemoryTable()
        self.queue = TableQueue(self.client, self.status, capacity=2, history=2)

    def enqueue(self, name="first", digest=None):
        return self.queue.enqueue(name, digest or name, 12, "submitted", "a" * 40)

    def test_duplicates_conflicts_and_capacity(self):
        self.assertEqual(self.enqueue(), "queued")
        self.assertEqual(self.enqueue(), "duplicate")
        self.assertEqual(self.enqueue("another-id", "first"), "duplicate")
        with self.assertRaises(DeliveryConflict):
            self.enqueue("first", "different")
        self.enqueue("second")
        with self.assertRaises(QueueFull):
            self.enqueue("third")
        self.assertEqual(self.queue.status(True)["counts"]["queued"], 2)

    def test_overlapping_workers_cannot_reclaim_live_or_complete_stale_claim(self):
        self.enqueue()
        first = self.queue.claim(now=100)
        other = TableQueue(self.client, self.status, capacity=2, history=2)
        other.recover()
        self.assertIsNone(other.claim(now=101))
        recovered = other.claim(now=100 + LEASE_SECONDS + 1)
        self.assertNotEqual(first["claim"], recovered["claim"])
        with self.assertRaises(StorageError):
            self.queue.finish("first", "accepted", claim=first["claim"])
        other.finish("first", "accepted", claim=recovered["claim"])
        self.assertEqual(other.status(True)["counts"]["accepted"], 1)

    def test_retry_and_completed_retention_preserve_bounded_counts(self):
        self.enqueue()
        row = self.queue.claim()
        self.queue.finish("first", "failed", error="denied", claim=row["claim"])
        self.queue.retry("first")
        row = self.queue.claim()
        self.assertEqual(row["attempts"], 1)
        self.queue.finish("first", "accepted", claim=row["claim"])
        for name in ("second", "third"):
            self.enqueue(name)
            row = self.queue.claim()
            self.queue.finish(name, "accepted", claim=row["claim"])
        self.enqueue("fourth")
        self.assertIsNone(self.queue._get("delivery:first"))
        self.assertIsNone(self.queue._get("digest:first"))
        self.assertEqual(self.queue.status(True)["counts"]["accepted"], 2)

    def test_lost_transaction_does_not_leave_dedup_index_or_capacity_change(self):
        original = self.client.submit_transaction
        calls = 0

        def race(operations):
            nonlocal calls
            calls += 1
            if calls == 1:
                error = HttpResponseError()
                error.status_code = 412
                raise error
            return original(operations)

        self.client.submit_transaction = race
        self.assertEqual(self.enqueue(), "queued")
        self.assertEqual(self.queue.status(True)["counts"]["queued"], 1)
        self.assertEqual(
            len([key for key in self.client.rows if key.startswith("digest:")]), 1
        )

    def test_concurrent_pruning_retries_without_losing_either_new_delivery(self):
        for name in ("first", "second", "third"):
            self.enqueue(name)
            row = self.queue.claim()
            self.queue.finish(name, "accepted", claim=row["claim"])
        other = TableQueue(self.client, self.status, capacity=2, history=2)
        submit = self.client.submit_transaction
        raced = False

        def concurrent_prune(operations):
            nonlocal raced
            if not raced:
                raced = True
                self.assertEqual(
                    other.enqueue("winner", "winner", 12, "submitted", "a" * 40),
                    "queued",
                )
            return submit(operations)

        self.client.submit_transaction = concurrent_prune
        self.assertEqual(self.enqueue("incoming"), "queued")
        for name in ("winner", "incoming"):
            row = self.queue._get("delivery:" + name)
            self.assertEqual(row["status"], "queued")
            self.assertEqual(self.queue._get("digest:" + name)["id"], name)
        counts = self.queue.status(True)["counts"]
        self.assertEqual(counts["queued"], 2)
        self.assertEqual(counts["accepted"], 2)
        self.assertIsNone(self.queue._get("delivery:first"))
        self.assertIsNone(self.queue._get("digest:first"))

    def test_status_projection_excludes_dispatch_payload_and_claim_data(self):
        self.enqueue()
        self.queue.publish_status(True)
        snapshot = self.status.rows["current"]
        payload = json.loads(snapshot["payload"])
        self.assertTrue(payload["running"])
        self.assertEqual(payload["counts"]["queued"], 1)
        for key in ("digest", "head_sha", "claim", "webhook_secret", "dispatch_token"):
            self.assertNotIn(key, snapshot["payload"])

    def test_storage_errors_fail_closed(self):
        def fail(*args):
            raise HttpResponseError()

        self.client.get_entity = fail
        with self.assertRaises(StorageError):
            self.enqueue()


if __name__ == "__main__":
    unittest.main()
