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

from .. import control, corp_names, rse_board, runtime
from ..store import rse_event_for_season
from .ws_signups import Rest

STATE_PREFIX = "rse-"


def now_utc() -> datetime:
    return datetime.now(UTC)


def corp_labels(store: Any) -> dict[str, str]:
    out = {c["corporation_id"]: c["name"] for c in store.list_corps()}
    out.update(corp_names.display_names())
    return out


def update_season(
    store: Any,
    rest: Rest,
    channel: str,
    season: int,
    board: dict[str, Any],
    stats: dict[str, int],
    *,
    final: bool,
) -> None:
    """Draw and send one season's board, only if its scores (or the design) changed since the
    last complete update. A failed update is retried next time."""
    rows = store.red_star_event_players(rse_event_for_season(season), 2000)
    labels = corp_labels(store)
    key = rse_board.data_hash(season, rows, labels, final=final)
    if board.get("drawn") == key and board.get("messages"):
        stats["unchanged"] += 1
        return
    want = rse_board.payloads(season, rows, labels, final=final)
    stats["drawn"] += 1
    result = sync_season(rest, channel, board, want, stats)
    if result == "deleted" and not final:
        # Someone deleted part of the live board: post it again in full, at the bottom.
        base = f"/channels/{channel}/messages"
        for m in board["messages"]:
            rest.call("DELETE", f"{base}/{m['id']}")
        board["messages"] = []
        result = sync_season(rest, channel, board, want, stats)
    if result == "ok":
        board["drawn"] = key


def sync_season(
    rest: Rest, channel: str, board: dict[str, Any], want: list[dict[str, Any]], stats: dict[str, int]
) -> str:
    """Make one season's messages match `want`: edit what changed, post or delete the difference.
    Returns "ok", "deleted" (someone deleted a message: the caller re-posts the season) or
    "failed" (Discord refused a change: tried again next time)."""
    base = f"/channels/{channel}/messages"
    msgs: list[dict[str, Any]] = board.setdefault("messages", [])
    failed = False
    for i, msg in enumerate(want):
        h = rse_board.payload_hash(msg)
        payload, files = msg["payload"], msg.get("files")
        if i < len(msgs):
            if msgs[i]["hash"] == h:
                continue
            status, body = rest.call("PATCH", f"{base}/{msgs[i]['id']}", payload, files)
            stats["edited"] += 1
            if status == 404:
                return "deleted"
            if status >= 300:
                runtime.log_event("rse_edit_failed", status=status, error=json.dumps(body)[:800])
                failed = True
                continue
            msgs[i]["hash"] = h
        else:
            status, body = rest.call("POST", base, payload, files)
            stats["posted"] += 1
            if status >= 300 or "id" not in body:
                runtime.log_event("rse_post_failed", status=status, error=json.dumps(body)[:800])
                return "failed"
            msgs.append({"id": str(body["id"]), "hash": h})
    while len(msgs) > len(want):  # fewer ranks pages than before
        rest.call("DELETE", f"{base}/{msgs.pop()['id']}")
        stats["deleted"] += 1
    return "failed" if failed else "ok"


def sync(store: Any, rest: Rest, channel: str, now: datetime) -> dict[str, int]:
    stats = {"posted": 0, "edited": 0, "deleted": 0, "drawn": 0, "unchanged": 0}
    key = f"{STATE_PREFIX}{channel}"
    state = store.ws_boards(key) or {"current": None, "seasons": {}}
    season = rse_board.season_on(now.date())
    current = state.get("current")
    if current is not None and current < season:  # the season ended: freeze its final standings
        old = state["seasons"].get(str(current))
        if old:
            update_season(store, rest, channel, current, old, stats, final=True)
            old["final"] = True
    board = state["seasons"].setdefault(str(season), {"messages": [], "final": False})
    state["current"] = season
    update_season(store, rest, channel, season, board, stats, final=False)
    store.ws_save_boards(key, state)
    return stats


def tick(event: dict[str, Any], _ctx: Any) -> dict[str, Any]:
    channel = os.environ.get("RSE_CHANNEL_ID", "")
    token = runtime.secret("BOT_TOKEN_SECRET_ARN")
    if not channel.isdigit() or token is None:
        return {"skipped": "not configured"}
    store = runtime.store()
    if not control.enabled(store, "rse_board"):
        return {"skipped": "switched off on the control panel"}
    owner = f"rse-{time.time_ns()}"
    if not store.acquire_lease("rse-board", owner, 110):
        return {"skipped": "busy"}
    try:
        stats = sync(store, Rest(token), channel, now_utc())
        runtime.log_event("rse_board", **stats)
        return stats
    finally:
        store.release_lease("rse-board", owner)
