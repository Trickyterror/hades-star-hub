"""Count runs stored before corp Red Star totals existed into those totals (one-off, safe to repeat).

Each run is counted at most once: the count is guarded by the run's corp_counted flag, so this
can run while the channel reader is live, and again after an interruption.
    python3 scripts/backfill_rs_stats.py <table-name> [--workers N]
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import boto3

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from hshub.dynamo import DynamoStore


def pending_runs(table: str) -> list[str]:
    """Finished runs not yet in their corp's totals."""
    pages = (
        boto3.client("dynamodb")
        .get_paginator("scan")
        .paginate(
            TableName=table,
            FilterExpression="begins_with(PK, :run) AND SK = :sk AND attribute_exists(ended_at) "
            "AND attribute_not_exists(corp_counted)",
            ExpressionAttributeValues={":run": {"S": "RUN#"}, ":sk": {"S": "RUN"}},
            ProjectionExpression="PK",
        )
    )
    return [i["PK"]["S"].removeprefix("RUN#") for page in pages for i in page["Items"]]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("table")
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args()
    store = DynamoStore(args.table)
    sids = pending_runs(args.table)
    print(f"{len(sids)} runs to count", flush=True)
    counts: Counter[str] = Counter()

    def one(sid: str) -> str:
        try:
            store._aggregate(sid)  # the same guarded path the reader uses
            return "ok"
        except Exception as exc:  # report and carry on; a rerun picks up whatever failed
            return f"error:{type(exc).__name__}"

    with ThreadPoolExecutor(args.workers) as ex:
        for i, result in enumerate(ex.map(one, sids), 1):
            counts[result] += 1
            if i % 1000 == 0:
                print(i, dict(counts), flush=True)
    print(dict(counts))
    left = len(pending_runs(args.table))
    print(f"{left} runs still uncounted")


if __name__ == "__main__":
    main()
