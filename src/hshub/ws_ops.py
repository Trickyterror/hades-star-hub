"""White Star match threads (e.g. Titans' Kronos): when the game posts that our team's White
Star has started, the bot gives its members a role, opens a thread, posts their key modules,
then follows the match there: ships destroyed (and when they can return, 18 hours later),
every score for either side, and the highlights at nova. A day after nova the role is removed.

This module decides what to send; it never calls Discord. Each post the channel reader stores
goes through on_post(), which updates the match's record and queues "ops" (some for later).
handlers/ws_ops.py sends due ops every minute and retries failures.
"""

from __future__ import annotations

import contextlib
import json
import re
from datetime import datetime, timedelta
from typing import Any

from . import settings
from .models import PayloadError, parse_ts
from .search import fold
from .store import name_key

RETURN_AFTER = timedelta(hours=18)  # a destroyed ship may come back after this
UNROLE_AFTER = timedelta(hours=24)  # members keep the role this long after nova
STATE_PREFIX = "wsop-"
SHIP_NAMES = {"Battleship": "battleship", "Transport": "transport", "Miner": "miner"}
# Module keys in the tsl.rocks tech data, and how the thread shows them (cargo bay separately).
MODULES = [
    ("chainray", "Chain Ray"),
    ("rocketlauncher", "Rocket Launcher"),
    ("leap", "Leap"),
    ("genesis", "Genesis"),
    ("enrich", "Enrich"),
    ("vengeance", "Vengeance"),
]
SHORT = {
    "chainray": "CR",
    "rocketlauncher": "RL",
    "leap": "LP",
    "genesis": "GN",
    "enrich": "EN",
    "vengeance": "VG",
}
MODULE_KEY = (
    "CR Chain Ray · RL Rocket Launcher · LP Leap · GN Genesis · EN Enrich · VG Vengeance · 📦 cargo slots"
)
# Cargo slots (game data, as published by the HadesSpace compendium): a transport's own by
# ship level 1-7, and the Cargo Bay module's extra slots by module level 1-15.
TRANSPORT_SLOTS = [1, 2, 3, 4, 6, 18, 60]
CARGO_BAY_SLOTS = [1, 2, 3, 4, 5, 6, 7, 9, 11, 13, 16, 18, 22, 26, 40]


def cargo_text(cargo_bay: int, transport_level: int | None) -> str:
    """A member's transport cargo: its own slots plus the Cargo Bay's, when the level is known."""
    extra = CARGO_BAY_SLOTS[cargo_bay - 1] if 1 <= cargo_bay <= len(CARGO_BAY_SLOTS) else 0
    if transport_level and 1 <= transport_level <= len(TRANSPORT_SLOTS):
        own = TRANSPORT_SLOTS[transport_level - 1]
        return f"Cargo **{own + extra}** slots (TS{transport_level} {own} + Cargo Bay {cargo_bay} {extra})"
    if cargo_bay:
        return f"Cargo Bay {cargo_bay} (+{extra} slots; transport level not seen yet)"
    return "no Cargo Bay"


def emoji_icons(emojis: list[dict[str, Any]]) -> dict[str, str]:
    """The server's own custom emoji for each module, by name: one whose name ends with the
    module's (case, spaces and underscores ignored), e.g. miner_05_Genesis for Genesis.
    Returns module key -> "<:name:id>"."""
    out: dict[str, str] = {}
    names = {k: (k,) for k, _l in MODULES} | {"cargobay": ("cargobay", "cargobayextension")}
    for key, ends in names.items():
        for e in emojis:
            name, eid = str(e.get("name") or ""), str(e.get("id") or "")
            if eid.isdigit() and re.sub(r"[^a-z0-9]", "", name.lower()).endswith(ends):
                out[key] = f"<{'a' if e.get('animated') else ''}:{name}:{eid}>"
                break
    return out


def cargo_short(cargo_bay: int, transport_level: int | None, bay_icon: str = "") -> str:
    """The cargo, short: "📦31 (TS6+CB10)", "📦CB10" when the transport level isn't known yet."""
    cb = f"{bay_icon or 'CB'}{cargo_bay}"
    extra = CARGO_BAY_SLOTS[cargo_bay - 1] if 1 <= cargo_bay <= len(CARGO_BAY_SLOTS) else 0
    if transport_level and 1 <= transport_level <= len(TRANSPORT_SLOTS):
        own = TRANSPORT_SLOTS[transport_level - 1]
        return f"📦{own + extra} (TS{transport_level}" + (f"+{cb})" if cargo_bay else ")")
    return f"📦{cb}" if cargo_bay else ""


