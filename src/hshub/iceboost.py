"""The ice planet boost monitor: one post that stays up and keeps itself current.

Every 65 bases destroyed, the next flare-up has an ice planet with 80 boosts. Each gate
member may take 2 (the gate count is locked when that flare-up starts); 4H can give a member
extra boosts, with a note saying why. In the flare-up's last hour anyone may take any. The post
shows the base count, boosts used and left, allowances assigned, who's over their allowance
and the countdown to the free-for-all.

Kept in store.ws_boards(KEY + corp): {"planets": count at "since", "since": iso, "extras":
{player_id: {"n": extra boosts, "note": why, "by": discord id, "at": iso}}, "ice": {"start",
"end", "gates"} for the upcoming or running ice planet flare-up, "msg": the post's id, "shown":
hash of what the post shows}.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Any

from . import quantum, settings

KEY = "iceboost:"
PLANETS_PER_ICE = 65
CAPACITY = 80
DEFAULT_EACH = 2
GATE_SLOTS = 40
FREE_HOUR = timedelta(hours=1)  # the last hour: anyone may take any boost
SETTLE = timedelta(minutes=30)  # posts can arrive a little after the end
BLUE = 0x5BC0EB


def config() -> dict[str, Any]:
    """{"corp", "channel"} plus optional "capacity", "each", "planets_per_ice"; {} when off."""
    try:
        c = json.loads(settings.get("ICE_BOOST", "") or "{}")
    except ValueError:
        return {}
    if not isinstance(c, dict) or not str(c.get("channel", "")).isdigit() or not c.get("corp"):
        return {}
    return {
        "corp": str(c["corp"]),
        "channel": str(c["channel"]),
        "capacity": int(c.get("capacity", CAPACITY)),
        "each": int(c.get("each", DEFAULT_EACH)),
        "per_ice": int(c.get("planets_per_ice", PLANETS_PER_ICE)),
        "start_planets": int(c.get("start_planets", 0)),  # the count when the monitor first runs
    }


def _t(s: Any) -> datetime | None:
    return quantum.at_or_none(s) if isinstance(s, str) else None


def planets_since(flares: list[dict[str, Any]], since: datetime) -> int:
    """Bases destroyed after `since` (each member's base once per flare-up)."""
    return sum(
        1 for f in flares for m in f.get("members") or [] if (t := _t(m.get("base_down_at"))) and t > since
    )


def advance(data: dict[str, Any], state: dict[str, Any] | None, flares: list[dict[str, Any]],
            cfg: dict[str, Any], now: datetime) -> dict[str, Any]:  # fmt: skip
    """Move the record on: count planets, mark the next flare-up as the ice planet one once the
    count reaches 65 (the rest carries over), lock the gate count when it starts, and clear the
    extras once it's over."""
    d = {**data, "extras": dict(data.get("extras") or {})}
    since = _t(d.get("since")) or now
    total = int(d.get("planets") or 0) + planets_since(flares, since)
    ice = d.get("ice")
    if ice and (end := _t(ice.get("end"))) and now > end + SETTLE:  # over: start again
        d["last_ice"] = ice
        d["extras"], ice = {}, None
    if ice is None and total >= cfg["per_ice"] and state:
        # the next flare-up to start from now on has the ice planet
        start = _t(state.get("next_flareup_start"))
        if state.get("in_flareup") or start is None or start <= now:
            start = None  # its start isn't known yet: wait for the game's next schedule
        if start is not None:
            length = state.get("flareup_length_s")
            span = (
                timedelta(seconds=length) if isinstance(length, int) and length > 0 else timedelta(hours=24)
            )
            ice = {"start": start.isoformat(), "end": (start + span).isoformat(), "gates": None}
            total -= cfg["per_ice"]
    # Boosts in a running flare-up mean it has the ice planet, whatever the count said: the count
    # can drift (bases missed, a wrong count entered), and the game is the final word.
    running = next(
        (f for f in flares if f.get("status") == "running" and (f.get("totals") or {}).get("boosted")), None
    )
    i_start, i_end = (_t(ice.get("start")), _t(ice.get("end"))) if ice else (None, None)
    covers = bool(i_start and i_end and i_start <= now <= i_end)
    if running and not covers and (f_start := _t(running.get("start"))) and (f_end := _t(running.get("end"))):
        if ice is None:
            total = max(0, total - cfg["per_ice"])  # this one used up the count
        ice = {"start": f_start.isoformat(), "end": f_end.isoformat(), "gates": None, "seen": "boosts"}
    if ice and ice.get("gates") is None and (start := _t(ice["start"])) and now >= start and state:
        ice["gates"] = len(state.get("gate_members") or [])  # locked in when the flare-up starts
    d.update(planets=total, since=now.isoformat(), ice=ice)
    return d


def usage(events: list[dict[str, Any]], cid: str, ice: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """Each member's ice planet boosts in the ice planet flare-up: {player_id: {"name", "used",
    "before_free" (boosts taken before the last hour)}}."""
    if not ice:
        return {}
    start, end = _t(ice["start"]), _t(ice["end"])
    if start is None or end is None:
        return {}
    free_from = end - FREE_HOUR
    out: dict[str, dict[str, Any]] = {}
    for e in events:
        if e["corporation_id"] != cid or e["event_type"] != "QuantumStarArtifactBoosted":
            continue
        t = _t(e["at"])
        if t is None or not start <= t <= end + SETTLE:
            continue
        p = next((x for x in e.get("players") or [] if x.get("role") == "Player"), None)
        if not p or not p.get("player_id"):
            continue
        r = out.setdefault(p["player_id"], {"name": p.get("name") or "?", "used": 0, "before_free": 0})
        r["used"] += 1
        r["before_free"] += int(t < free_from)
    return out


def view(data: dict[str, Any], state: dict[str, Any] | None, used: dict[str, dict[str, Any]],
         cfg: dict[str, Any], now: datetime) -> dict[str, Any]:  # fmt: skip
    """Everything the post shows, worked out."""
    gate = (state or {}).get("gate_members") or []
    ice = data.get("ice")
    gates = (ice or {}).get("gates") or len(gate)
    extras = data.get("extras") or {}
    extra_total = sum(int(x.get("n") or 0) for x in extras.values())
    default_total = gates * cfg["each"]
    names = {m["player_id"]: m["name"] for m in gate}
    for pid, r in used.items():  # the gate list's names first
        names.setdefault(pid, r["name"])
    rows = []
    for pid in set(names) | set(used) | set(extras):
        allowed = (cfg["each"] if pid in {m["player_id"] for m in gate} else 0) + int(
            (extras.get(pid) or {}).get("n") or 0
        )
        u = used.get(pid, {"used": 0, "before_free": 0})
        rows.append({
            "player_id": pid, "name": names.get(pid) or (extras.get(pid) or {}).get("name") or "?",
            "allowed": allowed, "used": u["used"], "over": max(0, u["before_free"] - allowed),
            "extra": int((extras.get(pid) or {}).get("n") or 0),
            "note": (extras.get(pid) or {}).get("note") or "",
        })  # fmt: skip
    rows.sort(key=lambda r: (-r["over"], -r["used"], r["name"].casefold()))
    start, end = _t((ice or {}).get("start")), _t((ice or {}).get("end"))
    phase = "counting"
    if ice and start and end:
        phase = "upcoming" if now < start else "free" if now >= end - FREE_HOUR and now < end else (
            "running" if now < end else "over")  # fmt: skip
    used_total = sum(r["used"] for r in rows)
    return {
        "planets": int(data.get("planets") or 0), "per_ice": cfg["per_ice"], "ice": ice, "phase": phase,
        "start": start, "end": end, "gates": gates, "gate_slots": GATE_SLOTS,
        "locked": bool((ice or {}).get("gates")),
        "capacity": cfg["capacity"], "each": cfg["each"], "default_total": default_total,
        "extra_total": extra_total, "assignable": cfg["capacity"] - default_total - extra_total,
        "used_total": used_total, "left": max(0, cfg["capacity"] - used_total), "rows": rows,
        "next_start": _t((state or {}).get("next_flareup_start")),
    }  # fmt: skip


def _ts(t: datetime, style: str = "R") -> str:
    return f"<t:{int(t.timestamp())}:{style}>"


def render(v: dict[str, Any]) -> dict[str, Any]:
    """The post: an embed and the 4H buttons."""
    lines = []
    if v["ice"]:
        if v["phase"] == "upcoming":
            lines.append(
                f"🧊 **The ice planet is up on the next flare-up**, "
                f"{_ts(v['start'])} ({_ts(v['start'], 'f')})."
            )
        elif v["phase"] in ("running", "free"):
            lines.append(
                f"🧊 **The ice planet is up now!** Flare-up ends {_ts(v['end'])} ({_ts(v['end'], 'f')})."
            )
        if v["phase"] in ("upcoming", "running"):
            lines.append(
                f"⏳ Last-hour free-for-all {_ts(v['end'] - FREE_HOUR)}: then anyone may take any boost."
            )
        elif v["phase"] == "free":
            lines.append("🎉 **Free-for-all!** It's the last hour: anyone may take any boost left.")
        lines.append(f"💥 Bases toward the following ice planet: **{v['planets']}/{v['per_ice']}**")
    else:
        to_go = max(0, v["per_ice"] - v["planets"])
        lines.append(f"💥 Bases destroyed: **{v['planets']}/{v['per_ice']}** · "
                     "the ice planet appears on the next"
                     f" flare-up after **{to_go}** more")  # fmt: skip
    lock = "locked in" if v["locked"] else "locks in when the flare-up starts"
    lines += [
        "",
        f"🧊 Boosts used: **{v['used_total']}/{v['capacity']}** · **{v['left']}** left",
        f"🎟️ Assigned: **{v['gates']}/{v['gate_slots']}** gates × {v['each']} = **{v['default_total']}**"
        f" + **{v['extra_total']}** extra"
        f" = **{v['default_total'] + v['extra_total']}/{v['capacity']}** ({lock})",
        f"🧮 Left for 4H to assign: **{v['assignable']}**"
        if v["assignable"] >= 0
        else f"⚠️ Assigned **{-v['assignable']}** more than the ice planet has: take some away with ➖",
    ]
    over = [r for r in v["rows"] if r["over"]]
    fields = [{
        "name": "⚠️ Over their allowance" if over else "✅ Nobody over their allowance",
        "value": "\n".join(
            f"• **{r['name']}** {r['used']}/{r['allowed']} (+{r['over']} over)" for r in over
        )[:1024]
        or "–",
        "inline": False,
    }]  # fmt: skip
    extra = [r for r in v["rows"] if r["extra"]]
    if extra:
        fields.append({
            "name": "➕ Extra boosts from 4H",
            "value": "\n".join(f"• **{r['name']}** +{r['extra']}" + (f" · {r['note']}" if r["note"] else "")
                               for r in extra)[:1024],
            "inline": False,
        })  # fmt: skip
    members = [
        f"{'⚠️' if r['over'] else '•'} {r['name']} {r['used']}/{r['allowed']}"
        for r in v["rows"]
        if r["allowed"] or r["used"]
    ]
    for i in range(0, len(members), 20):  # two columns of up to 20
        fields.append({"name": "Members (used/allowed)" if i == 0 else "\u200b",
                       "value": "\n".join(members[i : i + 20])[:1024], "inline": True})  # fmt: skip
    embed = {
        "title": "🧊 Ice planet boost monitor",
        "description": "\n".join(lines),
        "color": BLUE,
        "fields": fields[:25],
        "footer": {
            "text": "Testing · 4H: ➕ gives a member extra boosts (with a note), 💥 sets the base count"
        },
    }
    buttons = [
        {"type": 2, "style": 1, "label": "Give extra boosts", "emoji": {"name": "➕"}, "custom_id": "ice:a"},
        {
            "type": 2,
            "style": 4,
            "label": "Remove extra boosts",
            "emoji": {"name": "➖"},
            "custom_id": "ice:r",
        },
        {"type": 2, "style": 2, "label": "Set base count", "emoji": {"name": "💥"}, "custom_id": "ice:p"},
    ]
    return {"embeds": [embed], "components": [{"type": 1, "components": buttons}]}


def shown_hash(body: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def gate_halves(state: dict[str, Any] | None) -> list[list[dict[str, Any]]]:
    """The gate members by name, in up to two lists of at most 25 (Discord's menu limit)."""
    names = sorted((state or {}).get("gate_members") or [], key=lambda m: m["name"].casefold())[:50]
    if len(names) <= 25:
        return [names] if names else []
    half = (len(names) + 1) // 2
    return [names[:half], names[half:]]


def assign(data: dict[str, Any], v: dict[str, Any], member: dict[str, Any], n: int, note: str,
           who: str, now: datetime) -> tuple[dict[str, Any], str]:  # fmt: skip
    """Give a member n extra boosts (0 takes them away). Returns (new record, reply)."""
    extras = dict(data.get("extras") or {})
    had = int((extras.get(member["player_id"]) or {}).get("n") or 0)
    most = had + max(0, v["assignable"])  # what's left to assign, with their own extras counted back
    if n < 0:
        return data, "Extra boosts can't be negative."
    if n > most:
        return data, (
            f"**{member['name']}** can have at most **{most}** extra boost{'s' * (most != 1)}: only "
            f"**{max(0, v['assignable'])}** {'is' if v['assignable'] == 1 else 'are'} left to assign."
        )
    if n == 0:
        extras.pop(member["player_id"], None)
        msg = f"Took away **{member['name']}**'s extra boosts."
    else:
        extras[member["player_id"]] = {"n": n, "note": note.strip()[:200], "by": who, "at": now.isoformat(),
                                       "name": member["name"]}  # fmt: skip
        msg = f"**{member['name']}** now has **{n}** extra boost{'s' * (n != 1)}."
    return {**data, "extras": extras}, msg


def removal_picker(data: dict[str, Any]) -> dict[str, Any]:
    """A private list of the members who have extra boosts, to pick one to take them away from."""
    extras = sorted(
        (data.get("extras") or {}).items(), key=lambda kv: str(kv[1].get("name") or "").casefold()
    )
    if not extras:
        return {"content": "No one has extra boosts right now.", "components": []}
    options = [
        {
            "label": f"{x.get('name') or 'Someone'} · +{x.get('n', 0)}"[:100],
            "value": pid,
            **({"description": str(x["note"])[:100]} if x.get("note") else {}),
        }
        for pid, x in extras[:25]
    ]
    total = sum(int(x.get("n") or 0) for _pid, x in extras)
    people = f"**{len(extras)}** member{'s' * (len(extras) != 1)}"
    pick = {"type": 3, "custom_id": "ice:rm", "placeholder": "Member with extra boosts", "options": options}
    reset = {
        "type": 2,
        "style": 4,
        "label": "Reset everyone to 2",
        "emoji": {"name": "♻️"},
        "custom_id": "ice:ra",
    }
    return {
        "content": f"{people} have **{total}** extra boosts. Pick one to take theirs away, "
        "or reset everyone to the default 2.",
        "components": [{"type": 1, "components": [pick]}, {"type": 1, "components": [reset]}],
    }


def reset_confirm(data: dict[str, Any]) -> dict[str, Any]:
    """Ask before taking every extra boost away: it can't be undone."""
    extras = data.get("extras") or {}
    total = sum(int(x.get("n") or 0) for x in extras.values())
    return {
        "content": f"Take away all **{total}** extra boosts from **{len(extras)}** member"
        f"{'s' * (len(extras) != 1)}, notes included? Everyone goes back to 2. This can't be undone.",
        "components": [{"type": 1, "components": [
            {"type": 2, "style": 4, "label": "Yes, reset everyone to 2", "custom_id": "ice:ray"},
            {"type": 2, "style": 2, "label": "Cancel", "custom_id": "ice:rn"},
        ]}],
    }  # fmt: skip


def parse_now() -> datetime:
    return datetime.now(UTC)


def build(store: Any, cfg: dict[str, Any], now: datetime, data: dict[str, Any] | None = None
          ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:  # fmt: skip
    """The record moved on to now, what the post shows, and the post itself."""
    cid = cfg["corp"]
    if data is None:
        data = store.ws_boards(KEY + cid) or {
            "planets": cfg.get("start_planets", 0),
            "since": now.isoformat(),
        }
    raw = next((s for s in store.quantum_star_states() if s["corporation_id"] == cid), None)
    state = quantum.effective(raw, now) if raw else None
    events = [e for e in store.quantum_star_events(2000) if e["corporation_id"] == cid]
    flares = quantum.flareups(events, cid, now, state)
    data = advance(data, state, flares, cfg, now)
    v = view(data, state, usage(events, cid, data.get("ice")), cfg, now)
    return data, v, render(v)
