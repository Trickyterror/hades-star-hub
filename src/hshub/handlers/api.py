"""GET /api/*: read-only JSON API behind CloudFront (which caches responses)."""

from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from typing import Any

from .. import (
    corp_names,
    lore,
    quantum,
    rse_board,
    runtime,
    scoreboard,
    search,
    settings,
    ws_activity,
    ws_match,
    ws_ops,
    ws_teams,
)
from ..models import HEX64
from ..store import name_key, rse_event_for_season, rse_season

CACHE_S = 60
_ROUTES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^/api/corps$"), "corps"),
    (re.compile(r"^/api/overview$"), "overview"),
    (re.compile(r"^/api/quantumstars$"), "quantumstars"),
    (re.compile(r"^/api/corps/([0-9a-f]{64})/whitestars$"), "corp_whitestars"),
    (re.compile(r"^/api/corps/([0-9a-f]{64})$"), "corp"),
    (re.compile(r"^/api/players/([0-9a-f]{64})$"), "player"),
    (re.compile(r"^/api/players$"), "player_search"),
    (re.compile(r"^/api/whitestars$"), "whitestars"),
    (re.compile(r"^/api/whitestars/members$"), "ws_members"),
    (re.compile(r"^/api/quantumstars/members$"), "qs_members"),
    (re.compile(r"^/api/whitestars/activity$"), "ws_activity"),
    (re.compile(r"^/api/quantumstars/([0-9a-f]{64})/flareups/(\d{12})$"), "qs_flareup"),
    (re.compile(r"^/api/whitestars/([0-9a-f]{64})/([0-9a-f]{64})$"), "ws_match"),
    (re.compile(r"^/api/whitestars/active$"), "whitestars_active"),
    (re.compile(r"^/api/featured$"), "featured"),
    (re.compile(r"^/api/redstars$"), "redstars"),
    (re.compile(r"^/api/members$"), "members"),
    (re.compile(r"^/api/redstars/events/(\d{4}-\d{2}-\d{2})$"), "redstar_event"),
    (re.compile(r"^/api/pages/(history|charter)$"), "lore"),
]
RS_EVENT_EVERY = timedelta(days=28)  # every Red Star Event in the channel so far was 4 weeks apart


def _limit(qs: dict[str, str], default: int, cap: int) -> int:
    try:
        return max(1, min(cap, int(qs.get("limit", default))))
    except ValueError:
        return default


def featured_ids() -> list[str]:
    raw = settings.get("FEATURED_CORP_IDS", "")
    return [x for x in (p.strip() for p in raw.split(",")) if HEX64.match(x)]


def still_running(w: dict[str, Any], now: datetime | None = None) -> bool:
    """Not ended, and not past its scheduled end: the live file can drop a finished match
    without marking it ended, and no White Star runs past its scheduled end."""
    if w.get("ended"):
        return False
    end = w.get("scheduled_end")
    if not end:
        return True
    when = datetime.fromisoformat(str(end).replace("Z", "+00:00"))
    return when > (now or now_utc())


def now_utc() -> datetime:
    return datetime.now(UTC)


def one_per_match(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The live file can move a match's StartTime by a few seconds between updates, which
    leaves older copies stored under the old start: keep each solar system's newest copy."""
    best: dict[Any, dict[str, Any]] = {}
    for w in rows:
        key = (w.get("solar_system_id") or w.get("match_id") or id(w), w["corporation"]["corporation_id"])
        if key not in best or (w.get("feed_updated") or "", w["start_time"]) > (
            best[key].get("feed_updated") or "",
            best[key]["start_time"],
        ):
            best[key] = w
    return [
        w
        for w in rows
        if best.get(
            (w.get("solar_system_id") or w.get("match_id") or id(w), w["corporation"]["corporation_id"])
        )
        is w
    ]


def active_white_stars_for(store: Any, corp_id: str) -> list[dict[str, Any]]:
    """In-progress White Stars: the live feed when it has any (it has levels), else the
    corp's own channel (start messages without an end)."""
    live = one_per_match([w for w in store.corp_live_white_stars(corp_id, 10) if still_running(w)])
    channel = [w for w in store.corp_channel_active_white_stars(corp_id) if still_running(w)]
    if not live:
        return channel
    # The feed doesn't say which slot (Kronos/Gaia); the corp's start post does.
    by_opp = {w["opponent"]["corporation_id"]: w for w in channel}
    return [
        {
            **w,
            "team": w.get("team") or by_opp.get(w["opponent"]["corporation_id"], {}).get("team"),
            # the match page's id (the feed has none)
            "white_star_id": w.get("white_star_id")
            or by_opp.get(w["opponent"]["corporation_id"], {}).get("white_star_id"),
        }
        for w in live
    ]


def all_active_white_stars(store: Any, limit: int) -> list[dict[str, Any]]:
    """Every in-progress White Star: the live feed's, plus those our corps' channel reports for
    any featured corp the feed doesn't cover (the White Stars page and the corp cards agree)."""
    rows = one_per_match([w for w in store.active_white_stars(limit + 20) if still_running(w)])
    covered = {side["corporation_id"] for w in rows for side in (w["corporation"], w["opponent"])}
    for cid in featured_ids():
        channel = [w for w in store.corp_channel_active_white_stars(cid) if still_running(w)]
        if cid not in covered:
            rows += channel
            continue
        # Our corps' rows from the feed get their match page (the feed has no WhiteStarID).
        by_opp = {w["opponent"]["corporation_id"]: w["white_star_id"] for w in channel}
        for i, w in enumerate(rows):
            sides = (w["corporation"]["corporation_id"], w["opponent"]["corporation_id"])
            if cid in sides and not w.get("white_star_id"):
                other = sides[1] if sides[0] == cid else sides[0]
                if other in by_opp:
                    rows[i] = {**w, "white_star_id": by_opp[other], "match_corp_id": cid}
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
                "recent": _public_ws(store.corp_white_stars(cid, 5)),
            }
        )
    return out


