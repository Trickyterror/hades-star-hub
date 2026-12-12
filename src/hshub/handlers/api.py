"""GET /api/*: read-only JSON API behind CloudFront (which caches responses)."""

from __future__ import annotations

import os
import re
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
]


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
