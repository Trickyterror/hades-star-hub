"""Count each player's Red Stars run alone vs with others, from every counted run, and set
solo_runs / shared_runs on their PLAYER#<id> / STATS#ALL totals. Safe to repeat (it sets the
counts, it doesn't add to them).
    python3 scripts/backfill_rs_solo.py <table-name>
"""

from __future__ import annotations

import sys
from collections import Counter

import boto3
from boto3.dynamodb.types import TypeDeserializer
from botocore.exceptions import ClientError


def main() -> None:
    table = sys.argv[1]
    db = boto3.client("dynamodb")
    de = TypeDeserializer()
    solo: Counter[str] = Counter()
    shared: Counter[str] = Counter()
    runs = 0
    for page in db.get_paginator("scan").paginate(
        TableName=table,
        FilterExpression="begins_with(PK, :p) AND SK = :sk AND counted = :t",
        ExpressionAttributeValues={":p": {"S": "RUN#"}, ":sk": {"S": "RUN"}, ":t": {"BOOL": True}},
        ProjectionExpression="contributors",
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
            for pid in crew:
                (solo if len(crew) == 1 else shared)[pid] += 1
    done = 0
    for pid in set(solo) | set(shared):
        try:
            db.update_item(
                TableName=table,
                Key={"PK": {"S": f"PLAYER#{pid}"}, "SK": {"S": "STATS#ALL"}},
                UpdateExpression="SET solo_runs = :s, shared_runs = :h",
                ConditionExpression="attribute_exists(PK)",
                ExpressionAttributeValues={":s": {"N": str(solo[pid])}, ":h": {"N": str(shared[pid])}},
            )
            done += 1
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
    print(f"{runs} counted runs with a crew; {done} players updated; {sum(solo.values())} solo runs")


if __name__ == "__main__":
    main()
