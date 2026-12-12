"""GET /api/*: read-only JSON API behind CloudFront (which caches responses)."""

from __future__ import annotations

import os
import re
from datetime import date, timedelta
from typing import Any

from .. import runtime
from ..models import HEX64

CACHE_S = 60
_ROUTES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^/api/corps$"), "corps"),
    (re.compile(r"^/api/corps/([0-9a-f]{64})$"), "corp"),
    (re.compile(r"^/api/players/([0-9a-f]{64})$"), "player"),
    (re.compile(r"^/api/players$"), "player_search"),
    (re.compile(r"^/api/whitestars$"), "whitestars"),
    (re.compile(r"^/api/whitestars/active$"), "whitestars_active"),
    (re.compile(r"^/api/featured$"), "featured"),
    (re.compile(r"^/api/redstars$"), "redstars"),
    (re.compile(r"^/api/redstars/events/(\d{4}-\d{2}-\d{2})$"), "redstar_event"),
]
RS_EVENT_EVERY = timedelta(days=28)  # every Red Star Event in the channel so far was 4 weeks apart


def _limit(qs: dict[str, str], default: int, cap: int) -> int:
    try:
        return max(1, min(cap, int(qs.get("limit", default))))
    except ValueError:
        return default


def featured_ids() -> list[str]:
    raw = os.environ.get("FEATURED_CORP_IDS", "")
    return [x for x in (p.strip() for p in raw.split(",")) if HEX64.match(x)]


def active_white_stars_for(store: Any, corp_id: str) -> list[dict[str, Any]]:
    """In-progress White Stars: the live feed when it has any (it has levels), else the
    corp's own channel (start messages without an end)."""
    live = [w for w in store.corp_live_white_stars(corp_id, 5) if not w.get("ended")]
    return live or store.corp_channel_active_white_stars(corp_id)


def all_active_white_stars(store: Any, limit: int) -> list[dict[str, Any]]:
    """Every in-progress White Star: the live feed's, plus those our corps' channel reports for
    any featured corp the feed doesn't cover (the White Stars page and the corp cards agree)."""
    rows = store.active_white_stars(limit)
    covered = {side["corporation_id"] for w in rows for side in (w["corporation"], w["opponent"])}
    for cid in featured_ids():
        if cid not in covered:
            rows += store.corp_channel_active_white_stars(cid)
    return sorted(rows, key=lambda w: w["start_time"], reverse=True)[:limit]


def featured(store: Any, ids: list[str]) -> list[dict[str, Any]]:
    """Summary cards for the corps shown first on the White Stars page, in config order."""
    out = []
    for cid in ids:
        corp = store.get_corp(cid)
        if corp is None:
            continue
        out.append(
            {
                "corporation": corp,
                "active": active_white_stars_for(store, cid),
                "recent": store.corp_white_stars(cid, 5),
            }
        )
    return out


def _event_view(event: str, rows: list[dict[str, Any]], names: dict[str, str]) -> dict[str, Any]:
    corps = sorted(
        ({**r, "name": names.get(r["corporation_id"], "Unknown corporation")} for r in rows),
        key=lambda r: (-r["points"], r["corporation_id"]),
    )
    return {
        "event": event,
        "ends": (date.fromisoformat(event) + timedelta(days=1)).isoformat(),
        "runs": sum(r["runs"] for r in corps),
        "points": sum(r["points"] for r in corps),
        "corps": corps,
    }


def red_stars(store: Any) -> dict[str, Any]:
    """The Red Stars page: our corps' all-time stats and every Red Star Event's scores."""
    names = {c["corporation_id"]: c["name"] for c in store.list_corps()}
    ids = featured_ids() or sorted(names, key=lambda c: names[c].casefold())
    corps = []
    for cid in ids:
        stats = store.corp_red_star_stats(cid)
        if stats:
            corps.append({"corporation_id": cid, "name": names.get(cid, "Unknown corporation"), **stats})
    by_event: dict[str, list[dict[str, Any]]] = {}
    for r in store.red_star_events(1000):
        by_event.setdefault(r["event"], []).append(r)
    events = [_event_view(ev, rows, names) for ev, rows in sorted(by_event.items(), reverse=True)]
    expected = None
    if events:
        expected = (date.fromisoformat(events[0]["event"]) + RS_EVENT_EVERY).isoformat()
    return {"corps": corps, "events": events, "next_event_expected": expected}


def red_star_event(store: Any, event: str) -> tuple[int, Any]:
    rows = [r for r in store.red_star_events(1000) if r["event"] == event]
    if not rows:
        return 404, {"message": "no Red Star Event on that date"}
    names = {c["corporation_id"]: c["name"] for c in store.list_corps()}
    players = [
        {**p, "corporation_name": names.get(p["corporation_id"])}
        for p in store.red_star_event_players(event, 100)
    ]
    return 200, {**_event_view(event, rows, names), "players": players}


def route(path: str, qs: dict[str, str], store: Any) -> tuple[int, Any]:
    for pattern, name in _ROUTES:
        m = pattern.match(path)
        if not m:
            continue
        if name == "corps":
            return 200, {"corporations": store.list_corps()}
        if name == "corp":
            cid = m.group(1)
            corp = store.get_corp(cid)
            if corp is None:
                return 404, {"message": "corporation not found"}
            return 200, {
                "corporation": corp,
                "members": store.corp_members(cid) if corp.get("tracked") else [],
                "runs": store.corp_runs(cid, _limit(qs, 50, 200)),
                "whitestars": store.corp_white_stars(cid, 25),
                "live_whitestars": active_white_stars_for(store, cid),
                "progression": store.corp_progression(cid, 30),
            }
        if name == "player":
            p = store.get_player(m.group(1))
            if not p:
                return 404, {"message": "player not found"}
            corp = store.get_corp(p["corporation_id"])
            return 200, {"player": {**p, "corporation_name": corp["name"] if corp else None}}
        if name == "player_search":
            q = qs.get("name", "")[:64]
            return (200, {"players": store.find_player(q)}) if q else (400, {"message": "name required"})
        if name == "whitestars":
            return 200, {"whitestars": store.recent_white_stars(_limit(qs, 50, 200))}
        if name == "featured":
            return 200, {"featured": featured(store, featured_ids())}
        if name == "whitestars_active":
            return 200, {"whitestars": all_active_white_stars(store, _limit(qs, 100, 500))}
        if name == "redstars":
            return 200, red_stars(store)
        if name == "redstar_event":
            return red_star_event(store, m.group(1))
    return 404, {"message": "not found"}


def handler(event: dict[str, Any], _ctx: Any) -> dict[str, Any]:
    method = event.get("requestContext", {}).get("http", {}).get("method", "GET")
    if method != "GET":
        return runtime.respond(405, {"message": "method not allowed"})
    path = event.get("rawPath", "")
    if len(path) > 200:
        return runtime.respond(414, {"message": "uri too long"})
    try:
        status, body = route(path, event.get("queryStringParameters") or {}, runtime.store())
    except Exception:
        runtime.log.exception("api failed")
        return runtime.respond(500, {"message": "internal error"})
    return runtime.respond(status, body, cache_s=CACHE_S if status == 200 else 10)


__all__ = ["HEX64", "handler", "route"]