def module_key(icons: dict[str, str]) -> str:
    """The footer: the abbreviations still in use, and what 📦 and TS mean."""
    words = [f"{SHORT[k]} {label}" for k, label in MODULES if k not in icons]
    if "cargobay" not in icons:
        words.append("CB Cargo Bay")
    return " · ".join([*words, "📦 cargo slots", "TS transport level"])


def transport_levels(activity: list[dict[str, Any]]) -> dict[str, int]:
    """Each player's latest transport level, from live White Star posts (newest first) about
    their transport being destroyed or warping out."""
    out: dict[str, int] = {}
    for e in activity:
        d = e.get("details") or {}
        if d.get("ShipType") != "Transport" or not isinstance(d.get("ShipLevel"), int):
            continue
        for p in e.get("players") or []:
            if p.get("role") == "Player":
                out.setdefault(p["player_id"], d["ShipLevel"])
    return out


def configs() -> list[dict[str, Any]]:
    """Which teams get threads: [{"corp", "slot" (0 = WS1), "name", "role", "channel"}]."""
    try:
        raw = json.loads(settings.get("WS_THREADS", "[]"))
    except ValueError:
        return []
    keys = ("corp", "slot", "name", "role", "channel")
    return (
        [c for c in raw if isinstance(c, dict) and all(k in c for k in keys)] if isinstance(raw, list) else []
    )


def ts(dt: datetime) -> int:
    return int(dt.timestamp())


def _corp_id(raw: dict[str, Any]) -> str | None:
    c = raw.get("Corporation")
    return c.get("CorporationID") if isinstance(c, dict) else None


def _player(raw: dict[str, Any]) -> tuple[str, str]:
    p: dict[str, Any] = raw["Player"] if isinstance(raw.get("Player"), dict) else {}
    return str(p.get("PlayerID") or ""), str(p.get("PlayerName") or "(no name)")[:64]


