"""Opt-in Azure service contract, restricted to operator-created disposable tables."""

import os
import re
import unittest
from concurrent.futures import ThreadPoolExecutor

from azure.data.tables import TableServiceClient
from azure.identity import AzureCliCredential
from queue_errors import DeliveryConflict, QueueFull, StorageError
from table_queue import LEASE_SECONDS, TableQueue


@unittest.skipUnless(
    os.getenv("AW_TEST_TABLE_CONTRACT_ENDPOINT"),
    "Set explicit disposable Azure Table contract resources to opt in",
)
class AzureTableContractTests(unittest.TestCase):
    def test_transactions_concurrent_claims_and_fencing(self):
        endpoint = os.environ["AW_TEST_TABLE_CONTRACT_ENDPOINT"]
        delivery_name = os.environ["AW_TEST_TABLE_CONTRACT_DELIVERIES"]
        status_name = os.environ["AW_TEST_TABLE_CONTRACT_STATUS"]
        if not re.fullmatch(
            r"https://[a-z0-9]+\.table\.core\.windows\.net/?", endpoint
        ):
            self.fail("Contract endpoint must be Azure Table Storage")
        for name in (delivery_name, status_name):
            if not re.fullmatch(r"awtestvalidation[a-f0-9]{12}", name):
                self.fail("Contract tests require explicitly disposable table names")
        self.assertNotEqual(delivery_name, status_name)
        with (
            AzureCliCredential() as credential,
            TableServiceClient(
                endpoint, credential=credential, retry_total=1
            ) as service,
        ):
            deliveries = service.get_table_client(delivery_name)
            status = service.get_table_client(status_name)
            self.assertEqual(list(deliveries.list_entities()), [])
            queue = TableQueue(deliveries, status, capacity=2, history=2)
            self.assertEqual(
                queue.enqueue("first", "a" * 64, 1, "submitted", "b" * 40), "queued"
            )
            with self.assertRaises(DeliveryConflict):
                queue.enqueue("first", "c" * 64, 1, "submitted", "b" * 40)
            self.assertEqual(
                queue.enqueue("alias", "a" * 64, 1, "submitted", "b" * 40), "duplicate"
            )
            with ThreadPoolExecutor(max_workers=2) as workers:
                claims = list(workers.map(lambda _: queue.claim(now=100), range(2)))
            active = [claim for claim in claims if claim]
            self.assertEqual(len(active), 1)
            reclaimed = queue.claim(now=100 + LEASE_SECONDS + 1)
            with self.assertRaises(StorageError):
                queue.finish("first", "accepted", claim=active[0]["claim"])
            queue.finish("first", "accepted", claim=reclaimed["claim"])
            queue.enqueue("second", "d" * 64, 1, "submitted", "b" * 40)
            queue.enqueue("third", "e" * 64, 1, "submitted", "b" * 40)
            with self.assertRaises(QueueFull):
                queue.enqueue("fourth", "f" * 64, 1, "submitted", "b" * 40)
            self.assertIsNone(queue._get("digest:" + "f" * 64))
            counts = queue.status(True)["counts"]
            self.assertEqual(counts["accepted"], 1)
            self.assertEqual(counts["queued"], 2)
            queue.publish_status(True)
            self.assertTrue(status.get_entity("relay", "current")["payload"])


if __name__ == "__main__":
    unittest.main()
