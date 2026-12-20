"""Store one game event read from the Discord channel (or replayed from the archive).

Used by the channel reader and by scripts/replay_raw.py, so both treat events the same.

The channel's earliest messages (April 2025) came from an older webhook format with no
``Corporation``. Those are credited to the corp their players most often belong to, as
the hub already knows them from later messages; a White Star end message (which names no
players) goes to the corp its start message was credited to. Events that still can't be
credited are skipped (they stay in the raw archive).
"""

from __future__ import annotations

import logging
from collections import Counter
from typing import Any

from . import control, ws_ops
from .models import (
    RED_STAR_EVENTS,
    WHITE_STAR_EVENTS,
    PayloadError,
    event_type_of,
    parse_red_star_event,
    parse_webhook_white_star,
)
from .quantum import is_quantum_event, parse_quantum_star
from .ws_activity import is_ws_activity, parse_ws_activity

log = logging.getLogger(__name__)

PLAYER_FIELDS = ("Players", "PlayersWhoContributed", "OurParticipants")


def attribute(raw: dict[str, Any], store: Any) -> dict[str, Any] | None:
    """Return the event with a Corporation, inferring it if missing; None if unknowable."""
    if raw.get("Corporation"):
        return raw
    pids: set[str] = set()
    for field in PLAYER_FIELDS:
        for p in raw.get(field) or []:
            if isinstance(p, dict) and isinstance(p.get("PlayerID"), str):
                pids.add(p["PlayerID"])
    votes: Counter[str] = Counter()
    for pid in sorted(pids):
        prof = store.get_player(pid)
        if prof and prof.get("corporation_id"):
            votes[prof["corporation_id"]] += 1
    wid = raw.get("WhiteStarID")
    if not votes and isinstance(wid, str):
        # A White Star end message names no players: credit it to the corp whose start
        # message for the same White Star is stored, if exactly one is.
        sides = store.white_star_sides(wid)
        if len(sides) == 1:
            votes[sides[0]] += 1
    if not votes:
        return None
    # Most votes wins; ties go to the lowest id so the result is deterministic.
    cid = sorted(votes.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    corp = store.get_corp(cid)
    if not corp:
        return None
    return {**raw, "Corporation": {"CorporationID": cid, "CorporationName": corp["name"]}}


def process(store: Any, raw: dict[str, Any], part: int = 0) -> str:
    """Store one event (part: its place in its Discord message). Returns new, duplicate,
    unattributed or unsupported."""
    etype = event_type_of(raw)
    if is_quantum_event(etype):
        try:  # Quantum Star posts always name their corp
            ev = parse_quantum_star(raw)
            return "new" if store.record_quantum_star_event(ev, part) else "duplicate"
        except PayloadError:
            return "unsupported"
    if is_ws_activity(etype):
        try:  # live White Star posts (ships destroyed, relics delivered) name their corp
            new = store.record_white_star_activity(parse_ws_activity(raw))
        except PayloadError:
            return "unsupported"
        if new:
            follow(store, raw)
        return "new" if new else "duplicate"
    if etype not in RED_STAR_EVENTS and etype not in WHITE_STAR_EVENTS:
        return "unsupported"
    full = attribute(raw, store)
    if full is None:
        return "unattributed"
    try:
        if etype in RED_STAR_EVENTS:
            new = store.record_red_star_event(parse_red_star_event(full))
        else:
            new = store.record_webhook_white_star(parse_webhook_white_star(full))
            if new:
                follow(store, raw)
    except PayloadError:
        return "unsupported"
    return "new" if new else "duplicate"


def follow(store: Any, raw: dict[str, Any]) -> None:
    """Match threads (ws_ops): never let them get in the way of storing the post."""
    try:
        if ws_ops.configs() and control.enabled(store, "ws_threads"):
            ws_ops.on_post(store, raw)
    except Exception:
        log.exception("ws_ops failed for %s", raw.get("EventType"))
