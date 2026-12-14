"""Live White Star posts from the game's webhook (ships destroyed or warped out, relics
delivered), posted to both corps since December 2026 without a published format.

Each post is kept as an activity entry: type, time, corp, White Star, the players it names
(with the field that named them, e.g. "Player" or "DestroyedBy") and its simple fields. Each
named player also gets a small index entry, so per-member stats (kills, losses, relics) can be
counted once the formats are confirmed from real posts, without re-reading the archive.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .models import WHITE_STAR_EVENTS, Corporation, PayloadError, _corp, _player_name, iso, parse_ts
from .quantum import details_of

_TYPE = re.compile(r"^WhiteStar[A-Za-z0-9]{1,54}$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
MAX_PLAYERS = 40


def is_ws_activity(etype: str | None) -> bool:
    return bool(etype and _TYPE.match(etype) and etype not in WHITE_STAR_EVENTS)


@dataclass(frozen=True)
class WhiteStarActivity:
    event_type: str
    corporation: Corporation
    timestamp: datetime
    white_star_id: str | None
    players: tuple[dict[str, str], ...]  # {role, player_id, name}
    our_score: int | None
    opponent_score: int | None
    digest: str  # tells apart posts with the same time and type (deliveries sent together)
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def sort_key(self) -> str:
        return f"{iso(self.timestamp)}#{self.event_type}#{self.digest}"

    def entry(self) -> dict[str, Any]:
        return {
            "event_type": self.event_type,
            "corporation_id": self.corporation.corporation_id,
            "corporation_name": self.corporation.name,
            "white_star_id": self.white_star_id,
            "at": iso(self.timestamp),
            "players": list(self.players),
            **({"our_score": self.our_score} if self.our_score is not None else {}),
            **({"opponent_score": self.opponent_score} if self.opponent_score is not None else {}),
            "details": self.details,
        }


def _players_in(raw: dict[str, Any]) -> tuple[dict[str, str], ...]:
    """Players named anywhere at the top level: {"Field": {PlayerID, PlayerName}} or lists of them."""
    out: list[dict[str, str]] = []
    for k, v in raw.items():
        items = v if isinstance(v, list) else [v]
        for p in items:
            if isinstance(p, dict) and isinstance(p.get("PlayerID"), str) and _HEX64.match(p["PlayerID"]):
                out.append(
                    {"role": k[:64], "player_id": p["PlayerID"], "name": _player_name(p.get("PlayerName"))}
                )
                if len(out) >= MAX_PLAYERS:
                    return tuple(out)
    return tuple(out)


def _score(v: Any) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 10**6 else None


def parse_ws_activity(raw: Any) -> WhiteStarActivity:
    if not isinstance(raw, dict):
        raise PayloadError("payload must be an object")
    etype = raw.get("EventType")
    if not isinstance(etype, str) or not is_ws_activity(etype):
        raise PayloadError("not a live white star post")
    wid = raw.get("WhiteStarID")
    if wid is not None and not (isinstance(wid, str) and _HEX64.match(wid)):
        raise PayloadError("bad WhiteStarID")
    canonical = json.dumps(raw, sort_keys=True, ensure_ascii=False, default=str)
    return WhiteStarActivity(
        event_type=etype,
        corporation=_corp(raw.get("Corporation")),
        timestamp=parse_ts(raw.get("Timestamp")),
        white_star_id=wid,
        players=_players_in(raw),
        our_score=_score(raw.get("OurScore")),
        opponent_score=_score(raw.get("OpponentScore")),
        digest=hashlib.sha256(canonical.encode()).hexdigest()[:12],
        details=details_of(
            {k: v for k, v in raw.items() if k not in ("WhiteStarID", "OurScore", "OpponentScore")}
        ),
    )
