"""Quantum Star posts from the game's webhook (flare-ups, artifacts, bases, shipments).

The game started posting these in December 2026, without a published format. Flare-up
schedule posts are read in full (each corp's Quantum Star status). Every Quantum Star post
is also kept as an activity entry: its type, time and corp, plus its simple fields (numbers,
yes/no, short text, and lists of names), so the other post types show up on the site before
their formats are known. Anything else in a post stays in the raw archive only.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from .models import Corporation, PayloadError, Player, _corp, _int, _player_name, _players, iso, parse_ts

PREFIX = "QuantumStar"
SCHEDULE = "QuantumStarFlareupSchedule"
MAX_GATE_MEMBERS = 100
MAX_DETAIL_FIELDS = 30
MAX_LIST = 50
MAX_TEXT = 200
_TYPE = re.compile(r"^QuantumStar[A-Za-z0-9]{1,52}$")
_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
# Fields read into their own places (not repeated in details).
_KNOWN = {
    "EventType", "Timestamp", "Corporation", "QuantumStarID", "InFlareup", "NextFlareupStart",
    "CurrentFlareupEnd", "FlareupLengthSeconds", "HoursRushedThisRound", "GateMembers",
    "HydrogenRemaining",
}  # fmt: skip
ENDED = "QuantumStarFlareupEnded"


MAX_PLAYERS = 40


def players_in(raw: dict[str, Any]) -> tuple[dict[str, str], ...]:
    """Players a post names at its top level, with the field that names them (e.g. "Player",
    "GateOwner", "DestroyedBy"): {"Field": {PlayerID, PlayerName}} or lists of them."""
    out: list[dict[str, str]] = []
    for k, v in raw.items():
        if k == "GateMembers":
            continue  # the schedule's member list is kept separately
        for p in v if isinstance(v, list) else [v]:
            if isinstance(p, dict) and isinstance(p.get("PlayerID"), str) and _HEX64.match(p["PlayerID"]):
                out.append(
                    {"role": k[:64], "player_id": p["PlayerID"], "name": _player_name(p.get("PlayerName"))}
                )
                if len(out) >= MAX_PLAYERS:
                    return tuple(out)
    return tuple(out)


def qs_people(ev: Any) -> list[tuple[str, str]]:
    """The corp's own members a Quantum Star post names (whoever acted, whose gate, the gate
    member list), once each: a Quantum Star holds no one from another corp."""
    seen: dict[str, str] = {}
    for p in ev.players:
        seen.setdefault(p["player_id"], p["name"])
    for m in ev.gate_members or ():
        seen.setdefault(m.player_id, m.name)
    return list(seen.items())


def is_quantum_event(etype: str | None) -> bool:
    return bool(etype and _TYPE.match(etype))


@dataclass(frozen=True)
class QuantumStarEvent:
    event_type: str
    corporation: Corporation
    timestamp: datetime
    quantum_star_id: str | None = None
    in_flareup: bool | None = None
    next_flareup_start: datetime | None = None
    current_flareup_end: datetime | None = None
    flareup_length_s: int | None = None
    hours_rushed: int | None = None
    gate_members: tuple[Player, ...] | None = None
    details: dict[str, Any] = field(default_factory=dict)
    players: tuple[dict[str, str], ...] = ()  # e.g. who rushed, who picked up, whose gate
    hydrogen: tuple[dict[str, Any], ...] | None = None  # flare-up ended: hydrogen each player had left

    def state(self) -> dict[str, Any]:
        """The corp's Quantum Star status this post shows (schedule posts)."""
        return {
            "corporation_id": self.corporation.corporation_id,
            "quantum_star_id": self.quantum_star_id,
            "in_flareup": self.in_flareup,
            "next_flareup_start": self.next_flareup_start and iso(self.next_flareup_start),
            "current_flareup_end": self.current_flareup_end and iso(self.current_flareup_end),
            "flareup_length_s": self.flareup_length_s,
            "hours_rushed": self.hours_rushed,
            "gate_members": [{"player_id": p.player_id, "name": p.name} for p in self.gate_members or ()],
            "updated": iso(self.timestamp),
        }

    def entry(self) -> dict[str, Any]:
        """The activity-log entry for this post."""
        return {
            "event_type": self.event_type,
            "corporation_id": self.corporation.corporation_id,
            "corporation_name": self.corporation.name,
            "at": iso(self.timestamp),
            "quantum_star_id": self.quantum_star_id,
            **({"hours_rushed": self.hours_rushed} if self.hours_rushed is not None else {}),
            **({"in_flareup": self.in_flareup} if self.in_flareup is not None else {}),
            **({"next_flareup_start": iso(self.next_flareup_start)} if self.next_flareup_start else {}),
            **({"current_flareup_end": iso(self.current_flareup_end)} if self.current_flareup_end else {}),
            **({"gate_members": len(self.gate_members)} if self.gate_members is not None else {}),
            "players": list(self.players),
            "details": self.details,
            **({"hydrogen": list(self.hydrogen)} if self.hydrogen is not None else {}),
        }