def on_post(store: Any, raw: dict[str, Any]) -> int:
    """Update a followed match from one new post and queue what to send. Returns ops queued."""
    etype, cid, wid = raw.get("EventType"), _corp_id(raw), raw.get("WhiteStarID")
    if not isinstance(wid, str) or cid is None:
        return 0
    when = parse_ts(raw.get("Timestamp"))
    if etype == "WhiteStarStarted":
        cfg = next((c for c in configs() if c["corp"] == cid and c["slot"] == raw.get("Slot")), None)
        if cfg is None or store.ws_boards(STATE_PREFIX + wid) is not None:
            return 0
        opp: dict[str, Any] = raw["Opponent"] if isinstance(raw.get("Opponent"), dict) else {}
        start = parse_ts(raw.get("StartTime") or raw.get("Timestamp"))
        end = parse_ts(raw["ScheduledEndTime"]) if raw.get("ScheduledEndTime") else start + timedelta(days=5)
        state = {
            "white_star_id": wid,
            "corporation_id": cid,
            "team": cfg["name"],
            "role": cfg["role"],
            "channel": cfg["channel"],
            "opponent": str(opp.get("CorporationName") or "the enemy")[:60],
            "opponent_id": str(opp.get("CorporationID") or ""),
            "started_at": start.isoformat(),
            "ends_at": end.isoformat(),
            "players": [
                {"player_id": p.get("PlayerID"), "name": p.get("PlayerName")}
                for p in raw.get("OurParticipants") or []
                if isinstance(p, dict) and p.get("PlayerID")
            ],
            "score": [0, 0],
            "relics": [0, 0],
            "kills": {},  # enemy player -> times we destroyed their ship
            "losses": {},  # our player -> ships lost
            "warps": 0,
            "status": "running",
            "thread": None,
            "role_members": [],
        }
        store.ws_save_boards(STATE_PREFIX + wid, state)
        store.ops_enqueue(when.isoformat(), "start", {"wid": wid})
        begun = start + BATTLE_AFTER  # the prep is over: the battle is on
        store.ops_enqueue(
            begun.isoformat(), "say", {"wid": wid, "text": BEGUN, "ping": True, "only_running": True}
        )
        store.ops_enqueue(begun.isoformat(), "ships", {"wid": wid})  # anyone short a ship?
        return 1
    state = store.ws_boards(STATE_PREFIX + wid)
    if state is None or state["corporation_id"] != cid:  # not followed, or the enemy's copy
        return 0
    queued: int = 0
    if etype == "WhiteStarShipDestroyed":
        _pid, name = _player(raw)
        our_ship = bool(raw.get("IsOurShip"))
        ship = SHIP_NAMES.get(str(raw.get("ShipType")), str(raw.get("ShipType") or "ship").lower())
        level = raw.get("ShipLevel")
        what = f"{ship}" + (f" (L{level})" if isinstance(level, int) else "")
        back = when + RETURN_AFTER
        with contextlib.suppress(ValueError, PayloadError):  # the game's own return time, if posted
            back = parse_ts(raw["ReturnTime"]) if raw.get("ReturnTime") else back
        killer: dict[str, Any] = raw["LastDamagedBy"] if isinstance(raw.get("LastDamagedBy"), dict) else {}
        by = str(killer.get("PlayerName") or "")[:64]
        ends = state.get("ends_at")
        gone = bool(ends) and back >= datetime.fromisoformat(ends)  # it can't come back before the match ends
        side = "losses" if our_ship else "kills"
        state[side][name] = state[side].get(name, 0) + 1
        if by and not our_ship:  # one of ours got the kill
            state.setdefault("killers", {})[by] = state.get("killers", {}).get(by, 0) + 1
        if our_ship:
            hit = f" by enemy **{by}**" if by else ""
            text = f"💥 **{name}**'s {what} was destroyed{hit}. " + (
                "It's out for the rest of the match."
                if gone
                else f"It can return <t:{ts(back)}:R> (<t:{ts(back)}:t>)."
            )
            later = f"✅ **{name}**'s {ship} is ready to come back in."
        else:
            hit = (
                f"**{by}** destroyed enemy **{name}**'s {what}!"
                if by
                else f"Enemy **{name}**'s {what} destroyed!"
            )
            text = f"🎯 {hit} " + (
                "It's out for the rest of the match."
                if gone
                else f"They can bring it back <t:{ts(back)}:R> (<t:{ts(back)}:t>)."
            )
            later = f"⚠️ Enemy **{name}**'s {ship} can come back in now."
        store.ops_enqueue(when.isoformat(), "say", {"wid": wid, "text": text})
        queued = 1
        if not gone:
            store.ops_enqueue(back.isoformat(), "say", {"wid": wid, "text": later, "only_running": True})
            queued = 2
    elif etype == "WhiteStarShipWarpedOut":
        state["warps"] += 1
    elif etype == "WhiteStarRelicDelivered":
        ours, theirs = int(raw.get("OurScore") or 0), int(raw.get("OpponentScore") or 0)
        rel = [int(raw.get("OurRelicsDelivered") or 0), int(raw.get("OpponentRelicsDelivered") or 0)]
        old = state["score"]
        score = f"**{max(ours, old[0])}–{max(theirs, old[1])}**"
        if ours > old[0]:  # sent a little later, to credit the transport that warped out with it
            store.ops_enqueue(
                (when + CREDIT_WAIT).isoformat(),
                "say",
                {
                    "wid": wid,
                    "text": f"🎉 We scored! Great work, team: {score}.",
                    "credit": {"at": when.isoformat(), "points": ours - old[0], "score": score},
                },
            )
            queued += 1
        if theirs > old[1]:
            text = f"🚨 {state['opponent']} put points on the board: {score}. Stay sharp!"
            store.ops_enqueue(when.isoformat(), "say", {"wid": wid, "text": text})
            queued += 1
        state["score"] = [max(ours, old[0]), max(theirs, old[1])]
        state["relics"] = [max(rel[0], state["relics"][0]), max(rel[1], state["relics"][1])]
    elif etype == "WhiteStarEnded":
        state["status"] = "ended"
        state["result"] = raw.get("Result")
        state["score"] = [int(raw.get("OurScore") or 0), int(raw.get("OpponentScore") or 0)]
        store.ops_enqueue(when.isoformat(), "nova", {"wid": wid})
        store.ops_enqueue((when + UNROLE_AFTER).isoformat(), "unrole", {"wid": wid})
        queued = 2
    store.ws_save_boards(STATE_PREFIX + wid, state)
    return queued


