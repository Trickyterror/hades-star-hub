"""White Star signups in a Discord channel: cycles, placement and how boards look.

Each corp has two White Star slots (WS1/WS2; Titans call them Kronos/Gaia). Each slot runs in
cycles of 5 days. While one cycle runs, members sign up for the slot's next cycle; the running
cycle's roster stays on the board until it ends. Pure logic here; Discord calls and storage
live in handlers/ws_signups.py.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from . import settings
from .discord import ACTION_ROW, BUTTON, NO_MENTIONS, esc

DURATION = timedelta(days=5)
ROSTER_SIZE, BENCH_SIZE = 10, 5
STRING_SELECT, USER_SELECT = 3, 5
PRIMARY, SECONDARY, SUCCESS, DANGER = 1, 2, 3, 4
DEFAULT_WEEKDAY, DEFAULT_HOUR = 1, 8  # Tuesday morning, local time
ISO = "%Y-%m-%dT%H:%M:%SZ"


@dataclass(frozen=True)
class CorpCfg:
    corporation_id: str
    slots: tuple[str, str]  # names of WS1 and WS2, e.g. ("Kronos", "Gaia")
    hidden: tuple[bool, bool]  # hidden when first set up (officers change it afterwards)
    art: str = "titans"  # emblem web/assets/ws-<art>.png and accent colour


ART_COLORS = {"titans": 0xD62830, "kitties": 0x3BA7FF, "nebulae": 0xF0B232, "raptor": 0xF0386B}
BRAND = "TITANS OF TERROR · WHITE STAR COMMAND"
KEYCAPS = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]
BENCH_MARKS = ["🅑1", "🅑2", "🅑3", "🅑4", "🅑5"]

# What each availability level means (shown in the menu and to officers).
AVAILABILITY_LEVELS = {
    10: ("Always on", "Online around the clock; can answer almost any ping"),
    9: ("Nearly always", "Checks in every hour or two, day and night"),
    8: ("Very active", "Every few hours, including some late nights"),
    7: ("Active", "Regularly through most of my waking hours"),
    6: ("Steady", "Every 3 to 4 hours while I'm awake"),
    5: ("Moderate", "Several check-ins a day"),
    4: ("Fair", "Morning, midday and evening"),
    3: ("Light", "Once or twice a day"),
    2: ("Occasional", "About once a day, sometimes less"),
    1: ("Minimal", "When I can; please don't count on me for timing"),
}


ART_VERSION = "7"  # bump when web/assets/ws-* change: Discord caches images by URL


def asset_url(name: str) -> str | None:
    base = os.environ.get("WS_ASSET_URL", "").rstrip("/")
    return f"{base}/{name}?v={ART_VERSION}" if base.startswith("https://") else None


def color_of(cfg: CorpCfg) -> int:
    return ART_COLORS.get(cfg.art, 0xF4B340)


def corps_config() -> list[CorpCfg]:
    """The corps with signups, in board order (WS_CORPS: JSON list)."""
    raw = json.loads(settings.get("WS_CORPS", "[]"))
    return [
        CorpCfg(
            str(c["id"]),
            (str(c.get("slots", ["WS1", "WS2"])[0]), str(c.get("slots", ["WS1", "WS2"])[1])),
            (bool(c.get("hidden", [False, False])[0]), bool(c.get("hidden", [False, False])[1])),
            str(c.get("art", "titans")),
        )
        for c in raw
    ]


def utc_offset() -> timedelta:
    """The corp's clock for typed start dates (WS_UTC_OFFSET, e.g. "-07:00": Arizona, no DST)."""
    raw = os.environ.get("WS_UTC_OFFSET", "-07:00")
    sign = -1 if raw.startswith("-") else 1
    h, m = raw.lstrip("+-").split(":")
    return sign * timedelta(hours=int(h), minutes=int(m))


def tz_label() -> str:
    return os.environ.get("WS_TZ_LABEL", "Arizona time")


def iso(t: datetime) -> str:
    return t.astimezone(UTC).strftime(ISO)


def parse_iso(s: str) -> datetime:
    return datetime.strptime(s[:19] + "Z", ISO).replace(tzinfo=UTC)


def unix(s: str) -> int:
    return int(parse_iso(s).timestamp())


def default_start(after: datetime) -> datetime:
    """The first Tuesday 08:00 (corp time) at or after `after`."""
    off = utc_offset()
    local = (after + off).replace(second=0, microsecond=0)
    day = local.replace(hour=DEFAULT_HOUR, minute=0)
    day += timedelta(days=(DEFAULT_WEEKDAY - day.weekday()) % 7)
    if day < local:
        day += timedelta(days=7)
    return day - off