def _opt_ts(v: Any) -> datetime | None:
    return None if v is None else parse_ts(v)


def _opt_bool(v: Any, name: str) -> bool | None:
    if v is None:
        return None
    if not isinstance(v, bool):
        raise PayloadError(f"bad {name}")
    return v


def _names(items: list[Any]) -> list[str] | None:
    """A list of players/bases/objects as their names; None if it isn't one."""
    out = []
    for x in items[:MAX_LIST]:
        if isinstance(x, dict):
            n = next(
                (
                    x[k]
                    for k in ("PlayerName", "Name", "BaseName", "DisplayName")
                    if isinstance(x.get(k), str)
                ),
                None,
            )
            if n is None:
                return None
            out.append(n)
        elif isinstance(x, str | int) and not isinstance(x, bool):
            out.append(x)
        else:
            return None
    return [(_clean(n) if isinstance(n, str) else n) for n in out]


def _clean(s: str) -> str:
    return "".join(ch for ch in s if ch.isprintable()).strip()[:MAX_TEXT]


def gates_of(stations: Any) -> list[list[Any]]:
    """The artifact posts' Stations list (every jump gate in the star) as [player id, name,
    artifacts on it, boosted artifacts on it]; [] if it isn't one."""
    out: list[list[Any]] = []
    for s in stations[:MAX_GATE_MEMBERS] if isinstance(stations, list) else []:
        owner = s.get("GateOwner") if isinstance(s, dict) else None
        if not isinstance(owner, dict):
            continue
        pid = owner.get("PlayerID")
        try:
            arts = _int(s.get("Artifacts", 0), "Artifacts", 0, 100)
            boosted = _int(s.get("BoostedArtifacts", 0), "BoostedArtifacts", 0, 100)
            name = _player_name(owner.get("PlayerName"))
        except PayloadError:
            continue
        if isinstance(pid, str) and _HEX64.match(pid):
            out.append([pid, _clean(name), arts, boosted])
    return out


def details_of(raw: dict[str, Any]) -> dict[str, Any]:
    """The simple fields of a post we don't read yet (see module docstring)."""
    out: dict[str, Any] = {}
    for k, v in raw.items():
        if k in _KNOWN or not isinstance(k, str) or not _KEY.match(k) or len(out) >= MAX_DETAIL_FIELDS:
            continue
        if isinstance(v, bool) or (isinstance(v, int) and abs(v) < 10**15):
            out[k] = v
        elif isinstance(v, float) and math.isfinite(v):
            out[k] = round(v, 4)
        elif isinstance(v, str) and v.strip():
            out[k] = _clean(v)
        elif isinstance(v, list):
            names = _names(v)
            if names is not None:
                out[k] = names
                if len(v) > MAX_LIST:
                    out[f"{k}Count"] = len(v)
        elif isinstance(v, dict) and isinstance(v.get("CorporationName"), str):
            out[k] = _clean(v["CorporationName"])
    return out


