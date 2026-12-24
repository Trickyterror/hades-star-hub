"""Pull finished White Star matches from the game's public Google Cloud Storage bucket.

Each match is one small JSON object named by a UUID. Objects appear to expire after
about a month, so we poll on a schedule and keep our own permanent copy.

Incremental: only objects updated after (watermark - overlap) are fetched; storage
is idempotent on the object key, so the overlap never double counts.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.parse
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

from . import settings
from .models import UUID, PayloadError, iso, parse_live_feed, parse_white_star_match

LIST_URL = "https://storage.googleapis.com/storage/v1/b/{bucket}/o"
OBJECT_URL = "https://storage.googleapis.com/{bucket}/{name}"
MAX_OBJECT_BYTES = 16 * 1024
OVERLAP = timedelta(hours=2)
STATE_KEY = "whitestar_watermark"

Fetch = Callable[[str], tuple[int, bytes]]
log = logging.getLogger("hshub")


def _rfc3339(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class ListingIncompleteError(RuntimeError):
    """The bucket listing could not be completed; the watermark must not advance."""


def list_objects(bucket: str, fetch: Fetch, deadline: float | None = None) -> Iterator[dict[str, Any]]:
    """List every object. Names are random UUIDs (not time-ordered), so a partial
    listing could miss new matches: it raises instead of returning early."""
    token: str | None = None
    while True:
        if deadline is not None and time.monotonic() > deadline:
            raise ListingIncompleteError("deadline reached while listing")
        q = {"fields": "items(name,updated,size),nextPageToken", "maxResults": "1000"}
        if token:
            q["pageToken"] = token
        status, body = fetch(
            LIST_URL.format(bucket=urllib.parse.quote(bucket, safe="")) + "?" + urllib.parse.urlencode(q)
        )
        if status != 200:
            raise RuntimeError(f"bucket listing failed: HTTP {status}")
        page = json.loads(body)
        yield from page.get("items", [])
        token = page.get("nextPageToken")
        if not token:
            return


def poll(
    store: Any,
    bucket: str,
    fetch: Fetch,
    archive: Callable[[str, bytes], None] | None = None,
    deadline_s: float = 240.0,
    workers: int = 8,
) -> dict[str, int]:
    started = time.monotonic()
    wm_raw = store.get_state(STATE_KEY)
    since = _rfc3339(wm_raw) - OVERLAP if wm_raw else datetime.min.replace(tzinfo=UTC)

    todo: list[tuple[str, datetime]] = []
    newest = _rfc3339(wm_raw) if wm_raw else None
    # Listing must finish within half the budget, leaving the rest for fetching.
    for obj in list_objects(bucket, fetch, deadline=started + deadline_s / 2):
        name, updated = obj.get("name", ""), obj.get("updated")
        if not UUID.match(name) or not updated or int(obj.get("size", 0)) > MAX_OBJECT_BYTES:
            continue
        ts = _rfc3339(updated)
        if ts > since:
            todo.append((name, ts))
    todo.sort(key=lambda t: t[1])

    stats = {"listed_new": len(todo), "stored": 0, "duplicate": 0, "invalid": 0, "failed": 0}

    def get(name: str) -> tuple[int, bytes]:
        return fetch(
            OBJECT_URL.format(
                bucket=urllib.parse.quote(bucket, safe=""), name=urllib.parse.quote(name, safe="")
            )
        )

    # Fetch in parallel, store in order, and only advance the watermark past
    # objects that were handled, so a timeout or failure resumes correctly.
    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            step = workers * 4
            for i in range(0, len(todo), step):
                if time.monotonic() - started > deadline_s:
                    return stats  # watermark below covers what was finished
                batch = todo[i : i + step]
                for (name, ts), (status, body) in zip(
                    batch, pool.map(lambda t: get(t[0]), batch), strict=True
                ):
                    if status in (403, 404, 410):  # expired or forbidden: retrying won't help
                        log.warning(
                            json.dumps({"msg": "whitestar_object_skipped", "object": name, "status": status})
                        )
                        stats["invalid"] += 1
                    elif status != 200:
                        log.warning(
                            json.dumps({"msg": "whitestar_object_failed", "object": name, "status": status})
                        )
                        stats["failed"] += 1
                        return stats  # stop in order; retry from here next run
                    else:
                        try:
                            match = parse_white_star_match(name, json.loads(body))
                        except (PayloadError, ValueError):
                            stats["invalid"] += 1
                        else:
                            if archive:
                                archive(name, body)
                            stored = store.record_white_star_match(match)
                            stats["stored" if stored else "duplicate"] += 1
                    if newest is None or ts > newest:
                        newest = ts
    finally:
        if newest is not None:
            store.set_state(STATE_KEY, newest.isoformat())
    return stats


# --------------------------------------------------------------------------- live feed
LIVE_STATE_KEY = "whitestar_live_updated"
MAX_LIVE_FEED_BYTES = 5_000_000


def poll_live(
    store: Any, url: str, fetch: Fetch, archive: Callable[[str, bytes], None] | None = None
) -> dict[str, int]:
    """Import the live White Star feed (in-progress matches, start/end times, corp
    level/XP/badges). Skips work when the feed's Updated stamp hasn't moved."""
    status, body = fetch(url)
    if status != 200:
        raise RuntimeError(f"live feed fetch failed: HTTP {status}")
    if len(body) >= MAX_LIVE_FEED_BYTES:
        raise RuntimeError("live feed too large")
    feed, rejected = parse_live_feed(json.loads(body))
    updated = iso(feed.updated)
    stats = {"matches": len(feed.matches), "changed": 0, "rejected": rejected, "skipped_unchanged": 0}
    last = store.get_state(LIVE_STATE_KEY)
    if last is not None and updated <= last:
        stats["skipped_unchanged"] = 1
        return stats
    if archive:
        archive(updated, body)
    for m in feed.matches:
        stats["changed"] += int(store.record_live_white_star(m, updated))
    stats["transports"] = save_transports(store, feed)
    stats["ships"] = save_ships(store, feed)
    store.set_state(LIVE_STATE_KEY, updated)
    return stats


TRANSPORTS_KEY = "transports"  # our members' transport levels, for the White Star threads' cargo


SHIPS_PREFIX = "wsships:"  # + corp id: each running match's players and their ship types


def save_ships(store: Any, feed: Any) -> int:
    """For each of our corps, the ships each player has in its running White Stars (from the
    live feed), by match start: {"matches": [{"start": iso, "players": {id: [types]}}]}.
    Read when the prep ends, to say who's missing a battleship or support ship."""
    ours = {x for x in settings.get("FEATURED_CORP_IDS", "").split(",") if x}
    by_corp: dict[str, list[dict[str, Any]]] = {}
    for m in feed.matches:
        if m.ended:
            continue
        for side in (m.side1, m.side2):
            cid = side.corporation.corporation_id
            if cid in ours:
                other = m.side2 if side is m.side1 else m.side1
                players = {p.player_id: sorted({kind for kind, _lvl in p.ships}) for p in side.players}

                def roster(s: Any) -> dict[str, Any]:
                    return {
                        p.player_id: {"name": p.name, "ships": [list(x) for x in p.ships]} for p in s.players
                    }

                by_corp.setdefault(cid, []).append({
                    "start": m.start_time.isoformat(), "end": m.scheduled_end.isoformat(), "players": players,
                    "ours": roster(side), "theirs": roster(other),
                    "opponent": other.corporation.name, "opponent_id": other.corporation.corporation_id,
                })  # fmt: skip
    for cid, matches in by_corp.items():
        store.ws_save_boards(SHIPS_PREFIX + cid, {"matches": matches})
    return len(by_corp)


def save_transports(store: Any, feed: Any) -> int:
    """Remember the transport level of each player in our corps' running White Stars (the feed
    lists every player's ships). Returns how many levels changed."""
    ours = {x for x in settings.get("FEATURED_CORP_IDS", "").split(",") if x}
    seen = {
        p.player_id: level
        for m in feed.matches
        for side in (m.side1, m.side2)
        if side.corporation.corporation_id in ours
        for p in side.players
        for kind, level in p.ships
        if kind == "Transport"
    }
    if not seen:
        return 0
    old = store.ws_boards(TRANSPORTS_KEY) or {}
    changed = int(sum(old.get(k) != v for k, v in seen.items()))
    if changed:
        store.ws_save_boards(TRANSPORTS_KEY, {**old, **seen})
    return changed