# ---- Message content (used by the sender) ---------------------------------------------------


CREDIT_WAIT = timedelta(minutes=2)  # the transport's warp-out post can come in just after the score's


def credit_text(credit: dict[str, Any], credits: list[dict[str, Any]]) -> str | None:
    """Our score post naming the transport that delivered: the one that warped out with that
    relic delivery (ws_match.relic_credits). None when no transport warped out with it."""

    def t(v: str) -> datetime:
        return datetime.strptime(v[:19], "%Y-%m-%dT%H:%M:%S")

    at = t(credit["at"])
    hit = next((c for c in credits if c["player"] and abs((t(c["at"]) - at).total_seconds()) <= 2), None)
    if hit is None:
        return None
    pts = int(credit.get("points") or hit["points"] or 0)
    plus = f" for **+{pts}**" if pts else ""
    who = hit["player"]["name"]
    return f"🎉 We scored! **{who}**'s transport delivered{plus}. Great work, team: {credit['score']}."


BATTLE_AFTER = timedelta(hours=12)  # a White Star's battle begins 12 hours after its start
BEGUN = "⚔️ The White Star has officially begun! Good luck, Titans! 🌌"


SUPPORT = {"Transport", "Miner"}


def missing_ships(
    state: dict[str, Any], matches: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], int, int] | None:
    """Who's short when the prep ends: each roster member without a battleship or without a
    support ship (transport or miner), from the live feed's copy of this match (found by its
    start). Returns (rows: player, no_battleship, no_support), battleships in, support ships in;
    None when the feed hasn't shown the match."""
    start = datetime.fromisoformat(state["started_at"])
    match = next(
        (m for m in matches if abs((datetime.fromisoformat(m["start"]) - start).total_seconds()) <= 600), None
    )
    if match is None:
        return None
    ships = match["players"]
    rows, bs, sup = [], 0, 0
    for p in state["players"]:
        kinds = set(ships.get(p["player_id"], []))
        has_bs, has_sup = "Battleship" in kinds, bool(kinds & SUPPORT)
        bs, sup = bs + has_bs, sup + has_sup
        if not (has_bs and has_sup):
            rows.append({"player": p, "no_battleship": not has_bs, "no_support": not has_sup})
    return rows, bs, sup


def ships_text(
    rows: list[dict[str, Any]], bs: int, sup: int, total: int, links: dict[str, str | None]
) -> str:
    """The prep-is-over warning: the counts, then each member and what they're missing."""
    lines = [
        f"⚠️ Prep is over and we're short: **{bs}/{total}** battleships · **{sup}/{total}** support ships."
    ]
    for r in rows:
        p = r["player"]
        who = f"<@{links[p['player_id']]}>" if links.get(p["player_id"]) else f"**{p['name']}**"
        gaps = [
            x for x, gone in (("battleship", r["no_battleship"]), ("support ship", r["no_support"])) if gone
        ]
        lines.append(f"• {who} – no {' or '.join(gaps)}")
    return "\n".join(lines)


def thread_name(number: int, state: dict[str, Any]) -> str:
    day = datetime.fromisoformat(state["started_at"]) + timedelta(hours=-7)  # Arizona
    return f"WS#{number} {state['team']} vs {state['opponent']} {day:%b} {day.day}, {day.year}"[:100]


def tech_for(player_name: str, discord_id: str | None, tech: list[dict[str, Any]]) -> dict[str, Any] | None:
    """A member's tech record: the one whose in-game name matches, else their only record."""
    key = fold(player_name)
    by_name = [t for t in tech if key and fold(str(t.get("alt") or "")) == key]
    mine = [t for t in by_name if t.get("userId") == discord_id] or by_name
    if mine:
        return mine[0]
    own = [t for t in tech if discord_id and t.get("userId") == discord_id]
    return own[0] if len(own) == 1 else None