def _event_view(event: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """One Red Star Event: each corp's place and points. Points are the game's official score
    where imported, else the sum of the corp's runs from its channel (they agree when both exist)."""
    ranked = sorted(rows, key=lambda r: (r["place"] is None, r["place"] or 0, -r["points"], r["name"]))
    runs = [r["runs"] for r in ranked if r["runs"] is not None]
    return {
        "event": event,
        "season": rse_season(event),
        "ends": (date.fromisoformat(event) + timedelta(days=1)).isoformat(),
        "runs": sum(runs) if runs else None,
        "points": sum(r["points"] for r in ranked),
        "corps": ranked,
    }


def _merged_events(store: Any, names: dict[str, str]) -> dict[str, list[dict[str, Any]]]:
    """Every event's corp rows: the channel's run totals merged with imported places/scores."""
    by_event: dict[str, dict[str, dict[str, Any]]] = {}
    for r in store.red_star_events(2000):
        by_event.setdefault(r["event"], {})[r["corporation_id"]] = {
            "corporation_id": r["corporation_id"],
            "name": names.get(r["corporation_id"], "Unknown corporation"),
            "runs": r["runs"],
            "channel_points": r["points"],
            "best_points": r["best_points"],
            "place": None,
            "points": r["points"],
        }
    for rk in store.red_star_ranks(5000):
        key = rk["corporation_id"] or f"name:{rk['name']}"
        row = by_event.setdefault(rk["event"], {}).setdefault(
            key,
            {
                "corporation_id": rk["corporation_id"],
                "name": names.get(rk["corporation_id"] or "", rk["name"]),
                "runs": None,
                "channel_points": None,
                "best_points": None,
            },
        )
        row["place"] = rk["place"]
        row["points"] = rk["score"] if rk["score"] is not None else row.get("channel_points") or 0
    return {ev: list(rows.values()) for ev, rows in by_event.items()}


def _corp_names(store: Any) -> dict[str, str]:
    return {c["corporation_id"]: c["name"] for c in store.list_corps()}


RS_RUNNING_MAX = timedelta(hours=2)  # a start with no end after this is a run we never heard end


def red_stars_running(
    store: Any, ids: list[str], names: dict[str, str], now: datetime | None = None
) -> list[dict[str, Any]]:
    """Our corps' Red Stars started and not ended yet (who is in a Red Star right now)."""
    t = now or now_utc()
    out = []
    for cid in ids:
        for run in store.corp_runs(cid, 30):
            if run["status"] != "running" or not run.get("started_at"):
                continue
            started = datetime.strptime(run["started_at"][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=UTC)
            if timedelta(0) <= t - started <= RS_RUNNING_MAX:
                out.append({**run, "corporation_name": names.get(cid)})
    return sorted(out, key=lambda r: r["started_at"], reverse=True)


def _top_players(store: Any, event: str, names: dict[str, str]) -> list[dict[str, Any]]:
    """A season's three highest-scoring members, with the corp they scored for."""
    return [
        {
            "player_id": p.get("player_id"),
            "name": p.get("name"),
            "points": p.get("points", 0),
            "corporation_name": names.get(p.get("corporation_id") or ""),
            **({"covers_from": p["covers_from"]} if p.get("covers_from") else {}),
        }
        for p in store.red_star_event_players(event, 3)
    ]


def red_stars(store: Any) -> dict[str, Any]:
    """The Red Stars page: our corps' all-time stats and every Red Star Event's places and scores."""
    names = _corp_names(store)
    ids = featured_ids() or sorted(names, key=lambda c: names[c].casefold())
    corps = []
    for cid in ids:
        stats = store.corp_red_star_stats(cid)
        if stats:
            corps.append({"corporation_id": cid, "name": names.get(cid, "Unknown corporation"), **stats})
    merged = _merged_events(store, names)
    events = [
        {**_event_view(ev, rows), "top_players": _top_players(store, ev, names)}
        for ev, rows in sorted(merged.items(), reverse=True)
    ]
    expected = None
    if events:
        expected = (date.fromisoformat(events[0]["event"]) + RS_EVENT_EVERY).isoformat()
    return {
        "corps": corps,
        "in_progress": red_stars_running(store, ids, names),
        "events": events,
        "next_event_expected": expected,
        "next_season_expected": rse_season(expected) if expected else None,
    }


def _ws_art() -> dict[str, str]:
    """corp id -> emblem name (assets/ws-<art>.png), from the signup config."""
    try:
        corps = json.loads(settings.get("WS_CORPS", "[]"))
    except ValueError:
        return {}
    return {
        str(c["id"]): str(c["art"]) for c in corps if isinstance(c, dict) and c.get("id") and c.get("art")
    }


def corp_white_stars_with_teams(store: Any, cid: str) -> list[dict[str, Any]]:
    """Every White Star the corp has finished, newest first, each with its team (A/B or None)."""
    return ws_teams.fill_teams(store.corp_white_stars(cid, 2000))


def _ws_highlights(rows: list[dict[str, Any]]) -> dict[str, Any]:
    oldest_first = sorted(rows, key=lambda m: m.get("ended_at") or "")
    wins = [m for m in rows if m["result"] == "win"]
    biggest = max(
        wins, key=lambda m: (m["score"] - m["opponent_score"], m.get("ended_at") or ""), default=None
    )
    rec = {r: sum(1 for m in rows if m["result"] == r) for r in ("win", "loss", "draw")}
    return {
        **rec,
        "played": len(rows),
        "best_streak": ws_teams.best_streak(oldest_first),
        "biggest_win": biggest
        and {k: biggest.get(k) for k in ("score", "opponent_score", "opponent_name", "ended_at")},
    }


_SEARCH_CACHE: dict[str, Any] = {"at": 0.0, "players": []}
SEARCH_TTL_S = 300


def searchable_players(store: Any) -> list[dict[str, Any]]:
    """Our corps' players (name, id, corp), kept for a few minutes per warm container."""
    now = time.monotonic()
    if now - _SEARCH_CACHE["at"] > SEARCH_TTL_S or not _SEARCH_CACHE["players"]:
        names = _corp_names(store)
        players: dict[str, dict[str, Any]] = {}
        for cid in featured_ids():
            for m in store.corp_members(cid):
                players.setdefault(
                    m["player_id"],
                    {
                        "player_id": m["player_id"],
                        "name": m["name"],
                        "corporation_id": cid,
                        "corporation_name": names.get(cid),
                    },
                )
        _SEARCH_CACHE.update(at=now, players=list(players.values()))
    return list(_SEARCH_CACHE["players"])


def player_search(store: Any, q: str) -> list[dict[str, Any]]:
    """Exact name matches first, then our players whose names contain the query's letters
    however they are styled ("tricky" finds "Ƭʀιƈӄʏ Ф ᴛɛʀʀօƦ")."""
    exact = store.find_player(q)
    seen = {p["player_id"] for p in exact}
    names = _corp_names(store)
    out = [{**p, "corporation_name": names.get(p.get("corporation_id") or "")} for p in exact]
    out += [p for p in search.rank(searchable_players(store), q) if p["player_id"] not in seen]
    return [{**p, "aka": search.nicknames(p.get("player_id"))} for p in out[:25]]


def _public_ws(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: v for k, v in r.items() if k != "participant_ids"} for r in rows]


def _member_highlights(store: Any, ws_rows: list[dict[str, Any]], events: list[str]) -> dict[str, Any]:
    """Members' White Star counts and longest winning streaks (across our corps, in date order),
    most RSE points (all seasons) and most Red Stars run."""
    names = _corp_names(store)
    ws: dict[str, dict[str, Any]] = {}
    for m in sorted(ws_rows, key=lambda r: (r.get("ended_at") or "", r["match_id"])):
        for pid, name in zip(m.get("participant_ids") or [], m.get("participants") or [], strict=False):
            if not pid:
                continue
            p = ws.setdefault(pid, {"player_id": pid, "played": 0, "win": 0, "run": 0, "best_streak": 0})
            p.update(name=name, corporation_id=m["corporation_id"])
            p["played"] += 1
            if m["result"] == "win":
                p["win"] += 1
                p["run"] += 1
                p["best_streak"] = max(p["best_streak"], p["run"])
            else:
                p["run"] = 0

    def pick(rows: list[dict[str, Any]], key: str) -> dict[str, Any] | None:
        best = max(rows, key=lambda r: (r[key], r.get("name") or ""), default=None)
        if not best or not best[key]:
            return None
        return {**best, "corporation_name": names.get(best.get("corporation_id") or "")}

    with ThreadPoolExecutor(8) as ex:
        per_event = list(ex.map(lambda ev: store.red_star_event_players(ev, 1000), events))
    rse: dict[str, dict[str, Any]] = {}
    for rows in per_event:
        for p in rows:
            if not p["player_id"]:
                continue
            t = rse.setdefault(p["player_id"], {"player_id": p["player_id"], "points": 0})
            t["points"] += p["points"]
            t.setdefault("name", p["name"])
            t.setdefault("corporation_id", p["corporation_id"])
    for t in rse.values():
        t["points"] = int(t["points"])
    members = [{**m, "corporation_id": cid} for cid in featured_ids() for m in store.corp_members(cid)]
    regulars = [{**p, "pct": round(100 * p["win"] / p["played"])} for p in ws.values() if p["played"] >= 20]
    trim = ("player_id", "name", "corporation_name")
    out = {
        "most_white_stars": pick(list(ws.values()), "played"),
        "longest_win_streak": pick(list(ws.values()), "best_streak"),
        "best_win_rate": pick(regulars, "pct"),
        "most_rse_points": pick(list(rse.values()), "points"),
        "most_red_stars": pick(members, "total_runs"),
    }
    vals = ("played", "win", "best_streak", "pct", "points", "total_runs")
    return {k: v and {f: v.get(f) for f in (*trim, *vals) if f in v} for k, v in out.items()}


def qs_member_stats(store: Any) -> dict[str, Any]:
    """Every member's Quantum Star totals across our corps' flare-ups: flare-ups flown, bases
    defeated or left standing, ice boosts, red planet shipments and credits, artifacts."""
    names, now = _corp_names(store), now_utc()
    events = store.quantum_star_events(3000)
    states = {s["corporation_id"]: s for s in store.quantum_star_states()}
    players: dict[str, dict[str, Any]] = {}
    for cid in featured_ids():
        mine = [e for e in events if e["corporation_id"] == cid]
        for f in quantum.flareups(mine, cid, now, states.get(cid)):
            for m in f.get("members") or []:
                p = players.setdefault(
                    m["player_id"],
                    {"player_id": m["player_id"], "flareups": 0, "defeated": 0, "standing": 0, "last": ""}
                    | {k: 0 for k in quantum.HISTORY_KEYS},
                )
                if f["end"] >= p["last"]:
                    p.update(
                        name=m["name"], corporation_id=cid, corporation_name=names.get(cid), last=f["end"]
                    )
                p["flareups"] += 1
                p["defeated"] += m.get("base") == "defeated"
                p["standing"] += m.get("base") == "standing" and f["status"] == "ended"
                for k in quantum.HISTORY_KEYS:
                    p[k] += int(m.get(k) or 0)
    return {"players": sorted(players.values(), key=lambda p: (-p["flareups"], search.fold(p["name"])))}


def ws_member_stats(store: Any) -> dict[str, Any]:
    """Every member's White Stars across our corps (from each match's player list), plus counts
    of the live posts that name them, by post type and the field that named them."""
    names = _corp_names(store)
    rows: list[dict[str, Any]] = []
    team_names: dict[str, tuple[str, str]] = {}
    for cid in featured_ids():
        rows += corp_white_stars_with_teams(store, cid)
        team_names[cid] = ws_teams.team_names(cid)
    rows.sort(key=lambda r: (r.get("ended_at") or "", r["match_id"]))
    players: dict[str, dict[str, Any]] = {}
    for m in rows:
        for pid, name in zip(m.get("participant_ids") or [], m.get("participants") or [], strict=False):
            if not pid:
                continue
            p = players.setdefault(
                pid,
                {
                    "player_id": pid,
                    "played": 0,
                    "win": 0,
                    "loss": 0,
                    "draw": 0,
                    "best_streak": 0,
                    "streak": 0,
                    "teams": {},
                },
            )
            cid = m["corporation_id"]
            p.update(
                name=name, corporation_id=cid, corporation_name=names.get(cid), last_played=m.get("ended_at")
            )
            p["played"] += 1
            p[m["result"]] += 1
            p["streak"] = p["streak"] + 1 if m["result"] == "win" else 0
            p["best_streak"] = max(p["best_streak"], p["streak"])
            if m.get("team") in ("A", "B"):
                t = team_names[cid][0 if m["team"] == "A" else 1]
                p["teams"][t] = p["teams"].get(t, 0) + 1
    activity = store.white_star_activity(5000)
    for pid, combat in ws_match.combat_totals(activity).items():
        if pid in players:
            players[pid]["combat"] = {k: v for k, v in combat.items() if k != "matches"}  # kept small
    return {
        "players": sorted(players.values(), key=lambda p: (-p["played"], search.fold(p["name"]))),
        "kill_types": ws_match.KILL_TYPES,
        "team_names": list(
            dict.fromkeys(n for pair in team_names.values() for n in pair if n not in ("WS1", "WS2"))
        ),
    }


def round_rushes(events: list[dict[str, Any]], cid: str) -> list[dict[str, Any]]:
    """Who rushed the corp's flare-up this round (since its last flare-up ended), by how much:
    hours and crystals per member, most hours first. `events` newest first."""
    out: dict[str, dict[str, Any]] = {}
    for e in events:
        if e["corporation_id"] != cid:
            continue
        if e["event_type"] == "QuantumStarFlareupEnded":
            break  # the round started after this
        if e["event_type"] != "QuantumStarFlareupRushed":
            continue
        who = next((p for p in e.get("players") or [] if p.get("role") == "Player"), None)
        key = who["player_id"] if who else "?"
        blank = {"player_id": who and who["player_id"], "name": who["name"] if who else "Someone"}
        r = out.setdefault(key, {**blank, "hours": 0, "crystals": 0, "times": 0})
        d = e.get("details") or {}
        r["hours"] += int(d.get("Hours") or 0)
        r["crystals"] += int(d.get("CrystalsSpent") or 0)
        r["times"] += 1
    return sorted(out.values(), key=lambda r: (-r["hours"], -r["crystals"], r["name"]))


def _qs_corp(
    s: dict[str, Any],
    names: dict[str, str],
    art: dict[str, str],
    known: set[str],
    events: list[dict[str, Any]],
) -> dict[str, Any]:
    cid = s["corporation_id"]
    members = sorted(s.get("gate_members") or [], key=lambda m: search.fold(m["name"]) or m["name"])
    ended = next(
        (e for e in events if e["corporation_id"] == cid and e["event_type"] == "QuantumStarFlareupEnded"),
        None,
    )
    if ended and ended["at"] > s.get("updated", ""):  # a flare-up ended since the last schedule post
        s = {
            **s,
            "in_flareup": False,
            "current_flareup_end": None,
            "next_flareup_start": ended.get("next_flareup_start") or s.get("next_flareup_start"),
        }
    return {
        **s,
        "last_flareup": {
            "ended": (ended.get("details") or {}).get("FlareupEnd") or ended["at"],
            "hydrogen": ended.get("hydrogen") or [],
            "bases_left": (ended.get("details") or {}).get("BasesNotDestroyed") or [],
        }
        if ended
        else None,
        "name": names.get(cid) or cid[:8],
        "art": art.get(cid),
        "gate_members": [{**m, "known": m["player_id"] in known} for m in members],
        "rushes": round_rushes(events, cid),
    }


def quantum_stars(store: Any) -> dict[str, Any]:
    """Each corp's Quantum Star status (ours first, in order) and recent activity."""
    names, art = _corp_names(store), _ws_art()
    states = {s["corporation_id"]: quantum.effective(s, now_utc()) for s in store.quantum_star_states()}
    known = {p["player_id"] for p in searchable_players(store)}
    order = [c for c in featured_ids() if c in states] + sorted(c for c in states if c not in featured_ids())
    events = [
        {**e, "corporation_name": names.get(e["corporation_id"]) or e.get("corporation_name")}
        for e in store.quantum_star_events(500)
    ]
    corps = [
        {
            **_qs_corp(states[cid], names, art, known, events),
            "flareups": flareup_list(events, cid, states[cid]),
        }
        for cid in order
    ]
    return {"corps": corps, "events": [shown(e) for e in events[:100]]}


def shown(e: dict[str, Any]) -> dict[str, Any]:
    """A Quantum Star post for an activity list: without the gate counts every artifact post
    carries (every gate in the star), which only the bot uses."""
    d = e.get("details") or {}
    return {**e, "details": {k: v for k, v in d.items() if k != "Gates"}} if "Gates" in d else e


def flareup_list(
    events: list[dict[str, Any]], cid: str, state: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """A corp's flare-ups for its card: the summary, without the posts and members behind them."""
    return [
        {k: v for k, v in f.items() if k not in ("during", "rushes", "members")}
        | {"artifacts": len(f["during"])}
        for f in quantum.flareups(events, cid, now_utc(), state)
    ][:20]


def corp_quantum_star(store: Any, cid: str) -> dict[str, Any] | None:
    """The corp page's Quantum Star section: its status, this round's rushes, its activity."""
    state = next((s for s in store.quantum_star_states() if s["corporation_id"] == cid), None)
    state = quantum.effective(state, now_utc()) if state else None
    names = _corp_names(store)
    events = [
        {**e, "corporation_name": names.get(cid) or e.get("corporation_name")}
        for e in store.quantum_star_events(500)
        if e["corporation_id"] == cid
    ]
    if state is None and not events:
        return None
    known = {p["player_id"] for p in searchable_players(store)}
    status = _qs_corp(state, names, _ws_art(), known, events) if state else None
    return {
        "status": status,
        "events": [shown(e) for e in events[:30]],
        "flareups": flareup_list(events, cid, state),
    }


def with_opponent_records(
    store: Any, live: list[dict[str, Any]], ws_rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """In-progress White Stars with the opponent's record and ours against them."""
    out = []
    for w in live:
        opp = w.get("opponent") or {}
        oid, oname = opp.get("corporation_id"), name_key(opp.get("name") or "")
        theirs = store.get_corp(oid) if oid else None
        met = [
            r
            for r in ws_rows
            if (oid and r.get("opponent_id") == oid) or name_key(r.get("opponent_name") or "") == oname
        ]
        h2h = {k: sum(1 for r in met if r["result"] == k) for k in ("win", "loss", "draw")}
        out.append(
            {
                **w,
                "opponent_record": (theirs or {}).get("white_star_record"),
                "opponent_record_source": (theirs or {}).get("white_star_source"),
                "head_to_head": h2h,
            }
        )
    return out


def overview(store: Any) -> dict[str, Any]:
    """The home page: our corps' White Star and Red Star headlines, teams and monthly Red Stars."""
    art = _ws_art()
    corps = []
    all_ws: list[dict[str, Any]] = []
    for cid in featured_ids():
        corp = store.get_corp(cid)
        if corp is None:
            continue
        ws = corp_white_stars_with_teams(store, cid)
        all_ws += ws
        rs = store.corp_red_star_stats(cid) or {}
        corps.append(
            {
                "corporation_id": cid,
                "name": corp["name"],
                "level": corp.get("level"),
                "art": art.get(cid),
                "white_stars": _ws_highlights(ws),
                "teams": ws_teams.team_records(cid, ws),
                "recent": [m["result"] for m in ws[:10]],
                "red_stars": {k: rs.get(k) for k in ("runs", "dark", "event_points", "best", "by_month")},
                # What's happening now: White Stars in progress, and the Quantum Star's flare-up.
                "live_whitestars": _public_ws(active_white_stars_for(store, cid)),
                "quantum_star": (corp_quantum_star(store, cid) or {}).get("status"),
            }
        )
    names = _corp_names(store)
    merged = _merged_events(store, names)
    places = [
        {
            "season": ev["season"],
            "event": ev["event"],
            "corporation_id": r["corporation_id"],
            "place": r["place"],
        }
        for ev in (_event_view(e, rows) for e, rows in merged.items())
        for r in ev["corps"]
        if r.get("place") and r["corporation_id"] in featured_ids()
    ]
    best_place = min(places, key=lambda p: (p["place"], p["event"]), default=None)
    return {
        "corps": corps,
        "best_event_place": best_place,
        "top10_finishes": sum(1 for p in places if p["place"] <= 10),
        "members": _member_highlights(store, all_ws, sorted(merged)),
    }


def red_star_event(store: Any, event: str) -> tuple[int, Any]:
    names = _corp_names(store)
    rows = _merged_events(store, names).get(event)
    if not rows:
        return 404, {"message": "no Red Star Event on that date"}
    players = [
        {**p, "corporation_name": names.get(p["corporation_id"] or "")}
        for p in store.red_star_event_players(event, 200)
    ]
    return 200, {**_event_view(event, rows), "players": players}


def members(store: Any) -> dict[str, Any]:
    """The Members tab: our corps' current members, plus everyone who scored for one of our
    corps in a Red Star Event, with their points in each event (season)."""
    names = _corp_names(store)
    ids = featured_ids() or sorted(names, key=lambda c: names[c].casefold())
    players: dict[str, dict[str, Any]] = {}
    for cid in ids:
        for m in store.corp_members(cid):
            players[m["player_id"]] = {
                "player_id": m["player_id"],
                "name": m["name"],
                "corporation_id": cid,
                "corporation_name": names.get(cid),
                "red_stars": m.get("total_runs", 0),
                "last_red_star": m.get("last_run_at"),
                "solo_red_stars": m.get("solo_runs", 0),
                "shared_red_stars": m.get("shared_runs", 0),
                "member": False,
                "rse": {},
            }
    # Who is in our corps now: the game's gate-member roster (or the recently seen), as the
    # bot's /inactive and /unlinked use; everyone else here is a past member or RSE scorer.
    from ..commands import current_members

    for m in current_members(store, now_utc()):
        cid = m["corp_id"]
        row = players.setdefault(
            m["player_id"],
            {
                "player_id": m["player_id"], "name": m["name"], "red_stars": m.get("total_runs", 0),
                "last_red_star": m.get("last_run_at"), "solo_red_stars": m.get("solo_runs", 0),
                "shared_red_stars": m.get("shared_runs", 0), "rse": {},
            },
        )  # fmt: skip
        row.update(member=True, corporation_id=cid, corporation_name=names.get(cid))
    events = sorted(_merged_events(store, names), reverse=True)
    covers: dict[str, int] = {}  # event -> first season its imported player rows cover
    for ev in events:
        for p in store.red_star_event_players(ev, 1000):
            key = p["player_id"] or f"name:{p['name']}"
            entry = players.setdefault(
                key,
                {
                    "player_id": p["player_id"],
                    "name": p["name"],
                    "corporation_id": p["corporation_id"],
                    "corporation_name": names.get(p["corporation_id"] or ""),
                    "red_stars": None,
                    "last_red_star": None,
                    "member": False,
                    "rse": {},
                },
            )
            entry["rse"][ev] = {
                "points": p["points"],
                "runs": p["runs"],
                "corporation_name": names.get(p["corporation_id"] or ""),
            }
            if p["covers_from"] is not None:
                covers[ev] = p["covers_from"]
    seasons = [
        {
            "event": ev,
            "season": rse_season(ev),
            "ends": (date.fromisoformat(ev) + timedelta(days=1)).isoformat(),
            "players_from_season": covers.get(ev),  # player points here also cover earlier seasons
            "players_in": next(  # this season's player points are recorded with a later one
                (e for e, first in covers.items() if e > ev and (rse_season(ev) or 0) >= first), None
            ),
        }
        for ev in events
    ]
    records = store.players_white_star_records([p["player_id"] for p in players.values() if p["player_id"]])
    linked = store.linked_player_ids()  # only whether a player is linked: never who they are on Discord
    for p in players.values():
        p["white_stars"] = records.get(p["player_id"] or "")
        p["discord_linked"] = bool(p["player_id"]) and p["player_id"] in linked
    return {
        "corporations": [{"corporation_id": c, "name": names.get(c)} for c in ids if c in names],
        "seasons": seasons,
        "players": sorted(players.values(), key=lambda p: (p["name"] or "").casefold()),
    }


def route(path: str, qs: dict[str, str], store: Any) -> tuple[int, Any]:
    """Every response calls our corps by their display names (see corp_names)."""
    status, body = _route(path, qs, store)
    by_id = corp_names.display_names()
    if by_id:
        body = corp_names.display(body, by_id, corp_names.known_names(store))
    return status, body


def _route(path: str, qs: dict[str, str], store: Any) -> tuple[int, Any]:
    for pattern, name in _ROUTES:
        m = pattern.match(path)
        if not m:
            continue
        if name == "corps":
            return 200, {"corporations": corp_names.ordered(store.list_corps(), featured_ids())}
        if name == "lore":  # the History and Charter pages, as read from their Discord channels
            saved = store.ws_boards(lore.KEY + m.group(1)) or {}
            return 200, {
                "page": m.group(1),
                "updated": saved.get("at"),
                "entries": lore.entries(m.group(1), saved.get("posts") or []),
            }
        if name == "corp_whitestars":
            rows = corp_white_stars_with_teams(store, m.group(1))
            return 200, {"whitestars": _public_ws(rows[: _limit(qs, 1000, 2000)])}
        if name == "corp":
            cid = m.group(1)
            corp = store.get_corp(cid)
            if corp is None:
                return 404, {"message": "corporation not found"}
            ws_rows = corp_white_stars_with_teams(store, cid)
            return 200, {
                "corporation": corp,
                "art": _ws_art().get(cid),
                "red_stars": store.corp_red_star_stats(cid),
                "members": store.corp_members(cid) if corp.get("tracked") else [],
                "runs": store.corp_runs(cid, _limit(qs, 50, 200)),
                "whitestars": _public_ws(ws_rows[:25]),
                "teams": ws_teams.team_records(cid, ws_rows),
                "live_whitestars": with_opponent_records(store, active_white_stars_for(store, cid), ws_rows),
                "progression": store.corp_progression(cid, 30),
                "quantum_star": corp_quantum_star(store, cid),
            }
        if name == "player":
            p = store.get_player(m.group(1))
            if not p:
                return 404, {"message": "player not found"}
            names = _corp_names(store)
            rse = [
                {**e, "corporation_name": names.get(e["corporation_id"] or "")}
                for e in store.player_red_star_events(m.group(1))
            ]
            acts = store.white_star_activity(5000)
            return 200, {
                "player": {**p, "corporation_name": names.get(p["corporation_id"])},
                "red_star_events": rse,
                "white_stars": store.player_white_stars(m.group(1)),
                "ws_modules": ws_activity.module_usage(acts, m.group(1)),
                "ws_combat": ws_match.combat_totals(acts).get(m.group(1)),
                "quantum": quantum.player_history(
                    store.quantum_star_events(2000), m.group(1), store.quantum_star_states(), now_utc()
                ),
            }
        if name == "player_search":
            q = qs.get("name", "")[:64]
            return (
                (200, {"players": player_search(store, q)})
                if q.strip()
                else (400, {"message": "name required"})
            )
        if name == "whitestars":
            return 200, {"whitestars": store.recent_white_stars(_limit(qs, 50, 200))}
        if name == "featured":
            return 200, {"featured": featured(store, featured_ids())}
        if name == "whitestars_active":
            return 200, {"whitestars": all_active_white_stars(store, _limit(qs, 100, 500))}
        if name == "redstars":
            return 200, red_stars(store)
        if name == "redstar_event":
            return red_star_event(store, m.group(1))
        if name == "members":
            return 200, members(store)
        if name == "overview":
            return 200, overview(store)
        if name == "quantumstars":
            return 200, quantum_stars(store)
        if name == "qs_members":
            return 200, qs_member_stats(store)
        if name == "ws_members":
            return 200, ws_member_stats(store)
        if name == "qs_flareup":
            cid, fid = m.group(1), m.group(2)
            state = next((s for s in store.quantum_star_states() if s["corporation_id"] == cid), None)
            all_f = quantum.flareups(store.quantum_star_events(2000), cid, now_utc(), state)
            f = next((x for x in all_f if x["id"] == fid), None)
            if not f:
                return 404, {"message": "flare-up not found"}
            return 200, {"flareup": f, "corporation_name": _corp_names(store).get(cid)}
        if name == "ws_match":
            wid, cid = m.group(1), m.group(2)
            match = store.channel_white_star(wid, cid)
            if not match:
                return 404, {"message": "White Star not found"}
            posts = [
                e
                for e in store.white_star_activity(5000)
                if e.get("white_star_id") == wid and e["corporation_id"] == cid
            ]
            a_name, b_name = ws_teams.team_names(cid)
            team = {"A": a_name, "B": b_name}.get(str(match.get("team")))
            out = {"match": ws_match.match_view(match, posts, team), "activity": posts[:300], "live": None}
            state = store.ws_boards(ws_ops.STATE_PREFIX + wid)
            if state and state.get("corporation_id") == cid and state.get("status") == "running":
                try:  # a followed White Star still running: where it stands right now
                    letter = str(match.get("team") or "")
                    out["live"] = scoreboard.live_view(store, state, letter, team or "", now_utc())
                except Exception:
                    runtime.log.exception("live White Star view unavailable")
            return 200, out
        if name == "ws_activity":
            return 200, {"activity": store.white_star_activity(_limit(qs, 100, 500))}
    return 404, {"message": "not found"}


RSE_TEXT = re.compile(r"^/api/rse/(\d{1,3})\.txt$")


def rse_text(store: Any, season: int, now: datetime) -> str | None:
    """A season's Red Star Event standings as text (the Discord scoreboard's download)."""
    current = rse_board.season_on(now.date())
    if not 28 <= season <= current:
        return None
    labels = {c["corporation_id"]: c["name"] for c in store.list_corps()}
    labels.update(corp_names.display_names())
    rows = store.red_star_event_players(rse_event_for_season(season), 2000)
    return rse_board.text_table(season, rows, labels, final=season < current, now=now)


def handler(event: dict[str, Any], _ctx: Any) -> dict[str, Any]:
    method = event.get("requestContext", {}).get("http", {}).get("method", "GET")
    if method != "GET":
        return runtime.respond(405, {"message": "method not allowed"})
    path = event.get("rawPath", "")
    if len(path) > 200:
        return runtime.respond(414, {"message": "uri too long"})
    text = RSE_TEXT.match(path)
    if text:
        try:
            body_text = rse_text(runtime.store(), int(text.group(1)), datetime.now(UTC))
        except Exception:
            runtime.log.exception("api failed")
            return runtime.respond(500, {"message": "internal error"})
        if body_text is None:
            return runtime.respond(404, {"message": "no such season"})
        resp = runtime.respond(200, None, cache_s=60)
        resp["headers"].update(
            {
                "content-type": "text/plain; charset=utf-8",
                "content-disposition": f'inline; filename="rse-season-{text.group(1)}.txt"',
            }
        )
        resp["body"] = body_text
        return resp
    try:
        status, body = route(path, event.get("queryStringParameters") or {}, runtime.store())
    except Exception:
        runtime.log.exception("api failed")
        return runtime.respond(500, {"message": "internal error"})
    return runtime.respond(status, body, cache_s=CACHE_S if status == 200 else 10)


__all__ = ["HEX64", "handler", "route"]
