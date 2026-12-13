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


def corps_config() -> list[CorpCfg]:
    """The corps with signups, in board order (WS_CORPS: JSON list)."""
    raw = json.loads(os.environ.get("WS_CORPS", "[]"))
    return [
        CorpCfg(
            str(c["id"]),
            (str(c.get("slots", ["WS1", "WS2"])[0]), str(c.get("slots", ["WS1", "WS2"])[1])),
            (bool(c.get("hidden", [False, False])[0]), bool(c.get("hidden", [False, False])[1])),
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


def format_local(s: str) -> str:
    return (parse_iso(s) + utc_offset()).strftime("%Y-%m-%d %H:%M")


def new_slot(cid: str, n: int, hidden: bool, now: datetime) -> dict[str, Any]:
    return {
        "corp_id": cid,
        "slot": n,
        "cycle": 1,
        "next_start": iso(default_start(now)),
        "running_cycle": None,
        "running_start": None,
        "hidden": hidden,
        "version": 0,
    }


def advance(state: dict[str, Any], now: datetime) -> bool:
    """Start the next cycle when its time comes, end the running one after 5 days, and open
    signups for the one after. Returns True if anything changed."""
    changed = False
    if state.get("running_start") and now >= parse_iso(state["running_start"]) + DURATION:
        state["running_cycle"], state["running_start"] = None, None
        changed = True
    while now >= parse_iso(state["next_start"]):
        start = parse_iso(state["next_start"])
        if now < start + DURATION:
            state["running_cycle"], state["running_start"] = state["cycle"], state["next_start"]
        state["cycle"] += 1
        state["next_start"] = iso(default_start(start + DURATION))
        changed = True
    return changed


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


def _line(i: int, r: dict[str, Any]) -> str:
    avail = r.get("availability")
    bits = [f"{i}. {esc(str(r['name'])[:28])}", f"`{avail}/10`" if avail else "`?/10`"]
    if r.get("lead"):
        bits.append("⭐ lead")
    return " ".join(bits)


def roster_text(rows: list[dict[str, Any]]) -> str:
    roster = [r for r in ordered(rows) if r["place"] == "roster"]
    bench = [r for r in ordered(rows) if r["place"] == "bench"]
    out = [f"**Roster {len(roster)}/{ROSTER_SIZE}**"]
    out += [_line(i, r) for i, r in enumerate(roster, 1)] or ["_nobody yet_"]
    out.append(f"**Bench {len(bench)}/{BENCH_SIZE}**")
    out += [_line(i, r) for i, r in enumerate(bench, 1)] or ["_empty_"]
    return "\n".join(out)[:1024]


def board_payload(
    corp_name: str,
    cfg: CorpCfg,
    slots: list[tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]],
) -> dict[str, Any]:
    """One corp's board. slots: (state, next-cycle signups, running-cycle signups) for WS1, WS2."""
    fields = []
    for (state, nxt, running), name in zip(slots, cfg.slots, strict=True):
        if state.get("hidden"):
            continue
        start = unix(state["next_start"])
        fields.append(
            {
                "name": f"⚔️ {name}: signups for the next White Star",
                "value": f"Starts <t:{start}:F> (<t:{start}:R>)\n{roster_text(nxt)}"[:1024],
                "inline": True,
            }
        )
        if state.get("running_start"):
            end = unix(iso(parse_iso(state["running_start"]) + DURATION))
            team = ", ".join(esc(str(r["name"])[:24]) for r in ordered(running) if r["place"] == "roster")
            fields.append(
                {
                    "name": f"🛰️ {name}: in progress",
                    "value": f"Ends <t:{end}:F> (<t:{end}:R>)\n{team or '_no roster recorded_'}"[:1024],
                    "inline": False,
                }
            )
    cid = cfg.corporation_id
    return {
        "content": "",
        "allowed_mentions": NO_MENTIONS,
        "embeds": [
            {
                "title": corp_name[:256],
                "description": "Press **Sign up / change** to join or update your signup. No typing needed.",
                "color": 0x3B82F6,
                "fields": fields,
            }
        ],
        "components": [
            {
                "type": ACTION_ROW,
                "components": [
                    {
                        "type": BUTTON,
                        "style": PRIMARY,
                        "label": "Sign up / change",
                        "custom_id": f"ws:su:{cid}",
                    },
                    {"type": BUTTON, "style": SECONDARY, "label": "Withdraw", "custom_id": f"ws:wd:{cid}"},
                    {
                        "type": BUTTON,
                        "style": SECONDARY,
                        "label": "Officer tools",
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
    e = payload["embeds"][0]
    parts = [f"## {e['title']}", e.get("description", "")]
    parts += [f"**{f['name']}**\n{f['value']}" for f in e.get("fields", [])]
    text = "\n\n".join(p for p in parts if p)
    if len(text) > 2000:
        text = text[:1990].rsplit("\n", 1)[0] + "\n…"
    return {**{k: v for k, v in payload.items() if k != "embeds"}, "content": text}


def header_payload() -> dict[str, Any]:
    return {
        "content": (
            "## White Star signups\n"
            "Each corp runs two White Stars of 5 days. Pick your White Star, how available you'll be "
            "(1 = rarely, 10 = always on) and whether you'd like to lead. The first "
            f"{ROSTER_SIZE} make the roster, the next {BENCH_SIZE} the bench; officers can move people.\n"
            "When a White Star starts, signups for the next one open here straight away."
        ),
        "allowed_mentions": NO_MENTIONS,
        "components": [
            {
                "type": ACTION_ROW,
                "components": [
                    {
                        "type": BUTTON,
                        "style": SECONDARY,
                        "label": "Officer tools (all corps)",
                        "custom_id": "ws:oc",
                    }
                ],
            }
        ],
    }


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


AVAILABILITY = [
    (f"{n} – " + ("always on" if n == 10 else "rarely on" if n == 1 else "available"), str(n))
    for n in range(10, 0, -1)
]
