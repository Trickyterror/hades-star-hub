"""Count each player's Red Stars run alone vs with others, from every counted run, and set
solo_runs / shared_runs on their PLAYER#<id> / STATS#ALL totals and per star level
(STATS#<label>). Safe to repeat (it sets the
counts, it doesn't add to them).
    python3 scripts/backfill_rs_solo.py <table-name>
"""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

import boto3
from boto3.dynamodb.types import TypeDeserializer
from botocore.exceptions import ClientError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from hshub.store import star_label


def main() -> None:
    table = sys.argv[1]
    db = boto3.client("dynamodb")
    de = TypeDeserializer()
    solo: Counter[tuple[str, str]] = Counter()  # (player, ALL or star label)
    shared: Counter[tuple[str, str]] = Counter()
    runs = 0
    for page in db.get_paginator("scan").paginate(
        TableName=table,
        FilterExpression="begins_with(PK, :p) AND SK = :sk AND counted = :t",
        ExpressionAttributeValues={":p": {"S": "RUN#"}, ":sk": {"S": "RUN"}, ":t": {"BOOL": True}},
        ProjectionExpression="contributors, star_level, dark",
    ):
        for item in page["Items"]:
            crew = [
                p["player_id"]
                for p in de.deserialize(item.get("contributors", {"L": []}))
                if p.get("player_id")
            ]
            if not crew:
                continue
            runs += 1
            label = star_label(int(de.deserialize(item["star_level"])), bool(de.deserialize(item["dark"])))
            for pid in crew:
                for sk in ("ALL", label):
                    (solo if len(crew) == 1 else shared)[(pid, sk)] += 1
    done = 0
    for pid, sk in set(solo) | set(shared):
        try:
            db.update_item(
                TableName=table,
                Key={"PK": {"S": f"PLAYER#{pid}"}, "SK": {"S": f"STATS#{sk}"}},
                UpdateExpression="SET solo_runs = :s, shared_runs = :h",
                ConditionExpression="attribute_exists(PK)",
                ExpressionAttributeValues={
                    ":s": {"N": str(solo[(pid, sk)])},
                    ":h": {"N": str(shared[(pid, sk)])},
                },
            )
            done += 1
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
    alone = sum(v for (_p, sk), v in solo.items() if sk == "ALL")
    print(f"{runs} counted runs with a crew; {done} player totals updated; {alone} solo runs")


if __name__ == "__main__":
    main()
