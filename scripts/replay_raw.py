"""Re-ingest archived raw events from S3 into DynamoDB (safe to repeat: storage is idempotent).

Use after a storage outage or a parsing fix. Run in AWS CloudShell from the repo root:
    python3 scripts/replay_raw.py <raw-bucket> <table-name> [prefix]
prefix defaults to "webhook/"; use e.g. "webhook/2026/12/" to limit, or "whitestar/".
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import boto3

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from hshub.dynamo import DynamoStore
from hshub.models import PayloadError, parse_red_star_event, parse_white_star_match


def main(bucket: str, table: str, prefix: str = "webhook/") -> None:
    s3 = boto3.client("s3")
    store = DynamoStore(table)
    counts = {"new": 0, "duplicate": 0, "skipped": 0}
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            key = obj["Key"]
            raw = json.loads(s3.get_object(Bucket=bucket, Key=key)["Body"].read())
            try:
                if key.startswith("whitestar/"):
                    name = key.removeprefix("whitestar/").removesuffix(".json")
                    new = store.record_white_star_match(parse_white_star_match(name, raw))
                else:
                    new = store.record_red_star_event(parse_red_star_event(raw))
            except PayloadError:
                counts["skipped"] += 1
                continue
            counts["new" if new else "duplicate"] += 1
    print(counts)


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    main(*sys.argv[1:4])
