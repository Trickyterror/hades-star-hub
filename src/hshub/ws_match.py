"""One White Star match from our corp's side: who played, their kills and losses, the score as
relics were delivered, and every post in order. Built from the corp channel's match record and
its live posts (ship destroyed, warped out, relic delivered)."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

WS_DAYS = 5


def _ours(e: dict[str, Any]) -> bool:
    return bool((e.get("details") or {}).get("IsOurShip"))


def _who(e: dict[str, Any], role: str) -> dict[str, str] | None:
    return next((p for p in e.get("players", []) if p["role"] == role), None)


RELIC_WINDOW_S = 60  # a relic post and its transport's warp-out share a timestamp


def _t(at: str) -> datetime:
    return datetime.strptime(at[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=UTC)


def relic_credits(posts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Who scored each of our relic deliveries. The post doesn't say, but the transport that
    delivered warps out at the same moment: credit it with the relics and the points they put
    on the board. A delivery with no transport beside it is left unclaimed (player None)."""
    warps = [
        e
        for e in posts
        if e["event_type"] == "WhiteStarShipWarpedOut"
        and _ours(e)
        and (e.get("details") or {}).get("ShipType") == "Transport"
        and _who(e, "Player")
    ]
    used: set[int] = set()
    out = []
    last_score = 0
    for e in sorted(posts, key=lambda x: x["at"]):
        if e["event_type"] != "WhiteStarRelicDelivered":
            continue
        d = e.get("details") or {}
        score = e.get("our_score")
        points = score - last_score if isinstance(score, int) else None
        if isinstance(score, int):
            last_score = max(last_score, score)
        relics = d.get("OurRelicsDelivered")
        if not isinstance(relics, int) or relics <= 0:
            continue
        near = [
            (abs((_t(w["at"]) - _t(e["at"])).total_seconds()), i)
            for i, w in enumerate(warps)
            if i not in used and abs((_t(w["at"]) - _t(e["at"])).total_seconds()) <= RELIC_WINDOW_S
        ]
        who = None
        if near:
            _gap, i = min(near)
            used.add(i)
            who = _who(warps[i], "Player")
        out.append(
            {"at": e["at"], "relics": relics, "points": points if points and points > 0 else 0, "player": who}
        )
    return out