def hydrogen_left(v: Any) -> tuple[dict[str, Any], ...] | None:
    """HydrogenRemaining: [{Player: {PlayerID, PlayerName}, Hydrogen}] as
    [{player_id, name, hydrogen}], most first; None if absent or not that shape."""
    if not isinstance(v, list):
        return None
    out = []
    for x in v[:MAX_PLAYERS]:
        p = x.get("Player") if isinstance(x, dict) else None
        h = x.get("Hydrogen") if isinstance(x, dict) else None
        if not (isinstance(p, dict) and isinstance(p.get("PlayerID"), str) and _HEX64.match(p["PlayerID"])):
            continue
        if isinstance(h, bool) or not isinstance(h, int) or not 0 <= h < 10**12:
            continue
        out.append({"player_id": p["PlayerID"], "name": _player_name(p.get("PlayerName")), "hydrogen": h})
    return tuple(sorted(out, key=lambda r: -r["hydrogen"]))


def parse_quantum_star(raw: Any) -> QuantumStarEvent:
    if not isinstance(raw, dict):
        raise PayloadError("payload must be an object")
    etype = raw.get("EventType")
    if not isinstance(etype, str) or not is_quantum_event(etype):
        raise PayloadError("not a quantum star event")
    qsid = raw.get("QuantumStarID")
    if qsid is not None and not (isinstance(qsid, str) and _HEX64.match(qsid)):
        raise PayloadError("bad QuantumStarID")
    members = raw.get("GateMembers")
    return QuantumStarEvent(
        event_type=etype,
        corporation=_corp(raw.get("Corporation")),
        timestamp=parse_ts(raw.get("Timestamp")),
        quantum_star_id=qsid,
        in_flareup=_opt_bool(raw.get("InFlareup"), "InFlareup"),
        next_flareup_start=_opt_ts(raw.get("NextFlareupStart")),
        current_flareup_end=_opt_ts(raw.get("CurrentFlareupEnd")),
        flareup_length_s=None
        if raw.get("FlareupLengthSeconds") is None
        else _int(raw.get("FlareupLengthSeconds"), "FlareupLengthSeconds", 0, 30 * 86400),
        hours_rushed=None
        if raw.get("HoursRushedThisRound") is None
        else _int(raw.get("HoursRushedThisRound"), "HoursRushedThisRound", 0, 10_000),
        gate_members=None if members is None else _players(members, "GateMembers", MAX_GATE_MEMBERS),
        details={**details_of(raw), **({"Gates": g} if (g := gates_of(raw.get("Stations"))) else {})},
        players=players_in(raw),
        hydrogen=hydrogen_left(raw.get("HydrogenRemaining")),
    )


def updates_state(ev: QuantumStarEvent) -> bool:
    """Whether this post carries the corp's full Quantum Star status."""
    return ev.event_type == SCHEDULE or (ev.next_flareup_start is not None and ev.gate_members is not None)


def after_end(cur: dict[str, Any] | None, ev: QuantumStarEvent) -> dict[str, Any] | None:
    """The corp's status after a flare-up-ended post that names the next start but not the gate
    members: the flare-up is over, the next one is scheduled, and the members carry over.
    None when the post doesn't change the status (not such a post, or older than the status)."""
    if ev.event_type != ENDED or ev.next_flareup_start is None or updates_state(ev):
        return None
    at = iso(ev.timestamp)
    if cur and str(cur.get("updated") or "") >= at:
        return None
    base = cur or {
        "corporation_id": ev.corporation.corporation_id,
        "gate_members": [],
        "flareup_length_s": None,
    }
    return {
        **base,
        "quantum_star_id": ev.quantum_star_id or base.get("quantum_star_id"),
        "in_flareup": False,
        "next_flareup_start": iso(ev.next_flareup_start),
        "current_flareup_end": None,
        "hours_rushed": 0,  # a new round
        "updated": at,
    }


FLAREUP_MERGE = timedelta(minutes=45)  # ends within this of each other are the same flare-up
FLAREUP_SETTLE = timedelta(minutes=30)  # posts this long after an end still belong to it
ROUND_MAX = timedelta(days=30)


def _at(s: str) -> datetime:
    return datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=UTC)


def at_or_none(s: Any) -> datetime | None:
    """A post's time, or None when it's missing or unreadable."""
    try:
        return _at(s) if isinstance(s, str) else None
    except ValueError:
        return None