def has_tech(t: dict[str, Any] | None) -> bool:
    keys = [k for k, _ in MODULES] + ["cargobay"]
    return bool(t) and any(int(t.get(k) or 0) > 0 for k in keys)  # type: ignore[union-attr]


def tech_lines(
    state: dict[str, Any],
    links: dict[str, str | None],
    tech: list[dict[str, Any]],
    transports: dict[str, int] | None = None,
    icons: dict[str, str] | None = None,
) -> tuple[str, list[str]]:
    """Each member's key modules and cargo; and the Discord ids of linked members with no tech
    entered. `transports`: player id -> transport level, where seen."""
    lines, missing = [], []
    for p in state["players"]:
        uid = links.get(p["player_id"])
        t = tech_for(p["name"], uid, tech)
        if not has_tech(t) or t is None:
            lines.append(f"**{p['name']}** – no tech")
            if uid:
                missing.append(uid)
            continue
        ic = icons or {}
        mods = " ".join(
            f"{ic.get(k) or SHORT[k]}{int(t.get(k) or 0)}" for k, _l in MODULES if int(t.get(k) or 0) > 0
        )
        cargo = cargo_short(
            int(t.get("cargobay") or 0), (transports or {}).get(p["player_id"]), ic.get("cargobay", "")
        )
        lines.append(" · ".join(x for x in (f"**{p['name']}** {mods}".rstrip(), cargo) if x))
    return "\n".join(lines), missing


def _tally(rows: list[dict[str, Any]]) -> str:
    n = {k: sum(1 for r in rows if r.get("result") == k) for k in ("win", "loss", "draw")}
    words = [f"**{n['win']}** {'win' if n['win'] == 1 else 'wins'}",
             f"**{n['loss']}** {'loss' if n['loss'] == 1 else 'losses'}"]  # fmt: skip
    if n["draw"]:
        words.append(f"**{n['draw']}** {'draw' if n['draw'] == 1 else 'draws'}")
    return " · ".join(words)


def opponent_lines(
    state: dict[str, Any], theirs: list[dict[str, Any]], ours: list[dict[str, Any]]
) -> list[str]:
    """The opponent's White Star record (their finished matches the game has published) and
    their record against us. theirs: the opponent's matches; ours: our corp's."""
    opp, oid, key = state["opponent"], state.get("opponent_id") or "", name_key(state["opponent"])
    done = [r for r in theirs if r.get("result") and r.get("match_id") != state["white_star_id"]]
    lines = []
    if done:
        lines.append(f"📊 **{opp}'s White Star record:** {_tally(done)} (last {len(done)} we've seen)")
    else:
        lines.append(f"📊 No White Star record for **{opp}** yet.")
    met = [
        r
        for r in ours
        if r.get("result")
        and r.get("match_id") != state["white_star_id"]
        and ((oid and r.get("opponent_id") == oid) or name_key(r.get("opponent_name") or "") == key)
    ]
    # our wins are their losses: say it from our side
    lines.append(f"⚔️ **Us vs {opp}:** {_tally(met)}" if met else f"⚔️ First time we meet **{opp}**.")
    return lines


def welcome(state: dict[str, Any]) -> str:
    end = ts(datetime.fromisoformat(state["ends_at"]))
    return (
        f"<@&{state['role']}> Welcome team! Our White Star against **{state['opponent']}** has started. "
        f"A battle plan will be posted soon. Nova <t:{end}:R> (<t:{end}:f>)."
    )