def match_view(m: dict[str, Any], activity: list[dict[str, Any]], team_name: str | None) -> dict[str, Any]:
    """m: the stored channel match; activity: its posts (any order)."""
    posts = sorted(activity, key=lambda e: e["at"])
    started = m.get("started_at")
    end = m.get("ended_at")
    if not end and started:
        end_planned = datetime.strptime(started[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=UTC) + timedelta(
            days=WS_DAYS
        )
    roster = {p["player_id"]: p["name"] for p in m.get("our_participants") or []}
    stats: dict[str, Counter[str]] = {pid: Counter() for pid in roster}
    names = dict(roster)
    enemies: dict[str, dict[str, Any]] = {}
    lost_ships: dict[str, Counter[str]] = {pid: Counter() for pid in roster}
    kill_ships: dict[str, Counter[str]] = {}  # our pilot -> enemy ship types destroyed
    grid_kills: dict[str, Counter[str]] = {}  # our pilot -> enemy pilot -> ships of theirs destroyed
    grid_losses: dict[str, Counter[str]] = {}  # our pilot -> enemy pilot -> ships of ours they destroyed
    fits: dict[str, dict[str, dict[str, Any]]] = {}  # player -> ship -> latest fit
    scores = []
    relics = {"ours": None, "theirs": None}
    for e in posts:
        t, d = e["event_type"], e.get("details") or {}
        owner, hit = _who(e, "Player"), _who(e, "LastDamagedBy")
        if t == "WhiteStarShipDestroyed" and owner:
            if _ours(e):
                names.setdefault(owner["player_id"], owner["name"])
                stats.setdefault(owner["player_id"], Counter())["lost"] += 1
                lost_ships.setdefault(owner["player_id"], Counter())[str(d.get("ShipType") or "Ship")] += 1
                if hit:
                    foe = enemies.setdefault(hit["player_id"], {"name": hit["name"], "kills": 0, "lost": 0})
                    foe["kills"] += 1
                    grid_losses.setdefault(owner["player_id"], Counter())[hit["player_id"]] += 1
            else:
                foe = enemies.setdefault(owner["player_id"], {"name": owner["name"], "kills": 0, "lost": 0})
                foe["lost"] += 1
                if hit:
                    names.setdefault(hit["player_id"], hit["name"])
                    stats.setdefault(hit["player_id"], Counter())["kills"] += 1
                    kill_ships.setdefault(hit["player_id"], Counter())[str(d.get("ShipType") or "Ship")] += 1
                    grid_kills.setdefault(hit["player_id"], Counter())[owner["player_id"]] += 1
        elif t == "WhiteStarShipWarpedOut" and owner and _ours(e):
            names.setdefault(owner["player_id"], owner["name"])
            stats.setdefault(owner["player_id"], Counter())["warps"] += 1
        elif t == "WhiteStarShipWarpedIn" and owner and _ours(e):
            names.setdefault(owner["player_id"], owner["name"])
            stats.setdefault(owner["player_id"], Counter())["entries"] += 1
        if t.startswith("WhiteStarShip") and owner and _ours(e) and e.get("modules"):
            ship = str(d.get("ShipType") or "Ship")
            fits.setdefault(owner["player_id"], {})[ship] = {
                "ship": ship,
                "level": d.get("ShipLevel"),
                "modules": e["modules"],
            }  # the latest post wins
        elif t == "WhiteStarRelicDelivered":
            if isinstance(e.get("our_score"), int):
                scores.append({"at": e["at"], "ours": e["our_score"], "theirs": e.get("opponent_score")})
            relics = {
                "ours": d.get("OurRelicsDelivered", relics["ours"]),
                "theirs": d.get("OpponentRelicsDelivered", relics["theirs"]),
            }
    credits = relic_credits(posts)
    for c in credits:
        if c["player"]:
            pid = c["player"]["player_id"]
            names.setdefault(pid, c["player"]["name"])
            stats.setdefault(pid, Counter())["relics"] += c["relics"]
            stats[pid]["points"] += c["points"]
    players = sorted(
        (
            {
                "player_id": pid,
                "name": names[pid],
                "in_roster": pid in roster,
                "kills": c["kills"],
                "relics": c["relics"],
                "points": c["points"],
                "lost": c["lost"],
                "warps": c["warps"],
                "entries": c["entries"],
                "ships": sorted((fits.get(pid) or {}).values(), key=lambda f: f["ship"]),
                "lost_ships": dict(lost_ships.get(pid) or {}),
                "kill_ships": dict((kill_ships.get(pid) or Counter()).most_common()),
            }
            for pid, c in stats.items()
        ),
        key=lambda r: (-r["points"], -r["kills"], r["lost"], r["name"].casefold()),
    )
    kills = sum(r["kills"] for r in players)
    lost = sum(r["lost"] for r in players)
    return {
        "white_star_id": m["white_star_id"],
        "corporation_id": m["corporation_id"],
        "corporation_name": m["corporation_name"],
        "opponent_id": m.get("opponent_id"),
        "opponent_name": m["opponent_name"],
        "opponent_participants": m.get("opponent_participants"),
        "team": m.get("team"),
        "team_name": team_name,
        "is_underdog": m.get("is_underdog"),
        "started_at": started,
        "ended_at": m.get("ended_at"),
        "scheduled_end": None if end or not started else end_planned.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "score": m.get("our_score"),
        "opponent_score": m.get("opponent_score"),
        "xp_gained": m.get("xp_gained"),
        "players": players,
        "enemies": sorted(
            ({"player_id": k, **v} for k, v in enemies.items()),
            key=lambda r: (-r["kills"], -r["lost"], r["name"]),
        ),
        "totals": {"kills": kills, "lost": lost, "relics": relics},
        "scores": scores,
        "relic_credits": credits,
        "grid": {
            "kills": {k: dict(v) for k, v in grid_kills.items()},
            "losses": {k: dict(v) for k, v in grid_losses.items()},
        },
        "unclaimed_relics": sum(c["relics"] for c in credits if not c["player"]),
        "posts": len(posts),
    }


KILL_TYPES = ["Battleship", "Transport", "Miner", "Flagship"]


def combat_totals(activity: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Each player's White Star combat across every match: kills by the enemy ship type, total
    kills, relics delivered and the points they scored (credited as in relic_credits), ships lost,
    and the same per match ("matches": White Star id -> counts). A kill is counted from
    the killer's own corp post (the enemy ship's IsOurShip is false there), so a match between
    two of our corps isn't counted twice."""
    out: dict[str, dict[str, Any]] = {}

    def row(pid: str, wid: str) -> tuple[dict[str, Any], dict[str, int]]:
        r = out.setdefault(
            pid, {"kills": 0, "kills_by": {}, "relics": 0, "points": 0, "lost": 0, "matches": {}}
        )
        return r, r["matches"].setdefault(wid, {"kills": 0, "relics": 0, "points": 0, "lost": 0})

    by_match: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for e in activity:
        if e.get("white_star_id"):
            by_match.setdefault((e["white_star_id"], e["corporation_id"]), []).append(e)
        if e["event_type"] != "WhiteStarShipDestroyed":
            continue
        owner, hit = _who(e, "Player"), _who(e, "LastDamagedBy")
        wid = str(e.get("white_star_id") or "")
        if _ours(e) and owner:
            r, m = row(owner["player_id"], wid)
            r["lost"] += 1
            m["lost"] += 1
        elif not _ours(e) and hit:
            r, m = row(hit["player_id"], wid)
            ship = str((e.get("details") or {}).get("ShipType") or "Ship")
            r["kills"] += 1
            m["kills"] += 1
            r["kills_by"][ship] = r["kills_by"].get(ship, 0) + 1
    for (wid, _cid), posts in by_match.items():
        for c in relic_credits(posts):
            if c["player"]:
                r, m = row(c["player"]["player_id"], wid)
                for k in ("relics", "points"):
                    r[k] += c[k]
                    m[k] += c[k]
    return out
