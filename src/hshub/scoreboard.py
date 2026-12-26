"""A live scoreboard post for one White Star team (Kronos): the score, time left, both teams'
pilots and ships (ships that are out show when they're back), both corps' White Star records and
a rough win chance. One post that keeps itself current.

Sources: the score from the match thread's tally (the game's relic posts); both teams' ships
from the live White Star file (read every 5 minutes); ships that are out from the game's ship
destroyed posts (with their return time); records from finished matches.
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timedelta
from typing import Any

from . import settings, ws_ops
from .whitestar import SHIPS_PREFIX
from .ws_signups import asset_url

KEY = "scoreboard:"
PREP = timedelta(hours=12)  # the battle begins 12 hours after the start
SHORT = {"Battleship": "BS", "Transport": "TS", "Miner": "MN", "Flagship": "FS"}
DOT = {"Battleship": "🔴", "Transport": "🟡", "Miner": "🟣"}  # red, yellow, purple
SUPPORT = ("Transport", "Miner")
RED, GRAY = 0xD62830, 0x4F545C
BRAND = "TITANS OF TERROR · WHITE STAR COMMAND"
LEGEND = (
    "🔴 Battleship  🟡 Transport  🟣 Miner  💀 destroyed, back in … or out for the match  "
    "⏸️ not in the star  ·  "
    "Updates every minute · the win "
    "chance is a rough guess from score, time, ships in the fight, levels and records"
)


def config() -> dict[str, Any]:
    """{"channel", "corp", "team" ("A" first slot / "B" second), "name"}; {} when off."""
    try:
        c = json.loads(settings.get("SCOREBOARD", "") or "{}")
    except ValueError:
        return {}
    if not isinstance(c, dict) or not str(c.get("channel", "")).isdigit() or not c.get("corp"):
        return {}
    return {"channel": str(c["channel"]), "corp": str(c["corp"]), "team": str(c.get("team", "A")),
            "name": str(c.get("name", "Kronos"))}  # fmt: skip


def _t(s: Any) -> datetime | None:
    if not isinstance(s, str):
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def record(rows: list[dict[str, Any]], skip: str = "") -> tuple[int, int, int]:
    done = [r for r in rows if r.get("result") and r.get("match_id") != skip]
    return (sum(r["result"] == "win" for r in done), sum(r["result"] == "loss" for r in done),
            sum(r["result"] == "draw" for r in done))  # fmt: skip


def _rate(rec: tuple[int, int, int]) -> float:
    wins, losses, draws = rec
    return (wins + 0.5 * draws + 1) / (wins + losses + draws + 2)  # smoothed: no record counts as 50%


def avg_battleship(roster: dict[str, Any]) -> float | None:
    levels = [lvl for p in roster.values() for kind, lvl in p.get("ships") or [] if kind == "Battleship"]
    return sum(levels) / len(levels) if levels else None


def readiness(roster: dict[str, Any], players: int) -> dict[str, Any]:
    """How much of a full lineup is in the fight: every pilot with a battleship and a support
    ship (transport or miner). The live file lists only ships in the star, so a destroyed or
    never-sent ship counts as missing. Battleships weigh double. {"bs", "support", "players",
    "ready" 0-1}."""
    bs = sum(1 for p in roster.values() if any(k == "Battleship" for k, _l in p.get("ships") or []))
    sup = sum(1 for p in roster.values() if any(k in SUPPORT for k, _l in p.get("ships") or []))
    n = max(players, len(roster), 1)
    return {"bs": bs, "support": sup, "players": n, "ready": (2 * bs + sup) / (3 * n)}


def win_chance(
    us: int, them: int, left: float, bs_us: float | None, bs_them: float | None,
    rate_us: float, rate_them: float, ready_us: float = 1.0, ready_them: float = 1.0,
) -> float:  # fmt: skip
    """A rough chance we win, 0-1: the lead weighed against how much can still change (more
    time left, more swing); a nudge for higher battleship levels and better records that counts
    for more the more time is left; and how much of each lineup is in the fight right now (ships
    lost or never sent)."""
    left = min(max(left, 0.0), 1.0)
    swing = max(2.0, (us + them + 6) * math.sqrt(max(left, 0.02)))
    z = (us - them) / swing
    if bs_us is not None and bs_them is not None:
        z += 0.35 * (bs_us - bs_them) * left
    z += 1.5 * (rate_us - rate_them) * left
    z += 2.0 * (ready_us - ready_them) * max(left, 0.15)
    p = 1 / (1 + math.exp(-1.7 * z))
    return min(max(p, 0.03), 0.97)


def _ts(t: datetime, style: str = "R") -> str:
    return f"<t:{int(t.timestamp())}:{style}>"


def _bar(p: float, width: int = 10) -> str:
    n = round(p * width)
    return "🟥" * n + "⬛" * (width - n)


def destroyed_ships(activity: list[dict[str, Any]], wid: str) -> dict[tuple[str, str], tuple[datetime, int]]:
    """Each pilot's latest destroyed ship of each type in this match: (player id, ship type) ->
    (when it's back, its level), whether or not it's back yet."""
    out: dict[tuple[str, str], tuple[datetime, int]] = {}
    for e in activity:
        if e.get("white_star_id") != wid or e.get("event_type") != "WhiteStarShipDestroyed":
            continue
        # In the last 18 hours the game posts no return time: the ship is out for the match.
        at = _t(e.get("at"))
        back = _t((e.get("details") or {}).get("ReturnTime")) or (at + ws_ops.RETURN_AFTER if at else None)
        who = next((p for p in e.get("players") or [] if p.get("role") == "Player"), None)
        kind = (e.get("details") or {}).get("ShipType")
        if back and who and kind:
            key = (who["player_id"], str(kind))
            level = int((e.get("details") or {}).get("ShipLevel") or 0)
            if key not in out or back > out[key][0]:
                out[key] = (back, level)
    return out


def out_ships(
    activity: list[dict[str, Any]], wid: str, now: datetime
) -> dict[tuple[str, str], tuple[datetime, int]]:
    """Ships destroyed and not back yet: (player id, ship type) -> (when it's back, its level)."""
    return {k: v for k, v in destroyed_ships(activity, wid).items() if v[0] > now}


def slots(
    roster: dict[str, Any],
    destroyed: dict[tuple[str, str], tuple[datetime, int]],
    now: datetime | None = None,
    end: datetime | None = None,
) -> list[dict[str, Any]]:
    """Each pilot's battleship and support ship, by name: {"player_id", "name", "battleship",
    "support"}, each {"state", "type", "level", "back"}. state: "in" (in the star), "out"
    (destroyed, back at "back"), "gone" (destroyed, can't come back before the end), "back"
    (back but not put back in) or "none" (never sent). The live file lists only ships in the star."""
    out = []
    for pid, p in sorted(roster.items(), key=lambda x: x[1]["name"].casefold()):
        here = {str(k): int(lv) for k, lv in p.get("ships") or []}
        mine = {k: v for (who, k), v in destroyed.items() if who == pid}
        row: dict[str, Any] = {"player_id": pid, "name": p["name"]}
        for slot in ("battleship", "support"):
            kinds = ["Battleship"] if slot == "battleship" else list(SUPPORT)
            in_star = next((k for k in kinds if k in here), None)
            lost = max(((k, mine[k]) for k in kinds if k in mine), key=lambda x: x[1][0], default=None)
            if in_star:
                row[slot] = {"state": "in", "type": in_star, "level": here[in_star], "back": None}
            elif lost:
                kind, (back, lvl) = lost
                state = (
                    "gone"
                    if end is not None and back >= end
                    else "out"
                    if now is None or back > now
                    else "back"
                )
                row[slot] = {"state": state, "type": kind, "level": lvl or None, "back": back.isoformat()}
            else:
                row[slot] = {"state": "none", "type": None, "level": None, "back": None}
        out.append(row)
    return out


def roster_lines(
    roster: dict[str, Any],
    destroyed: dict[tuple[str, str], tuple[datetime, int]],
    now: datetime | None = None,
    end: datetime | None = None,
) -> list[str]:
    """Each pilot with a battleship and a support ship: in the star (🔴 BS6), destroyed and
    counting down to its return (struck through), out for the match, back but not put back in
    the star yet, or never sent."""
    lines = []
    for row in slots(roster, destroyed, now, end):
        bits = []
        for slot in ("battleship", "support"):
            x = row[slot]
            if x["state"] == "none":
                bits.append("🔴 ⏸️ not in" if slot == "battleship" else "🟡🟣 ⏸️ not in")
                continue
            tag = f"{DOT[x['type']]} {SHORT[x['type']]}{x['level'] or ''}"
            back = _t(x["back"])
            bits.append(
                {
                    "in": tag,
                    "gone": f"~~{tag}~~ 💀 out for the match",
                    "out": f"~~{tag}~~ 💀 {_ts(back)}" if back else f"~~{tag}~~ 💀",
                    "back": f"{tag} ⏸️ not back in",
                }[x["state"]]
            )
        lines.append(f"**{row['name'][:20]}** ┃ " + "  ".join(bits))
    return lines


def _fields(title: str, lines: list[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    cur = ""
    for ln in lines:
        if cur and len(cur) + len(ln) + 1 > 1000:
            out.append({"name": title if not out else f"{title} (cont.)", "value": cur, "inline": False})
            cur = ""
        cur = f"{cur}\n{ln}" if cur else ln
    out.append({"name": title if not out else f"{title} (cont.)", "value": cur or "–", "inline": False})
    return out


def snapshot(store: Any, state: dict[str, Any], team: str, name: str, now: datetime) -> dict[str, Any]:
    """Where a followed White Star stands now: score, times, both rosters and their ships, records,
    average battleships, battle-ready and the win chance (shared by the post and the site)."""
    cid = state["corporation_id"]
    wid, opp = state["white_star_id"], state.get("opponent") or "the enemy"
    start = _t(state["started_at"]) or now
    board = store.ws_boards(SHIPS_PREFIX + cid) or {}
    live = next((m for m in board.get("matches") or []
                 if (t := _t(m.get("start"))) and abs((t - start).total_seconds()) <= 600), None)  # fmt: skip
    end = _t((live or {}).get("end")) or start + timedelta(days=5)
    us, them = (state.get("score") or [0, 0])[:2]
    ours_roster = (live or {}).get("ours") or {
        p["player_id"]: {"name": p["name"], "ships": []} for p in state.get("players") or []
    }
    theirs_roster = (live or {}).get("theirs") or {}
    destroyed = destroyed_ships(store.white_star_activity(3000), wid)
    opp_id = state.get("opponent_id") or (live or {}).get("opponent_id") or ""
    mine_rows = store.corp_white_stars(cid, 300)
    team_rows = [r for r in mine_rows if r.get("team") in (name, team)] or mine_rows
    rec_us = record(team_rows, wid)
    rec_them = record(store.corp_white_stars(opp_id, 300), wid) if opp_id else (0, 0, 0)
    battle = start + PREP
    span = max((end - battle).total_seconds(), 1)
    left = 1.0 if now < battle else max(0.0, (end - now).total_seconds() / span)
    bs_us, bs_them = avg_battleship(ours_roster), avg_battleship(theirs_roster)
    r_us = readiness(ours_roster, len(state.get("players") or []))
    r_them = readiness(theirs_roster, len(theirs_roster))
    p = win_chance(us, them, left, bs_us, bs_them, _rate(rec_us), _rate(rec_them),
                   r_us["ready"], r_them["ready"] if theirs_roster else r_us["ready"])  # fmt: skip

    return {
        "opponent": opp, "start": start, "end": end, "battle": battle, "score": (us, them),
        "ours_roster": ours_roster, "theirs_roster": theirs_roster, "destroyed": destroyed,
        "rec_us": rec_us, "rec_them": rec_them, "bs_us": bs_us, "bs_them": bs_them,
        "ready_us": r_us, "ready_them": r_them, "win": p,
    }  # fmt: skip


def live_view(store: Any, state: dict[str, Any], team: str, name: str, now: datetime) -> dict[str, Any]:
    """The site's live section for a running followed White Star (plain values only)."""
    snap = snapshot(store, state, team, name, now)
    end = snap["end"]

    def ready(r: dict[str, Any]) -> dict[str, Any]:
        return {k: r[k] for k in ("bs", "support", "players", "ready")}

    return {
        "score": list(snap["score"]), "end": end.isoformat(), "battle_begins": snap["battle"].isoformat(),
        "win_chance": round(snap["win"], 3), "record": list(snap["rec_us"]),
        "opponent_record": list(snap["rec_them"]), "avg_battleship": snap["bs_us"],
        "opponent_avg_battleship": snap["bs_them"], "ready": ready(snap["ready_us"]),
        "opponent_ready": ready(snap["ready_them"]) if snap["theirs_roster"] else None,
        "ours": slots(snap["ours_roster"], snap["destroyed"], now, end),
        "theirs": slots(snap["theirs_roster"], snap["destroyed"], now, end),
    }  # fmt: skip


def build(store: Any, cfg: dict[str, Any], now: datetime) -> dict[str, Any]:
    """The scoreboard post for the team's running White Star (or a note that none is)."""
    title = f"⚔️ {cfg['name']} scoreboard"
    active = [r for r in store.corp_channel_active_white_stars(cfg["corp"]) if r.get("team") == cfg["team"]]
    state = store.ws_boards(ws_ops.STATE_PREFIX + active[0]["white_star_id"]) if active else None
    if not state or state.get("status") != "running":
        e = {"title": title, "description": f"No {cfg['name']} White Star running right now. "
             "This post comes alive when the next one starts.", "color": RED}  # fmt: skip
        return {"embeds": [e]}
    snap = snapshot(store, state, cfg["team"], cfg["name"], now)
    opp, end, battle = snap["opponent"], snap["end"], snap["battle"]
    us, them = snap["score"]
    ours_roster, theirs_roster, destroyed = snap["ours_roster"], snap["theirs_roster"], snap["destroyed"]
    rec_us, rec_them, bs_us, bs_them = snap["rec_us"], snap["rec_them"], snap["bs_us"], snap["bs_them"]
    r_us, r_them, p = snap["ready_us"], snap["ready_them"], snap["win"]

    def rec_text(r: tuple[int, int, int]) -> str:
        return f"{r[0]}–{r[1]}" + (f"–{r[2]}" if r[2] else "")

    def ready_text(r: dict[str, Any]) -> str:
        n = r["players"]
        return f"**{round(r['ready'] * 100)}%** (🔴 {r['bs']}/{n} · 🟡🟣 {r['support']}/{n})"

    name = cfg["name"]
    when = (f"Prep ends {_ts(battle)} · match ends {_ts(end, 'f')}" if now < battle
            else f"Ends **{_ts(end)}** · {_ts(end, 'f')}")  # fmt: skip
    head = [
        f"# {name}  {us}  ⚔️  {them}  {opp}",
        f"⏳ {when}",
        "",
        f"**Win chance  {round(p * 100)}%**",
        f"{_bar(p)}",
        "",
        f"📊 **Records**   {name} {rec_text(rec_us)}  ┃  {opp} {rec_text(rec_them)}",
    ]
    if bs_us is not None and bs_them is not None:
        head.append(f"🚀 **Avg battleship**   {name} {bs_us:.1f}  ┃  {opp} {bs_them:.1f}")
    head.append(f"🛡️ **Battle-ready**   {name} {ready_text(r_us)}")
    if theirs_roster:
        head.append(f"\u2003\u2003\u2003\u2003{opp} {ready_text(r_them)}")  # em spaces: Discord keeps them
    header: dict[str, Any] = {
        "author": {"name": f"Ф  {BRAND}"},
        "title": f"{name.upper()} SCOREBOARD · WS#{state.get('number', '?')}",
        "description": "\n".join(head),
        "color": RED,
    }
    brand = asset_url("ws-brand.png")
    if brand:
        header["thumbnail"] = {"url": brand}
        header["author"]["icon_url"] = brand
    theirs = (
        roster_lines(theirs_roster, destroyed, now, end)
        if theirs_roster
        else ["*Ships show once the live White Star file has them.*"]
    )
    mine = {
        "title": f"🔴 {name} · {len(ours_roster)} pilots",
        "description": "\n".join(roster_lines(ours_roster, destroyed, now, end))[:4000],
        "color": RED,
    }
    enemy = {
        "title": f"⚫ {opp} · {len(theirs_roster)} pilots"[:256],
        "description": "\n".join(theirs)[:4000],
        "color": GRAY,
        "footer": {"text": LEGEND, **({"icon_url": brand} if brand else {})},
    }
    return {"embeds": [header, mine, enemy]}
