"""Import Red Star Event history from the corp's RSE tracking workbook (.xlsx). Safe to repeat.

Imports:
  * each tracked corp's leaderboard place and official score per season, from the "RSE Team" sheet,
    filled in from the per-season leaderboard sheets ("Season 57", "All corps", ...) where the
    team sheet has no entry;
  * players' points per season from "All time list", only for seasons before the Discord channel
    existed (later seasons come from the channel itself, keyed by player id).

    python3 scripts/import_rse_sheet.py <workbook.xlsx> <table-name> [--dry-run]

Needs openpyxl (not a Lambda dependency: this runs on an operator's machine).
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from hshub.store import name_key, rse_event_for_season

# Column groups in the "RSE Team" sheet, and the corps they mean.
TEAM_CORPS = {
    "Titans": ("Ƭιтαηѕ Ф тєʀʀσƦ", "61696db57416971a365d3034c85eb5815c9ff04c0fbe5fa4be99689883df54af"),
    "3K": ("three kitties", "04ae72b5736fbdc80a2fe9e4c2baaad3258a1e0ef0acc8122295fb64d6b3d292"),
    "Nebulae Traders": (
        "Nebulae Traders",
        "bf2f9c50afbe2077dd734f484504f5167ee53a4c7f5315b9ab1cb0ee5620a39f",
    ),
    "Dark Monarchs": ("Dark Monarchs", "c23ec9ebc110eb3dd1c56d100e206f8e421ad61de0748f4c6229e6297d736b4c"),
    "Raptor Armada": ("Raptor Armada", "5964326e22b48ad60773cb2b0c3bc3650edca9d8e23962ec4ac9981c052d2b7b"),
}
FIRST_CHANNEL_SEASON = 37  # the Discord channel starts in April 2025: player data from then on is exact
# The sheet's "35.5" rows are seasons 35 and 36 together (they add up exactly to Titans' two
# scores). They are stored once, on season 36's event, marked as covering from season 35.
COMBINED_SEASONS = {35.5: (35, 36)}
TITANS = TEAM_CORPS["Titans"][1]


def _season(v: Any) -> int | None:
    if isinstance(v, (int, float)) and float(v).is_integer():
        return int(v)
    return None


def _int(v: Any) -> int | None:
    try:
        return round(float(v))
    except (TypeError, ValueError):
        return None


def team_ranks(wb: Any) -> dict[tuple[int, str], dict[str, Any]]:
    ws = wb["RSE Team"]
    rows = list(ws.iter_rows(values_only=True))
    head = next(i for i, r in enumerate(rows) if any(c in TEAM_CORPS for c in r if isinstance(c, str)))
    cols = {c: i for i, c in enumerate(rows[head]) if c in TEAM_CORPS}  # "Place" column; "points" is next
    out: dict[tuple[int, str], dict[str, Any]] = {}
    for r in rows[head + 2 :]:
        season = _season(r[2]) if len(r) > 2 else None
        if season is None or not isinstance(r[1], (date, datetime)):
            continue
        event = rse_event_for_season(season)
        drift = abs((r[1].date() if isinstance(r[1], datetime) else r[1]) - date.fromisoformat(event)).days
        if drift > 3:
            raise SystemExit(
                f"RSE Team: season {season} dated {r[1]:%Y-%m-%d}, expected the weekend of {event}"
            )
        for team, ci in cols.items():
            place, score = _int(r[ci]), _int(r[ci + 1])
            if place is None and score is None:
                continue
            name, cid = TEAM_CORPS[team]
            out[(season, cid)] = {
                "event": event,
                "corporation_id": cid,
                "name": name,
                "place": place,
                "score": score,
            }
    return out


def leaderboard_ranks(wb: Any) -> dict[tuple[int, str], dict[str, Any]]:
    """Our corps' rows in the per-season top-200 leaderboards, whatever each sheet's layout."""
    ours = {name_key(n): (n, cid) for n, cid in TEAM_CORPS.values()}
    out: dict[tuple[int, str], dict[str, Any]] = {}
    for ws in wb.worksheets:
        m = re.fullmatch(r"Season (\d+)", ws.title.strip())
        if not m and ws.title != "All corps":
            continue
        for r in ws.iter_rows(values_only=True):
            cells = list(r[:8])
            texts = [c for c in cells if isinstance(c, str)]
            hit = next((ours[k] for t in texts if (k := name_key(t.replace("(ours)", ""))) in ours), None)
            if hit is None:
                continue
            nums = [c for c in cells if isinstance(c, (int, float)) and not isinstance(c, bool)]
            if ws.title == "All corps":  # Corp, Rank, Score, Season
                place, score, season = _int(cells[1]), _int(cells[2]), _season(cells[3])
            elif m and len(nums) >= 3 and _season(nums[0]) == int(m.group(1)):  # season, rank, score, name
                season, place, score = int(m.group(1)), _int(nums[1]), _int(nums[2])
            else:  # rank, score (in that order) somewhere around the name
                season = int(m.group(1)) if m else None
                place = next((_int(c) for c in cells if isinstance(c, int) and 0 < c <= 1000), None)
                score = next((_int(c) for c in cells if isinstance(c, (int, float)) and c > 1000), None)
            if season is None or (place is None and score is None):
                continue
            name, cid = hit
            key = (season, cid)
            if key not in out:  # a season's own sheet comes before "All corps"
                out[key] = {
                    "event": rse_event_for_season(season),
                    "corporation_id": cid,
                    "name": name,
                    "place": place,
                    "score": score,
                }
    return out


def player_seasons(wb: Any) -> list[dict[str, Any]]:
    out = []
    for r in wb["All time list"].iter_rows(min_row=2, values_only=True):
        name, pts, _lvl, runs, season = (list(r[:5]) + [None] * 5)[:5]
        if not name or pts is None or season is None:
            continue
        covers_from = None
        if season in COMBINED_SEASONS:
            covers_from, season = COMBINED_SEASONS[season]
        if _season(season) is None or season >= FIRST_CHANNEL_SEASON:
            continue
        out.append(
            {
                "event": rse_event_for_season(int(season)),
                "name": str(name).strip(),
                "points": round(float(pts), 4),
                "runs": _int(runs) or 0,
                "corporation_id": TITANS,  # every pre-channel season adds up exactly to Titans' score
                "covers_from": covers_from,
            }
        )
    return out


def main() -> None:
    import openpyxl

    ap = argparse.ArgumentParser()
    ap.add_argument("workbook")
    ap.add_argument("table")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    wb = openpyxl.load_workbook(args.workbook, data_only=True, read_only=True)

    team, board = team_ranks(wb), leaderboard_ranks(wb)
    ranks = dict(team)
    conflicts = []
    for key, row in board.items():
        if key in ranks and (ranks[key]["place"], ranks[key]["score"]) != (row["place"], row["score"]):
            conflicts.append((key[0], row["name"], ranks[key], row))
        ranks[key] = row  # the leaderboard sheets are the game's own data; RSE Team is typed in
    players = player_seasons(wb)
    print(f"{len(team)} places from RSE Team, {len(ranks) - len(team)} more from the leaderboards")
    for (season, _), r in sorted(ranks.items()):
        if (season, r["corporation_id"]) not in team:
            print(f"  + season {season} {r['name']}: place {r['place']}, score {r['score']}")
    for season, name, a, b in conflicts:
        print(
            f"  season {season} {name}: leaderboard {b['place']}/{b['score']}"
            f" over RSE Team {a['place']}/{a['score']}"
        )
    print(f"{len(players)} player-season rows before season {FIRST_CHANNEL_SEASON}")
    if args.dry_run:
        return

    from hshub.dynamo import DynamoStore

    store = DynamoStore(args.table)
    known = {c["corporation_id"] for c in store.list_corps()}
    for r in ranks.values():
        store.record_red_star_rank(
            {**r, "corporation_id": r["corporation_id"] if r["corporation_id"] in known else None}
        )
    matched: Counter[str] = Counter()
    for p in players:
        found = store.find_player(p["name"])
        pid = found[0]["player_id"] if len(found) == 1 else None
        matched["by id" if pid else "name only"] += 1
        store.record_imported_player_event({**p, "player_id": pid})
    print(f"imported {len(ranks)} places; players {dict(matched)}")


if __name__ == "__main__":
    main()
