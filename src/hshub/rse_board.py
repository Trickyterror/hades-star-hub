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

from .store import RSE_SEASON_28, rse_event_for_season

TOP = 40
TITANS_RED = 0xD62830
GOLD = 0xF0B232


def season_on(day: date) -> int:
    """The season a day falls in (season 28 began on Saturday 2024-08-17)."""
    return 28 + (day - RSE_SEASON_28).days // 28


def season_dates(season: int) -> tuple[date, date, date]:
    """The event's Saturday and Sunday, and the day the next season starts."""
    sat = date.fromisoformat(rse_event_for_season(season))
    return sat, sat + timedelta(days=1), sat + timedelta(days=28)


def _day(d: date) -> str:
    return f"{d:%a} {d:%b} {d.day}"


def corp_art() -> dict[str, str]:
    try:
        corps = json.loads(os.environ.get("WS_CORPS", "[]"))
    except ValueError:
        return {}
    return {str(c["id"]): str(c.get("art", "")) for c in corps if isinstance(c, dict) and c.get("id")}


CORP_SHORT = {"titans": "Titans", "kitties": "Kitties", "nebulae": "Nebulae", "raptor": "Raptor"}


def corp_info(corp_labels: dict[str, str]) -> dict[str, tuple[str, str]]:
    """corp id -> (short name, art) for the images: Titans, Kitties, Nebulae, Raptor."""
    art = corp_art()
    return {
        cid: (CORP_SHORT.get(art.get(cid, ""), label), art.get(cid, "")) for cid, label in corp_labels.items()
    }


PAGES_PER_MESSAGE = 4  # after the first message (header + top 40)


def payloads(
    season: int, rows: list[dict[str, Any]], corp_labels: dict[str, str], *, final: bool
) -> list[dict[str, Any]]:
    """The board's messages as images: header + ranks 1-20 and 21-40 (with the top-40 cutoff
    line) first, then 20 ranks per image, 4 images per message. Each message is
    {"payload": <message JSON>, "files": [(filename, png bytes)]}."""
    from . import rse_image  # Pillow is only needed by the board job

    rows = [r for r in rows if r["points"] > 0]
    sat, sun, next_start = season_dates(season)
    ranked = list(enumerate(rows, 1))
    info = {
        "season": season,
        "final": final,
        "dates": f"{_day(sat)} – {_day(sun)}, {sun.year}",
        "pilots": len(rows),
        "runs": sum(int(r.get("runs") or 0) for r in rows),
        "total": sum(int(r["points"]) for r in rows),
    }
    corps = corp_info(corp_labels)
    cutoff = TOP if len(ranked) > TOP else None
    per = rse_image.ROWS_PER_IMAGE
    pages = [ranked[i : i + per] for i in range(0, len(ranked), per)] or [[]]
    images = [
        rse_image.page(
            p,
            corps,
            info,
            first=(n == 0),
            cutoff_after=cutoff if p and p[0][0] <= TOP <= p[-1][0] else None,
            empty_text=f"No event points yet. The Red Star Event runs {_day(sat)} – {_day(sun)}.",
        )
        for n, p in enumerate(pages)
    ]
    # Each corp's points (members counted under the corp they ran the most in), as the footer.
    totals: dict[str, int] = {}
    for r in rows:
        cid = r.get("main_corporation_id") or ""
        totals[cid] = totals.get(cid, 0) + int(r["points"])
    footer = " · ".join(
        f"{corp_labels.get(cid, 'Other')}: {pts:,}"
        for cid, pts in sorted(totals.items(), key=lambda kv: -kv[1])
    )
    status = (
        f"Final standings for season {season}."
        if final
        else f"Live tally, updated every few minutes. "
        f"Final when season {season + 1} starts on {_day(next_start)}."
    )
    groups = [list(range(min(2, len(images))))]
    rest = list(range(len(groups[0]), len(images)))
    groups += [rest[i : i + PAGES_PER_MESSAGE] for i in range(0, len(rest), PAGES_PER_MESSAGE)]
    out = []
    for g, idx in enumerate(groups):
        files = [(f"rse-{season}-{i + 1}.png", images[i]) for i in idx]
        embeds: list[dict[str, Any]] = [
            {"image": {"url": f"attachment://{name}"}, "color": GOLD if final else TITANS_RED}
            for name, _ in files
        ]
        if g == 0:
            embeds[0]["description"] = status
            embeds[-1]["footer"] = {"text": footer or "Titans Star Hub"}
        out.append({"payload": {"embeds": embeds, "allowed_mentions": {"parse": []}}, "files": files})
    return out


def data_hash(season: int, rows: list[dict[str, Any]], corp_labels: dict[str, str], *, final: bool) -> str:
    """Everything a board is drawn from: when this is unchanged, nothing is drawn or sent."""
    from .rse_image import RENDER_VERSION

    fields = ("player_id", "name", "points", "runs", "main_corporation_id", "main_level")
    used = [[str(r.get(f)) for f in fields] for r in rows if r["points"] > 0]
    key = [RENDER_VERSION, season, final, used, sorted(corp_labels.items()), sorted(corp_art().items())]
    return hashlib.sha256(json.dumps(key, ensure_ascii=False, default=str).encode()).hexdigest()[:20]


def payload_hash(msg: dict[str, Any]) -> str:
    """Changes when the message or any of its images would change."""
    h = hashlib.sha256(json.dumps(msg["payload"], sort_keys=True, ensure_ascii=False).encode())
    for name, data in msg.get("files", []):
        h.update(name.encode())
        h.update(data)
    return h.hexdigest()[:16]
