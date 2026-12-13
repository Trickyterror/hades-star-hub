"""Record each player's latest finished Red Star from the stored runs (one-off; safe to repeat).

The channel reader keeps this up to date for new runs; this fills it in for runs stored
before it did. Each update only ever moves a player's date forward.
    python3 scripts/backfill_last_run.py <table-name>
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import boto3
from boto3.dynamodb.conditions import Attr

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from hshub.dynamo import DynamoStore


def main() -> None:
    table = sys.argv[1]
    t = boto3.resource("dynamodb").Table(table)
    latest: dict[str, str] = {}
    kw: dict[str, Any] = {
        "FilterExpression": Attr("SK").eq("RUN") & Attr("ended_at").exists(),
        "ProjectionExpression": "ended_at, contributors",
    }
    runs = 0
    while True:
        page = t.scan(**kw)
        for run in page["Items"]:
            runs += 1
            for p in run.get("contributors") or []:
                if run["ended_at"] > latest.get(p["player_id"], ""):
                    latest[p["player_id"]] = run["ended_at"]
        if "LastEvaluatedKey" not in page:
            break
        kw["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    print(f"{runs} finished runs, {len(latest)} players")
    store = DynamoStore(table)
    for pid, ended in latest.items():
        store.raise_last_run(pid, ended)
    print("done")


if __name__ == "__main__":
    main()
