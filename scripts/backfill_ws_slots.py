"""Label every stored White Star with the game's slot (Kronos/Gaia, WS1/WS2) from its start post
in the raw archive. The game's Slot replaces the workbook's A/B tag and any inferred team.
Safe to repeat; only matches that exist are updated.
    python3 scripts/backfill_ws_slots.py <table-name> <raw-archive-bucket> <discord-channel-id>
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import boto3
from botocore.exceptions import ClientError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from hshub.models import SLOT_TEAMS


def main() -> None:
    table, bucket, channel = sys.argv[1:4]
    s3, db = boto3.client("s3"), boto3.client("dynamodb")
    keys = [
        o["Key"]
        for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=f"discord/{channel}/")
        for o in page.get("Contents", [])
        if "WhiteStarStarted" in o["Key"]
    ]

    def get(k: str) -> Any:
        return json.loads(s3.get_object(Bucket=bucket, Key=k)["Body"].read())

    with ThreadPoolExecutor(16) as ex:
        posts = list(ex.map(get, keys))
    stats: Counter[str] = Counter()
    for d in posts:
        cid = (d.get("Corporation") or {}).get("CorporationID")
        wid, slot = d.get("WhiteStarID"), d.get("Slot")
        if not cid or not isinstance(wid, str) or slot not in SLOT_TEAMS or isinstance(slot, bool):
            stats["skipped (no corp or slot)"] += 1
            continue
        names, vals = {"#t": "team", "#s": "slot"}, {":t": {"S": SLOT_TEAMS[slot]}, ":s": {"N": str(slot)}}
        expr = "SET #t = :t, #s = :s"
        if isinstance(d.get("IsUnderdog"), bool):
            expr += ", is_underdog = :u"
            vals[":u"] = {"BOOL": d["IsUnderdog"]}
        try:
            old = db.update_item(
                TableName=table,
                Key={"PK": {"S": f"WSW#{wid}#{cid}"}, "SK": {"S": "WSW"}},
                UpdateExpression=expr,
                ConditionExpression="attribute_exists(PK)",
                ExpressionAttributeNames=names,
                ExpressionAttributeValues=vals,
                ReturnValues="UPDATED_OLD",
            ).get("Attributes", {})
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            stats["no stored match"] += 1
            continue
        before = old.get("team", {}).get("S")
        stats["labelled" if before is None else "same" if before == SLOT_TEAMS[slot] else "corrected"] += 1
    print(f"{len(posts)} start posts:", dict(stats))


if __name__ == "__main__":
    main()
