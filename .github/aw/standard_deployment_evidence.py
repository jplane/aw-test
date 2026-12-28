"""Read bounded Azure deployment receipts without modifying deployment state."""

import json
import math
import os
import re
import sys
import time

COMPONENTS = ("app", "dashboard", "relay")
LIMIT = 1000
WINDOW = 6 * 24 * 60 * 60


def read_inventories(service, merged_at, now=None):
    now = time.time() if now is None else now
    if (
        isinstance(merged_at, bool)
        or not isinstance(merged_at, (int, float))
        or not math.isfinite(merged_at)
        or not 0 < now - merged_at < WINDOW
    ):
        raise ValueError("Merge is outside the complete receipt window")
    deadline = time.monotonic() + 15
    start = int(merged_at * 1000)
    result = {}
    for component in COMPONENTS:
        table = service.get_table_client("deployments" + component)
        rows = table.query_entities(
            query_filter=(
                "PartitionKey eq @part and ((RowKey ge @event and RowKey lt 'event;') "
                "or (RowKey ge @unchanged and RowKey lt 'unchanged;'))"
            ),
            parameters={
                "part": component,
                "event": f"event:{start:016d}:",
                "unchanged": f"unchanged:{start:016d}:",
            },
            select=["PartitionKey", "RowKey", "schema", "receipt", "verified_at"],
            results_per_page=100,
        )
        records = []
        for row in rows:
            if time.monotonic() >= deadline or len(records) >= LIMIT - 1:
                raise ValueError("Receipt inventory exceeded its budget")
            if (
                not isinstance(row.get("receipt"), str)
                or len(row["receipt"].encode("utf-8")) > 8192
            ):
                raise ValueError("Invalid bounded receipt")
            records.append(
                {
                    key: row[key]
                    for key in (
                        "PartitionKey",
                        "RowKey",
                        "schema",
                        "receipt",
                        "verified_at",
                    )
                }
            )
        if time.monotonic() >= deadline:
            raise ValueError("Receipt inventory exceeded its deadline")
        result[component] = {"complete": True, "records": records}
    return result


def main():
    if len(sys.argv) != 2:
        raise ValueError("A merge timestamp is required")
    endpoint = os.environ["LINEAGE_ENDPOINT"]
    if not re.fullmatch(r"https://[a-z0-9]+\.table\.core\.windows\.net/?", endpoint):
        raise ValueError("Invalid Azure Table endpoint")
    from azure.data.tables import TableServiceClient
    from azure.identity import AzureCliCredential

    with (
        AzureCliCredential() as credential,
        TableServiceClient(
            endpoint,
            credential=credential,
            retry_total=1,
            connection_timeout=2,
            read_timeout=2,
        ) as service,
    ):
        print(
            json.dumps(read_inventories(service, float(sys.argv[1])), allow_nan=False)
        )


if __name__ == "__main__":
    main()
