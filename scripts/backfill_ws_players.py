"""Add every finished channel White Star to its players' records (one-off; safe to repeat).

Each match is counted at most once, guarded by its players_counted flag, the same path the
channel reader uses for new matches.
    python3 scripts/backfill_ws_players.py <table-name>
"""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path
from typing import Any

import boto3

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from hshub.dynamo import DynamoStore


def main() -> None:
    table = sys.argv[1]
    t = boto3.resource("dynamodb").Table(table)
    kw: dict[str, Any] = {
        "FilterExpression": "begins_with(PK, :p) AND SK = :sk AND attribute_exists(ended_at) "
        "AND attribute_exists(our_participants) AND attribute_not_exists(players_counted)",
        "ExpressionAttributeValues": {":p": "WSW#", ":sk": "WSW"},
        "ProjectionExpression": "PK",
    }
    keys: list[str] = []
    while True:
        page = t.scan(**kw)
        keys += [i["PK"].removeprefix("WSW#") for i in page["Items"]]
        if "LastEvaluatedKey" not in page:
            break
        kw["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    print(f"{len(keys)} White Stars to add to players' records")
    store = DynamoStore(table)
    done: Counter[str] = Counter()
    for mk in keys:  # one at a time: matches share players, so parallel writes would conflict
        try:
            store._count_ws_players(mk)  # the same guarded path the reader uses
            done["ok"] += 1
        except Exception as exc:  # report and carry on; a rerun picks up whatever failed
            done[f"error:{type(exc).__name__}"] += 1
    print(dict(done))


if __name__ == "__main__":
    main()
