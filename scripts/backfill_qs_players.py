"""Rewrite stored Quantum Star activity entries from the raw archive, so entries stored before
they kept the players a post names (who rushed, who picked up, whose gate) gain them. Only
entries that exist are rewritten; safe to repeat.
    python3 scripts/backfill_qs_players.py <table-name> <raw-archive-bucket> <discord-channel-id>
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from hshub.models import PayloadError
from hshub.quantum import parse_quantum_star


def main() -> None:
    table, bucket, channel = sys.argv[1:4]
    s3, db = boto3.client("s3"), boto3.client("dynamodb")
    keys = [
        o["Key"]
        for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=f"discord/{channel}/")
        for o in page.get("Contents", [])
        if "QuantumStar" in o["Key"]
    ]
    done = 0
    for k in keys:
        try:
            ev = parse_quantum_star(json.loads(s3.get_object(Bucket=bucket, Key=k)["Body"].read()))
        except PayloadError:
            continue
        e = ev.entry()
        try:
            db.update_item(
                TableName=table,
                Key={
                    "PK": {"S": f"QSEV#{e['corporation_id']}"},
                    "SK": {"S": f"EV#{e['at']}#{e['event_type']}"},
                },
                UpdateExpression="SET #d = :d",
                ConditionExpression="attribute_exists(PK)",
                ExpressionAttributeNames={"#d": "data"},
                ExpressionAttributeValues={
                    ":d": {"S": json.dumps(e, ensure_ascii=False, separators=(",", ":"))}
                },
            )
            done += 1
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
    print(f"{len(keys)} archived Quantum Star posts, {done} entries rewritten")


if __name__ == "__main__":
    main()
