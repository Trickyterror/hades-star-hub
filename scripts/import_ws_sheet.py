"""Import White Stars from the corp's White Star records workbook (.xlsx). Safe to repeat.

Reads the per-player match sheets Y1, Y2 and Y3 (one row per player per White Star) and imports
every match the Discord channel doesn't already have: all of Year 1 (no dates were recorded),
Year 2 before the channel started (April 2025), and any later match missing from the channel.
A sheet match is the channel's when the same corp started a White Star within 3 days of it
against the same opponent, or with at least 5 of the same players.

Only match data is read. The workbook's Discord member list is never read or stored.

    python3 scripts/import_ws_sheet.py <workbook.xlsx> <table-name> [--dry-run]
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import boto3

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from hshub.store import name_key

SHEETS = {"Y1": "Year 1", "Y2": "Year 2", "Y3": "Year 3"}
CORPS = {
    name_key("Ƭιтαηѕ Ф тєʀʀσƦ"): (
        "61696db57416971a365d3034c85eb5815c9ff04c0fbe5fa4be99689883df54af",
        "Ƭιтαηѕ Ф тєʀʀσƦ",
    ),
    name_key("three kitties"): (
        "04ae72b5736fbdc80a2fe9e4c2baaad3258a1e0ef0acc8122295fb64d6b3d292",
        "three kitties",
    ),
    name_key("Nebulae Traders"): (
        "bf2f9c50afbe2077dd734f484504f5167ee53a4c7f5315b9ab1cb0ee5620a39f",
        "Nebulae Traders",
    ),
    name_key("Raptor Armada"): (
        "5964326e22b48ad60773cb2b0c3bc3650edca9d8e23962ec4ac9981c052d2b7b",
        "Raptor Armada",
    ),
}
SAME_WITHIN = timedelta(days=3)
MIN_SHARED_PLAYERS = 5


def clean(v: Any) -> str:
    return str(v or "").replace("​", "").replace("\xa0", " ").strip()


def iso_day(v: Any) -> str | None:
    if isinstance(v, datetime):
        v = v.date()
    return f"{v.isoformat()}T00:00:00.000000Z" if isinstance(v, date) else None


def sheet_matches(wb: Any) -> list[dict[str, Any]]:
    out = []
    for sheet, period in SHEETS.items():
        groups: dict[tuple[Any, ...], list[Any]] = defaultdict(list)
        for r in wb[sheet].iter_rows(min_row=2, values_only=True):
            if r[0] and r[1]:
                groups[(clean(r[1]), r[7], clean(r[8]), clean(r[3]))].append(r)
        for (corp, ws_no, team, opp), rows in groups.items():
            hit = CORPS.get(name_key(corp))
            first = rows[0]
            if (
                hit is None
                or not isinstance(first[4], (int, float))
                or not isinstance(first[5], (int, float))
            ):
                continue
            cid, cname = hit
            tag = hashlib.sha256(f"{opp}|{iso_day(first[9])}".encode()).hexdigest()[:8]
            out.append(
                {
                    "white_star_id": f"sheet-{sheet}-{ws_no}-{team or 'x'}-{tag}",
                    "corporation_id": cid,
                    "corporation_name": cname,
                    "opponent_id": None,
                    "opponent_name": opp,
                    "our_score": int(first[4]),
                    "opponent_score": int(first[5]),
                    "started_at": iso_day(first[9]),
                    "ended_at": iso_day(first[10])
                    or (iso_day(first[9] + timedelta(days=5)) if first[9] else None),
                    "period": None if first[9] else period,
                    "order": f"{sheet}-{int(ws_no or 0):06d}",
                    "players": [{"name": clean(r[0])} for r in rows],
                }
            )
    return out


def channel_starts(table: str) -> list[dict[str, Any]]:
    """The channel's White Stars: corp, start (or end) date, opponent and player names."""
    t = boto3.resource("dynamodb").Table(table)
    kw: dict[str, Any] = {
        "FilterExpression": "begins_with(PK, :p) AND SK = :sk",
        "ExpressionAttributeValues": {":p": "WSW#", ":sk": "WSW"},
        "ProjectionExpression": "corporation_id, started_at, ended_at, opponent_name, our_participants, #s",
        "ExpressionAttributeNames": {"#s": "source"},
    }
    out = []
    while True:
        page = t.scan(**kw)
        out += [i for i in page["Items"] if i.get("source") != "import"]
        if "LastEvaluatedKey" not in page:
            return out
        kw["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def in_channel(m: dict[str, Any], starts: list[dict[str, Any]]) -> bool:
    if not m["started_at"]:
        return False  # Year 1: long before the channel
    when = datetime.fromisoformat(m["started_at"][:10])
    names = {name_key(p["name"]) for p in m["players"]}
    for c in starts:
        if c["corporation_id"] != m["corporation_id"]:
            continue
        # A match known only from its end message started about 5 days before it ended.
        start = c.get("started_at") or (
            c.get("ended_at") and (datetime.fromisoformat(c["ended_at"][:10]) - timedelta(days=5)).isoformat()
        )
        if not start or abs(datetime.fromisoformat(start[:10]) - when) > SAME_WITHIN:
            continue
        shared = names & {name_key(p["name"]) for p in c.get("our_participants") or []}
        if (
            name_key(c.get("opponent_name") or "") == name_key(m["opponent_name"])
            or len(shared) >= MIN_SHARED_PLAYERS
        ):
            return True
    return False


def main() -> None:
    import openpyxl

    ap = argparse.ArgumentParser()
    ap.add_argument("workbook")
    ap.add_argument("table")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    wb = openpyxl.load_workbook(args.workbook, data_only=True, read_only=True)
    matches = sheet_matches(wb)
    starts = channel_starts(args.table)
    new = [m for m in matches if not in_channel(m, starts)]
    print(f"{len(matches)} White Stars in the sheet, {len(matches) - len(new)} already in the channel")
    print("to import:", dict(Counter((m["order"][:2], m["corporation_name"]) for m in new)))
    if args.dry_run:
        for m in new:
            if m["started_at"]:
                print(
                    f"  {m['started_at'][:10]} {m['corporation_name']} vs {m['opponent_name']}"
                    f" {m['our_score']}-{m['opponent_score']}"
                )
        return

    from hshub.dynamo import DynamoStore

    store = DynamoStore(args.table)
    ids: dict[str, str | None] = {}
    stored = 0
    for m in new:
        for p in m["players"]:
            if p["name"] not in ids:
                found = store.find_player(p["name"])
                ids[p["name"]] = found[0]["player_id"] if len(found) == 1 else None
            p["player_id"] = ids[p["name"]]
        stored += store.record_imported_white_star(m)
    known = sum(1 for v in ids.values() if v)
    print(
        f"stored {stored} new White Stars (others were already imported);"
        f" players matched {known} of {len(ids)} names"
    )
    print("unmatched names:", ", ".join(sorted(n for n, v in ids.items() if not v)))


if __name__ == "__main__":
    main()