def flareup_id(end: datetime) -> str:
    return end.strftime("%Y%m%d%H%M")


BASE_DESTROYED = "QuantumStarBaseDestroyed"
DEFAULT_LENGTH = timedelta(hours=24)


def effective(state: dict[str, Any], now: datetime) -> dict[str, Any]:
    """A corp's Quantum Star status as of now. The game posts its schedule only now and then, so
    a flare-up can begin with the last post still saying "next flare-up at ...": from then until
    that start plus the flare-up's length, it's on, ending then (an estimate until the game posts)."""
    if state.get("in_flareup") or not state.get("next_flareup_start"):
        return state
    start = _at(state["next_flareup_start"])
    length_s = state.get("flareup_length_s")
    length = timedelta(seconds=length_s) if isinstance(length_s, int) and length_s > 0 else DEFAULT_LENGTH
    if not start <= now < start + length:
        return state
    return {**state, "in_flareup": True, "current_flareup_end": iso(start + length), "end_estimated": True}


def _who(e: dict[str, Any]) -> dict[str, Any] | None:
    """The member a post is about: its Player (else the first named player)."""
    players = e.get("players") or []
    return next((p for p in players if p.get("role") == "Player"), players[0] if players else None)


def _num(v: Any) -> int:
    return int(v) if isinstance(v, int | float) and not isinstance(v, bool) else 0


