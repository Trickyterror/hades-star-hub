"""Strict parsing of untrusted game payloads.

Everything arriving from the webhook or the public White Star bucket is untrusted input,
so every field is type-checked and length-bounded before it reaches storage.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

HEX64 = re.compile(r"^[0-9a-f]{64}$")
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
MAX_NAME_LEN = 64
MAX_PLAYERS = 8  # Red Stars hold 4 today; headroom if that changes
_TS = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(\.\d+)?Z$")

RED_STAR_EVENTS = frozenset({"RedStarStarted", "RedStarEnded"})


class PayloadError(ValueError):
    """Raised when an untrusted payload fails validation."""


def parse_ts(value: Any) -> datetime:
    """Parse .NET-style UTC timestamps (up to 7 fractional digits, trailing Z)."""
    if not isinstance(value, str) or len(value) > 40:
        raise PayloadError("bad timestamp")
    m = _TS.match(value)
    if not m:
        raise PayloadError("bad timestamp")
    frac = (m.group(2) or ".0")[1:7].ljust(6, "0")
    try:
        return datetime.fromisoformat(f"{m.group(1)}.{frac}").replace(tzinfo=UTC)
    except ValueError as exc:
        raise PayloadError("bad timestamp") from exc


def iso(dt: datetime) -> str:
    """Canonical sortable UTC string used as storage sort keys."""
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _hex64(value: Any, field: str) -> str:
    if not isinstance(value, str) or not HEX64.match(value):
        raise PayloadError(f"bad {field}")
    return value


def _name(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise PayloadError(f"bad {field}")
    # Strip control characters; keep the decorative Unicode players use.
    cleaned = "".join(ch for ch in value if ch.isprintable()).strip()
    if not cleaned or len(cleaned) > MAX_NAME_LEN:
        raise PayloadError(f"bad {field}")
    return cleaned


UNNAMED = "(no name)"


def _player_name(value: Any) -> str:
    """A player's name. Some are made only of invisible characters: those show as UNNAMED
    rather than making the whole message unreadable (a non-string is still rejected)."""
    if isinstance(value, str) and not "".join(ch for ch in value if ch.isprintable()).strip():
        return UNNAMED
    return _name(value, "PlayerName")


def _int(value: Any, field: str, lo: int, hi: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise PayloadError(f"bad {field}")
    return value


@dataclass(frozen=True)
class Player:
    player_id: str
    name: str


@dataclass(frozen=True)
class Corporation:
    corporation_id: str
    name: str
    symbol_idx: int | None = None
    border_idx: int | None = None
    color1_idx: int | None = None
    color2_idx: int | None = None


@dataclass(frozen=True)
class RedStarEvent:
    event_type: str  # RedStarStarted | RedStarEnded
    star_system_id: str
    star_level: int
    dark: bool
    players: tuple[Player, ...]
    corporation: Corporation
    timestamp: datetime
    rs_event_points: int | None  # only on RedStarEnded

    @property
    def started(self) -> bool:
        return self.event_type == "RedStarStarted"

    @property
    def dedupe_key(self) -> str:
        return f"{self.event_type}#{self.star_system_id}"


@dataclass(frozen=True)
class WhiteStarMatch:
    object_key: str
    corp1: Corporation
    corp2: Corporation
    score1: int
    score2: int
    ended_at: datetime


def _corp(raw: Any) -> Corporation:
    if not isinstance(raw, dict):
        raise PayloadError("bad Corporation")

    def opt(key: str) -> int | None:
        v = raw.get(key)
        return None if v is None else _int(v, key, 0, 255)

    return Corporation(
        corporation_id=_hex64(raw.get("CorporationID"), "CorporationID"),
        name=_name(raw.get("CorporationName"), "CorporationName"),
        symbol_idx=opt("SymbolIdx"),
        border_idx=opt("BorderIdx"),
        color1_idx=opt("Color1Idx"),
        color2_idx=opt("Color2Idx"),
    )


def event_type_of(raw: Any) -> str | None:
    if isinstance(raw, dict) and isinstance(raw.get("EventType"), str):
        return str(raw["EventType"])[:64]
    return None


def parse_red_star_event(raw: Any) -> RedStarEvent:
    if not isinstance(raw, dict):
        raise PayloadError("payload must be an object")
    etype = raw.get("EventType")
    if etype not in RED_STAR_EVENTS:
        raise PayloadError("not a red star event")
    started = etype == "RedStarStarted"
    plist = raw.get("Players" if started else "PlayersWhoContributed")
    if plist is None:
        plist = []
    if not isinstance(plist, list) or len(plist) > MAX_PLAYERS:
        raise PayloadError("bad players")
    players: list[Player] = []
    seen: set[str] = set()
    for p in plist:
        if not isinstance(p, dict):
            raise PayloadError("bad player")
        pid = _hex64(p.get("PlayerID"), "PlayerID")
        if pid not in seen:
            seen.add(pid)
            players.append(Player(pid, _player_name(p.get("PlayerName"))))
    dark = raw.get("DarkRedStar")
    if not isinstance(dark, bool):
        raise PayloadError("bad DarkRedStar")
    points = None if started else _int(raw.get("RSEventPoints", 0), "RSEventPoints", 0, 10**9)
    return RedStarEvent(
        event_type=etype,
        star_system_id=_hex64(raw.get("StarSystemID"), "StarSystemID"),
        star_level=_int(raw.get("StarLevel"), "StarLevel", 1, 20),
        dark=dark,
        players=tuple(players),
        corporation=_corp(raw.get("Corporation")),
        timestamp=parse_ts(raw.get("Timestamp")),
        rs_event_points=points,
    )


def parse_white_star_match(object_key: str, raw: Any) -> WhiteStarMatch:
    if not UUID.match(object_key):
        raise PayloadError("bad object key")
    if not isinstance(raw, dict):
        raise PayloadError("payload must be an object")
    return WhiteStarMatch(
        object_key=object_key,
        corp1=Corporation(
            _hex64(raw.get("Corporation1Id"), "Corporation1Id"),
            _name(raw.get("Corporation1Name"), "Corporation1Name"),
        ),
        corp2=Corporation(
            _hex64(raw.get("Corporation2Id"), "Corporation2Id"),
            _name(raw.get("Corporation2Name"), "Corporation2Name"),
        ),
        score1=_int(raw.get("Corporation1Score"), "Corporation1Score", 0, 10**6),
        score2=_int(raw.get("Corporation2Score"), "Corporation2Score", 0, 10**6),
        ended_at=parse_ts(raw.get("DateEnded")),
    )


def star_label(level: int, dark: bool) -> str:
    return f"{'DRS' if dark else 'RS'}{level}"


# --------------------------------------------------------------------------- live White Stars
MAX_LIVE_MATCHES = 5000
MAX_SOLAR_SYSTEM_ID = 2**63 - 1


@dataclass(frozen=True)
class Badge:
    symbol: int
    shape: int
    color1: int
    color2: int


@dataclass(frozen=True)
class LivePlayer:
    player_id: str
    name: str
    ships: tuple[tuple[str, int], ...]  # (ShipType, ShipLevel)


@dataclass(frozen=True)
class LiveSide:
    corporation: Corporation
    badge: Badge | None
    score: int
    level: int | None
    xp: int | None
    players: tuple[LivePlayer, ...] = ()


@dataclass(frozen=True)
class LiveWhiteStar:
    """One White Star from the live feed.

    Level, XP and badge are as of the match's end for ended matches, and current
    for running ones (observed: a corp's XP steps up between two matches that ended
    minutes apart, and running matches show the newest value). Scores are not
    reliable (0 even after the match ends), so results come from the final reports.
    """

    solar_system_id: str
    side1: LiveSide
    side2: LiveSide
    start_time: datetime
    scheduled_end: datetime
    ended: bool


def snapshot_as_of(m: LiveWhiteStar, feed_updated: str) -> str:
    """When this match's level/XP/badge values were true (sortable ISO string)."""
    return iso(m.scheduled_end) if m.ended else feed_updated


