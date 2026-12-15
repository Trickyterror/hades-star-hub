"""Fill in each player's runs per corp (rc_<corpId>) and per level (rl_<label>) for a finished
Red Star Event.

Players' event records gained these counters in December 2026, for the leaderboard's "corp
they ran the most Red Stars in" and "level they ran most". This counts a past event's runs
from the stored runs and sets the counters exactly, so it is safe to repeat. It refuses an
event still running.
    python3 scripts/backfill_rse_corp_runs.py <table-name> --season 58
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import boto3

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from hshub.models import star_label
from hshub.store import red_star_event_id, rse_event_for_season


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("table")
    ap.add_argument("--season", type=int, required=True)
    args = ap.parse_args()
    event = rse_event_for_season(args.season)
    if datetime.now(UTC).date() <= date.fromisoformat(event) + timedelta(days=2):
        sys.exit(f"season {args.season}'s event ({event}) may still be running; try after it ends")
    pages = (
        boto3.client("dynamodb")
        .get_paginator("scan")
        .paginate(
            TableName=args.table,
            FilterExpression="begins_with(PK, :run) AND SK = :sk AND attribute_exists(corp_counted) "
            "AND ended_at BETWEEN :a AND :b AND points > :z",
            ExpressionAttributeValues={
                ":run": {"S": "RUN#"},
                ":sk": {"S": "RUN"},
                ":a": {"S": event},
                ":b": {"S": (date.fromisoformat(event) + timedelta(days=2)).isoformat()},
                ":z": {"N": "0"},
            },
            ProjectionExpression="corporation_id, ended_at, contributors, star_level, dark",
        )
    )
    counts: Counter[tuple[str, str]] = Counter()
    levels: Counter[tuple[str, str]] = Counter()
    runs = 0
    for page in pages:
        for r in page["Items"]:
            if red_star_event_id(r["ended_at"]["S"]) != event:
                continue
            runs += 1
            label = star_label(int(r["star_level"]["N"]), bool(r.get("dark", {}).get("BOOL")))
            for p in r.get("contributors", {}).get("L", []):
                counts[(p["M"]["player_id"]["S"], f"rc_{r['corporation_id']['S']}")] += 1
                levels[(p["M"]["player_id"]["S"], f"rl_{label}")] += 1
    print(f"event {event}: {runs} runs, {len({p for p, _ in counts})} players")
    t = boto3.resource("dynamodb").Table(args.table)
    for (pid, attr), n in sorted({**counts, **levels}.items()):
        t.update_item(
            Key={"PK": f"RSEVENT#{event}", "SK": f"PLAYER#{pid}"},
            UpdateExpression="SET #c = :n",
            ConditionExpression="attribute_exists(PK)",
            ExpressionAttributeNames={"#c": attr},
            ExpressionAttributeValues={":n": n},
        )
    print("done")


if __name__ == "__main__":
    main()