def flareup_members(
    during: list[dict[str, Any]],
    gate: list[dict[str, Any]] | None,
    hydrogen: list[dict[str, Any]],
    bases_left: list[str],
    rushes: list[dict[str, Any]],
    ended: bool,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Each member's flare-up: their base (defeated, still standing, or not known), the artifacts
    their base made quantum, artifacts carried (picked up, dropped), boosted at the ice planet,
    shipments and credits loaded, hours rushed before it, and hydrogen left once it ended.
    Members are the gate members, plus anyone the posts name. Returns (rows, totals)."""
    rows: dict[str, dict[str, Any]] = {}

    def row(pid: str, name: str) -> dict[str, Any]:
        r = rows.get(pid)
        if r is None:
            r = rows[pid] = {
                "player_id": pid, "name": name, "gate": False, "base": "unknown", "base_down_at": None,
                "made_quantum": 0, "picked_up": 0, "dropped": 0, "boosted": 0, "yield_gain": 0,
                "shipments": 0, "credits": 0, "rushed_hours": 0, "rushes": 0, "rush_crystals": 0,
                "hydrogen": None, "boosts": [],
            }  # fmt: skip
        return r

    for m in gate or []:
        row(m["player_id"], m["name"])["gate"] = True
    for e in during:
        p = _who(e)
        if not p or not p.get("player_id"):
            continue
        r, d, t = row(p["player_id"], p.get("name") or "?"), e.get("details") or {}, e["event_type"]
        if t == BASE_DESTROYED:
            if r["base_down_at"] is None:  # the game can post a base twice: count it once
                r["base_down_at"] = e["at"]
                r["made_quantum"] += _num(d.get("ArtifactsMadeQuantum"))
        elif t == "QuantumStarArtifactPickedUp":
            r["picked_up"] += 1
        elif t == "QuantumStarArtifactDropped":
            r["dropped"] += 1
        elif t == "QuantumStarArtifactBoosted":
            r["boosted"] += 1
            before, after = _num(d.get("YieldBonusBefore")), _num(d.get("YieldBonusAfter"))
            r["yield_gain"] += max(0, after - before)
            kind, level = str(d.get("ArtifactType") or ""), _num(d.get("ArtifactLevel"))
            r["boosts"].append(
                {"at": e["at"], "type": kind, "level": level, "before": before, "after": after}
            )
        elif t == "QuantumStarShipmentLoaded":
            r["shipments"] += 1
            r["credits"] += _num(d.get("Credits"))
    for h in hydrogen:
        row(h["player_id"], h["name"])["hydrogen"] = h["hydrogen"]
    for x in rushes:
        if x.get("player_id"):
            r = row(x["player_id"], x["name"])
            r.update(rushed_hours=x["hours"], rushes=x.get("times", 0), rush_crystals=x.get("crystals", 0))
    left = {n.casefold() for n in bases_left}
    for r in rows.values():
        if r["base_down_at"]:
            r["base"] = "defeated"
        elif r["name"].casefold() in left or (r["gate"] and not ended):
            r["base"] = "standing"
        elif r["gate"] and ended and not bases_left:
            r["base"] = "unknown"
    out = sorted(rows.values(), key=lambda r: ({"standing": 0, "defeated": 1}.get(r["base"], 2),
                                              r["base_down_at"] or "", r["name"].casefold()))  # fmt: skip
    keys = ("made_quantum", "picked_up", "dropped", "boosted", "yield_gain", "shipments", "credits")
    totals: dict[str, Any] = {k: sum(r[k] for r in out) for k in keys}
    totals["members"] = len(out)
    totals["defeated"] = sum(1 for r in out if r["base"] == "defeated")
    # bases not destroyed: the game's own list once it ended; else gate members still standing
    standing = sum(1 for r in out if r["base"] == "standing")
    totals["standing"] = max(standing, len(bases_left)) if ended else standing
    totals["bases"] = totals["defeated"] + totals["standing"]
    totals["hydrogen"] = sum(r["hydrogen"] or 0 for r in out) if hydrogen else None
    return out, totals


def flareups(
    events: list[dict[str, Any]], corp_id: str, now: datetime, state: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """The corp's flare-ups, newest first, each with what its posts say: when it started and
    ended, who rushed it in the round before, artifacts picked up or boosted during it, and (once
    it ended) the hydrogen each member had left and the bases not destroyed.

    A flare-up is known from a schedule post made while it ran (its CurrentFlareupEnd) or from
    its FlareupEnded post; its start is the NextFlareupStart the schedule announced for it."""
    mine = sorted((e for e in events if e["corporation_id"] == corp_id), key=lambda e: e["at"])
    ends: list[dict[str, Any]] = []
    for e in mine:
        end = None
        if e["event_type"] == ENDED:
            raw = (e.get("details") or {}).get("FlareupEnd")
            end = _at(raw) if isinstance(raw, str) else _at(e["at"])
        elif e.get("in_flareup") and e.get("current_flareup_end"):
            end = _at(e["current_flareup_end"])
        if end is None:
            continue
        f = next((x for x in ends if abs(x["end"] - end) <= FLAREUP_MERGE), None)
        if f is None:
            f = {"end": end, "ended_post": None, "seen_running": e["at"]}
            ends.append(f)
        if e["event_type"] == ENDED:
            f["ended_post"], f["end"] = e, end
    # A flare-up that has begun before the game posted its schedule again: known from the start
    # announced last, and the flare-up's length.
    announced_start = (state or {}).get("next_flareup_start") or next(
        (e["next_flareup_start"] for e in reversed(mine) if e.get("next_flareup_start")), None
    )
    if announced_start:
        start_at = _at(announced_start)
        length_s = (state or {}).get("flareup_length_s")
        length = timedelta(seconds=length_s) if isinstance(length_s, int) and length_s > 0 else DEFAULT_LENGTH
        guess = start_at + length
        if start_at <= now and not any(start_at < f["end"] <= guess + FLAREUP_MERGE for f in ends):
            ends.append({"end": guess, "ended_post": None, "seen_running": None, "estimated": start_at})
    ends.sort(key=lambda f: f["end"])
    out = []
    prev_end: datetime | None = None
    for f in ends:
        end = f["end"]
        # its start: the NextFlareupStart in the latest post before it (rushes move it earlier)
        announced = [
            _at(e["next_flareup_start"])
            for e in mine
            if e.get("next_flareup_start")
            and _at(e["at"]) < end
            and (prev_end is None or _at(e["at"]) >= prev_end)
            and timedelta(0) < end - _at(e["next_flareup_start"]) <= timedelta(days=3)
        ]
        start = announced[-1] if announced else f.get("estimated")
        round_from = prev_end or end - ROUND_MAX
        rushes: dict[str, dict[str, Any]] = {}
        during: list[dict[str, Any]] = []
        for e in mine:
            t = _at(e["at"])
            if e["event_type"] == "QuantumStarFlareupRushed" and round_from <= t <= (start or end):
                who = next((p for p in e.get("players") or [] if p.get("role") == "Player"), None)
                key = who["player_id"] if who else "?"
                r = rushes.setdefault(
                    key,
                    {
                        "player_id": who and who["player_id"],
                        "name": who["name"] if who else "Someone",
                        "hours": 0,
                        "crystals": 0,
                        "times": 0,
                    },
                )
                d = e.get("details") or {}
                r["times"] += 1
                r["hours"] += int(d.get("Hours") or 0)
                r["crystals"] += int(d.get("CrystalsSpent") or 0)
            elif (
                e["event_type"] not in ("QuantumStarFlareupRushed", "QuantumStarFlareupSchedule", ENDED)
                and (start or end - timedelta(days=1)) <= t <= end + FLAREUP_SETTLE
            ):
                during.append(e)
        post = f["ended_post"]
        details = (post or {}).get("details") or {}
        ended = bool(post) or now >= end + FLAREUP_SETTLE
        bases_left = [str(n) for n in details.get("BasesNotDestroyed") or []]
        hydrogen = (post or {}).get("hydrogen") or []
        rush_list = sorted(rushes.values(), key=lambda r: (-r["hours"], r["name"]))
        is_latest = f is ends[-1]
        gate = (state or {}).get("gate_members") if is_latest else None
        members, totals = flareup_members(during, gate, hydrogen, bases_left, rush_list, ended)
        out.append(
            {
                "id": flareup_id(end),
                "corporation_id": corp_id,
                "start": iso(start) if start else None,
                "end": iso(end),
                "status": "ended" if ended else "running",
                "estimated_end": bool(f.get("estimated")),
                "rushes": rush_list,
                "rushed_hours": sum(r["hours"] for r in rushes.values()),
                "during": sorted(during, key=lambda e: e["at"]),
                "hydrogen": hydrogen,
                "bases_left": bases_left,
                "members": members,
                "totals": totals,
                "next_flareup_start": (post or {}).get("next_flareup_start"),
                "ended_post": bool(post),
            }
        )
        prev_end = end
    return list(reversed(out))


HISTORY_KEYS = (
    "boosted", "shipments", "credits", "made_quantum", "picked_up", "dropped",
    "rushed_hours", "rushes", "rush_crystals",
)  # fmt: skip


def player_history(
    events: list[dict[str, Any]], pid: str, states: list[dict[str, Any]], now: datetime
) -> dict[str, Any]:
    """A member's Quantum Star record: their row in each flare-up of each corp they've flown
    with (base, ice planet boosts, red planet shipments and credits, artifacts, hours rushed),
    newest first, and totals."""
    corps = {
        e["corporation_id"] for e in events if any(p.get("player_id") == pid for p in e.get("players") or [])
    }
    corps |= {
        s["corporation_id"]
        for s in states
        if any(m.get("player_id") == pid for m in s.get("gate_members") or [])
    }
    by_corp = {s["corporation_id"]: s for s in states}
    rows: list[dict[str, Any]] = []
    for cid in corps:
        state = effective(by_corp[cid], now) if cid in by_corp else None
        for f in flareups([e for e in events if e["corporation_id"] == cid], cid, now, state):
            me = next((m for m in f.get("members") or [] if m["player_id"] == pid), None)
            if me is None:
                continue
            rows.append(
                {"id": f["id"], "corporation_id": cid, "end": f["end"], "status": f["status"],
                 "base": me["base"], "base_down_at": me["base_down_at"]}
                | {k: me[k] for k in HISTORY_KEYS}
            )  # fmt: skip
    rows.sort(key=lambda r: r["end"], reverse=True)
    totals: dict[str, Any] = {k: sum(r[k] for r in rows) for k in HISTORY_KEYS}
    totals["flareups"] = len(rows)
    totals["defeated"] = sum(1 for r in rows if r["base"] == "defeated")
    totals["standing"] = sum(1 for r in rows if r["base"] == "standing" and r["status"] == "ended")
    return {"flareups": rows, "totals": totals}
