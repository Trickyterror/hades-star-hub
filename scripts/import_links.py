"""Link Discord members to their in-game players from an officers' spreadsheet. Safe to repeat.

Each row: corporation | in-game name, e.g. "Menemyr (641)" | Discord name and user id, e.g.
"Menemyr 242461643693359114", optionally followed by "primary" or "secondary · alt of X".
Rows marked secondary are linked as alts; every other row as the member's primary account.
Links made here count as approved (an officer prepared the list). Nothing is linked if the
in-game name doesn't match exactly one known player, or the player is linked to someone else.

Also moves links stored in the old one-per-member format to the current one.

    python3 scripts/import_links.py <links.xlsx> <table-name> [--dry-run]

The spreadsheet holds Discord user ids: keep it out of the repository.
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import boto3

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from hshub.store import name_key

DISCORD_ID = re.compile(r"(?<!\d)(\d{15,21})(?!\d)")
TRAILING_NUMBER = re.compile(r"\s*\(\d+\)\s*$")


def parse(path: str) -> list[dict[str, Any]]:
    import openpyxl

    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    rows = []
    for r in wb.worksheets[0].iter_rows(values_only=True):
        corp, player, member = (list(r[:3]) + [None] * 3)[:3]
        m = DISCORD_ID.search(str(member or ""))
        if not player or not m:
            continue
        after = str(member)[m.end() :].strip().lower()
        rows.append(
            {
                "corp": str(corp or "").strip(),
                "player": TRAILING_NUMBER.sub("", str(player)).strip(),
                "discord_id": m.group(1),
                "discord_name": str(member)[: m.start()].strip() or m.group(1),
                "primary": not after.startswith("secondary"),
            }
        )
    return rows


def migrate_old_links(table: str) -> int:
    """Links saved before alts existed (SK 'LINK'): re-save them as LINK#<playerId>."""
    from hshub.dynamo import DynamoStore

    t = boto3.resource("dynamodb").Table(table)
    old: list[dict[str, Any]] = []
    kw: dict[str, Any] = {
        "FilterExpression": "begins_with(PK, :p) AND SK = :sk",
        "ExpressionAttributeValues": {":p": "DLINK#", ":sk": "LINK"},
    }
    while True:
        page = t.scan(**kw)
        old += page["Items"]
        if "LastEvaluatedKey" not in page:
            break
        kw["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    store = DynamoStore(table)
    for item in old:
        t.delete_item(Key={"PK": item["PK"], "SK": "LINK"})  # frees the old per-player index entry
        if item.get("status") == "approved":
            store.set_link(
                item["discord_id"],
                item.get("discord_name", ""),
                item["player_id"],
                item["player_name"],
                item.get("decided_by", "migrated"),
                item.get("decided_at") or item.get("requested_at", ""),
            )
        else:
            store.request_link(
                item["discord_id"],
                item.get("discord_name", ""),
                item["player_id"],
                item["player_name"],
                item.get("requested_at", ""),
            )
    return len(old)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("workbook")
    ap.add_argument("table")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    from hshub.dynamo import DynamoStore

    store = DynamoStore(args.table)
    corp_ids = {name_key(c["name"]): c["corporation_id"] for c in store.list_corps()}
    rows = parse(args.workbook)
    plan, problems = [], []
    for r in rows:
        found = store.find_player(r["player"])
        if len(found) > 1:  # several players share the name: use the sheet's corp
            cid = corp_ids.get(name_key(r["corp"]))
            found = [f for f in found if f.get("corporation_id") == cid] if cid else found
        if len(found) != 1:
            problems.append(
                f"{r['player']}: {'no player' if not found else f'{len(found)} players'} with that name"
            )
            continue
        p = found[0]
        holder = store.player_link_holder(p["player_id"])
        if holder and holder != r["discord_id"]:
            problems.append(f"{r['player']}: already linked to another Discord account")
            continue
        plan.append((r, p))
    print(f"{len(rows)} rows: {len(plan)} to link ({sum(1 for r, _ in plan if not r['primary'])} as alts)")
    for msg in problems:
        print("  not linked:", msg)
    if args.dry_run:
        return
    print(f"moved {migrate_old_links(args.table)} links from the old format")
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    # Primaries first, so a member's alt never becomes their primary by arriving first.
    for r, p in sorted(plan, key=lambda x: not x[0]["primary"]):
        store.set_link(
            r["discord_id"], r["discord_name"], p["player_id"], p["name"], "import", now, primary=r["primary"]
        )
    print(f"linked {len(plan)}")


if __name__ == "__main__":
    main()
