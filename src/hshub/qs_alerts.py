"""Quantum Star flare-up alerts in a corp's Discord channel: the battle plan, step by step.

Before: a 4-hour and a 15-minute warning. When it begins: "flare-up on".
During, counting bases destroyed in the flare-up (the game's QuantumStarBaseDestroyed posts):
  8 down  -> 1-hour break, then back on until 16
  16 down -> 1-hour break, then back on until 24
  24 down -> 8-hour break, then back on until 32
  32 down -> 1-hour break, then destroy every remaining base (and ping whoever's base stands)
plus a last call an hour before the flare-up ends, pinging whoever's base still stands, and a
cheer if every base goes down.

plan() is pure: it says which messages are due and the keys that mark them sent. The handler
posts them and records a key only once its post went through, so a failed post is retried.
Config: QS_ALERTS=[{"corp": <corp id>, "channel": <channel id>, "role": <role id, optional>}].
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from typing import Any

BASE_DESTROYED = "QuantumStarBaseDestroyed"
# (bases down in total, break before going on)
STEPS = [
    (8, timedelta(hours=1)),
    (16, timedelta(hours=1)),
    (24, timedelta(hours=8)),
    (32, timedelta(hours=1)),
]
WARN_EARLY, WARN_LATE = timedelta(hours=4), timedelta(minutes=15)
LAST_CALL = timedelta(hours=1)  # before the flare-up ends
OWNER_ROLES = ("BaseOwner", "Owner", "GateOwner", "Player")  # who a destroyed base belonged to
STATE_PREFIX = "qsalert:"


def configs() -> list[dict[str, str]]:
    try:
        raw = json.loads(os.environ.get("QS_ALERTS", "[]"))
    except ValueError:
        return []
    return [
        {"corp": str(c["corp"]), "channel": str(c["channel"]), "role": str(c.get("role") or "")}
        for c in (raw if isinstance(raw, list) else [])
        if isinstance(c, dict) and c.get("corp") and str(c.get("channel", "")).isdigit()
    ]


def _t(s: str | None) -> datetime | None:
    return datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=UTC) if s else None


def ts(d: datetime) -> int:
    return int(d.timestamp())


def _when(d: datetime) -> str:
    return f"<t:{ts(d)}:t> (<t:{ts(d)}:R>)"


def owner_of(e: dict[str, Any]) -> dict[str, str] | None:
    players: list[dict[str, str]] = e.get("players") or []
    for role in OWNER_ROLES:
        for p in players:
            if p.get("role") == role:
                return p
    return None


def plan(
    alert: dict[str, Any], qs: dict[str, Any], events: list[dict[str, Any]], now: datetime, role: str = ""
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """alert: what was sent this round ({"end", "sent"}); qs: the corp's Quantum Star state;
    events: its posts (any order). Returns (messages due: {"key", "content", "users"}, alert)."""
    start = _t(qs.get("next_flareup_start"))
    end = _t(qs.get("current_flareup_end")) if qs.get("in_flareup") else None
    length = qs.get("flareup_length_s")
    if end is None and start and now >= start and isinstance(length, int | float) and length > 0:
        end = start + timedelta(seconds=length)  # it began, with no schedule post since
    # One round: the warnings before a flare-up and the flare-up itself. It's tied to the
    # flare-up's end once that's known, and starts afresh half an hour after that end.
    alert = {"end": alert.get("end"), "sent": list(alert.get("sent") or [])}
    old_end = _t(alert["end"])
    if old_end is not None and now >= old_end + timedelta(minutes=30):
        alert = {"end": None, "sent": []}
        old_end = None
    if end is not None and now >= end + timedelta(minutes=30):
        end = None  # over
    if end is not None:
        if old_end is not None and abs(old_end - end) > timedelta(minutes=45):
            alert["sent"] = []  # a different flare-up
        alert["end"] = end.isoformat()
    sent = set(alert["sent"])
    out: list[dict[str, Any]] = []
    ping = {"roles": [role]} if role else {}
    mention = f"<@&{role}> " if role else ""

    def say(key: str, text: str, users: list[str] | None = None) -> None:
        if key not in sent:
            out.append({"key": key, "content": text, "users": users or [], "roles": ping.get("roles", [])})

    if end is None:  # waiting for it
        if start and now < start:
            if now >= start - WARN_LATE:
                sent.add("4h")  # too late for the 4-hour warning
                say(
                    "15m",
                    f"{mention}⏳ **Flare-up in 15 minutes** ({_when(start)}). Get to your gates, Titans!",
                )
            elif now >= start - WARN_EARLY:
                say(
                    "4h",
                    f"{mention}🛰️ **Flare-up in 4 hours**: it begins {_when(start)}. "
                    "Plan your hydrogen and be ready.",
                )
        return out, {**alert, "sent": sorted(sent)}

    begun = start if start and start <= now else now
    since = (start if start and start <= end else end - timedelta(days=2)) - timedelta(minutes=5)
    downs = sorted(
        (e for e in events if e["event_type"] == BASE_DESTROYED and (_t(e["at"]) or since) >= since),
        key=lambda e: e["at"],
    )
    count = len(downs)
    members = qs.get("gate_members") or []
    gone = {o["player_id"] for o in (owner_of(e) for e in downs) if o}
    standing = [m for m in members if m["player_id"] not in gone]
    total = len(members) or None
    say(
        "start",
        f"{mention}🔥 **Flare-up is ON!** Take down the first **8 bases**, then we break for an hour. "
        f"It ends {_when(end)}.",
    )
    if total and count >= total:
        sent.update(f"{k}{i}" for i in range(len(STEPS)) for k in ("break", "resume"))
        sent.add("lastcall")
        say("all", f"{mention}✅ **All {total} bases destroyed!** Outstanding work, Titans. 🌌")
        return out, {**alert, "sent": sorted(sent)}
    for i, (need, rest) in enumerate(STEPS):
        if count < need:
            break
        later = i + 1 < len(STEPS) and count >= STEPS[i + 1][0]
        at = _t(downs[need - 1]["at"]) or begun
        resume = at + rest
        hours = "1-hour" if rest == timedelta(hours=1) else f"{int(rest.total_seconds() // 3600)}-hour"
        if later or now >= resume + timedelta(hours=1):  # long past: don't announce it late
            sent.update({f"break{i}", f"resume{i}"})
            continue
        say(f"break{i}", f"⏸️ **{need} bases down!** Take a {hours} break. Battle resumes {_when(resume)}.")
        if now >= resume:
            if i + 1 < len(STEPS):
                nxt = STEPS[i + 1][0]
                say(
                    f"resume{i}",
                    f"{mention}▶️ **Battle back on!** Take down the next 8 bases ({nxt} in all), "
                    "then we break again.",
                )
            else:
                users = _linked(standing)
                names = ", ".join(m["name"] for m in standing) or "nobody"
                say(
                    f"resume{i}",
                    f"{mention}▶️ **Final push: defeat all remaining bases!** Still standing: {names}. "
                    + " ".join(f"<@{u}>" for u in users),
                    users,
                )
    if now >= end - LAST_CALL and standing and count >= STEPS[-1][0]:
        users = _linked(standing)
        say(
            "lastcall",
            f"⏰ **One hour left** in the flare-up (ends {_when(end)}). Bases still standing: "
            + ", ".join(m["name"] for m in standing)
            + ". "
            + " ".join(f"<@{u}>" for u in users),
            users,
        )
    return out, {**alert, "sent": sorted(sent)}


def _linked(members: list[dict[str, Any]]) -> list[str]:
    return [str(m["discord_id"]) for m in members if m.get("discord_id")]