@dataclass(frozen=True)
class LiveFeed:
    updated: datetime
    matches: tuple[LiveWhiteStar, ...]


def _badge(raw: Any) -> Badge | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise PayloadError("bad badge")
    return Badge(*(_int(raw.get(k), f"badge {k}", 0, 1000) for k in ("Symbol", "Shape", "Color1", "Color2")))


def _live_side(raw: dict[str, Any], n: int) -> LiveSide:
    def opt(key: str, hi: int) -> int | None:
        v = raw.get(key)
        return None if v is None else _int(v, key, 0, hi)

    return LiveSide(
        players=_live_players(raw.get(f"Corporation{n}Players")),
        corporation=Corporation(
            _hex64(raw.get(f"Corporation{n}Id"), f"Corporation{n}Id"),
            _name(raw.get(f"Corporation{n}Name"), f"Corporation{n}Name"),
        ),
        badge=_badge(raw.get(f"Corporation{n}Badge")),
        score=_int(raw.get(f"Corporation{n}Score", 0), f"Corporation{n}Score", 0, 10**6),
        level=opt(f"Corporation{n}Level", 1000),
        xp=opt(f"Corporation{n}XP", 10**12),
    )


def _live_players(raw: Any) -> tuple[LivePlayer, ...]:
    """Corporation{n}Players: each player's ships. Bad entries are skipped, not fatal."""
    out = []
    for p in raw[:60] if isinstance(raw, list) else []:
        if not (isinstance(p, dict) and isinstance(p.get("PlayerID"), str) and HEX64.match(p["PlayerID"])):
            continue
        raw_ships: list[Any] = p["Ships"] if isinstance(p.get("Ships"), list) else []
        ships = tuple(
            (str(sh["ShipType"])[:32], sh["ShipLevel"])
            for sh in raw_ships[:10]
            if isinstance(sh, dict)
            and isinstance(sh.get("ShipType"), str)
            and isinstance(sh.get("ShipLevel"), int)
            and not isinstance(sh.get("ShipLevel"), bool)
            and 0 < sh["ShipLevel"] <= 100
        )
        name = p.get("PlayerName")
        out.append(LivePlayer(p["PlayerID"], name.strip()[:64] if isinstance(name, str) else "?", ships))
    return tuple(out)


