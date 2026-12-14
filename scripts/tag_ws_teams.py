"""Store which team (A = WS1/Kronos, B = WS2/Gaia) played each White Star, from the workbook.

The tracking workbook (WhiteStarRecordsv4.xlsx) has an A/B column. Matches imported from it carry
the team in their id; matches from the channel are matched to the workbook the same way the
importer did (same corp, started within 3 days, same opponent or 5+ shared players). Newer matches
are worked out on the fly (hshub.ws_teams). Safe to repeat; it only sets `team`.
    python3 scripts/tag_ws_teams.py WhiteStarRecordsv4.xlsx <table-name> [--dry-run]
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import boto3

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from import_ws_sheet import MIN_SHARED_PLAYERS, SAME_WITHIN, sheet_matches

from hshub.store import name_key


def stored_white_stars(table: str) -> list[dict[str, Any]]:
    t = boto3.resource("dynamodb").Table(table)
    kw: dict[str, Any] = {
        "FilterExpression": "begins_with(PK, :p) AND SK = :sk",
        "ExpressionAttributeValues": {":p": "WSW#", ":sk": "WSW"},
        "ProjectionExpression": "PK, white_star_id, corporation_id, started_at, ended_at, opponent_name, "
        "our_participants, #s, team",
        "ExpressionAttributeNames": {"#s": "source"},
    }
    out: list[dict[str, Any]] = []
    while True:
        page = t.scan(**kw)
        out += page["Items"]
        if "LastEvaluatedKey" not in page:
            return out
        kw["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def imported_team(wid: str) -> str | None:
    parts = wid.split("-")  # sheet-Y2-<ws>-<team>-<tag>
    return parts[3] if wid.startswith("sheet-") and len(parts) == 5 and parts[3] in ("A", "B") else None


def start_of(c: dict[str, Any]) -> datetime | None:
    if c.get("started_at"):
        return datetime.fromisoformat(str(c["started_at"])[:10])
    if c.get("ended_at"):
        return datetime.fromisoformat(str(c["ended_at"])[:10]) - timedelta(days=5)
    return None


def sheet_team(c: dict[str, Any], tagged: list[dict[str, Any]]) -> str | None:
    when = start_of(c)
    if when is None:
        return None
    names = {name_key(p["name"]) for p in c.get("our_participants") or []}
    hits = set()
    for m in tagged:
        if m["corporation_id"] != c["corporation_id"] or not m["started_at"]:
            continue
        if abs(datetime.fromisoformat(m["started_at"][:10]) - when) > SAME_WITHIN:
            continue
        shared = names & {name_key(p["name"]) for p in m["players"]}
        if (
            name_key(c.get("opponent_name") or "") == name_key(m["opponent_name"])
            or len(shared) >= MIN_SHARED_PLAYERS
        ):
            hits.add(m["team"])
    return hits.pop() if len(hits) == 1 else None  # never guess between two


def main() -> None:
    import openpyxl

    ap = argparse.ArgumentParser()
    ap.add_argument("workbook")
    ap.add_argument("table")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    wb = openpyxl.load_workbook(args.workbook, data_only=True, read_only=True)
    tagged = []
    for m in sheet_matches(wb):
        team = imported_team(m["white_star_id"])
        if team:
            tagged.append({**m, "team": team})
    rows = stored_white_stars(args.table)
    updates = []
    for c in rows:
        team = imported_team(c["white_star_id"]) if c.get("source") == "import" else sheet_team(c, tagged)
        if team and c.get("team") != team:
            updates.append((c["PK"], team))
    found = Counter(
        (
            c["corporation_id"][:6],
            imported_team(c["white_star_id"]) if c.get("source") == "import" else "chan",
        )
        for c in rows
    )
    print(f"{len(rows)} stored White Stars, {len(tagged)} tagged in the workbook; {len(updates)} to set")
    print(dict(Counter(t for _, t in updates)), dict(found))
    if args.dry_run:
        return
    t = boto3.resource("dynamodb").Table(args.table)
    for pk, team in updates:
        t.update_item(
            Key={"PK": pk, "SK": "WSW"},
            UpdateExpression="SET team = :t",
            ConditionExpression="attribute_exists(PK)",
            ExpressionAttributeValues={":t": team},
        )
    print("done")


if __name__ == "__main__":
    main()
