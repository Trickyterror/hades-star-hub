"""Add the destroyed ship's modules to White Star activity already stored before the bot kept
them (the game started posting Modules in December 2026). Safe to repeat.
    python3 scripts/backfill_ws_modules.py <table-name> <raw-archive-bucket> <discord-channel-id>
"""

from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import boto3
from botocore.exceptions import ClientError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from hshub.ws_activity import parse_ws_activity


def main() -> None:
    table, bucket, channel = sys.argv[1:4]
    s3, db = boto3.client("s3"), boto3.client("dynamodb")
    keys = [
        o["Key"]
        for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=f"discord/{channel}/")
        for o in page.get("Contents", [])
        if any(t in o["Key"] for t in ("WhiteStarShipDestroyed", "WhiteStarShipWarped"))
        and o["LastModified"].isoformat() >= "2026-12-14"
    ]

    def get(k: str) -> Any:
        return json.loads(s3.get_object(Bucket=bucket, Key=k)["Body"].read())

    with ThreadPoolExecutor(16) as ex:
        posts = [p for p in ex.map(get, keys) if p.get("Modules")]
    done = missing = 0
    for raw in posts:
        ev = parse_ws_activity(raw)
        data = json.dumps(ev.entry(), ensure_ascii=False, separators=(",", ":"))
        try:
            db.update_item(
                TableName=table,
                Key={"PK": {"S": f"WSACT#{ev.corporation.corporation_id}"}, "SK": {"S": f"EV#{ev.sort_key}"}},
                UpdateExpression="SET #d = :d",
                ConditionExpression="attribute_exists(PK)",
                ExpressionAttributeNames={"#d": "data"},
                ExpressionAttributeValues={":d": {"S": data}},
            )
            done += 1
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            missing += 1
    print(f"{len(keys)} ship posts, {len(posts)} with modules: {done} updated, {missing} not stored")


if __name__ == "__main__":
    main()
