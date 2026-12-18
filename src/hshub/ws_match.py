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
            else:
                foe = enemies.setdefault(owner["player_id"], {"name": owner["name"], "kills": 0, "lost": 0})
                foe["lost"] += 1
                if hit:
                    names.setdefault(hit["player_id"], hit["name"])
                    stats.setdefault(hit["player_id"], Counter())["kills"] += 1
                    kill_ships.setdefault(hit["player_id"], Counter())[str(d.get("ShipType") or "Ship")] += 1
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
    players = sorted(
        (
            {
                "player_id": pid,
                "name": names[pid],
                "in_roster": pid in roster,
                "kills": c["kills"],
                "lost": c["lost"],
                "warps": c["warps"],
                "entries": c["entries"],
                "ships": sorted((fits.get(pid) or {}).values(), key=lambda f: f["ship"]),
                "lost_ships": dict(lost_ships.get(pid) or {}),
                "kill_ships": dict((kill_ships.get(pid) or Counter()).most_common()),
            }
            for pid, c in stats.items()
        ),
        key=lambda r: (-r["kills"], r["lost"], r["name"].casefold()),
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
        "posts": len(posts),
    }
