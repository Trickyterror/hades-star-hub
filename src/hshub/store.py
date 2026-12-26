"""Storage contract and an in-memory implementation (used by tests and local dev).

The production implementation is :mod:`hshub.dynamo`. Both implement the same
:class:`Store` protocol and are run through the same contract tests.

Idempotency rules (shared by both implementations):
* A webhook event is identified by ``EventType + StarSystemID``; replays are ignored.
* A run is *counted* (runs, points) exactly once, when its end event is seen.
* A run is *timed* (duration) exactly once, when both start and end are known,
  in whatever order they arrive.
* A White Star match is identified by its bucket object key and counted once.
"""

from __future__ import annotations

import json
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any, Protocol

from .models import (
    SLOT_TEAMS,
    Badge,
    Corporation,
    LiveSide,
    LiveWhiteStar,
    RedStarEvent,
    WebhookWhiteStar,
    WhiteStarMatch,
    iso,
    snapshot_as_of,
    star_label,
)


def name_key(name: str) -> str:
    return unicodedata.normalize("NFKC", name).casefold().strip()


def result_for(score_self: int, score_other: int) -> str:
    if score_self > score_other:
        return "win"
    if score_self < score_other:
        return "loss"
    return "draw"


class Store(Protocol):
    # --- writes -------------------------------------------------------------
    def record_red_star_event(self, ev: RedStarEvent) -> bool:
        """Store an event. Returns False if it was already stored (replay)."""

    def record_white_star_match(self, m: WhiteStarMatch) -> bool:
        """Store a match. Returns False if it was already stored."""

    def record_live_white_star(self, m: LiveWhiteStar, feed_updated: str) -> bool:
        """Upsert a live match. Older feed snapshots never overwrite newer ones.
        Returns False if a same-or-newer snapshot was already stored."""

    def record_webhook_white_star(self, ev: WebhookWhiteStar) -> bool:
        """Store a White Star event from the corp channel. Returns False on a replay.
        A match is counted in its corp's record exactly once, when its end is known."""

    def acquire_lease(self, name: str, owner: str, ttl_s: int, now: float | None = None) -> bool:
        """Take a named lock until now+ttl_s. Succeeds if free, expired, or already ours."""

    def release_lease(self, name: str, owner: str) -> None: ...

    def get_state(self, key: str) -> str | None: ...

    def set_state(self, key: str, value: str) -> None: ...

    # --- reads --------------------------------------------------------------
    def list_corps(self) -> list[dict[str, Any]]: ...

    def get_corp(self, corp_id: str) -> dict[str, Any] | None: ...

    def corp_runs(self, corp_id: str, limit: int) -> list[dict[str, Any]]: ...

    def corp_members(self, corp_id: str) -> list[dict[str, Any]]:
        """Players whose latest corp this is, with total_runs and last_run_at (latest Red Star end)."""

    def corp_white_stars(self, corp_id: str, limit: int) -> list[dict[str, Any]]: ...

    def recent_white_stars(self, limit: int) -> list[dict[str, Any]]: ...

    def corp_live_white_stars(self, corp_id: str, limit: int) -> list[dict[str, Any]]: ...

    def corp_channel_active_white_stars(
        self, corp_id: str, now: datetime | None = None
    ) -> list[dict[str, Any]]:
        """White Stars the corp's channel says started and haven't ended (live-view shape)."""

    def active_white_stars(self, limit: int) -> list[dict[str, Any]]: ...

    def corp_progression(self, corp_id: str, limit: int) -> list[dict[str, Any]]: ...

    def corp_red_star_stats(self, corp_id: str) -> dict[str, Any] | None:
        """All-time Red Star totals for a corp (rs_stats_view shape), or None if it has none."""

    def red_star_events(self, limit: int) -> list[dict[str, Any]]:
        """One row per (Red Star Event, corp) with event points, newest event first."""

    def red_star_event_players(self, event: str, limit: int) -> list[dict[str, Any]]:
        """Players' event points in one Red Star Event, highest first. A run's points are shared
        equally by the players who contributed. player_id is None for a name-only import."""

    def player_red_star_events(self, player_id: str) -> list[dict[str, Any]]:
        """One player's points in each Red Star Event, newest first."""

    def red_star_ranks(self, limit: int) -> list[dict[str, Any]]:
        """Imported leaderboard places and official scores, newest event first."""

    def record_red_star_rank(self, rank: dict[str, Any]) -> None:
        """Upsert one corp's place and official score in one event (from an import)."""

    def record_imported_player_event(self, row: dict[str, Any]) -> None:
        """Upsert one player's points in an event from before the channel (from an import)."""

    def record_imported_white_star(self, m: dict[str, Any]) -> bool:
        """Store a White Star the channel never saw (from an import), counting it in its corp's
        record and its known players' records exactly once. Returns False if already stored."""

    def white_star_sides(self, white_star_id: str) -> list[str]:
        """The tracked corps that have a channel record of this White Star."""

    # --- Discord account <-> in-game player links (kept private: never shown on the website).
    # A member can link several game accounts (alts); one approved link is their primary.
    def player_links(self, discord_id: str) -> list[dict[str, Any]]:
        """The member's links and requests: approved (primary first), then pending."""

    def request_link(
        self, discord_id: str, discord_name: str, player_id: str, player_name: str, now: str
    ) -> None:
        """Ask to link this player (pending until an officer decides)."""

    def decide_link(self, discord_id: str, player_id: str, approve: bool, officer_id: str, now: str) -> str:
        """Approve or reject a pending request for exactly this player. Returns 'approved',
        'rejected', 'stale' (no such pending request) or 'taken' (someone else has the player)."""

    def set_link(
        self,
        discord_id: str,
        discord_name: str,
        player_id: str,
        player_name: str,
        officer_id: str,
        now: str,
        primary: bool | None = None,
    ) -> str:
        """Link directly (an officer or an import): 'approved' or 'taken'. primary=None makes
        it the primary only if the member has no other approved link."""

    def unlink(self, discord_id: str, player_id: str | None = None) -> int:
        """Remove one link (or request), or all of the member's. Returns how many."""

    def player_link_holder(self, player_id: str) -> str | None:
        """The Discord id with an approved link to this player, if any."""

    def linked_player_ids(self) -> set[str]:
        """Every player with an approved link."""

    # --- White Star signups (Discord channel): slot states, signups and board messages
    def ws_slot(self, corp_id: str, slot: int) -> dict[str, Any] | None:
        """A corp's White Star slot: next cycle and start, running cycle, hidden, version."""

    def ws_save_slot(self, state: dict[str, Any]) -> bool:
        """Save if nobody saved since it was read (state['version'] is the version read)."""

    def ws_signups(self, corp_id: str, slot: int, cycle: int) -> list[dict[str, Any]]:
        """Signups for one cycle of a slot."""

    def ws_put_signup(self, corp_id: str, slot: int, cycle: int, row: dict[str, Any]) -> None: ...

    def ws_delete_signup(self, corp_id: str, slot: int, cycle: int, discord_id: str) -> bool: ...

    def record_quantum_star_event(self, ev: Any, part: int = 0) -> bool:
        """Store a Quantum Star post in its corp's activity log and, for a schedule post newer
        than the last, as the corp's Quantum Star status. Returns False for a duplicate.
        part: the post's place in its Discord message. The game sends several posts with the
        same time in one message (each artifact boosted on one ice planet visit)."""

    def quantum_star_states(self) -> list[dict[str, Any]]:
        """Each corp's latest Quantum Star status."""

    def record_white_star_activity(self, ev: Any) -> bool:
        """Store a live White Star post (and an index entry per player it names).
        Returns False for a duplicate."""

    def white_star_activity(self, limit: int) -> list[dict[str, Any]]:
        """Live White Star posts across our corps, newest first."""

    def channel_white_star(self, white_star_id: str, corp_id: str) -> dict[str, Any] | None:
        """One match from the corp channel, as stored."""

    def quantum_star_events(self, limit: int) -> list[dict[str, Any]]:
        """Quantum Star activity across corps, newest first."""

    def ops_enqueue(self, due: str, kind: str, data: dict[str, Any]) -> None:
        """Queue something for the White Star thread sender (ws_ops) to do at `due` (ISO time)."""

    def ops_due(self, now: str, limit: int) -> list[dict[str, Any]]:
        """Queued ops due by `now`, oldest first: {"key", "kind", "data", "attempts"}."""

    def ops_done(self, key: str) -> None:
        """Remove a finished op."""

    def ops_retry(self, key: str, due: str, attempts: int) -> None:
        """Move a failed op to a later time."""

    def count_white_stars_started(self, corp_id: str, until: str) -> int:
        """How many of a corp's White Stars started at or before `until` (finished or not)."""

    def ws_boards(self, channel_id: str) -> dict[str, Any] | None:
        """Which messages in the signup channel are ours: header and one board per corp."""

    def ws_save_boards(self, channel_id: str, state: dict[str, Any]) -> None: ...

    def player_white_stars(self, player_id: str) -> dict[str, Any]:
        """A player's White Star record (win/loss/draw) and their matches, newest first."""

    def players_white_star_records(self, player_ids: list[str]) -> dict[str, dict[str, int]]:
        """White Star win/loss/draw records for many players (missing ids have none)."""

    def get_player(self, player_id: str) -> dict[str, Any] | None: ...

    def find_player(self, name: str) -> list[dict[str, Any]]: ...

    def find_corp(self, name: str) -> list[dict[str, Any]]: ...


