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

KEY = "scoreboard:"
PREP = timedelta(hours=12)  # the battle begins 12 hours after the start
SHORT = {"Battleship": "BS", "Transport": "TS", "Miner": "MN", "Flagship": "FS"}
RED = 0xD62830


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


def win_chance(us: int, them: int, left: float, bs_us: float | None, bs_them: float | None,
               rate_us: float, rate_them: float) -> float:  # fmt: skip
    """A rough chance we win, 0-1: the lead weighed against how much can still change (more
    time left, more swing), with a nudge for higher battleship levels and better records that
    counts for more the more time is left."""
    left = min(max(left, 0.0), 1.0)
    swing = max(2.0, (us + them + 6) * math.sqrt(max(left, 0.02)))
    z = (us - them) / swing
    if bs_us is not None and bs_them is not None:
        z += 0.35 * (bs_us - bs_them) * left
    z += 1.5 * (rate_us - rate_them) * left
    p = 1 / (1 + math.exp(-1.7 * z))
    return min(max(p, 0.03), 0.97)


def _ts(t: datetime, style: str = "R") -> str:
    return f"<t:{int(t.timestamp())}:{style}>"


def _bar(p: float, width: int = 12) -> str:
    n = round(p * width)
    return "▰" * n + "▱" * (width - n)


def out_ships(
    activity: list[dict[str, Any]], wid: str, now: datetime
) -> dict[tuple[str, str], tuple[datetime, int]]:
    """Ships destroyed and not back yet: (player id, ship type) -> (when it's back, its level)."""
    out: dict[tuple[str, str], tuple[datetime, int]] = {}
    for e in activity:
        if e.get("white_star_id") != wid or e.get("event_type") != "WhiteStarShipDestroyed":
            continue
        back = _t((e.get("details") or {}).get("ReturnTime"))
        who = next((p for p in e.get("players") or [] if p.get("role") == "Player"), None)
        kind = (e.get("details") or {}).get("ShipType")
        if back and who and kind and back > now:
            key = (who["player_id"], str(kind))
            level = int((e.get("details") or {}).get("ShipLevel") or 0)
            if key not in out or back > out[key][0]:
                out[key] = (back, level)
    return out


def roster_lines(roster: dict[str, Any], out: dict[tuple[str, str], tuple[datetime, int]]) -> list[str]:
    """Each pilot and their ships; a destroyed ship (gone from the live file) shows struck
    through with when it's back."""
    lines = []
    for pid, p in sorted(roster.items(), key=lambda x: x[1]["name"].casefold()):
        bits = []
        ships = [(str(k), int(lv)) for k, lv in p.get("ships") or []]
        for (who, kind), (_b, lvl) in out.items():
            if who == pid and kind not in {k for k, _l in ships}:
                ships.append((kind, lvl))
        for kind, lvl in sorted(ships, key=lambda s: ["Battleship", "Transport", "Miner"].index(s[0])
                                if s[0] in ("Battleship", "Transport", "Miner") else 9):  # fmt: skip
            tag = f"{SHORT.get(kind, kind[:2].upper())}{lvl or ''}"
            gone = out.get((pid, kind))
            bits.append(f"~~{tag}~~ 💀 back {_ts(gone[0])}" if gone else tag)
        lines.append(f"**{p['name'][:20]}** · " + (" · ".join(bits) if bits else "no ships seen"))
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


def build(store: Any, cfg: dict[str, Any], now: datetime) -> dict[str, Any]:
    """The scoreboard post for the team's running White Star (or a note that none is)."""
    title = f"⚔️ {cfg['name']} scoreboard"
    active = [r for r in store.corp_channel_active_white_stars(cfg["corp"]) if r.get("team") == cfg["team"]]
    state = store.ws_boards(ws_ops.STATE_PREFIX + active[0]["white_star_id"]) if active else None
    if not state or state.get("status") != "running":
        e = {"title": title, "description": f"No {cfg['name']} White Star running right now. "
             "This post comes alive when the next one starts.", "color": RED}  # fmt: skip
        return {"embeds": [e]}
    wid, opp = state["white_star_id"], state.get("opponent") or "the enemy"
    start = _t(state["started_at"]) or now
    board = store.ws_boards(SHIPS_PREFIX + cfg["corp"]) or {}
    live = next((m for m in board.get("matches") or []
                 if (t := _t(m.get("start"))) and abs((t - start).total_seconds()) <= 600), None)  # fmt: skip
    end = _t((live or {}).get("end")) or start + timedelta(days=5)
    us, them = (state.get("score") or [0, 0])[:2]
    ours_roster = (live or {}).get("ours") or {
        p["player_id"]: {"name": p["name"], "ships": []} for p in state.get("players") or []
    }
    theirs_roster = (live or {}).get("theirs") or {}
    out = out_ships(store.white_star_activity(3000), wid, now)
    opp_id = state.get("opponent_id") or (live or {}).get("opponent_id") or ""
    mine_rows = store.corp_white_stars(cfg["corp"], 300)
    team_rows = [r for r in mine_rows if r.get("team") in (cfg["name"], cfg["team"])] or mine_rows
    rec_us = record(team_rows, wid)
    rec_them = record(store.corp_white_stars(opp_id, 300), wid) if opp_id else (0, 0, 0)
    battle = start + PREP
    span = max((end - battle).total_seconds(), 1)
    left = 1.0 if now < battle else max(0.0, (end - now).total_seconds() / span)
    bs_us, bs_them = avg_battleship(ours_roster), avg_battleship(theirs_roster)
    p = win_chance(us, them, left, bs_us, bs_them, _rate(rec_us), _rate(rec_them))
    out_us = sum(1 for (pid, _k) in out if pid in ours_roster)
    out_them = sum(1 for (pid, _k) in out if pid in theirs_roster)

    def rec_text(r: tuple[int, int, int]) -> str:
        return f"{r[0]}–{r[1]}" + (f"–{r[2]}" if r[2] else "")

    lines = [
        f"## {cfg['name']} **{us}** – **{them}** {opp}",
        (
            f"⏳ Prep ends {_ts(battle)} · match ends {_ts(end, 'f')}"
            if now < battle
            else f"⏳ Ends **{_ts(end)}** ({_ts(end, 'f')})"
        ),
        f"🎲 Win chance: **{round(p * 100)}%** {_bar(p)}",
        f"📊 Records: {cfg['name']} **{rec_text(rec_us)}** · {opp} **{rec_text(rec_them)}**",
    ]
    if bs_us is not None and bs_them is not None:
        lines.append(f"🚀 Avg battleship: {cfg['name']} **{bs_us:.1f}** · {opp} **{bs_them:.1f}**")
    lines.append(f"💀 Ships out: {cfg['name']} **{out_us}** · {opp} **{out_them}**")
    fields = _fields(f"{cfg['name']} ({len(ours_roster)})", roster_lines(ours_roster, out))
    theirs = (
        roster_lines(theirs_roster, out)
        if theirs_roster
        else ["Ships show once the live White Star file has them."]
    )
    fields += _fields(f"{opp} ({len(theirs_roster)})"[:250], theirs)
    e = {
        "title": f"{title} · WS#{state.get('number', '?')}",
        "description": "\n".join(lines),
        "color": RED,
        "fields": fields[:25],
        "footer": {"text": "Updates every minute · BS battleship, TS transport, MN miner · "
                           "the win chance is a rough guess from score, time, levels and records"},
    }  # fmt: skip
    return {"embeds": [e]}