def _nth(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _run_of(rows: list[dict[str, Any]], result: str) -> int:
    """How many of the newest rows in a row have this result."""
    n = 0
    for r in rows:
        if r.get("result") != result:
            break
        n += 1
    return n


RESULT_WORD = {"win": ("win", "wins"), "loss": ("loss", "losses"), "draw": ("draw", "draws")}


def result_lines(
    state: dict[str, Any], match: dict[str, Any] | None, history: list[dict[str, Any]]
) -> list[str]:
    """The closing post's head: the result and margin, our record against this corp, and the
    team's current run. `history`: the corp's finished White Stars, this one included."""
    ours, theirs = state["score"]
    team, opp = state.get("team") or "We", state["opponent"]
    gap = abs(ours - theirs)
    by = f" (by {gap})" if gap else ""
    if ours > theirs:
        head, result = f"🏆 **{team}** beat **{opp}** **{ours}–{theirs}**{by}!", "win"
    elif ours < theirs:
        head, result = f"**{team}** lost to **{opp}** **{ours}–{theirs}**{by}.", "loss"
    else:
        head, result = f"**{team}** drew with **{opp}** **{ours}–{theirs}**.", "draw"
    lines = [f"🌟 **Nova!** {head}"]
    rows = sorted(history, key=lambda r: (r.get("ended_at") or "", r.get("match_id") or ""), reverse=True)
    wid = state["white_star_id"]
    if not any(r.get("match_id") == wid for r in rows):  # not recorded yet: count it in
        rows.insert(0, {"match_id": wid, "result": result, "team": (match or {}).get("team"),
                        "opponent_id": (match or {}).get("opponent_id"), "opponent_name": opp})  # fmt: skip
    opp_id = (match or {}).get("opponent_id")
    same = name_key(opp)
    met = [
        r
        for r in rows
        if (opp_id and r.get("opponent_id") == opp_id) or name_key(r.get("opponent_name") or "") == same
    ]
    if len(met) <= 1:
        lines.append(f"📊 First time we've met **{opp}**.")
    else:
        w = sum(r["result"] == "win" for r in met)
        lo = sum(r["result"] == "loss" for r in met)
        d = sum(r["result"] == "draw" for r in met)
        run = _run_of(met, result)
        streak = f" · our {_nth(run)} {RESULT_WORD[result][0]} in a row against them" if run >= 2 else ""
        lines.append(f"📊 Against **{opp}**: {w}–{lo}–{d} all time (won–lost–drawn){streak}.")
    letter = (match or {}).get("team")
    if letter:
        mine = [r for r in rows if r.get("team") == letter]
        run = _run_of(mine, result)
        if run >= 2:
            lines.append(f"🔥 {team}'s run: {run} {RESULT_WORD[result][1]} in a row.")
        w, lo, d = (sum(r.get("result") == x for r in mine) for x in ("win", "loss", "draw"))
        lines.append(f"📈 {team}'s record now: **{w}–{lo}–{d}** (won–lost–drawn).")
    return lines


def highlights(
    state: dict[str, Any],
    head: list[str] | None = None,
    courier: dict[str, Any] | None = None,
    url: str | None = None,
) -> str:
    ours, theirs = state["score"]
    result = {"Win": "🏆 Victory", "Loss": "Defeat", "Draw": "Draw"}.get(str(state.get("result")), "Final")
    lines = [
        *(head or [f"🌟 **Nova!** {result} against **{state['opponent']}**: **{ours}–{theirs}**"]),
        f"📦 Relics delivered: us {state['relics'][0]} · them {state['relics'][1]}",
        f"🎯 Enemy ships destroyed: {sum(state['kills'].values())} · 💥 Ships we lost: "
        f"{sum(state['losses'].values())} · Warped out: {state['warps']}",
    ]
    if courier:
        n = courier["relics"]
        lines.append(
            f"🚚 Top courier: **{courier['name']}** "
            f"({n} relic{'s' if n != 1 else ''}, +{courier['points']} points)"
        )
    if state.get("killers"):
        top = sorted(state["killers"].items(), key=lambda kv: (-kv[1], kv[0].casefold()))[:3]
        medals = ("🥇", "🥈", "🥉")
        lines.append(
            "⚔️ Top guns: " + " · ".join(f"{medals[i]} **{n}** ({k})" for i, (n, k) in enumerate(top))
        )
    if state["kills"]:
        name, n = max(state["kills"].items(), key=lambda kv: (kv[1], kv[0]))
        lines.append(f"🔥 Most destroyed enemy: **{name}** ({n} time{'s' if n != 1 else ''})")
    if state["losses"]:
        name, n = max(state["losses"].items(), key=lambda kv: (kv[1], kv[0]))
        lines.append(f"🛡️ In the thick of it: **{name}** (lost {n} ship{'s' if n != 1 else ''})")
    if url:
        lines.append(f"📈 Full match stats: <{url}>")
    lines.append("Thanks everyone, great fight! The role comes off in 24 hours, and this thread is archived.")
    return "\n".join(lines)