def parse_local(text: str) -> datetime | None:
    """A start typed by an officer, "YYYY-MM-DD HH:MM" in corp time, as UTC."""
    try:
        local = datetime.strptime(text.strip(), "%Y-%m-%d %H:%M").replace(tzinfo=UTC)
    except ValueError:
        return None
    return local - utc_offset()


PICK_DAYS = 7  # the start-date form offers this many days


def start_choices(state: dict[str, Any], now: datetime) -> dict[str, Any]:
    """The start-date form's choices, in corp time: 7 days from the first day a launch is
    possible (today, or the day the running White Star ends), every hour, and :00/:15/:30/:45.
    Pre-selected: the current planned start, else the earliest possible one."""
    first = earliest_start(state, now) + utc_offset()
    current = parse_iso(state["next_start"]) + utc_offset() if state.get("next_start") else None
    if current is None or current < first:
        current = first + timedelta(minutes=-first.minute % 15)  # next quarter hour
    days = [(first + timedelta(days=i)).date() for i in range(PICK_DAYS)]
    return {
        "days": [(d.isoformat(), d.strftime("%a %b %-d"), d == current.date()) for d in days],
        "hours": [
            (f"{h:02d}", f"{(h % 12) or 12} {'AM' if h < 12 else 'PM'}", h == current.hour) for h in range(24)
        ],
        "minutes": [(f"{m:02d}", f":{m:02d}", m == current.minute // 15 * 15) for m in (0, 15, 30, 45)],
    }


def format_local(s: str) -> str:
    return (parse_iso(s) + utc_offset()).strftime("%Y-%m-%d %H:%M")


def new_slot(cid: str, n: int, hidden: bool, now: datetime) -> dict[str, Any]:
    return {
        "corp_id": cid,
        "slot": n,
        "cycle": 1,
        "next_start": None,  # None: ready to launch any time; else an officer's plan or the earliest
        "running_cycle": None,
        "running_start": None,
        "hidden": hidden,
        "version": 0,
    }


def advance(state: dict[str, Any], now: datetime) -> bool:
    """Only the game starts a White Star (follow_game). Here: a running one ends 5 days after
    its start, and a launch time that has passed with nothing started goes back to "any time".
    Returns True if anything changed."""
    changed = False
    if state.get("running_start") and now >= parse_iso(state["running_start"]) + DURATION:
        state["running_cycle"], state["running_start"] = None, None
        state.pop("running_from_game", None)
        changed = True
    if not state.get("running_start") and state.get("next_start") and now >= parse_iso(state["next_start"]):
        state["next_start"] = None
        changed = True
    return changed


def forget_unstarted(state: dict[str, Any]) -> bool:
    """Undo a White Star the board once started on its own schedule, with no start from the
    game: its signups go back to being the next launch's. Returns True if anything changed."""
    if not state.get("running_start") or state.get("running_from_game"):
        return False
    if state.get("running_cycle") == state["cycle"] - 1:
        state["cycle"] = state["running_cycle"]
    state["running_cycle"], state["running_start"], state["next_start"] = None, None, None
    return True


def follow_game(state: dict[str, Any], started: datetime, now: datetime) -> bool:
    """The game's start post starts a White Star: it started at `started` and ends 5 days
    later, the earliest the next one can launch. A start well away from the running one's (or
    with none running) is the next launch: its signups become the running roster.
    Returns True if anything changed."""
    end = started + DURATION
    if now >= end:
        return False
    s = iso(started)
    if state.get("running_start") == s:
        if state.get("running_from_game"):
            return False
        state["running_from_game"] = True
        return True
    running = state.get("running_start")
    if running and abs(parse_iso(running) - started) < timedelta(days=2):
        state["running_start"] = s  # the same White Star, at its real start
    else:  # the next launch
        state["running_cycle"], state["running_start"] = state["cycle"], s
        state["cycle"] += 1
    state["running_from_game"] = True
    state["next_start"] = iso(end)
    return True


def launch_text(state: dict[str, Any], short: bool = False) -> str:
    """When the next White Star launches: after the running one, an officer's plan, or any time."""
    nxt = state.get("next_start")
    if not nxt:
        return "ready to launch any time" if short else "🚀 Ready to launch **any time**"
    t = unix(nxt)
    if state.get("running_start"):
        return f"launches after <t:{t}:f>" if short else f"🗓️ Launches after <t:{t}:f>\n⏳ <t:{t}:R>"
    return f"launches <t:{t}:f>" if short else f"🗓️ Launch <t:{t}:f>\n⏳ <t:{t}:R>"


def earliest_start(state: dict[str, Any], now: datetime) -> datetime:
    """A new start can't come before the running White Star finishes (or before now)."""
    floor = now - timedelta(minutes=1)
    if state.get("running_start"):
        floor = max(floor, parse_iso(state["running_start"]) + DURATION)
    return floor


def place_for(rows: list[dict[str, Any]], want: str | None = None) -> str | None:
    """Where a new signup goes: the roster while it has room, then the bench; None if full."""
    roster = sum(1 for r in rows if r["place"] == "roster")
    bench = sum(1 for r in rows if r["place"] == "bench")
    if want in (None, "roster") and roster < ROSTER_SIZE:
        return "roster"
    if want in (None, "bench") and bench < BENCH_SIZE:
        return "bench"
    return None


def ordered(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(rows, key=lambda r: (r["place"] != "roster", r.get("signed_at", ""), r["discord_id"]))


# ------------------------------------------------------------------- rendering


def bar(n: int | None) -> str:
    return f"`{'▰' * n}{'▱' * (10 - n)}`" if n else "`??????????`"


def _name(r: dict[str, Any]) -> str:
    return esc(str(r["name"])[:20]) + (" ⭐" if r.get("lead") else "")


def roster_text(rows: list[dict[str, Any]]) -> str:
    """Every roster place (1-10) and bench place, filled or open."""
    roster = [r for r in ordered(rows) if r["place"] == "roster"]
    bench = [r for r in ordered(rows) if r["place"] == "bench"]
    out = [f"**🚀 Roster {len(roster)}/{ROSTER_SIZE}**"]
    for i in range(ROSTER_SIZE):
        out.append(
            f"{KEYCAPS[i]} {_name(roster[i])} {bar(roster[i].get('availability'))}"
            if i < len(roster)
            else f"{KEYCAPS[i]} ▫️ *open*"
        )
    if not bench:  # the bench appears once someone is on it (normally: the roster is full)
        return "\n".join(out)
    out.append(f"**🛰️ Bench {len(bench)}/{BENCH_SIZE}**")
    for i in range(BENCH_SIZE):
        out.append(
            f"{BENCH_MARKS[i]} {_name(bench[i])} {bar(bench[i].get('availability'))}"
            if i < len(bench)
            else f"{BENCH_MARKS[i]} ▫️ *open*"
        )
    return "\n".join(out)


def _fit(text: str, limit: int = 1024) -> str:
    return text if len(text) <= limit else text[: limit - 2].rsplit("\n", 1)[0] + "\n…"


def board_payload(
    corp_name: str,
    cfg: CorpCfg,
    slots: list[tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]],
) -> dict[str, Any]:
    """One corp's board. slots: (state, next-cycle signups, running-cycle signups) for WS1, WS2."""
    fields = []
    in_orbit = []
    for (state, nxt, running), name in zip(slots, cfg.slots, strict=True):
        if state.get("hidden"):
            continue
        fields.append(
            {
                "name": f"⚔️ {name.upper()}",
                "value": _fit(f"{launch_text(state)}\n\n{roster_text(nxt)}"),
                "inline": True,
            }
        )
        if state.get("running_start"):
            end = unix(iso(parse_iso(state["running_start"]) + DURATION))
            team = " · ".join(_name(r) for r in ordered(running) if r["place"] == "roster")
            in_orbit.append(
                {
                    "name": f"🌌 {name.upper()} · IN PROGRESS",
                    "value": _fit(f"Ends <t:{end}:f> (<t:{end}:R>)\n{team or '*no roster recorded*'}"),
                    "inline": False,
                }
            )
    cid = cfg.corporation_id
    embed: dict[str, Any] = {
        "author": {"name": BRAND},
        "title": f"🪐 {corp_name}"[:256],
        "description": "Tap **🚀 Sign up / change**: pick a White Star, availability and lead.",
        "color": color_of(cfg),
        "fields": fields + in_orbit,
        "footer": {
            "text": f"⭐ = wants to lead  ·  ▰ = availability  ·  {ROSTER_SIZE} roster + {BENCH_SIZE} bench"
        },
    }
    embeds = [embed]
    plate = asset_url(f"ws-name-{cfg.art}.png")
    if plate:
        # The corp's name, large and in its colour, as a nameplate above the board (Discord
        # can't size or colour title text).
        embed.pop("title")
        embed["author"]["icon_url"] = asset_url("ws-brand.png")
        embeds = [{"color": color_of(cfg), "image": {"url": plate}}, embed]
    return {
        "_title": embed.get("title") or f"🪐 {corp_name}",  # for the text version; never sent
        "content": "",
        "allowed_mentions": NO_MENTIONS,
        "embeds": embeds,
        "components": [
            {
                "type": ACTION_ROW,
                "components": [
                    {
                        "type": BUTTON,
                        "style": PRIMARY,
                        "label": "Sign up / change",
                        "emoji": {"name": "🚀"},
                        "custom_id": f"ws:su:{cid}",
                    },
                    {
                        "type": BUTTON,
                        "style": SECONDARY,
                        "label": "Withdraw",
                        "emoji": {"name": "🛬"},
                        "custom_id": f"ws:wd:{cid}",
                    },
                    {
                        "type": BUTTON,
                        "style": SECONDARY,
                        "label": "Officer tools",
                        "emoji": {"name": "🛠️"},
                        "custom_id": f"ws:of:{cid}",
                    },
                ],
            }
        ],
    }


def as_text(payload: dict[str, Any]) -> dict[str, Any]:
    """The same board as plain text, for a channel where the bot may not post embeds."""
    if not payload.get("embeds"):
        return payload
    e = next((x for x in payload["embeds"] if "fields" in x or "description" in x), payload["embeds"][-1])
    title = e.get("title") or payload.get("_title", "")
    parts = [f"## {title}" if title else "", e.get("description", "")]
    parts += [f"**{f['name']}**\n{f['value']}" for f in e.get("fields", [])]
    text = "\n\n".join(p for p in parts if p)
    if len(text) > 2000:
        text = text[:1990].rsplit("\n", 1)[0] + "\n…"
    return {**{k: v for k, v in payload.items() if k != "embeds"}, "content": text}


def header_payload(hidden: list[tuple[str, str]] | None = None) -> dict[str, Any]:
    """The channel's first message: banner, how it works, officer tools, and an Unhide button
    for each corp whose signups are hidden. hidden: (corp id, name)."""
    embed: dict[str, Any] = {
        "title": "Ф  TITANS OF TERROR · WHITE STAR COMMAND",
        "description": (
            "Each corp flies **two White Stars** of 5 days. Sign up on your corp's board below:\n"
            "🚀 **Pick** your White Star · 📶 **Availability** 1 to 10 · ⭐ **Lead** if you'd like to"
        ),
        "color": ART_COLORS["titans"],
        "footer": {"text": BRAND},
    }
    banner = asset_url("ws-banner.png")
    if banner:
        embed["image"] = {"url": banner}
        embed["footer"]["icon_url"] = asset_url("ws-brand.png")
    rows: list[dict[str, Any]] = [
        {
            "type": ACTION_ROW,
            "components": [
                {
                    "type": BUTTON,
                    "style": SECONDARY,
                    "label": "Officer tools",
                    "emoji": {"name": "🛠️"},
                    "custom_id": "ws:oc",
                }
            ],
        }
    ]
    if hidden:
        rows.append(
            {
                "type": ACTION_ROW,
                "components": [
                    {
                        "type": BUTTON,
                        "style": SECONDARY,
                        "label": f"Unhide {name}"[:80],
                        "emoji": {"name": "🔓"},
                        "custom_id": f"ws:uh:{cid}",
                    }
                    for cid, name in hidden[:5]
                ],
            }
        )
    return {"content": "", "allowed_mentions": NO_MENTIONS, "embeds": [embed], "components": rows}


def sendable(payload: dict[str, Any]) -> dict[str, Any]:
    """What goes to Discord: without our own bookkeeping keys (those start with '_')."""
    return {k: v for k, v in payload.items() if not k.startswith("_")}


def payload_hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:16]


def select(
    custom_id: str, placeholder: str, options: list[tuple[str, str]], chosen: str | None = None
) -> dict[str, Any]:
    return {
        "type": ACTION_ROW,
        "components": [
            {
                "type": STRING_SELECT,
                "custom_id": custom_id,
                "placeholder": placeholder,
                "options": [
                    {"label": label[:100], "value": value, "default": value == chosen}
                    for label, value in options
                ][:25],
            }
        ],
    }


def buttons(*items: tuple[str, int, str]) -> dict[str, Any]:
    return {
        "type": ACTION_ROW,
        "components": [
            {"type": BUTTON, "style": s, "label": label, "custom_id": cid} for label, s, cid in items
        ],
    }


AVAILABILITY = [(f"{n} · {AVAILABILITY_LEVELS[n][0]}", str(n)) for n in range(10, 0, -1)]


def availability_select(custom_id: str, chosen: int | None) -> dict[str, Any]:
    """1-10 with a description for each level."""
    return {
        "type": ACTION_ROW,
        "components": [
            {
                "type": STRING_SELECT,
                "custom_id": custom_id,
                "placeholder": "📶 How available will you be?",
                "options": [
                    {
                        "label": f"{n} · {AVAILABILITY_LEVELS[n][0]}",
                        "description": AVAILABILITY_LEVELS[n][1][:100],
                        "value": str(n),
                        "default": n == chosen,
                    }
                    for n in range(10, 0, -1)
                ],
            }
        ],
    }
