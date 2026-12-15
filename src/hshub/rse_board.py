"""The Red Star Event leaderboard posted in Discord: members ranked by their event points.

A season starts on its Red Star Event's Saturday and lasts four weeks. The current season's
board is a live tally; when the next season starts, the old board is marked final and stays
in the channel, and a new board is posted under it. Pure rendering; the job is in
handlers/rse_board.py.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import date, timedelta
from typing import Any

from .discord import esc
from .store import RSE_SEASON_28, rse_event_for_season

TOP = 40
TITANS_RED = 0xD62830
GOLD = 0xF0B232
MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}
CORP_MARKS = {"titans": "🟥", "kitties": "🟦", "nebulae": "🟨", "raptor": "🟪"}
MAX_NAME = 28
MAX_EMBED_TEXT = 3900  # Discord allows 4096 per embed description
MAX_MESSAGE_TEXT = 5800  # and 6000 across a message's embeds
ART_VERSION = "7"


def season_on(day: date) -> int:
    """The season a day falls in (season 28 began on Saturday 2024-08-17)."""
    return 28 + (day - RSE_SEASON_28).days // 28


def season_dates(season: int) -> tuple[date, date, date]:
    """The event's Saturday and Sunday, and the day the next season starts."""
    sat = date.fromisoformat(rse_event_for_season(season))
    return sat, sat + timedelta(days=1), sat + timedelta(days=28)


def _day(d: date) -> str:
    return f"{d:%a} {d:%b} {d.day}"


def asset(name: str) -> str | None:
    base = os.environ.get("WS_ASSET_URL", "").rstrip("/")
    return f"{base}/{name}?v={ART_VERSION}" if base.startswith("https://") else None


def corp_art() -> dict[str, str]:
    try:
        corps = json.loads(os.environ.get("WS_CORPS", "[]"))
    except ValueError:
        return {}
    return {str(c["id"]): str(c.get("art", "")) for c in corps if isinstance(c, dict) and c.get("id")}


def line(rank: int, row: dict[str, Any], corp_label: str, art: str | None, max_name: int = MAX_NAME) -> str:
    mark = MEDALS.get(rank, f"`#{rank:>2}`" if rank < 100 else f"`#{rank}`")
    name = row["name"] or "(no name)"
    name = name if len(name) <= max_name else name[: max_name - 1] + "…"
    corp = f"{CORP_MARKS.get(art or '', '⬛')} {esc(corp_label)}"
    return f"{mark} **{esc(name)}** — **{row['points']:,}** · {corp}"


def payloads(
    season: int, rows: list[dict[str, Any]], corp_labels: dict[str, str], *, final: bool
) -> list[dict[str, Any]]:
    """The board's messages: header + top 40 in the first, the rest after the divider."""
    art = corp_art()
    rows = [r for r in rows if r["points"] > 0]
    sat, sun, next_start = season_dates(season)

    def render(max_name: int) -> list[str]:
        return [
            line(
                i,
                r,
                corp_labels.get(r["main_corporation_id"] or "", "–"),
                art.get(r["main_corporation_id"] or ""),
                max_name,
            )
            for i, r in enumerate(rows, 1)
        ]

    lines = render(MAX_NAME)
    # The top 40 share one embed: shorten names rather than drop a rank if they don't fit.
    for max_name in (20, 14, 10):
        if len("\n".join(lines[:TOP])) <= MAX_EMBED_TEXT - 60:
            break
        lines = render(max_name)
    total = sum(r["points"] for r in rows)
    status = (
        f"🏁 **Final standings** for season {season}."
        if final
        else f"🔴 **Live tally**, updated every few minutes. "
        f"Final when season {season + 1} starts on {_day(next_start)}."
    )
    header: dict[str, Any] = {
        "title": f"RED STAR EVENT · SEASON {season}",
        "description": f"{status}\nMembers ranked by their Red Star Event points: each run's points are "
        "shared by the players who ran it. Corp is where they ran the most event Red Stars.",
        "color": GOLD if final else TITANS_RED,
        "fields": [
            {"name": "Event", "value": f"{_day(sat)} – {_day(sun)}, {sun.year}", "inline": True},
            {"name": "Pilots", "value": f"{len(rows):,}", "inline": True},
            {"name": "Total points", "value": f"{total:,}", "inline": True},
        ],
        "footer": {"text": "Titans Star Hub · Titans o Terror"},
    }
    banner = asset("ws-banner.png")
    if banner:
        header["image"] = {"url": banner}
    top = lines[:TOP]
    text = (
        "\n".join(top) if top else f"No event points yet. The Red Star Event runs {_day(sat)} – {_day(sun)}."
    )
    if len(lines) > TOP:
        text += "\n\n━━━━━━━━━━ ✦ TOP 40 CUTOFF ✦ ━━━━━━━━━━"
    top_embed = {"title": "🏆 TOP 40", "description": text, "color": GOLD if final else TITANS_RED}
    out: list[dict[str, Any]] = [{"embeds": [header, top_embed]}]
    rest, start = lines[TOP:], TOP + 1
    while rest:
        chunk: list[str] = []
        while rest and len("\n".join([*chunk, rest[0]])) <= MAX_EMBED_TEXT:
            chunk.append(rest.pop(0))
        if not chunk:  # a single over-long line: never stall
            chunk.append(rest.pop(0)[:MAX_EMBED_TEXT])
        end = start + len(chunk) - 1
        out.append(
            {
                "embeds": [
                    {"title": f"RANKS {start}–{end}", "description": "\n".join(chunk), "color": 0x2B2F3A}
                ]
            }
        )
        start = end + 1
    for p in out:
        p["allowed_mentions"] = {"parse": []}
    return out


def payload_hash(p: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(p, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
