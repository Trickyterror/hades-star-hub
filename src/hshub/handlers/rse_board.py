"""Keeps the Red Star Event leaderboard channel current (every few minutes).

State (stored like the signup boards' state): the board messages of each season posted, and
the season shown live. When a new season starts, the previous board is edited to its final
standings and left in place, and the new season's board is posted below it.
"""

from __future__ import annotations

import json
import os
import time
from datetime import UTC, datetime
from typing import Any

from .. import corp_names, rse_board, runtime
from ..store import rse_event_for_season
from .ws_signups import Rest

STATE_PREFIX = "rse-"


def now_utc() -> datetime:
    return datetime.now(UTC)


def corp_labels(store: Any) -> dict[str, str]:
    out = {c["corporation_id"]: c["name"] for c in store.list_corps()}
    out.update(corp_names.display_names())
    return out


def season_payloads(store: Any, season: int, *, final: bool) -> list[dict[str, Any]]:
    rows = store.red_star_event_players(rse_event_for_season(season), 2000)
    return rse_board.payloads(season, rows, corp_labels(store), final=final)


def sync_season(
    rest: Rest, channel: str, board: dict[str, Any], want: list[dict[str, Any]], stats: dict[str, int]
) -> bool:
    """Make one season's messages match `want`: edit what changed, post or delete the difference.
    Returns False if a message had been deleted by someone (the caller re-posts the season)."""
    base = f"/channels/{channel}/messages"
    msgs: list[dict[str, Any]] = board.setdefault("messages", [])
    for i, msg in enumerate(want):
        h = rse_board.payload_hash(msg)
        payload, files = msg["payload"], msg.get("files")
        if i < len(msgs):
            if msgs[i]["hash"] == h:
                continue
            status, body = rest.call("PATCH", f"{base}/{msgs[i]['id']}", payload, files)
            stats["edited"] += 1
            if status == 404:
                return False
            if status >= 300:
                runtime.log_event("rse_edit_failed", status=status, error=json.dumps(body)[:800])
                continue
            msgs[i]["hash"] = h
        else:
            status, body = rest.call("POST", base, payload, files)
            stats["posted"] += 1
            if status >= 300 or "id" not in body:
                runtime.log_event("rse_post_failed", status=status, error=json.dumps(body)[:800])
                return True  # try again next time
            msgs.append({"id": str(body["id"]), "hash": h})
    while len(msgs) > len(want):  # fewer ranks pages than before
        rest.call("DELETE", f"{base}/{msgs.pop()['id']}")
        stats["deleted"] += 1
    return True


def sync(store: Any, rest: Rest, channel: str, now: datetime) -> dict[str, int]:
    stats = {"posted": 0, "edited": 0, "deleted": 0}
    key = f"{STATE_PREFIX}{channel}"
    state = store.ws_boards(key) or {"current": None, "seasons": {}}
    season = rse_board.season_on(now.date())
    current = state.get("current")
    if current is not None and current < season:  # the season ended: freeze its final standings
        old = state["seasons"].get(str(current))
        if old:
            sync_season(rest, channel, old, season_payloads(store, current, final=True), stats)
            old["final"] = True
    board = state["seasons"].setdefault(str(season), {"messages": [], "final": False})
    state["current"] = season
    want = season_payloads(store, season, final=False)
    if not sync_season(rest, channel, board, want, stats):
        # Someone deleted part of the live board: post it again in full, at the bottom.
        base = f"/channels/{channel}/messages"
        for m in board["messages"]:
            rest.call("DELETE", f"{base}/{m['id']}")
        board["messages"] = []
        sync_season(rest, channel, board, want, stats)
    store.ws_save_boards(key, state)
    return stats


def tick(event: dict[str, Any], _ctx: Any) -> dict[str, Any]:
    channel = os.environ.get("RSE_CHANNEL_ID", "")
    token = runtime.secret("BOT_TOKEN_SECRET_ARN")
    if not channel.isdigit() or token is None:
        return {"skipped": "not configured"}
    store = runtime.store()
    owner = f"rse-{time.time_ns()}"
    if not store.acquire_lease("rse-board", owner, 110):
        return {"skipped": "busy"}
    try:
        stats = sync(store, Rest(token), channel, now_utc())
        runtime.log_event("rse_board", **stats)
        return stats
    finally:
        store.release_lease("rse-board", owner)
