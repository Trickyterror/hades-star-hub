"""Add runs counted before monthly Red Star totals existed into their corp's m_YYYYMM counters.

Each run is added once, guarded by its month_counted flag (the reader sets it as it counts a new
run), so this is safe to repeat and to run while the reader is live. Runs go in batches of up to
99 per transaction (one corp and month each); a batch that loses a race is retried run by run.
    python3 scripts/backfill_rs_months.py <table-name>
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import boto3
from botocore.exceptions import ClientError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from hshub.store import month_counter

BATCH = 99


def pending(table: str) -> dict[tuple[str, str], list[str]]:
    """(corp, counter) -> run PKs counted in corp totals but not yet in a month."""
    pages = (
        boto3.client("dynamodb")
        .get_paginator("scan")
        .paginate(
            TableName=table,
            FilterExpression="begins_with(PK, :run) AND SK = :sk AND attribute_exists(corp_counted) "
            "AND attribute_not_exists(month_counted)",
            ExpressionAttributeValues={":run": {"S": "RUN#"}, ":sk": {"S": "RUN"}},
            ProjectionExpression="PK, corporation_id, ended_at",
        )
    )
    out: dict[tuple[str, str], list[str]] = defaultdict(list)
    for page in pages:
        for i in page["Items"]:
            out[(i["corporation_id"]["S"], month_counter(i["ended_at"]["S"]))].append(i["PK"]["S"])
    return out


def add(db: Any, table: str, cid: str, counter: str, pks: list[str]) -> None:
    db.transact_write_items(
        TransactItems=[
            *(
                {
                    "Update": {
                        "TableName": table,
                        "Key": {"PK": {"S": pk}, "SK": {"S": "RUN"}},
                        "UpdateExpression": "SET month_counted = :t",
                        "ConditionExpression": (
                            "attribute_exists(corp_counted) AND attribute_not_exists(month_counted)"
                        ),
                        "ExpressionAttributeValues": {":t": {"BOOL": True}},
                    }
                }
                for pk in pks
            ),
            {
                "Update": {
                    "TableName": table,
                    "Key": {"PK": {"S": f"CORP#{cid}"}, "SK": {"S": "RSSTATS"}},
                    "UpdateExpression": "ADD #m :n",
                    "ExpressionAttributeNames": {"#m": counter},
                    "ExpressionAttributeValues": {":n": {"N": str(len(pks))}},
                }
            },
        ]
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("table")
    args = ap.parse_args()
    db = boto3.client("dynamodb")
    groups = pending(args.table)
    print(f"{sum(map(len, groups.values()))} runs in {len(groups)} corp-months", flush=True)
    done = singles = 0
    for (cid, counter), pks in sorted(groups.items()):
        for i in range(0, len(pks), BATCH):
            chunk = pks[i : i + BATCH]
            try:
                add(db, args.table, cid, counter, chunk)
                done += len(chunk)
            except ClientError as exc:
                if exc.response["Error"]["Code"] != "TransactionCanceledException":
                    raise
                for pk in chunk:  # one was counted meanwhile: go run by run, skipping it
                    try:
                        add(db, args.table, cid, counter, [pk])
                        done += 1
                        singles += 1
                    except ClientError as e:
                        if e.response["Error"]["Code"] != "TransactionCanceledException":
                            raise
    print(f"added {done} runs ({singles} one at a time)")


if __name__ == "__main__":
    main()