def corp_profile(c: Corporation) -> dict[str, Any]:
    return {
        "corporation_id": c.corporation_id,
        "name": c.name,
        "symbol_idx": c.symbol_idx,
        "border_idx": c.border_idx,
        "color1_idx": c.color1_idx,
        "color2_idx": c.color2_idx,
    }


def stats_view(raw: dict[str, Any]) -> dict[str, Any]:
    """Turn running sums into the numbers shown to users."""
    runs = int(raw.get("runs", 0))
    dur_n, pts_n = int(raw.get("dur_n", 0)), int(raw.get("pts_n", 0))
    return {
        "runs": runs,
        "avg_duration_s": round(float(raw["dur_sum"]) / dur_n, 1) if dur_n else None,
        "avg_points": round(float(raw["pts_sum"]) / pts_n) if pts_n else None,
        "best_points": int(raw["pts_max"]) if raw.get("pts_max") is not None else None,
        "solo_runs": int(raw.get("solo_runs", 0)),  # run alone (of runs with a known crew)
        "shared_runs": int(raw.get("shared_runs", 0)),
    }


def badge_dict(b: Badge | None) -> dict[str, int] | None:
    return (
        None if b is None else {"symbol": b.symbol, "shape": b.shape, "color1": b.color1, "color2": b.color2}
    )


def live_view(m: LiveWhiteStar, perspective: str | None, feed_updated: str) -> dict[str, Any]:
    """A live match as seen from one corp (or from side 1 when perspective is None)."""
    me, them = m.side1, m.side2
    if perspective == m.side2.corporation.corporation_id:
        me, them = them, me

    def side(s: LiveSide) -> dict[str, Any]:
        return {
            "corporation_id": s.corporation.corporation_id,
            "name": s.corporation.name,
            "level": s.level,
            "xp": s.xp,
            "badge": badge_dict(s.badge),
        }

    return {
        "solar_system_id": m.solar_system_id,
        "start_time": iso(m.start_time),
        "scheduled_end": iso(m.scheduled_end),
        "ended": m.ended,
        "corporation": side(me),
        "opponent": side(them),
        "feed_updated": feed_updated,
    }


WS_DAYS = 5  # a White Star runs five days


def channel_ws_view(m: dict[str, Any]) -> dict[str, Any]:
    """A finished channel White Star in the same shape as a public match view, plus the
    extras only the channel has (XP, start time, our participants)."""
    return {
        "match_id": m["white_star_id"],
        "ended_at": m["ended_at"],
        "started_at": m.get("started_at"),
        "corporation_id": m["corporation_id"],
        "corporation_name": m["corporation_name"],
        "score": m["our_score"],
        "opponent_id": m.get("opponent_id"),  # imported matches have none
        "opponent_name": m["opponent_name"],
        "opponent_score": m["opponent_score"],
        "result": result_for(int(m["our_score"]), int(m["opponent_score"])),
        "xp_gained": m.get("xp_gained"),
        "participants": [p["name"] for p in m.get("our_participants") or []],
        # Internal (member highlights); the API drops it from responses.
        "participant_ids": [p.get("player_id") for p in m.get("our_participants") or []],
        "source": m.get("source", "channel"),
        "team": m.get("team"),  # "A"/"B" when known (see ws_teams)
    }


