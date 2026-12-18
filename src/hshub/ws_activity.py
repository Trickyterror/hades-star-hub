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

from .models import WHITE_STAR_EVENTS, Corporation, PayloadError, _corp, iso, parse_ts
from .quantum import details_of, players_in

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
    modules: tuple[dict[str, Any], ...] = ()  # the destroyed ship's modules (since Dec 2026)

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
            **({"modules": list(self.modules)} if self.modules else {}),
        }


_MODULE = re.compile(r"^[A-Za-z][A-Za-z0-9]{0,39}$")


def modules_of(v: Any) -> tuple[dict[str, Any], ...]:
    """Modules: [{Name, Level, QuantumType, QuantumLevel}] as [{name, level, quantum, quantum_level}];
    bad entries are skipped."""
    out = []
    for m in v[:20] if isinstance(v, list) else []:
        if not isinstance(m, dict) or not isinstance(m.get("Name"), str) or not _MODULE.match(m["Name"]):
            continue
        level, ql, qt = m.get("Level"), m.get("QuantumLevel"), m.get("QuantumType")
        if isinstance(level, bool) or not isinstance(level, int) or not 0 <= level <= 100:
            continue
        good_q = (
            isinstance(qt, str) and _MODULE.match(qt) and isinstance(ql, int) and not isinstance(ql, bool)
        )
        out.append(
            {
                "name": m["Name"],
                "level": level,
                **({"quantum": qt, "quantum_level": ql} if good_q and 0 < ql <= 100 else {}),  # type: ignore[operator]
            }
        )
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
        players=players_in(raw),
        our_score=_score(raw.get("OurScore")),
        opponent_score=_score(raw.get("OpponentScore")),
        digest=hashlib.sha256(canonical.encode()).hexdigest()[:12],
        details=details_of(
            {k: v for k, v in raw.items() if k not in ("WhiteStarID", "OurScore", "OpponentScore", "Modules")}
        ),
        modules=modules_of(raw.get("Modules")),
    )


SHIP_POSTS = ("WhiteStarShipWarpedIn", "WhiteStarShipWarpedOut", "WhiteStarShipDestroyed")  # carry Modules


def module_usage(activity: list[dict[str, Any]], player_id: str) -> dict[str, Any]:
    """A player's White Star modules, from their ships' posts (warped in, warped out, destroyed):
    per ship and module, in how many White Stars it was fitted and its level (and quantum) the
    last time it was seen. Most used first."""
    seen: dict[tuple[str, str], dict[str, Any]] = {}
    trips: dict[tuple[str, str], set[str]] = {}  # (ship, module) -> White Stars
    all_trips: set[tuple[str, str]] = set()
    first = None
    for e in activity:
        if e.get("event_type") not in SHIP_POSTS or not e.get("modules"):
            continue
        if not any(p["role"] == "Player" and p["player_id"] == player_id for p in e.get("players", [])):
            continue
        first = min(first or e["at"], e["at"])
        ship = str((e.get("details") or {}).get("ShipType") or "Ship")
        trip = str(e.get("white_star_id") or e["at"][:10])
        all_trips.add((trip, ship))
        for m in e["modules"]:
            key = (ship, m["name"])
            row = seen.setdefault(key, {"ship": ship, "module": m["name"], "times": 0, "at": ""})
            trips.setdefault(key, set()).add(trip)
            row["times"] = len(trips[key])
            if e["at"] >= row["at"]:  # the latest sighting's level
                row.update(
                    at=e["at"],
                    level=m["level"],
                    quantum=m.get("quantum"),
                    quantum_level=m.get("quantum_level"),
                )
    rows = sorted(seen.values(), key=lambda r: (-r["times"], r["ship"], -r["level"], r["module"]))
    return {"ships_seen": len(all_trips), "since": first, "modules": rows}
