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
from datetime import UTC, datetime, timedelta
from typing import Any

from . import settings
from .control import human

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
        raw = json.loads(settings.get("QS_ALERTS", "[]"))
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


def bases_down(events: list[dict[str, Any]], start: datetime | None, end: datetime) -> list[dict[str, Any]]:
    """This flare-up's base-destroyed posts in order, one per member's base (the game can post
    a base twice)."""
    since = (start if start and start <= end else end - timedelta(days=2)) - timedelta(minutes=5)
    out, seen = [], set()
    for e in sorted(events, key=lambda e: e["at"]):
        if e["event_type"] != BASE_DESTROYED or (_t(e["at"]) or since) < since:
            continue
        o = owner_of(e)
        if o:
            if o["player_id"] in seen:
                continue
            seen.add(o["player_id"])
        out.append(e)
    return out


def _plan_steps(schedule: dict[str, Any] | None) -> list[tuple[int, timedelta]]:
    sched = schedule or {}
    return [
        (int(b), timedelta(seconds=int(r)))
        for b, r in sched.get("steps") or [(b, r.total_seconds()) for b, r in STEPS]
    ]


LONG_BREAK = timedelta(hours=2)  # a break this long or longer is a "long break"


def phase(
    qs: dict[str, Any], events: list[dict[str, Any]], now: datetime, schedule: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Where the battle plan stands now. {"phase": "waiting" | "combat" | "short_break" |
    "long_break" | "final" | "done" | "none", "start", "end", "count", "total", "need" (bases to
    go before the next break, or to finish), "next_stop" (the count the next break comes at),
    "resume" (when a break ends), "left_s" (seconds of break left), "step" (1-based), "steps"}."""
    start = _t(qs.get("next_flareup_start"))
    end = _t(qs.get("current_flareup_end")) if qs.get("in_flareup") else None
    length = qs.get("flareup_length_s")
    if end is None and start and now >= start and isinstance(length, int | float) and length > 0:
        end = start + timedelta(seconds=length)
    steps = _plan_steps(schedule)
    total = len(qs.get("gate_members") or []) or None
    base: dict[str, Any] = {"start": start, "end": end, "total": total, "steps": steps, "count": 0}
    if end is None or now >= end:
        return {**base, "phase": "waiting" if start and now < start else "none"}
    downs = bases_down(events, start, end)
    count = len(downs)
    base["count"] = count
    if total and count >= total:
        return {**base, "phase": "done", "need": 0}
    begun = start if start and start <= now else now
    for i in range(len(steps) - 1, -1, -1):  # the latest break reached
        need, rest = steps[i]
        if count >= need:
            resume = (_t(downs[need - 1]["at"]) or begun) + rest
            reached_next = i + 1 < len(steps) and count >= steps[i + 1][0]
            if now < resume and not reached_next:
                kind = "long_break" if rest >= LONG_BREAK else "short_break"
                left = int((resume - now).total_seconds())
                return {**base, "phase": kind, "resume": resume, "left_s": left,
                        "step": i + 1, "break_s": int(rest.total_seconds())}  # fmt: skip
            break
    nxt = next(((i, n) for i, (n, _r) in enumerate(steps) if n > count), None)
    if nxt is None:
        return {**base, "phase": "final", "need": (total - count) if total else None}
    return {**base, "phase": "combat", "need": nxt[1] - count, "next_stop": nxt[1], "step": nxt[0] + 1,
            "next_break_s": int(steps[nxt[0]][1].total_seconds())}  # fmt: skip


def plan(
    alert: dict[str, Any],
    qs: dict[str, Any],
    events: list[dict[str, Any]],
    now: datetime,
    role: str = "",
    schedule: dict[str, Any] | None = None,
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
    sched = schedule or {}
    steps = _plan_steps(schedule)
    warnings = sorted(
        (int(w) for w in sched.get("warnings", [WARN_EARLY.total_seconds(), WARN_LATE.total_seconds()])),
        reverse=True,
    )
    last_call = timedelta(seconds=int(sched.get("last_call", LAST_CALL.total_seconds())))
    out: list[dict[str, Any]] = []
    ping = {"roles": [role]} if role else {}
    mention = f"<@&{role}> " if role else ""

    def say(key: str, text: str, users: list[str] | None = None) -> None:
        if key not in sent:
            out.append({"key": key, "content": text, "users": users or [], "roles": ping.get("roles", [])})

    if end is None:  # waiting for it
        if start and now < start:
            due = [w for w in warnings if now >= start - timedelta(seconds=w)]
            if due:
                soonest = min(due)
                sent.update(warn_key(w) for w in due if w != soonest)  # skipped: too late for them
                ready = (
                    "Get to your gates, Titans!" if soonest <= 1800 else "Plan your hydrogen and be ready."
                )
                icon = "⏳" if soonest <= 1800 else "🛰️"
                say(
                    warn_key(soonest),
                    f"{mention}{icon} **Flare-up in {human(soonest)}**: it begins {_when(start)}. {ready}",
                )
        return out, {**alert, "sent": sorted(sent)}

    begun = start if start and start <= now else now
    downs = bases_down(events, start, end)
    members = qs.get("gate_members") or []
    gone = {o["player_id"] for o in (owner_of(e) for e in downs) if o}
    count = len(downs)
    standing = [m for m in members if m["player_id"] not in gone]
    total = len(members) or None
    say(
        "start",
        f"{mention}🔥 **Flare-up is ON!** Take down the first **{steps[0][0]} bases**, then we break "
        f"for {human(int(steps[0][1].total_seconds()))}. It ends {_when(end)}.",
    )
    if total and count >= total:
        sent.update(f"{k}{i}" for i in range(len(steps)) for k in ("break", "resume"))
        sent.add("lastcall")
        say("all", f"{mention}✅ **All {total} bases destroyed!** Outstanding work, Titans. 🌌")
        return out, {**alert, "sent": sorted(sent)}
    for i, (need, rest) in enumerate(steps):
        if count < need:
            break
        later = i + 1 < len(steps) and count >= steps[i + 1][0]
        at = _t(downs[need - 1]["at"]) or begun
        resume = at + rest
        if later or now >= resume + timedelta(hours=1):  # long past: don't announce it late
            sent.update({f"break{i}", f"resume{i}"})
            continue
        say(
            f"break{i}",
            f"⏸️ **{need} bases down!** Break for {human(int(rest.total_seconds()))}. "
            f"Battle resumes {_when(resume)}.",
        )
        if now >= resume:
            if i + 1 < len(steps):
                nxt = steps[i + 1][0]
                say(
                    f"resume{i}",
                    f"{mention}▶️ **Battle back on!** Take down the next {nxt - need} bases ({nxt} in all), "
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
    if last_call and now >= end - last_call and standing and count >= steps[-1][0]:
        users = _linked(standing)
        say(
            "lastcall",
            f"⏰ **{human(int(last_call.total_seconds()))} left** in the flare-up (ends {_when(end)}). "
            "Bases still standing: "
            + ", ".join(m["name"] for m in standing)
            + ". "
            + " ".join(f"<@{u}>" for u in users),
            users,
        )
    return out, {**alert, "sent": sorted(sent)}


def warn_key(seconds: int) -> str:
    """Kept as the original keys for the defaults, so a deploy doesn't repeat a warning."""
    return {14400: "4h", 900: "15m"}.get(seconds, f"warn{seconds}")


def _linked(members: list[dict[str, Any]]) -> list[str]:
    return [str(m["discord_id"]) for m in members if m.get("discord_id")]


WRAP_PREFIX = "qswrap:"
WRAP_WAIT = timedelta(hours=1)  # without the game's ended post, wrap up this long after the end
WRAP_WINDOW = timedelta(hours=8)  # never wrap up a flare-up that ended longer ago than this


def _big(n: int) -> str:
    return f"{n / 1_000_000:.1f}M" if n >= 1_000_000 else f"{n:,}"


def wrapup_due(flare: dict[str, Any] | None, last: dict[str, Any], now: datetime) -> bool:
    """Whether to post the wrap-up for this flare-up now: it's over (the game's ended post, or an
    hour past the end), it ended recently, and it isn't the one already wrapped up."""
    if not flare or flare.get("status") != "ended":
        return False
    end = _t(flare["end"])
    if end is None or now - end > WRAP_WINDOW:
        return False
    if not flare.get("ended_post") and now < end + WRAP_WAIT:
        return False
    done = _t(last.get("end"))
    return not (done and abs(end - done) < timedelta(hours=6))  # its end can shift once posted


def wrapup(flare: dict[str, Any], corp_name: str, url: str | None) -> str:
    """The corp's totals for a flare-up that just ended."""
    t = flare.get("totals") or {}
    lines = [f"🏁 **Flare-up over · {corp_name}**", ""]
    if t.get("bases"):
        lines.append(f"💥 **{t['defeated']}/{t['bases']}** bases defeated")
    elif t.get("defeated"):
        lines.append(f"💥 **{t['defeated']}** bases defeated")
    if t.get("boosted"):
        lines.append(f"🧊 **{t['boosted']}** ice planet boosts")
    if t.get("shipments"):
        lines.append(
            f"🚀 **{t['shipments']}** red planet shipments delivered · **{_big(t['credits'])}** credits"
        )
    if t.get("made_quantum"):
        lines.append(f"✨ **{t['made_quantum']:,}** artifacts made quantum")
    if t.get("picked_up") or t.get("dropped"):
        lines.append(
            f"📦 **{t.get('picked_up', 0)}** artifacts picked up · **{t.get('dropped', 0)}** dropped"
        )
    if flare.get("rushed_hours"):
        lines.append(f"⏩ **{flare['rushed_hours']}h** rushed before it")
    if len(lines) == 2:
        lines.append("No base, boost or shipment posts came in for this one.")
    lines += ["", "Well fought, Titans. ⚔️" + (f"\n{url}" if url else "")]
    return "\n".join(lines)


GATE_FULL = 8  # quantum boosted artifacts a jump gate holds
GATES_PREFIX = "qsgates:"
GATES_FRESH = timedelta(days=2)  # a gate count older than this is too old to ping on


def full_gates(events: list[dict[str, Any]], now: datetime, full: int = GATE_FULL) -> list[list[Any]] | None:
    """The jump gates holding `full` quantum boosted artifacts, from the newest post that lists
    the gates: [[player id, name, artifacts, boosted]]. None when no post lists them lately."""
    newest = max(
        (e for e in events if (e.get("details") or {}).get("Gates")), key=lambda e: e["at"], default=None
    )
    if newest is None or (_t(newest["at"]) or now) < now - GATES_FRESH:
        return None
    return [g for g in newest["details"]["Gates"] if int(g[3]) >= full]


def gate_pings(
    pinged: list[str], gates: list[list[Any]] | None, links: dict[str, str | None]
) -> tuple[list[dict[str, Any]], list[str]]:
    """Who to ping now (once per time their gate fills up) and who's pinged: a member drops off
    once their gate isn't full any more, so a later fill pings again."""
    if gates is None:
        return [], pinged
    out, now_full = [], [g[0] for g in gates]
    for pid, name, _arts, boosted in gates:
        if pid in pinged:
            continue
        who = f"<@{links[pid]}>" if links.get(pid) else f"**{name}**"
        out.append({
            "key": pid,
            "users": [links[pid]] if links.get(pid) else [],
            "content": f"🔄 {who}, your jump gate has **{boosted}** quantum boosted artifacts. "
            "Swap out your quantum boosted artifacts.",
        })  # fmt: skip
    return out, now_full
