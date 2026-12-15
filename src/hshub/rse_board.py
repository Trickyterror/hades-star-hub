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
import unicodedata
from datetime import date, timedelta
from typing import Any

from .discord import esc
from .store import RSE_SEASON_28, rse_event_for_season

TOP = 40
TITANS_RED = 0xD62830
GOLD = 0xF0B232
MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}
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


CORP_SHORT = {"titans": "Titans", "kitties": "Kitties", "nebulae": "Nebulae", "raptor": "Raptor"}
NAME_W, POINTS_W, RUNS_W, CORP_W, LEVEL_W = 16, 9, 3, 7, 5


def width(text: str) -> int:
    """Columns a string takes in Discord's monospace font (wide characters take two)."""
    return sum(
        0 if unicodedata.combining(c) else 2 if unicodedata.east_asian_width(c) in ("W", "F") else 1
        for c in text
    )


def fit(text: str, cols: int) -> str:
    """Cut and pad to exactly `cols` columns. Backticks would end the code block."""
    text = "".join(c for c in text if c.isprintable()).replace("`", "'")
    out, used = "", 0
    for c in text:
        w = width(c)
        if used + w > cols - (1 if width(text) > cols else 0):
            out += "…"
            used += 1
            break
        out, used = out + c, used + w
    return out + " " * (cols - used)


def table(rows: list[tuple[int, dict[str, Any]]], corp_short: dict[str, str]) -> str:
    """Ranks as an aligned table: # · member · points · Red Stars run · corp · level."""
    rank_w = len(str(rows[-1][0])) if rows else 2
    head = (
        f"{'#'.rjust(rank_w)} {fit('MEMBER', NAME_W)} {'POINTS'.rjust(POINTS_W)} {'RS'.rjust(RUNS_W)} "
        f"{fit('CORP', CORP_W)} LEVEL"
    )
    lines = [head, "─" * width(head)]
    for rank, r in rows:
        corp = corp_short.get(r.get("main_corporation_id") or "", "–")
        lines.append(
            f"{str(rank).rjust(rank_w)} {fit(r['name'] or '(no name)', NAME_W)} "
            f"{f'{int(r["points"]):,}'.rjust(POINTS_W)} {str(int(r.get('runs') or 0)).rjust(RUNS_W)} "
            f"{fit(corp, CORP_W)} {r.get('main_level') or '–'}"
        )
    return "```\n" + "\n".join(lines) + "\n```"


def short_names(corp_labels: dict[str, str]) -> dict[str, str]:
    art = corp_art()
    return {
        cid: CORP_SHORT.get(art.get(cid, ""), (label.split() or ["–"])[0])
        for cid, label in corp_labels.items()
    }


def payloads(
    season: int, rows: list[dict[str, Any]], corp_labels: dict[str, str], *, final: bool
) -> list[dict[str, Any]]:
    """The board's messages: header + top 40 in the first, the rest after the divider."""
    rows = [r for r in rows if r["points"] > 0]
    sat, sun, next_start = season_dates(season)

    short = short_names(corp_labels)
    ranked = list(enumerate(rows, 1))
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
        "shared by the players who ran it. RS: event Red Stars they ran. Corp and level: where and what "
        "they ran most this event.",
        "color": GOLD if final else TITANS_RED,
        "fields": [
            {"name": "Event", "value": f"{_day(sat)} – {_day(sun)}, {sun.year}", "inline": True},
            {"name": "Pilots", "value": f"{len(rows):,}", "inline": True},
            {"name": "Total points", "value": f"{total:,}", "inline": True},
        ],
        "footer": {"text": "Titans Star Hub · Titans o Terror"},
    }
    banner = asset("rse-banner.png")
    if banner:
        header["image"] = {"url": banner}
    medals = "  ".join(f"{MEDALS[i]} **{esc(r['name'] or '(no name)')}**" for i, r in ranked[:3])
    text = (
        f"{medals}\n{table(ranked[:TOP], short)}"
        if ranked
        else f"No event points yet. The Red Star Event runs {_day(sat)} – {_day(sun)}."
    )
    if len(ranked) > TOP:
        text += "\n━━━━━━━━━━ ✦ TOP 40 CUTOFF ✦ ━━━━━━━━━━"
    top_embed = {"title": "🏆 TOP 40", "description": text, "color": GOLD if final else TITANS_RED}
    out: list[dict[str, Any]] = [{"embeds": [header, top_embed]}]
    rest = ranked[TOP:]
    while rest:
        chunk: list[tuple[int, dict[str, Any]]] = []
        while rest and len(table([*chunk, rest[0]], short)) <= MAX_EMBED_TEXT:
            chunk.append(rest.pop(0))
        if not chunk:  # can't happen with fitted names; never stall
            chunk.append(rest.pop(0))
        out.append(
            {
                "embeds": [
                    {
                        "title": f"RANKS {chunk[0][0]}–{chunk[-1][0]}",
                        "description": table(chunk, short),
                        "color": 0x2B2F3A,
                    }
                ]
            }
        )
    for p in out:
        p["allowed_mentions"] = {"parse": []}
    return out


def payload_hash(p: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(p, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
