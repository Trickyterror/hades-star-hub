"""The weekly digest: what the corps did in the last seven days, posted every Monday.

For each corp: Red Stars run, White Star results and Quantum Star totals. Then the family's top
Red Star runners, and members whose first tracked Red Star was this week. No ranking of ice planet
boosters: a high count can mean someone took more than their share.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timedelta
from typing import Any

from . import quantum, settings
from .models import iso

KEY = "digest"  # store.ws_boards key: the last week posted
WEEK = timedelta(days=7)
RED, NAVY = 0xE74C3C, 0x1F2A44
EMOJI = {"win": "🏆", "loss": "💀", "draw": "🤝"}


def config() -> dict[str, Any]:
    """{"channel": id, "weekday": 0 (Monday), "hour": UTC hour}, or {} when off."""
    try:
        c = json.loads(settings.get("DIGEST", "") or "{}")
    except ValueError:
        return {}
    if not isinstance(c, dict) or not str(c.get("channel", "")).isdigit():
        return {}
    return {"channel": str(c["channel"]), "weekday": int(c.get("weekday", 0)), "hour": int(c.get("hour", 16))}


def week_id(now: datetime) -> str:
    y, w, _ = now.isocalendar()
    return f"{y}-W{w:02d}"


def due(cfg: dict[str, Any], last: dict[str, Any], now: datetime) -> bool:
    """On the configured weekday from the configured hour, once per week."""
    if not cfg or now.weekday() != cfg["weekday"] or now.hour < cfg["hour"]:
        return False
    return last.get("week") != week_id(now)


def _in(at: str | None, since: datetime, until: datetime) -> bool:
    t = quantum.at_or_none(at)
    return t is not None and since <= t < until


def _big(n: int) -> str:
    return f"{n / 1_000_000:.1f}M" if n >= 1_000_000 else f"{n:,}"


def _esc(s: str) -> str:
    return "".join("\\" + c if c in "*_~`|>" else c for c in s)


def month_id(now: datetime) -> str:
    return f"{now:%Y-%m}"


def month_due(cfg: dict[str, Any], last: dict[str, Any], now: datetime) -> bool:
    """On the configured day of the month from the configured hour, once per month."""
    if not cfg or now.day != cfg["day"] or now.hour < cfg["hour"]:
        return False
    return last.get("month") != month_id(now)


def last_month(now: datetime) -> tuple[datetime, datetime]:
    """The calendar month before now's: from its first day to this month's first day (UTC)."""
    until = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    since = (until - timedelta(days=1)).replace(day=1)
    return since, until


def monthly_config() -> dict[str, Any]:
    """{"channel": id, "day": 1, "hour": UTC hour}, or {} when off."""
    try:
        c = json.loads(settings.get("MONTHLY_DIGEST", "") or "{}")
    except ValueError:
        return {}
    if not isinstance(c, dict) or not str(c.get("channel", "")).isdigit():
        return {}
    return {"channel": str(c["channel"]), "day": int(c.get("day", 1)), "hour": int(c.get("hour", 16))}


def build(
    store: Any,
    corps: list[tuple[str, str]],
    now: datetime,
    site: str = "",
    since: datetime | None = None,
    rse_events: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """The digest embed for the seven days before now, or (given since) the month from since to
    now. corps: (id, display name), in order. rse_events: the Red Stars page's events, for the
    month's Red Star Event places, points and top point getters."""
    monthly = since is not None
    since = since or now - WEEK
    states = {s["corporation_id"]: s for s in store.quantum_star_states()}
    qs_events = store.quantum_star_events(3000)
    runners: Counter[str] = Counter()
    names: dict[str, str] = {}
    new: list[str] = []
    fields: list[dict[str, Any]] = []
    for cid, name in corps:
        lines: list[str] = []
        runs = [
            r for r in store.corp_runs(cid, 2000) if _in(r.get("ended_at") or r.get("started_at"), since, now)
        ]
        week_runs: Counter[str] = Counter()
        for r in runs:
            for p in r.get("players") or []:
                if p.get("player_id"):
                    week_runs[p["player_id"]] += 1
                    names[p["player_id"]] = p.get("name") or "?"
        runners.update(week_runs)
        if runs:
            lines.append(f"🔴 **{len(runs):,}** Red Stars run by **{len(week_runs)}** members")
            if monthly:
                dark = sum(1 for r in runs if str(r.get("label") or "").startswith("DRS"))
                if dark:
                    lines.append(f"🌑 **{dark:,}** of them Dark Red Stars")
        for m in store.corp_members(cid):  # first tracked Red Star this week
            pid = m.get("player_id")
            if pid and week_runs.get(pid) and int(m.get("total_runs") or 0) <= week_runs[pid]:
                new.append(_esc(m.get("name") or names.get(pid, "?")))
        played = [
            w
            for w in store.corp_white_stars(cid, 20)
            if w.get("result") and _in(w.get("ended_at"), since, now)
        ]
        if monthly and played:
            rec = Counter(w["result"] for w in played)
            lines.append(
                f"⚪ White Stars: **{rec['win']}** won · **{rec['loss']}** lost"
                + (f" · {rec['draw']} drawn" if rec["draw"] else "")
            )
        for ws in played:
            if ws.get("result"):
                lines.append(
                    f"{EMOJI.get(ws['result'], '⚪')} White Star {ws['result']} **{ws.get('score', 0)}–"
                    f"{ws.get('opponent_score', 0)}** vs {_esc(ws.get('opponent_name') or '?')}"
                )
        mine = [e for e in qs_events if e["corporation_id"] == cid]
        state = quantum.effective(states[cid], now) if cid in states else None
        for f in quantum.flareups(mine, cid, now, state):
            if f["status"] != "ended" or not _in(f["end"], since, now):
                continue
            t = f.get("totals") or {}
            bits = []
            if t.get("bases"):
                bits.append(f"**{t['defeated']}/{t['bases']}** bases")
            if t.get("boosted"):
                bits.append(f"**{t['boosted']}** ice planet boosts")
            if t.get("shipments"):
                bits.append(
                    f"**{t['shipments']}** red planet shipments ({_big(t.get('credits', 0))} credits)"
                )
            lines.append("🌌 Quantum Star flare-up: " + (" · ".join(bits) if bits else "done"))
        for ev in rse_events or []:  # the month's Red Star Event: points and place
            if not _in(f"{ev['event']}T12:00:00Z", since, now):
                continue
            mine_ev = next((c for c in ev.get("corps") or [] if c["corporation_id"] == cid), None)
            if mine_ev and mine_ev.get("points"):
                place = (
                    f" · **#{mine_ev['place']}** on the leaderboard"
                    if mine_ev.get("place")
                    else " · place not entered yet (officers: `/rseplace`)"
                )
                season = ev.get("season") or "?"
                lines.append(
                    f"🏅 Red Star Event season {season}: **{_big(mine_ev['points'])}** points{place}"
                )
        fields.append(
            {
                "name": f"⚔️ {name}",
                "value": "\n".join(lines)[:1024] or ("A quiet month." if monthly else "A quiet week."),
                "inline": False,
            }
        )
    medals = ["🥇", "🥈", "🥉", "4.", "5."]
    for ev in rse_events or []:  # the month's Red Star Event top point getters
        if _in(f"{ev['event']}T12:00:00Z", since, now) and ev.get("top_players"):
            fields.append({
                "name": f"🏅 Season {ev.get('season') or '?'} top point getters",
                "value": "\n".join(
                    f"{medals[i]} {_esc(p.get('name') or '?')} · **{p.get('points', 0):,}**"
                    + (f" · {_esc(p['corporation_name'])}" if p.get("corporation_name") else "")
                    for i, p in enumerate(ev["top_players"][:3])
                ),
                "inline": False,
            })  # fmt: skip
    if runners:
        top = runners.most_common(5)
        fields.append({
            "name": "🔴 Top Red Star runners",
            "value": "\n".join(f"{medals[i]} {_esc(names[p])} · **{n}**" for i, (p, n) in enumerate(top)),
            "inline": True,
        })  # fmt: skip
    if new:
        fields.append({
            "name": f"🛸 First Red Star with us ({len(new)})",
            "value": ", ".join(sorted(set(new), key=str.casefold))[:1024],
            "inline": False,
        })  # fmt: skip
    e: dict[str, Any] = {
        "title": f"🗓️ Titans monthly digest · {since:%B %Y}" if monthly else "📡 Titans weekly digest",
        "description": (
            f"The highlights of {since:%B %Y} for the Titans family. 🌌"
            if monthly
            else f"{since:%b %-d} – {now:%b %-d}, {now:%Y} · what the Titans family did this week. 🌌"
        ),
        "color": RED,
        "fields": fields[:25],
        "timestamp": iso(now),
        "footer": {"text": "Titans Star Hub"},
    }
    if site:
        e["url"] = site
    return e