SLOT_TEAMS = {0: "A", 1: "B"}  # the game's slot -> our team key (A = WS1/Kronos, B = WS2/Gaia)


def solar_system_id(v: Any) -> str | None:
    """SolarSystemId as a string: posts may send it as text (it overflows JavaScript numbers)."""
    if v is None:
        return None
    if isinstance(v, str) and v.isdigit() and len(v) <= 20:
        v = int(v)
    return str(_int(v, "SolarSystemId", 0, MAX_SOLAR_SYSTEM_ID))


def parse_live_white_star(raw: Any) -> LiveWhiteStar:
    if not isinstance(raw, dict):
        raise PayloadError("match must be an object")
    ssid = solar_system_id(raw.get("SolarSystemId"))
    if ssid is None:
        raise PayloadError("bad SolarSystemId")
    ended = raw.get("Ended")
    if not isinstance(ended, bool):
        raise PayloadError("bad Ended")
    start, end = parse_ts(raw.get("StartTime")), parse_ts(raw.get("ScheduledEndTime"))
    if end < start:
        raise PayloadError("end before start")
    return LiveWhiteStar(ssid, _live_side(raw, 1), _live_side(raw, 2), start, end, ended)


def parse_live_feed(raw: Any) -> tuple[LiveFeed, int]:
    """Parse the whole feed. Invalid matches are dropped (and counted), so one bad
    entry can't block the rest. Returns (feed, number_of_rejected_matches)."""
    if not isinstance(raw, dict) or not isinstance(raw.get("Matches"), list):
        raise PayloadError("feed must be an object with a Matches list")
    if len(raw["Matches"]) > MAX_LIVE_MATCHES:
        raise PayloadError("too many matches")
    matches: list[LiveWhiteStar] = []
    rejected = 0
    for m in raw["Matches"]:
        try:
            matches.append(parse_live_white_star(m))
        except PayloadError:
            rejected += 1
    return LiveFeed(parse_ts(raw.get("Updated")), tuple(matches)), rejected


