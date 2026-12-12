"""Correct imported White Stars against a corp's match list from ws.tsl.rocks. Safe to repeat.

The rows file has one match per line, as listed on https://ws.tsl.rocks/corp/<corpId>/
(the date there is the day the match ended):
    YYYY/MM/DD|our-their|Opponent name|W/L/D

For the corp's imported White Stars (those from a tracking sheet), this:
  * dates the undated ones (Year 1), matched by score and opponent;
  * corrects the end date, and the score if the site's differs, of dated ones;
  * removes an imported match that duplicates one the channel has;
  * with --add-missing, adds the site's matches the hub has nowhere, as results without
    players (the site doesn't list them), so the corp's record matches the site's.
Channel matches are never changed. Each change is one transaction that also keeps the corp's
and its players' White Star records right.

    python3 scripts/date_ws_from_site.py <rows.txt> <corpId> <table-name> [--dry-run]
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from hshub.store import name_key, player_ws_item, result_for, ws_sort_key

SAME_MATCH_DAYS = 3  # a channel match and a site row this close, same score, are the same match
FIX_DATE_DAYS = 10  # how far an imported match's guessed date may be from the site's


def day(s: str) -> date:
    return date.fromisoformat(s[:10].replace("/", "-"))


def load_rows(path: str) -> list[dict[str, Any]]:
    rows = []
    for line in Path(path).read_text("utf-8").splitlines():
        if not line.strip():
            continue
        when, score, opp, _ = line.split("|")
        ours, theirs = (int(x) for x in score.split("-"))
        rows.append({"ended": day(when), "ours": ours, "theirs": theirs, "opp": opp.strip()})
    return rows


def corp_items(table: Any, cid: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    kw: dict[str, Any] = {"IndexName": "GSI1", "KeyConditionExpression": Key("GSI1PK").eq(f"CORPWSW#{cid}")}
    while True:
        page = table.query(**kw)
        items += page["Items"]
        if "LastEvaluatedKey" not in page:
            return [{**i, **table.get_item(Key={"PK": i["PK"], "SK": "WSW"})["Item"]} for i in items]
        kw["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def pair(
    rows: list[dict[str, Any]], items: list[dict[str, Any]], days: int, same_score: bool
) -> list[tuple[Any, Any]]:
    """Greedy match of site rows to items: same score (or same result), same opponent first,
    nearest date within `days` (undated items match any date)."""
    out, used = [], set()
    for r in rows:
        best = None
        for i, it in enumerate(items):
            if i in used or "our_score" not in it:
                continue
            a, b = int(it["our_score"]), int(it["opponent_score"])
            if same_score and (a, b) != (r["ours"], r["theirs"]):
                continue
            if not same_score and result_for(a, b) != result_for(r["ours"], r["theirs"]):
                continue
            gap = abs((day(it["ended_at"]) - r["ended"]).days) if it.get("ended_at") else 0
            if gap > days:
                continue
            same_name = name_key(it.get("opponent_name", "")) == name_key(r["opp"])
            if not same_score and not same_name:
                continue
            rank = (not same_name, gap)
            if best is None or rank < best[0]:
                best = (rank, i)
        if best is not None:
            used.add(best[1])
            out.append((r, items[best[1]]))
    return out


def players(it: dict[str, Any]) -> list[str]:
    return [p["player_id"] for p in it.get("our_participants") or []]


def retime(it: dict[str, Any], r: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    ended = f"{r['ended'].isoformat()}T00:00:00.000000Z"
    started = f"{(r['ended'] - timedelta(days=5)).isoformat()}T00:00:00.000000Z"
    new = {**it, "ended_at": ended, "our_score": r["ours"], "opponent_score": r["theirs"]}
    new.pop("period", None)
    if not it.get("started_at"):
        new["started_at"] = started
    return it, new


def apply_change(client: Any, table: str, old: dict[str, Any], new: dict[str, Any] | None) -> None:
    """Replace (or, with new=None, remove) an imported match and everything counted from it."""
    from hshub.dynamo import _av, _key

    cid = old["corporation_id"]
    r_old = result_for(int(old["our_score"]), int(old["opponent_score"]))
    r_new = result_for(int(new["our_score"]), int(new["opponent_score"])) if new else None
    ops: list[dict[str, Any]] = []
    if new is None:
        ops.append({"Delete": {"TableName": table, "Key": {"PK": {"S": old["PK"]}, "SK": {"S": "WSW"}}}})
    else:
        item = {k: v for k, v in new.items() if k not in ("GSI1SK",)}
        item["GSI1SK"] = ws_sort_key(new)
        ops.append(
            {
                "Put": {
                    "TableName": table,
                    "Item": {k: _av(int(v) if isinstance(v, float) else v) for k, v in item.items()},
                }
            }
        )

    def add(key: dict[str, Any], deltas: dict[str, int]) -> None:
        deltas = {k: v for k, v in deltas.items() if v}
        if deltas:
            ops.append(
                {
                    "Update": {
                        "TableName": table,
                        "Key": key,
                        "UpdateExpression": "ADD " + ", ".join(f"#k{i} :v{i}" for i in range(len(deltas))),
                        "ExpressionAttributeNames": {f"#k{i}": k for i, k in enumerate(deltas)},
                        "ExpressionAttributeValues": {
                            f":v{i}": _av(v) for i, v in enumerate(deltas.values())
                        },
                    }
                }
            )

    def change() -> dict[str, int]:
        d = {r_old: -1}
        if r_new:
            d[r_new] = d.get(r_new, 0) + 1
        return d

    if r_old != r_new:
        add(_key(f"CORP#{cid}", "WSWSTATS"), change())
    for pid in players(old):
        if new is None or ws_sort_key(new) != ws_sort_key(old):  # else the Put below replaces it
            ops.append(
                {"Delete": {"TableName": table, "Key": _key(f"PLAYER#{pid}", f"WSP#{ws_sort_key(old)}")}}
            )
        if new is not None:
            hist = {k: v for k, v in player_ws_item(new).items() if v is not None}
            ops.append(
                {
                    "Put": {
                        "TableName": table,
                        "Item": {
                            **_key(f"PLAYER#{pid}", f"WSP#{ws_sort_key(new)}"),
                            **{k: _av(v) for k, v in hist.items()},
                        },
                    }
                }
            )
        if r_old != r_new:
            add(_key(f"PLAYER#{pid}", "WSREC"), change())
    client.transact_write_items(TransactItems=ops)


def plain(it: dict[str, Any]) -> dict[str, Any]:
    from decimal import Decimal

    return {k: (int(v) if isinstance(v, Decimal) else v) for k, v in it.items()}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("rows")
    ap.add_argument("corp_id")
    ap.add_argument("table")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--add-missing", action="store_true")
    args = ap.parse_args()
    rows = load_rows(args.rows)
    t = boto3.resource("dynamodb").Table(args.table)
    items = [plain(i) for i in corp_items(t, args.corp_id) if "our_score" in i]
    channel = [i for i in items if i.get("source") != "import"]
    imported = [i for i in items if i.get("source") == "import"]

    # 1. Site rows the channel already has.
    by_channel = pair(rows, channel, SAME_MATCH_DAYS, same_score=True)
    left = [r for r in rows if not any(r is a for a, _ in by_channel)]
    # 2. Imported matches: same score first (dates Year 1), then same opponent and result.
    first = pair(left, imported, FIX_DATE_DAYS, same_score=True)
    left2 = [r for r in left if not any(r is a for a, _ in first)]
    rest = [i for i in imported if not any(i is b for _, b in first)]
    second = pair(left2, rest, FIX_DATE_DAYS, same_score=False)
    fixes = first + second
    unmatched = [i for i in rest if not any(i is b for _, b in second)]

    def in_channel(it: dict[str, Any]) -> bool:
        return bool(it.get("ended_at")) and any(
            (int(c["our_score"]), int(c["opponent_score"]))
            == (int(it["our_score"]), int(it["opponent_score"]))
            and c.get("ended_at")
            and abs((day(c["ended_at"]) - day(it["ended_at"])).days) <= FIX_DATE_DAYS
            for c in channel
        )

    dupes = [i for i in unmatched if in_channel(i)]
    kept = [i for i in unmatched if not in_channel(i)]
    missing = [r for r in left2 if not any(r is a for a, _ in second)]

    changed = [
        (r, it)
        for r, it in fixes
        if (it.get("ended_at") or "")[:10] != r["ended"].isoformat()
        or (int(it["our_score"]), int(it["opponent_score"])) != (r["ours"], r["theirs"])
    ]
    print(f"{len(rows)} site rows: {len(by_channel)} in the channel, {len(fixes)} imported")
    print(f"{len(changed)} imported matches to date or correct; {len(dupes)} imported duplicates to remove")
    for r, it in changed:
        if it.get("ended_at") and (int(it["our_score"]), int(it["opponent_score"])) != (
            r["ours"],
            r["theirs"],
        ):
            print(
                f"  score {it['our_score']}-{it['opponent_score']} -> {r['ours']}-{r['theirs']} vs {r['opp']}"
            )
    for it in dupes:
        print(
            f"  duplicate: {(it.get('ended_at') or '')[:10]} vs {it['opponent_name']}"
            f" {it['our_score']}-{it['opponent_score']}"
        )
    for r in missing:
        print(f"  on the site only: {r['ended']} vs {r['opp']} {r['ours']}-{r['theirs']}")
    for it in kept:
        print(
            f"  imported, not on the site (kept): {it.get('period') or it.get('ended_at')}"
            f" vs {it['opponent_name']}"
        )
    on_site = {id(b) for _, b in by_channel}
    for c in channel:
        if id(c) not in on_site and c.get("ended_at"):
            print(
                f"  channel match not on the site: {c['ended_at'][:10]} vs {c.get('opponent_name')}"
                f" {c['our_score']}-{c['opponent_score']}"
            )
    print(
        f"{len(missing)} site matches the hub has nowhere"
        + ("" if args.add_missing else " (use --add-missing)")
    )
    if args.dry_run:
        return
    client = boto3.client("dynamodb")
    for r, it in changed:
        apply_change(client, args.table, *retime(it, r))
    for it in dupes:
        apply_change(client, args.table, it, None)
    if args.add_missing:
        from hshub.dynamo import DynamoStore

        store = DynamoStore(args.table)
        cname = channel[0]["corporation_name"] if channel else imported[0]["corporation_name"]
        added = 0
        for r in missing:
            tag = hashlib.sha256(f"{r['ended']}|{r['opp']}|{r['ours']}-{r['theirs']}".encode()).hexdigest()[
                :10
            ]
            added += store.record_imported_white_star(
                {
                    "white_star_id": f"site-{r['ended'].isoformat()}-{tag}",
                    "corporation_id": args.corp_id,
                    "corporation_name": cname,
                    "opponent_id": None,
                    "opponent_name": r["opp"],
                    "our_score": r["ours"],
                    "opponent_score": r["theirs"],
                    "started_at": f"{(r['ended'] - timedelta(days=5)).isoformat()}T00:00:00.000000Z",
                    "ended_at": f"{r['ended'].isoformat()}T00:00:00.000000Z",
                    "period": None,
                    "order": "",
                    "origin": "ws.tsl.rocks",
                    "players": [],
                }
            )
        print(f"added {added} matches from the site")
    print("done")


if __name__ == "__main__":
    main()
