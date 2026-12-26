"""Rewrite stored Quantum Star activity entries from the raw archive, so entries stored before
they kept the players a post names (who rushed, who picked up, whose gate) gain them. Only
entries that exist are rewritten; safe to repeat. Each member a post names is also added to the
corp's player list (as new posts do), so members seen only in Quantum Stars can /link.
    python3 scripts/backfill_qs_players.py <table-name> <raw-archive-bucket> <discord-channel-id>
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from hshub.discord_channel import repeat_in_message
from hshub.dynamo import DynamoStore
from hshub.models import PayloadError
from hshub.quantum import parse_quantum_star, qs_people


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
    people = DynamoStore(table)

    def order(k: str) -> tuple[str, int]:  # a message's posts in their order: -N is post N
        m = re.search(r"-(\d+)\.json$", k)
        return (k.rsplit("/", 1)[-1].split("-", 1)[0], int(m.group(1)) if m else 0)

    same: dict[str, dict[tuple[str, str], int]] = {}
    for k in sorted(keys, key=order):
        raw = json.loads(s3.get_object(Bucket=bucket, Key=k)["Body"].read())
        try:
            ev = parse_quantum_star(raw)
        except PayloadError:
            continue
        # posts of one message sharing a type and time are stored apart, as #1, #2... (as ingest does)
        part = repeat_in_message(same.setdefault(order(k)[0], {}), raw, str(raw.get("EventType") or ""))
        tail = f"#{part}" if part else ""
        e = ev.entry()
        for pid, name in qs_people(ev):
            people._upsert_player(pid, name, e["corporation_id"], e["at"])
        try:
            db.update_item(
                TableName=table,
                Key={
                    "PK": {"S": f"QSEV#{e['corporation_id']}"},
                    "SK": {"S": f"EV#{e['at']}#{e['event_type']}{tail}"},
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