# --------------------------------------------------------------- channel White Star events
WHITE_STAR_EVENTS = frozenset({"WhiteStarStarted", "WhiteStarEnded"})
MAX_WS_PARTICIPANTS = 40  # White Stars are 5v5 to 15v15; generous headroom


@dataclass(frozen=True)
class WebhookWhiteStar:
    """A White Star event the game posted to the corp's own channel.

    Unlike the public match reports, these carry the corp's real final score, the XP
    it gained and (on start) both sides' participants.
    """

    event_type: str  # WhiteStarStarted | WhiteStarEnded
    white_star_id: str
    corporation: Corporation
    opponent: Corporation
    timestamp: datetime
    our_score: int | None = None  # ended only
    opponent_score: int | None = None
    xp_gained: int | None = None
    our_participants: tuple[Player, ...] = ()  # started only
    opponent_participants: tuple[Player, ...] = ()
    start_time: datetime | None = None  # StartTime: on both posts since Dec 2026
    solar_system_id: str | None = None  # same id as the public match files
    slot: int | None = None  # started: 0 = the corp's first White Star (Titans: Kronos), 1 = second
    is_underdog: bool | None = None  # started

    @property
    def started(self) -> bool:
        return self.event_type == "WhiteStarStarted"

    @property
    def match_key(self) -> str:
        """One match per corp: two corps that both post to channels can fight each other,
        and each side's messages share the same WhiteStarID."""
        return f"{self.white_star_id}#{self.corporation.corporation_id}"

    @property
    def dedupe_key(self) -> str:
        return f"{self.event_type}#{self.match_key}"


def _players(raw: Any, field: str, limit: int) -> tuple[Player, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or len(raw) > limit:
        raise PayloadError(f"bad {field}")
    out: dict[str, Player] = {}
    for p in raw:
        if not isinstance(p, dict):
            raise PayloadError(f"bad {field}")
        pid = _hex64(p.get("PlayerID"), "PlayerID")
        out.setdefault(pid, Player(pid, _player_name(p.get("PlayerName"))))
    return tuple(out.values())


def parse_webhook_white_star(raw: Any) -> WebhookWhiteStar:
    if not isinstance(raw, dict):
        raise PayloadError("payload must be an object")
    etype = raw.get("EventType")
    if etype not in WHITE_STAR_EVENTS:
        raise PayloadError("not a white star event")
    started = etype == "WhiteStarStarted"
    score = 10**6
    return WebhookWhiteStar(
        event_type=etype,
        white_star_id=_hex64(raw.get("WhiteStarID"), "WhiteStarID"),
        corporation=_corp(raw.get("Corporation")),
        opponent=_corp(raw.get("Opponent")),
        timestamp=parse_ts(raw.get("Timestamp")),
        our_score=None if started else _int(raw.get("OurScore"), "OurScore", 0, score),
        opponent_score=None if started else _int(raw.get("OpponentScore"), "OpponentScore", 0, score),
        xp_gained=None
        if started or raw.get("XPGained") is None
        else _int(raw.get("XPGained"), "XPGained", 0, 10**7),
        our_participants=_players(raw.get("OurParticipants"), "OurParticipants", MAX_WS_PARTICIPANTS),
        opponent_participants=_players(
            raw.get("OpponentParticipants"), "OpponentParticipants", MAX_WS_PARTICIPANTS
        ),
        start_time=None if raw.get("StartTime") is None else parse_ts(raw.get("StartTime")),
        solar_system_id=solar_system_id(raw.get("SolarSystemId")),
        slot=raw["Slot"] if raw.get("Slot") in (0, 1) and not isinstance(raw.get("Slot"), bool) else None,
        is_underdog=raw["IsUnderdog"] if isinstance(raw.get("IsUnderdog"), bool) else None,
    )