def sort_links(links: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Approved links first (the primary first), then pending requests."""
    return sorted(
        links, key=lambda v: (v["status"] != "approved", not v.get("primary"), name_key(v["player_name"]))
    )


def player_ws_item(m: dict[str, Any]) -> dict[str, Any]:
    """What a player's history keeps about one of their White Stars."""
    return {
        "white_star_id": m["white_star_id"],
        "corporation_id": m["corporation_id"],
        "corporation_name": m["corporation_name"],
        "opponent_name": m["opponent_name"],
        "our_score": int(m["our_score"]),
        "opponent_score": int(m["opponent_score"]),
        "ended_at": m.get("ended_at"),
        "period": m.get("period"),
        "source": m.get("source", "channel"),
    }


def player_ws_view(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        **{k: raw.get(k) for k in ("white_star_id", "corporation_id", "corporation_name", "opponent_name")},
        "score": int(raw["our_score"]),
        "opponent_score": int(raw["opponent_score"]),
        "result": result_for(int(raw["our_score"]), int(raw["opponent_score"])),
        "ended_at": raw.get("ended_at"),
        "period": raw.get("period"),  # e.g. "Year 1" for imported matches without a date
        "source": raw.get("source", "channel"),
    }


def ws_sort_key(m: dict[str, Any]) -> str:
    """Newest last when sorted ascending; undated (imported) matches sort before all dated ones."""
    return f"{m.get('ended_at') or '0000'}#{m.get('order', '')}#{m['white_star_id']}"


def channel_active_view(m: dict[str, Any]) -> dict[str, Any]:
    """An unfinished channel White Star in the live-feed view's shape."""
    start = datetime.strptime(m["started_at"], "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)
    side = {"level": None, "xp": None, "badge": None}
    return {
        "white_star_id": m["white_star_id"],
        "start_time": m["started_at"],
        "scheduled_end": iso(start + timedelta(days=WS_DAYS)),
        "ended": False,
        "corporation": {"corporation_id": m["corporation_id"], "name": m["corporation_name"], **side},
        "opponent": {"corporation_id": m["opponent_id"], "name": m["opponent_name"], **side},
        "participants": [p["name"] for p in m.get("our_participants") or []],
        "team": m.get("team"),
        "source": "channel",
    }


def is_channel_active(m: dict[str, Any], now: datetime) -> bool:
    """Started, not ended, and still inside its five days (plus a day's grace for a lost end)."""
    if m.get("ended_at") or not m.get("started_at"):
        return False
    start = datetime.strptime(m["started_at"], "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)
    return start <= now <= start + timedelta(days=WS_DAYS + 1)


@dataclass
class _Run:
    star_system_id: str
    corporation_id: str
    star_level: int
    dark: bool
    started_at: str | None = None
    ended_at: str | None = None
    points: int | None = None
    joined: list[dict[str, str]] = field(default_factory=list)
    contributors: list[dict[str, str]] = field(default_factory=list)
    counted: bool = False
    timed: bool = False
    corp_counted: bool = False

    def sort_ts(self) -> str:
        return self.started_at or self.ended_at or ""

    def view(self) -> dict[str, Any]:
        return run_view(
            self.star_system_id,
            self.corporation_id,
            self.star_level,
            self.dark,
            self.started_at,
            self.ended_at,
            self.points,
            self.joined,
            self.contributors,
        )


def duration_s(started_at: str | None, ended_at: str | None) -> float | None:
    if not started_at or not ended_at:
        return None
    from datetime import datetime

    fmt = "%Y-%m-%dT%H:%M:%S.%fZ"
    d = (datetime.strptime(ended_at, fmt) - datetime.strptime(started_at, fmt)).total_seconds()
    return round(d, 1) if d >= 0 else None


RSE_SEASON_28 = date(2024, 8, 17)  # Saturday of Red Star Event season 28; one season every 4 weeks


def rse_season(event: str) -> int | None:
    """The game's season number for a Red Star Event (identified by its Saturday)."""
    days = (date.fromisoformat(event) - RSE_SEASON_28).days
    return 28 + days // 28 if days % 28 == 0 else None


def rse_event_for_season(season: int) -> str:
    return (RSE_SEASON_28 + timedelta(days=28 * (season - 28))).isoformat()


def player_share(points: int, players: int) -> Decimal:
    """Each contributor's share of a run's event points (the corp's own tracking splits evenly)."""
    return (Decimal(points) / max(players, 1)).quantize(Decimal("0.0001"), ROUND_HALF_EVEN)


def rank_key(rank: dict[str, Any]) -> str:
    return rank.get("corporation_id") or f"name:{name_key(rank['name'])}"


def rank_view(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "event": raw["event"],
        "season": rse_season(raw["event"]),
        "corporation_id": raw.get("corporation_id"),
        "name": raw["name"],
        "place": int(raw["place"]) if raw.get("place") is not None else None,
        "score": int(raw["score"]) if raw.get("score") is not None else None,
    }


def _level_order(label: str) -> tuple[int, int]:
    """Ties go to the higher level (dark above normal at the same number)."""
    digits = "".join(c for c in label if c.isdigit())
    return (int(digits or 0), label.startswith("D"))


def player_event_view(raw: dict[str, Any]) -> dict[str, Any]:
    corp_runs = {k[3:]: int(v) for k, v in raw.items() if k.startswith("rc_") and len(k) == 67 and int(v) > 0}
    level_runs = {k[3:]: int(v) for k, v in raw.items() if k.startswith("rl_") and int(v) > 0}
    return {
        "event": raw["event"],
        "season": rse_season(raw["event"]),
        "player_id": raw.get("player_id"),
        "name": raw.get("name"),
        "corporation_id": raw.get("corporation_id"),
        "runs": int(raw.get("runs", 0)),
        "points": round(float(raw.get("points", 0))),
        "source": raw.get("source", "channel"),
        # Runs per corp this event (rc_<corpId> counters); the main corp is where they ran most.
        "corp_runs": corp_runs,
        "main_corporation_id": max(corp_runs, key=lambda c: (corp_runs[c], c == raw.get("corporation_id")))
        if corp_runs
        else raw.get("corporation_id"),
        # Runs per Red Star level this event (rl_<label>, e.g. rl_DRS12); the level they ran most.
        "level_runs": level_runs,
        "main_level": max(level_runs, key=lambda lv: (level_runs[lv], _level_order(lv)))
        if level_runs
        else None,
        # Set when an imported row covers several seasons at once (it ends at this event's).
        "covers_from": int(raw["covers_from"]) if raw.get("covers_from") is not None else None,
    }


def red_star_event_id(ended_at: str) -> str:
    """Red Star Events run over a weekend (Saturday and Sunday, UTC). A run that earned event
    points belongs to the event whose Saturday is on or before the day it ended."""
    d = datetime.strptime(ended_at[:10], "%Y-%m-%d").date()
    return (d - timedelta(days=(d.weekday() - 5) % 7)).isoformat()


def _when(text: str) -> datetime:
    t = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def _ws_start(m: dict[str, Any]) -> datetime | None:
    """When a stored White Star started (imported ones without a start: five days before its end)."""
    if m.get("started_at"):
        return _when(m["started_at"])
    if m.get("ended_at"):
        return _when(m["ended_at"]) - timedelta(days=5)
    return None


def started_by(m: dict[str, Any], until: str) -> bool:
    start = _ws_start(m)
    return start is not None and start <= _when(until)


def month_counter(ended_at: str) -> str:
    """The corp Red Star counter for a run's month (UTC): m_YYYYMM."""
    return f"m_{ended_at[:4]}{ended_at[5:7]}"


def rs_stats_view(raw: dict[str, Any]) -> dict[str, Any]:
    """Shape a corp's Red Star counters (levels are stored as flat n_<label> counters)."""
    levels = {k[2:]: int(v) for k, v in raw.items() if k.startswith("n_") and int(v)}
    order = sorted(levels, key=lambda lb: (lb.startswith("RS"), -int(lb.lstrip("DRS"))))  # DRS12 … RS1
    best = raw.get("best_points")
    return {
        "runs": int(raw.get("runs", 0)),
        "dark": int(raw.get("dark", 0)),
        "levels": {lb: levels[lb] for lb in order},
        "event_points": int(raw.get("event_points", 0)),
        "event_runs": int(raw.get("event_runs", 0)),
        # m_YYYYMM counters -> {"YYYY-MM": runs}, oldest first
        "by_month": {
            f"{k[2:6]}-{k[6:8]}": int(v) for k, v in sorted(raw.items()) if k.startswith("m_") and len(k) == 8
        },
        "best": None
        if best is None
        else {"points": int(best), "label": raw.get("best_label"), "ended_at": raw.get("best_at")},
    }


def rs_event_view(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "event": raw["event"],
        "corporation_id": raw["corporation_id"],
        "runs": int(raw.get("runs", 0)),
        "points": int(raw.get("points", 0)),
        "best_points": int(raw["best_points"]) if raw.get("best_points") is not None else None,
    }


def run_view(
    sid: str,
    cid: str,
    level: int,
    dark: bool,
    started_at: str | None,
    ended_at: str | None,
    points: int | None,
    joined: list[dict[str, str]],
    contributors: list[dict[str, str]],
) -> dict[str, Any]:
    return {
        "star_system_id": sid,
        "corporation_id": cid,
        "label": star_label(level, dark),
        "star_level": level,
        "dark": dark,
        "started_at": started_at,
        "ended_at": ended_at,
        "duration_s": duration_s(started_at, ended_at),
        "points": points,
        "players": contributors or joined,
        "status": "ended" if ended_at else "running",
    }


class MemoryStore:
    """Thread-unsafe in-memory Store, for tests and local development."""

    def __init__(self) -> None:
        self.events: set[str] = set()
        self.runs: dict[str, _Run] = {}
        self.corps: dict[str, dict[str, Any]] = {}
        self.tracked: set[str] = set()
        self.players: dict[str, dict[str, Any]] = {}
        self.stats: dict[tuple[str, str], dict[str, Any]] = {}
        self.matches: dict[str, WhiteStarMatch] = {}
        self.ws_stats: dict[str, dict[str, int]] = {}
        self.state: dict[str, str] = {}
        self.live: dict[str, tuple[str, LiveWhiteStar]] = {}
        self.leases: dict[str, tuple[str, int]] = {}
        self.channel_ws: dict[str, dict[str, Any]] = {}
        self.channel_ws_stats: dict[str, dict[str, int]] = {}
        self.snapshots: dict[str, dict[str, Any]] = {}
        self.progression: dict[str, dict[str, dict[str, Any]]] = {}
        self.rs_stats: dict[str, dict[str, Any]] = {}
        self.rs_events: dict[tuple[str, str], dict[str, Any]] = {}
        self.rs_event_players: dict[tuple[str, str], dict[str, Any]] = {}
        self.rs_ranks: dict[tuple[str, str], dict[str, Any]] = {}
        self.ws_records: dict[str, dict[str, int]] = {}
        self.last_run: dict[str, str] = {}
        self.links: dict[tuple[str, str], dict[str, Any]] = {}
        self.ws_slots: dict[tuple[str, int], dict[str, Any]] = {}
        self.ws_rows: dict[tuple[str, int, int, str], dict[str, Any]] = {}
        self.ws_board_state: dict[str, dict[str, Any]] = {}
        self.qs_events: dict[tuple[str, str], dict[str, Any]] = {}
        self.qs_states: dict[str, dict[str, Any]] = {}
        self.ws_activity: dict[tuple[str, str], dict[str, Any]] = {}
        self.ops: dict[str, dict[str, Any]] = {}
        self.ws_history: dict[tuple[str, str], dict[str, Any]] = {}

    # -- writes ---------------------------------------------------------------
    def _upsert_corp(self, c: Corporation, ts: str, tracked: bool) -> None:
        cur = self.corps.get(c.corporation_id)
        if cur is None or cur["_ts"] <= ts:
            prof = corp_profile(c)
            if cur is not None and c.symbol_idx is None:  # WS data has no emblem; keep ours
                for k in ("symbol_idx", "border_idx", "color1_idx", "color2_idx"):
                    prof[k] = cur.get(k)
            self.corps[c.corporation_id] = {**prof, "_ts": ts}
        if tracked:
            self.tracked.add(c.corporation_id)

    def _bump(self, pid: str, sk: str, **adds: float) -> None:
        s = self.stats.setdefault((pid, sk), {})
        for k, v in adds.items():
            if k == "pts_max":
                s[k] = max(s.get(k, v), v)
            else:
                s[k] = s.get(k, 0) + v

    def record_red_star_event(self, ev: RedStarEvent) -> bool:
        ts = iso(ev.timestamp)
        new = ev.dedupe_key not in self.events
        self.events.add(ev.dedupe_key)
        cid = ev.corporation.corporation_id
        self._upsert_corp(ev.corporation, ts, tracked=True)
        players = [{"player_id": p.player_id, "name": p.name} for p in ev.players]
        for p in ev.players:
            cur = self.players.get(p.player_id)
            if cur is None or cur["_ts"] <= ts:
                self.players[p.player_id] = {
                    "player_id": p.player_id,
                    "name": p.name,
                    "corporation_id": cid,
                    "_ts": ts,
                }
        run = self.runs.setdefault(ev.star_system_id, _Run(ev.star_system_id, cid, ev.star_level, ev.dark))
        if new:
            if ev.started:
                run.started_at, run.joined = ts, players
            else:
                run.ended_at, run.points, run.contributors = ts, ev.rs_event_points, players
        self._aggregate(run)
        return new

    def _aggregate(self, run: _Run) -> None:
        label = star_label(run.star_level, run.dark)
        if run.ended_at:
            for p in run.contributors:
                if run.ended_at > self.last_run.get(p["player_id"], ""):
                    self.last_run[p["player_id"]] = run.ended_at
        if run.ended_at and not run.counted:
            run.counted = True
            for p in run.contributors:
                crew = "solo_runs" if len(run.contributors) == 1 else "shared_runs"
                self._bump(p["player_id"], "ALL", runs=1, **{crew: 1})
                if run.points is not None:
                    self._bump(
                        p["player_id"],
                        label,
                        runs=1,
                        pts_sum=run.points,
                        pts_n=1,
                        pts_max=run.points,
                        **{crew: 1},
                    )
                else:
                    self._bump(p["player_id"], label, runs=1, **{crew: 1})
        d = duration_s(run.started_at, run.ended_at)
        if d is not None and run.counted and not run.timed:
            run.timed = True
            for p in run.contributors:
                self._bump(p["player_id"], label, dur_sum=d, dur_n=1)
        if run.ended_at and not run.corp_counted:
            run.corp_counted = True
            self._count_corp_run(run, label)

    def _count_corp_run(self, run: _Run, label: str) -> None:
        cid, pts, ended = run.corporation_id, run.points, run.ended_at or ""
        s = self.rs_stats.setdefault(cid, {})
        adds = {"runs": 1, f"n_{label}": 1, "dark": int(run.dark)}
        if ended:
            adds[month_counter(ended)] = 1
        for k, v in adds.items():
            s[k] = s.get(k, 0) + v
        if not pts:
            return
        s["event_points"] = s.get("event_points", 0) + pts
        s["event_runs"] = s.get("event_runs", 0) + 1
        if s.get("best_points") is None or s["best_points"] < pts:
            s.update(best_points=pts, best_label=label, best_at=ended)
        ev = red_star_event_id(ended)
        e = self.rs_events.setdefault((ev, cid), {"event": ev, "corporation_id": cid, "runs": 0, "points": 0})
        e["runs"] += 1
        e["points"] += pts
        e["best_points"] = max(e.get("best_points") or 0, pts)
        share = player_share(pts, len(run.contributors))
        for p in run.contributors:
            blank = {
                "event": ev,
                "player_id": p["player_id"],
                "corporation_id": cid,
                "runs": 0,
                "points": Decimal(0),
            }
            ep = self.rs_event_players.setdefault((ev, p["player_id"]), blank)
            ep.update(name=p["name"], runs=ep["runs"] + 1, points=ep["points"] + share, corporation_id=cid)
            ep[f"rc_{cid}"] = ep.get(f"rc_{cid}", 0) + 1
            ep[f"rl_{label}"] = ep.get(f"rl_{label}", 0) + 1

    def record_white_star_match(self, m: WhiteStarMatch) -> bool:
        if m.object_key in self.matches:
            return False
        self.matches[m.object_key] = m
        ts = iso(m.ended_at)
        for me, them, s_me, s_them in (
            (m.corp1, m.corp2, m.score1, m.score2),
            (m.corp2, m.corp1, m.score2, m.score1),
        ):
            self._upsert_corp(me, ts, tracked=False)
            s = self.ws_stats.setdefault(me.corporation_id, {"win": 0, "loss": 0, "draw": 0})
            s[result_for(s_me, s_them)] += 1
            del them
        return True

    def record_live_white_star(self, m: LiveWhiteStar, feed_updated: str) -> bool:
        cur = self.live.get(m.solar_system_id)
        changed = cur is None or cur[0] < feed_updated
        if changed:
            self.live[m.solar_system_id] = (feed_updated, m)
        as_of = snapshot_as_of(m, feed_updated)
        for s in (m.side1, m.side2):
            cid = s.corporation.corporation_id
            self._upsert_corp(s.corporation, as_of, tracked=False)
            snap = self.snapshots.get(cid)
            if snap is None or snap["as_of"] <= as_of:
                self.snapshots[cid] = {
                    "level": s.level,
                    "xp": s.xp,
                    "badge": badge_dict(s.badge),
                    "as_of": as_of,
                }
            if m.ended and s.level is not None:  # one history point per finished match
                self.progression.setdefault(cid, {})[as_of] = {"as_of": as_of, "level": s.level, "xp": s.xp}
        return changed

    def record_webhook_white_star(self, ev: WebhookWhiteStar) -> bool:
        ts = iso(ev.timestamp)
        new = ev.dedupe_key not in self.events
        self.events.add(ev.dedupe_key)
        cid = ev.corporation.corporation_id
        self._upsert_corp(ev.corporation, ts, tracked=True)
        self._upsert_corp(ev.opponent, ts, tracked=False)
        for p in ev.our_participants:
            cur = self.players.get(p.player_id)
            if cur is None or cur["_ts"] <= ts:
                self.players[p.player_id] = {
                    "player_id": p.player_id,
                    "name": p.name,
                    "corporation_id": cid,
                    "_ts": ts,
                }
        m = self.channel_ws.setdefault(
            ev.match_key,
            {
                "white_star_id": ev.white_star_id,
                "corporation_id": cid,
                "corporation_name": ev.corporation.name,
                "opponent_id": ev.opponent.corporation_id,
                "opponent_name": ev.opponent.name,
            },
        )
        if new:
            if ev.started:
                m["started_at"] = iso(ev.start_time) if ev.start_time else ts  # the game's StartTime
                m["our_participants"] = [
                    {"player_id": p.player_id, "name": p.name} for p in ev.our_participants
                ]
                m["opponent_participants"] = len(ev.opponent_participants)
            else:
                m.update(
                    ended_at=ts,
                    our_score=ev.our_score,
                    opponent_score=ev.opponent_score,
                    xp_gained=ev.xp_gained,
                )
                if ev.start_time:
                    m.setdefault("started_at", iso(ev.start_time))
            if ev.solar_system_id:
                m["solar_system_id"] = ev.solar_system_id
            if ev.slot is not None:  # the game's own Kronos/Gaia (WS1/WS2)
                m.update(team=SLOT_TEAMS[ev.slot], slot=ev.slot)
            if ev.is_underdog is not None:
                m["is_underdog"] = ev.is_underdog
        if m.get("ended_at") and not m.get("counted"):
            m["counted"] = True
            s = self.channel_ws_stats.setdefault(cid, {"win": 0, "loss": 0, "draw": 0, "xp": 0})
            s[result_for(int(m["our_score"]), int(m["opponent_score"]))] += 1
            s["xp"] += int(m.get("xp_gained") or 0)
        if m.get("ended_at") and m.get("our_participants") and not m.get("players_counted"):
            m["players_counted"] = True
            self._count_ws_players(m, [p["player_id"] for p in m["our_participants"]])
        return new

    def _count_ws_players(self, m: dict[str, Any], player_ids: list[str]) -> None:
        result = result_for(int(m["our_score"]), int(m["opponent_score"]))
        for pid in player_ids:
            r = self.ws_records.setdefault(pid, {"win": 0, "loss": 0, "draw": 0})
            r[result] += 1
            self.ws_history[(pid, ws_sort_key(m))] = player_ws_item(m)

    def record_imported_white_star(self, m: dict[str, Any]) -> bool:
        key = f"{m['white_star_id']}#{m['corporation_id']}"
        if key in self.channel_ws:
            return False
        self.channel_ws[key] = {**m, "counted": True, "players_counted": True, "source": "import"}
        s = self.channel_ws_stats.setdefault(m["corporation_id"], {"win": 0, "loss": 0, "draw": 0, "xp": 0})
        s[result_for(int(m["our_score"]), int(m["opponent_score"]))] += 1
        known = [p["player_id"] for p in m.get("players", []) if p.get("player_id")]
        self._count_ws_players({**m, "source": "import"}, known)
        return True

    def ws_slot(self, corp_id: str, slot: int) -> dict[str, Any] | None:
        st = self.ws_slots.get((corp_id, slot))
        return dict(st) if st else None

    def ws_save_slot(self, state: dict[str, Any]) -> bool:
        key = (state["corp_id"], state["slot"])
        if self.ws_slots.get(key, {}).get("version", 0) != state["version"]:
            return False
        self.ws_slots[key] = {**state, "version": state["version"] + 1}
        return True

    def ws_signups(self, corp_id: str, slot: int, cycle: int) -> list[dict[str, Any]]:
        return [dict(v) for (c, s, cy, _), v in self.ws_rows.items() if (c, s, cy) == (corp_id, slot, cycle)]

    def ws_put_signup(self, corp_id: str, slot: int, cycle: int, row: dict[str, Any]) -> None:
        self.ws_rows[(corp_id, slot, cycle, row["discord_id"])] = dict(row)

    def ws_delete_signup(self, corp_id: str, slot: int, cycle: int, discord_id: str) -> bool:
        return self.ws_rows.pop((corp_id, slot, cycle, discord_id), None) is not None

    def record_quantum_star_event(self, ev: Any, part: int = 0) -> bool:
        from .quantum import after_end, qs_people, updates_state

        e = ev.entry()
        key = (e["corporation_id"], f"{e['at']}#{e['event_type']}" + (f"#{part}" if part else ""))
        if key in self.qs_events:
            return False
        self.qs_events[key] = json.loads(json.dumps(e))
        for pid, name in qs_people(ev):  # new members often show up here first
            cur = self.players.get(pid)
            if cur is None or cur["_ts"] <= e["at"]:
                self.players[pid] = {
                    "player_id": pid, "name": name, "corporation_id": e["corporation_id"], "_ts": e["at"]
                }  # fmt: skip
        cur = self.qs_states.get(e["corporation_id"])
        if updates_state(ev) and (cur is None or cur["updated"] < e["at"]):
            self.qs_states[e["corporation_id"]] = ev.state()
        elif (after := after_end(cur, ev)) is not None:
            self.qs_states[e["corporation_id"]] = after
        return True

    def ops_enqueue(self, due: str, kind: str, data: dict[str, Any]) -> None:
        key = f"{due}#{uuid.uuid4().hex}"
        self.ops[key] = {"key": key, "kind": kind, "data": json.loads(json.dumps(data)), "attempts": 0}

    def ops_due(self, now: str, limit: int) -> list[dict[str, Any]]:
        return [dict(self.ops[k]) for k in sorted(self.ops) if k.split("#")[0] <= now][:limit]

    def ops_done(self, key: str) -> None:
        self.ops.pop(key, None)

    def ops_retry(self, key: str, due: str, attempts: int) -> None:
        op = self.ops.pop(key, None)
        if op is not None:
            new = f"{due}#{key.split('#', 1)[1]}"
            self.ops[new] = {**op, "key": new, "attempts": attempts}

    def count_white_stars_started(self, corp_id: str, until: str) -> int:
        return sum(
            1 for m in self.channel_ws.values() if m["corporation_id"] == corp_id and started_by(m, until)
        )

    def record_white_star_activity(self, ev: Any) -> bool:
        key = (ev.corporation.corporation_id, ev.sort_key)
        if key in self.ws_activity:
            return False
        self.ws_activity[key] = json.loads(json.dumps(ev.entry()))
        return True

    def channel_white_star(self, white_star_id: str, corp_id: str) -> dict[str, Any] | None:
        m = self.channel_ws.get(f"{white_star_id}#{corp_id}")
        return json.loads(json.dumps(m)) if m else None

    def white_star_activity(self, limit: int) -> list[dict[str, Any]]:
        rows = sorted(self.ws_activity.items(), key=lambda kv: (kv[0][1], kv[0][0]), reverse=True)
        return [json.loads(json.dumps(v)) for _, v in rows[:limit]]

    def quantum_star_states(self) -> list[dict[str, Any]]:
        return [json.loads(json.dumps(v)) for _, v in sorted(self.qs_states.items())]

    def quantum_star_events(self, limit: int) -> list[dict[str, Any]]:
        rows = sorted(self.qs_events.values(), key=lambda e: (e["at"], e["corporation_id"]), reverse=True)
        return [json.loads(json.dumps(e)) for e in rows[:limit]]

    def ws_boards(self, channel_id: str) -> dict[str, Any] | None:
        b = self.ws_board_state.get(channel_id)
        return json.loads(json.dumps(b)) if b else None

    def ws_save_boards(self, channel_id: str, state: dict[str, Any]) -> None:
        self.ws_board_state[channel_id] = json.loads(json.dumps(state))

    def player_links(self, discord_id: str) -> list[dict[str, Any]]:
        return sort_links([dict(v) for (d, _), v in self.links.items() if d == discord_id])

    def request_link(
        self, discord_id: str, discord_name: str, player_id: str, player_name: str, now: str
    ) -> None:
        if self.links.get((discord_id, player_id), {}).get("status") == "approved":
            return
        self.links[(discord_id, player_id)] = {
            "discord_id": discord_id,
            "discord_name": discord_name,
            "player_id": player_id,
            "player_name": player_name,
            "status": "pending",
            "primary": False,
            "requested_at": now,
        }

    def _approve(
        self, discord_id: str, player_id: str, officer_id: str, now: str, primary: bool | None
    ) -> None:
        others = [
            v
            for (d, p), v in self.links.items()
            if d == discord_id and p != player_id and v["status"] == "approved"
        ]
        primary = not any(v["primary"] for v in others) if primary is None else primary
        if primary:
            for v in others:
                v["primary"] = False
        self.links[(discord_id, player_id)].update(
            status="approved", primary=primary, decided_by=officer_id, decided_at=now
        )

    def decide_link(self, discord_id: str, player_id: str, approve: bool, officer_id: str, now: str) -> str:
        link = self.links.get((discord_id, player_id))
        if not link or link["status"] != "pending":
            return "stale"
        if not approve:
            del self.links[(discord_id, player_id)]
            return "rejected"
        holder = self.player_link_holder(player_id)
        if holder and holder != discord_id:
            return "taken"
        self._approve(discord_id, player_id, officer_id, now, None)
        return "approved"

    def set_link(
        self,
        discord_id: str,
        discord_name: str,
        player_id: str,
        player_name: str,
        officer_id: str,
        now: str,
        primary: bool | None = None,
    ) -> str:
        holder = self.player_link_holder(player_id)
        if holder and holder != discord_id:
            return "taken"
        self.request_link(discord_id, discord_name, player_id, player_name, now)
        self.links[(discord_id, player_id)]["discord_name"] = discord_name
        self._approve(discord_id, player_id, officer_id, now, primary)
        return "approved"

    def unlink(self, discord_id: str, player_id: str | None = None) -> int:
        gone = [k for k in self.links if k[0] == discord_id and (player_id is None or k[1] == player_id)]
        for k in gone:
            del self.links[k]
        return len(gone)

    def player_link_holder(self, player_id: str) -> str | None:
        return next(
            (d for (d, p), v in self.links.items() if p == player_id and v["status"] == "approved"), None
        )

    def linked_player_ids(self) -> set[str]:
        return {v["player_id"] for v in self.links.values() if v["status"] == "approved"}

    def white_star_sides(self, white_star_id: str) -> list[str]:
        return sorted(
            m["corporation_id"] for m in self.channel_ws.values() if m["white_star_id"] == white_star_id
        )

    def player_white_stars(self, player_id: str) -> dict[str, Any]:
        rows = sorted(((k, v) for (pid, k), v in self.ws_history.items() if pid == player_id), reverse=True)
        return {
            "record": dict(self.ws_records.get(player_id, {"win": 0, "loss": 0, "draw": 0})),
            "matches": [player_ws_view(v) for _, v in rows],
        }

    def players_white_star_records(self, player_ids: list[str]) -> dict[str, dict[str, int]]:
        return {pid: dict(self.ws_records[pid]) for pid in player_ids if pid in self.ws_records}

    def acquire_lease(self, name: str, owner: str, ttl_s: int, now: float | None = None) -> bool:
        import time

        t = int(now if now is not None else time.time())
        cur = self.leases.get(name)
        if cur is not None and cur[1] >= t and cur[0] != owner:
            return False
        self.leases[name] = (owner, t + ttl_s)
        return True

    def release_lease(self, name: str, owner: str) -> None:
        if self.leases.get(name, ("", 0))[0] == owner:
            del self.leases[name]

    def get_state(self, key: str) -> str | None:
        return self.state.get(key)

    def set_state(self, key: str, value: str) -> None:
        self.state[key] = value

    # -- reads ----------------------------------------------------------------
    @staticmethod
    def _clean(d: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in d.items() if not k.startswith("_")}

    def list_corps(self) -> list[dict[str, Any]]:
        return sorted((self._clean(self.corps[c]) for c in self.tracked), key=lambda c: name_key(c["name"]))

    def get_corp(self, corp_id: str) -> dict[str, Any] | None:
        c = self.corps.get(corp_id)
        if c is None:
            return None
        ch = self.channel_ws_stats.get(corp_id)
        ws = self.ws_stats.get(corp_id, {"win": 0, "loss": 0, "draw": 0})
        snap = self.snapshots.get(corp_id, {})
        return {
            **self._clean(c),
            "tracked": corp_id in self.tracked,
            # The corp's own channel is complete and exact; the public feed keeps ~a month.
            "white_star_record": {k: ch[k] for k in ("win", "loss", "draw")} if ch else dict(ws),
            "white_star_xp": ch["xp"] if ch else None,
            "white_star_source": "channel" if ch else "public",
            "level": snap.get("level"),
            "xp": snap.get("xp"),
            "badge": snap.get("badge"),
            "level_as_of": snap.get("as_of"),
        }

    def corp_runs(self, corp_id: str, limit: int) -> list[dict[str, Any]]:
        runs = [r for r in self.runs.values() if r.corporation_id == corp_id]
        runs.sort(key=lambda r: r.sort_ts(), reverse=True)
        return [r.view() for r in runs[:limit]]

    def corp_members(self, corp_id: str) -> list[dict[str, Any]]:
        out = []
        for p in self.players.values():
            if p["corporation_id"] == corp_id:
                total = self.stats.get((p["player_id"], "ALL"), {})
                out.append(
                    {
                        **self._clean(p),
                        "total_runs": int(total.get("runs", 0)),
                        "last_run_at": self.last_run.get(p["player_id"]),
                        "solo_runs": int(total.get("solo_runs", 0)),
                        "shared_runs": int(total.get("shared_runs", 0)),
                    }
                )
        return sorted(out, key=lambda p: (-p["total_runs"], name_key(p["name"])))

    def _ws_view(self, m: WhiteStarMatch, perspective: str | None) -> dict[str, Any]:
        a, b, sa, sb = m.corp1, m.corp2, m.score1, m.score2
        if perspective == m.corp2.corporation_id:
            a, b, sa, sb = b, a, sb, sa
        return {
            "match_id": m.object_key,
            "ended_at": iso(m.ended_at),
            "corporation_id": a.corporation_id,
            "corporation_name": a.name,
            "score": sa,
            "opponent_id": b.corporation_id,
            "opponent_name": b.name,
            "opponent_score": sb,
            "result": result_for(sa, sb),
        }

    def corp_white_stars(self, corp_id: str, limit: int) -> list[dict[str, Any]]:
        ch = sorted(
            (m for m in self.channel_ws.values() if m["corporation_id"] == corp_id and m.get("ended_at")),
            key=lambda m: (m["ended_at"], m["white_star_id"]),
            reverse=True,
        )
        if ch:
            return [channel_ws_view(m) for m in ch[:limit]]
        ms = [m for m in self.matches.values() if corp_id in (m.corp1.corporation_id, m.corp2.corporation_id)]
        ms.sort(key=lambda m: (m.ended_at, m.object_key), reverse=True)
        return [self._ws_view(m, corp_id) for m in ms[:limit]]

    def recent_white_stars(self, limit: int) -> list[dict[str, Any]]:
        ms = sorted(self.matches.values(), key=lambda m: (m.ended_at, m.object_key), reverse=True)
        return [self._ws_view(m, None) for m in ms[:limit]]

    def _live_sorted(self) -> list[tuple[str, LiveWhiteStar]]:
        return sorted(self.live.values(), key=lambda t: (t[1].start_time, t[1].solar_system_id), reverse=True)

    def corp_channel_active_white_stars(
        self, corp_id: str, now: datetime | None = None
    ) -> list[dict[str, Any]]:
        t = now or datetime.now(UTC)
        rows = [
            m for m in self.channel_ws.values() if m["corporation_id"] == corp_id and is_channel_active(m, t)
        ]
        return [channel_active_view(m) for m in sorted(rows, key=lambda m: m["started_at"], reverse=True)]

    def corp_live_white_stars(self, corp_id: str, limit: int) -> list[dict[str, Any]]:
        rows = [
            live_view(m, corp_id, u)
            for u, m in self._live_sorted()
            if corp_id in (m.side1.corporation.corporation_id, m.side2.corporation.corporation_id)
        ]
        return rows[:limit]

    def active_white_stars(self, limit: int) -> list[dict[str, Any]]:
        return [live_view(m, None, u) for u, m in self._live_sorted() if not m.ended][:limit]

    def corp_red_star_stats(self, corp_id: str) -> dict[str, Any] | None:
        raw = self.rs_stats.get(corp_id)
        return rs_stats_view(raw) if raw else None

    def red_star_events(self, limit: int) -> list[dict[str, Any]]:
        rows = sorted(self.rs_events.values(), key=lambda e: (e["event"], e["corporation_id"]), reverse=True)
        return [rs_event_view(e) for e in rows[:limit]]

    def red_star_event_players(self, event: str, limit: int) -> list[dict[str, Any]]:
        rows = [player_event_view(v) for (ev, _), v in self.rs_event_players.items() if ev == event]
        return sorted(rows, key=lambda r: (-r["points"], r["name"] or ""))[:limit]

    def player_red_star_events(self, player_id: str) -> list[dict[str, Any]]:
        rows = [
            player_event_view(v) for v in self.rs_event_players.values() if v.get("player_id") == player_id
        ]
        return sorted(rows, key=lambda r: r["event"], reverse=True)

    def red_star_ranks(self, limit: int) -> list[dict[str, Any]]:
        rows = sorted(self.rs_ranks.values(), key=lambda r: (r["event"], rank_key(r)), reverse=True)
        return [rank_view(r) for r in rows[:limit]]

    def record_red_star_rank(self, rank: dict[str, Any]) -> None:
        self.rs_ranks[(rank["event"], rank_key(rank))] = dict(rank)

    def record_imported_player_event(self, row: dict[str, Any]) -> None:
        who = row.get("player_id") or f"name:{name_key(row['name'])}"
        self.rs_event_players[(row["event"], who)] = {
            **row,
            "points": Decimal(str(row["points"])),
            "source": "import",
        }

    def corp_progression(self, corp_id: str, limit: int) -> list[dict[str, Any]]:
        rows = sorted(self.progression.get(corp_id, {}).values(), key=lambda r: r["as_of"], reverse=True)
        return rows[:limit]

    def get_player(self, player_id: str) -> dict[str, Any] | None:
        p = self.players.get(player_id)
        if p is None:
            return None
        stats = {sk: stats_view(v) for (pid, sk), v in self.stats.items() if pid == player_id}
        total = stats.pop("ALL", {"runs": 0})
        return {
            **self._clean(p),
            "total_runs": total["runs"],
            "solo_runs": total.get("solo_runs", 0),
            "shared_runs": total.get("shared_runs", 0),
            "stats": dict(sorted(stats.items())),
        }

    def find_player(self, name: str) -> list[dict[str, Any]]:
        k = name_key(name)
        return [self._clean(p) for p in self.players.values() if name_key(p["name"]) == k]

    def find_corp(self, name: str) -> list[dict[str, Any]]:
        k = name_key(name)
        return [self._clean(c) for c in self.corps.values() if name_key(c["name"]) == k]
