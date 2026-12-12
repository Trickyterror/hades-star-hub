"""Rebuild every player's Red Star Event points from the stored runs (one-off; safe to repeat).

Recomputes the RSEVENT#<saturday> / PLAYER#<id> items from the runs, with each run's points
shared equally by its contributors and the per-player index (GSI2) set. Imported rows (seasons
before the channel) are left alone. Run it outside an event weekend: a run counted while this
runs could be lost from the player totals (corp totals are unaffected).
    python3 scripts/rebuild_rse_players.py <table-name> [--dry-run]
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import boto3
from boto3.dynamodb.conditions import Attr, Key

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from hshub.store import player_share, red_star_event_id, rse_season


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("table")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    now = datetime.now(UTC)
    if rse_season(red_star_event_id(now.isoformat())) is not None and now.weekday() in (5, 6, 0):
        raise SystemExit("A Red Star Event may be running: run this outside an event weekend.")
    table = boto3.resource("dynamodb").Table(args.table)

    totals: dict[tuple[str, str], dict[str, Any]] = defaultdict(lambda: {"runs": 0, "points": Decimal(0)})
    kw: dict[str, Any] = {
        "FilterExpression": Attr("SK").eq("RUN") & Attr("corp_counted").exists() & Attr("points").gt(0),
        "ProjectionExpression": "PK, points, ended_at, contributors, corporation_id",
    }
    runs = 0
    while True:
        page = table.scan(**kw)
        for run in page["Items"]:
            contributors = run.get("contributors") or []
            if not contributors:
                continue
            runs += 1
            ev = red_star_event_id(run["ended_at"])
            share = player_share(int(run["points"]), len(contributors))
            for p in contributors:
                t = totals[(ev, p["player_id"])]
                t["runs"] += 1
                t["points"] += share
                if run["ended_at"] >= t.get("last", ""):  # keep the name from their latest run
                    t.update(name=p["name"], corporation_id=run["corporation_id"], last=run["ended_at"])
        if "LastEvaluatedKey" not in page:
            break
        kw["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    events = sorted({ev for ev, _ in totals})
    print(f"{runs} scoring runs -> {len(totals)} player scores in {len(events)} events")
    if args.dry_run:
        return

    removed = 0
    with table.batch_writer() as batch:
        for ev in events:
            old = table.query(
                KeyConditionExpression=Key("PK").eq(f"RSEVENT#{ev}") & Key("SK").begins_with("PLAYER#")
            )
            for item in old["Items"]:
                if item.get("source") != "import":
                    batch.delete_item(Key={"PK": item["PK"], "SK": item["SK"]})
                    removed += 1
    with table.batch_writer() as batch:
        for (ev, pid), t in totals.items():
            batch.put_item(
                Item={
                    "PK": f"RSEVENT#{ev}",
                    "SK": f"PLAYER#{pid}",
                    "GSI2PK": f"RSEP#{pid}",
                    "GSI2SK": ev,
                    "event": ev,
                    "player_id": pid,
                    "name": t["name"],
                    "corporation_id": t["corporation_id"],
                    "runs": t["runs"],
                    "points": t["points"],
                }
            )
    print(f"replaced {removed} old items with {len(totals)}")


if __name__ == "__main__":
    main()
