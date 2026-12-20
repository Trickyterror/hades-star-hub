"""Re-import archived raw events from S3 into DynamoDB (safe to repeat: storage is idempotent).

Use after a storage outage or a parsing fix. Run from the repo root with AWS credentials:
    python3 scripts/replay_raw.py <raw-bucket> <table-name> [prefix] [--only-new-kinds]
prefix defaults to "webhook/"; use "discord/<channelId>/" for the channel reader's archive,
"whitestar/" for public White Star reports. --only-new-kinds replays just White Star events
and events without a Corporation (the ones older hub versions couldn't store), which is
much faster than replaying everything. --only-quantum replays just Quantum Star posts.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

import boto3

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from hshub.channel_events import process
from hshub.dynamo import DynamoStore
from hshub.models import PayloadError, parse_white_star_match


def main(
    bucket: str,
    table: str,
    prefix: str = "webhook/",
    only_new_kinds: bool = False,
    only_quantum: bool = False,
) -> None:
    s3 = boto3.client("s3")
    store = DynamoStore(table)
    counts: Counter[str] = Counter()
    keys = [
        o["Key"]
        for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix)
        for o in page.get("Contents", [])
    ]
    if only_new_kinds and not prefix.startswith("whitestar/"):
        keys = [k for k in keys if "-WhiteStar" in k or "-RedStar" in k]
    if only_quantum:
        keys = [k for k in keys if "-QuantumStar" in k]
    # Early events are credited by their players' known corps, which later-format events
    # (already stored) provide, so order doesn't matter.
    for i, key in enumerate(sorted(keys)):
        raw = json.loads(s3.get_object(Bucket=bucket, Key=key)["Body"].read())
        if only_new_kinds and "-RedStar" in key and raw.get("Corporation"):
            counts["skipped_already_supported"] += 1
            continue
        if key.startswith("whitestar/"):
            try:
                name = key.removeprefix("whitestar/").removesuffix(".json")
                counts[
                    "new" if store.record_white_star_match(parse_white_star_match(name, raw)) else "duplicate"
                ] += 1
            except PayloadError:
                counts["unsupported"] += 1
        else:
            m = re.search(r"-(\d+)\.json$", key)  # a later post in the same Discord message
            counts[process(store, raw, int(m.group(1)) if m else 0)] += 1
        if i and i % 200 == 0:
            print(i, dict(counts), flush=True)
    print(dict(counts))


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) < 2:
        sys.exit(__doc__)
    main(*args[:3], only_new_kinds="--only-new-kinds" in sys.argv, only_quantum="--only-quantum" in sys.argv)
