"""The Discord commands' answers: Titan-branded embeds built from the hub's data.

Every builder takes the store (and what the command was asked) and returns a message body
({"embeds", "components", ...}) ready to send. They don't talk to Discord; the interactions
handler answers quick ones directly and hands slow ones to the commands worker.
"""

from __future__ import annotations

import os
from datetime import UTC, date, datetime, timedelta
from typing import Any

from . import (
    control,
    iceboost,
    qs_alerts,
    quantum,
    rse_board,
    search,
    settings,
    welcome,
    ws_activity,
    ws_match,
    ws_ops,
)
from .discord import esc
from .store import RSE_SEASON_28, name_key, rse_event_for_season

RED, GOLD, GREEN, BLUE, GREY = 0xD62830, 0xF0B232, 0x3BA55D, 0x5B8DEF, 0x6B7280
BRAND = "Titans Star Hub"
QUIET_DAYS, INACTIVE_DAYS = 7, 14
KILL_TYPES = ["Battleship", "Transport", "Miner", "Flagship"]


def site() -> str:
    return os.environ.get("SITE_URL", "").rstrip("/")


def embed(title: str, color: int = RED, description: str = "", url: str | None = None) -> dict[str, Any]:
    e: dict[str, Any] = {"title": title[:256], "color": color, "footer": {"text": BRAND}}
    if description:
        e["description"] = description[:4000]
    if url:
        e["url"] = url
    icon = welcome.asset_url("ws-brand.png")
    if icon:
        e["footer"]["icon_url"] = icon
    return e


def field(name: str, value: str, inline: bool = True) -> dict[str, Any]:
    return {"name": name[:256], "value": (value or "–")[:1024], "inline": inline}


def link_button(label: str, url: str | None) -> list[dict[str, Any]]:
    if not url or not url.startswith("https://"):
        return []
    return [{"type": 1, "components": [{"type": 2, "style": 5, "label": label[:80], "url": url}]}]


def reply(
    embeds: list[dict[str, Any]], url: str | None = None, label: str = "Open on the website"
) -> dict[str, Any]:
    return {"embeds": embeds[:10], "components": link_button(label, url), "allowed_mentions": {"parse": []}}


def text(content: str) -> dict[str, Any]:
    return {"content": content[:2000], "embeds": [], "components": [], "allowed_mentions": {"parse": []}}


def _t(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")[:32])
    except ValueError:
        return datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=UTC)


def when(s: str | None, style: str = "R") -> str:
    d = _t(s)
    return f"<t:{int(d.timestamp())}:{style}>" if d else "–"


def n(v: Any) -> str:
    return f"{int(v or 0):,}"


def featured() -> list[str]:
    return [c for c in settings.get("FEATURED_CORP_IDS", "").split(",") if c]


def corp_label(store: Any, cid: str | None) -> str:
    """The name the hub shows for a corp: our corps' display names (Titans o Terror)."""
    from .corp_names import display_names
    from .handlers.api import _corp_names

    if not cid:
        return "?"
    return display_names().get(cid) or _corp_names(store).get(cid, "?")


def corp_shown(store: Any, name: str, cid: str | None = None) -> str:
    """A corp name as the hub shows it: ours by display name, others as the game has them."""
    from .corp_names import display_names, known_names

    if cid and cid in display_names():
        return display_names()[cid]
    return known_names(store).get(name_key(name), name)


# ---------------------------------------------------------------- one player


def profile(store: Any, pid: str, activity: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """Everything a profile card shows about one player."""
    p = store.get_player(pid)
    if p is None:
        return None
    acts = activity if activity is not None else store.white_star_activity(5000)
    ws = store.player_white_stars(pid)
    combat = ws_match.combat_totals(acts).get(pid) or {"kills": 0, "kills_by": {}, "relics": 0, "lost": 0}
    season = rse_board.season_on(date.today())
    rows = sorted(
        store.red_star_event_players(rse_event_for_season(season), 2000), key=lambda r: -r["points"]
    )
    rank = next(
        (i for i, r in enumerate((r for r in rows if r["points"] > 0), 1) if r["player_id"] == pid), None
    )
    pts = next((r["points"] for r in rows if r["player_id"] == pid), 0)
    rush_h = picked = 0
    for e in store.quantum_star_events(2000):
        if any(x.get("player_id") == pid and x.get("role") == "Player" for x in e.get("players") or []):
            d = e.get("details") or {}
            if e["event_type"] == "QuantumStarFlareupRushed":
                rush_h += int(d.get("Hours") or 0)
            elif e["event_type"] == "QuantumStarArtifactPickedUp":
                picked += 1
    mods = ws_activity.module_usage(acts, pid)["modules"][:4]
    return {
        "player": p,
        "corp_name": corp_label(store, p.get("corporation_id")),
        "ws": ws,
        "combat": combat,
        "season": season,
        "rse_points": pts,
        "rse_rank": rank,
        "rush_hours": rush_h,
        "artifacts": picked,
        "modules": mods,
    }


def ws_line(rec: dict[str, int]) -> str:
    played = sum(rec.get(k, 0) for k in ("win", "loss", "draw"))
    if not played:
        return "No White Stars on record"
    pct = round(100 * rec.get("win", 0) / played)
    return f"**{rec.get('win', 0)}–{rec.get('loss', 0)}–{rec.get('draw', 0)}** ({pct}% won, {played} played)"


def profile_card(prof: dict[str, Any]) -> dict[str, Any]:
    p, c = prof["player"], prof["combat"]
    solo, shared = int(p.get("solo_runs") or 0), int(p.get("shared_runs") or 0)
    solo_txt = f" · {n(solo)} solo ({round(100 * solo / (solo + shared))}%)" if solo + shared else ""
    kills = " · ".join(f"{t} {c['kills_by'].get(t, 0)}" for t in KILL_TYPES if c["kills_by"].get(t))
    last_ws = prof["ws"]["matches"][0]["ended_at"] if prof["ws"]["matches"] else None
    e = embed(
        f"🛡️ {p['name']}",
        RED,
        f"**{esc(prof['corp_name'])}**",
        f"{site()}/#/player/{p['player_id']}" if site() else None,
    )
    e["fields"] = [
        field(
            "⚔️ White Stars",
            ws_line(prof["ws"]["record"]) + (f"\nLast: {when(last_ws)}" if last_ws else ""),
            False,
        ),
        field("🎯 Kills", f"**{n(c['kills'])}**" + (f"\n{kills}" if kills else "")),
        field("🔷 Relics", f"**{n(c['relics'])}**"),
        field("💥 Ships lost", f"**{n(c['lost'])}**"),
        field(
            "🔴 Red Stars",
            f"**{n(p.get('total_runs'))}** run{solo_txt}"
            + (f"\nLast: {when(p.get('last_run_at'))}" if p.get("last_run_at") else ""),
            False,
        ),
        field(
            f"🏆 RSE season {prof['season']}",
            f"**{n(prof['rse_points'])}** points"
            + (f" · rank **#{prof['rse_rank']}**" if prof["rse_rank"] else ""),
        ),
        field("🌌 Quantum Star", f"Rushed **{prof['rush_hours']}h** · {prof['artifacts']} artifact pick-ups"),
    ]
    if prof["modules"]:
        e["fields"].append(
            field(
                "🧩 Modules used most",
                ", ".join(f"{m['module']} {m['level']}" for m in prof["modules"]),
                False,
            )
        )
    return e


def player_reply(store: Any, pid: str, alts: list[str] | None = None) -> dict[str, Any]:
    prof = profile(store, pid)
    if prof is None:
        return text("I don't have that player on record yet.")
    card = profile_card(prof)
    if alts:
        card["fields"].append(field("Other linked accounts", ", ".join(f"**{esc(a)}**" for a in alts), False))
    return reply([card], f"{site()}/#/player/{pid}" if site() else None)


def compare_reply(store: Any, a: str, b: str) -> dict[str, Any]:
    acts = store.white_star_activity(5000)
    pa, pb = profile(store, a, acts), profile(store, b, acts)
    if pa is None or pb is None:
        return text("I couldn't find one of those players.")

    def col(pr: dict[str, Any]) -> str:
        p, c, rec = pr["player"], pr["combat"], pr["ws"]["record"]
        played = sum(rec.values())
        pct = f"{round(100 * rec.get('win', 0) / played)}%" if played else "–"
        solo, shared = int(p.get("solo_runs") or 0), int(p.get("shared_runs") or 0)
        return "\n".join(
            [
                f"*{esc(pr['corp_name'])}*",
                f"⚔️ WS {rec.get('win', 0)}–{rec.get('loss', 0)}–{rec.get('draw', 0)} ({pct})",
                f"🎯 Kills {n(c['kills'])}",
                f"🔷 Relics {n(c['relics'])}",
                f"💥 Lost {n(c['lost'])}",
                f"🔴 Red Stars {n(p.get('total_runs'))}",
                f"🧍 Solo {round(100 * solo / (solo + shared)) if solo + shared else 0}%",
                f"🏆 RSE S{pr['season']} {n(pr['rse_points'])}"
                + (f" (#{pr['rse_rank']})" if pr["rse_rank"] else ""),
                f"🌌 Rushed {pr['rush_hours']}h",
            ]
        )

    e = embed(f"⚖️ {pa['player']['name']} vs {pb['player']['name']}", GOLD)
    e["fields"] = [field(pa["player"]["name"], col(pa)), field(pb["player"]["name"], col(pb))]
    return reply([e])


# ---------------------------------------------------------------- corps and White Stars


def find_corp_id(store: Any, query: str) -> str | None:
    from . import corp_names

    q = query.strip()
    if len(q) == 64 and all(ch in "0123456789abcdef" for ch in q):
        return q
    cid = corp_names.find_by_display_name(q)
    if cid:
        return cid
    found = store.find_corp(q[:64])
    return found[0]["corporation_id"] if found else None


def corp_reply(store: Any, cid: str) -> dict[str, Any]:
    from .handlers.api import active_white_stars_for, corp_quantum_star

    corp = store.get_corp(cid)
    if corp is None:
        return text("I don't know that corporation yet.")
    name = corp_shown(store, corp["name"], cid)
    rec = corp.get("white_star_record", {})
    e = embed(f"🏛️ {name}", RED, f"Level **{corp['level']}**" if corp.get("level") is not None else "",
              f"{site()}/#/corp/{cid}" if site() and corp.get("tracked") else None)  # fmt: skip
    e["fields"] = [field("⚔️ White Stars", ws_line(rec), False)]
    live = active_white_stars_for(store, cid)
    if live:
        e["fields"].append(field("🌌 In progress", "\n".join(live_line(store, cid, w) for w in live), False))
    recent = store.corp_white_stars(cid, 5)
    if recent:
        e["fields"].append(
            field(
                "Recent results",
                "\n".join(result_line(w, store) + f" · {when(w['ended_at'], 'd')}" for w in recent),
                False,
            )
        )
    qs = (corp_quantum_star(store, cid) or {}).get("status")
    if qs:
        e["fields"].append(field("🔥 Quantum Star", flare_line(qs), False))
    rs = store.corp_red_star_stats(cid) or {}
    if rs.get("runs"):
        e["fields"].append(field("🔴 Red Stars", f"**{n(rs['runs'])}** runs tracked"))
    return reply([e], f"{site()}/#/corp/{cid}" if site() and corp.get("tracked") else None)


def result_line(w: dict[str, Any], store: Any = None) -> str:
    mark = {"win": "🏆", "loss": "❌"}.get(w["result"], "➖")
    opp = (
        corp_shown(store, w["opponent_name"], w.get("opponent_id"))
        if store is not None
        else w["opponent_name"]
    )
    return f"{mark} {w['score']}–{w['opponent_score']} vs {esc(opp)}"


def live_line(store: Any, cid: str, w: dict[str, Any]) -> str:
    from .ws_teams import team_names

    a, b = team_names(cid)
    team = {"A": a, "B": b}.get(str(w.get("team")), "White Star")
    score = (
        f" · **{w['score']}–{w['opponent_score']}**"
        if w.get("score") is not None and w.get("opponent_score") is not None
        else ""
    )
    url = f"{site()}/#/whitestar/{w['white_star_id']}/{cid}" if site() and w.get("white_star_id") else None
    opp = esc(corp_shown(store, w["opponent"]["name"], w["opponent"].get("corporation_id")))
    vs = f"[{opp}]({url})" if url else f"**{opp}**"
    return f"**{team}** vs {vs}{score} · ends {when(w.get('scheduled_end'))}"


def whitestar_reply(store: Any) -> dict[str, Any]:
    from .handlers.api import active_white_stars_for

    e = embed("⚔️ White Stars in progress", RED, url=f"{site()}/#/whitestars" if site() else None)
    lines = []
    for cid in featured():
        live = active_white_stars_for(store, cid)
        lines.append(f"__**{esc(corp_label(store, cid))}**__")
        lines += [live_line(store, cid, w) for w in live] or ["Not in a White Star"]
    e["description"] = "\n".join(lines)
    return reply([e], f"{site()}/#/whitestars" if site() else None, "All White Stars")


def vs_reply(store: Any, opp: str) -> dict[str, Any]:
    corp = store.get_corp(opp)
    name = corp_shown(store, corp["name"], opp) if corp else None
    if not corp or not name:
        return text("I don't know that corporation yet.")
    key = name_key(name)
    e = embed(
        f"🔭 Scouting: {name}", BLUE, f"Level **{corp['level']}**" if corp.get("level") is not None else ""
    )
    e["fields"] = [field("Their White Stars", ws_line(corp.get("white_star_record", {})), False)]
    for cid in featured():
        met = [
            w for w in store.corp_white_stars(cid, 1000)
            if w.get("opponent_id") == opp or name_key(w.get("opponent_name") or "") == key
        ]  # fmt: skip
        if not met:
            continue
        w_, l_, d_ = (sum(x["result"] == r for x in met) for r in ("win", "loss", "draw"))
        last = met[0]
        e["fields"].append(
            field(
                f"{corp_label(store, cid)} vs them",
                f"**{w_}–{l_}–{d_}** · last {last['score']}–{last['opponent_score']} "
                f"{when(last['ended_at'], 'd')}",
                False,
            )
        )
    recent = store.corp_white_stars(opp, 5)
    if recent:
        e["fields"].append(
            field(
                "Their recent results",
                "\n".join(result_line(w, store) for w in recent),
                False,
            )
        )
    if len(e["fields"]) == 1 or not any(f["name"].endswith("vs them") for f in e["fields"]):
        e["fields"].insert(1, field("Our record", "We haven't met them yet.", False))
    return reply([e], f"{site()}/#/corp/{opp}" if site() and corp.get("tracked") else None)


# ---------------------------------------------------------------- Quantum Star and RSE


def flare_line(qs: dict[str, Any]) -> str:
    now = datetime.now(UTC)
    end, nxt = _t(qs.get("current_flareup_end")), _t(qs.get("next_flareup_start"))
    if qs.get("in_flareup") and end and end > now:
        return f"🔥 **Flare-up ON**, ends {when(qs['current_flareup_end'])}"
    if nxt and nxt > now:
        warn = "⚠️ " if nxt - now < timedelta(hours=24) else ""
        return f"{warn}Next flare-up {when(qs['next_flareup_start'])} ({when(qs['next_flareup_start'], 'f')})"
    return "No flare-up scheduled"


def flareup_reply(store: Any) -> dict[str, Any]:
    now = datetime.now(UTC)
    states = {s["corporation_id"]: quantum.effective(s, now) for s in store.quantum_star_states()}
    events = store.quantum_star_events(1000)
    e = embed("🔥 Quantum Star flare-ups", GOLD, url=f"{site()}/#/quantumstars" if site() else None)
    e["fields"] = []
    for cid in featured():
        qs = states.get(cid)
        if not qs:
            continue
        value = flare_line(qs)
        end = _t(qs.get("current_flareup_end"))
        if qs.get("in_flareup") and end and end > datetime.now(UTC):
            start = _t(qs.get("next_flareup_start"))
            since = (start if start and start < end else end - timedelta(days=2)) - timedelta(minutes=5)
            downs = [
                x
                for x in events
                if x["corporation_id"] == cid
                and x["event_type"] == qs_alerts.BASE_DESTROYED
                and (_t(x["at"]) or since) >= since
            ]
            gone = {o["player_id"] for o in (qs_alerts.owner_of(x) for x in downs) if o}
            members = qs.get("gate_members") or []
            standing = [m["name"] for m in members if m["player_id"] not in gone]
            down = len(gone) + sum(1 for x in downs if qs_alerts.owner_of(x) is None)
            value += f"\nBases down: **{down}**" + (f" of {len(members)}" if members else "")
            if downs and standing:
                value += "\nStill standing: " + ", ".join(esc(x) for x in standing[:40])
        e["fields"].append(field(corp_label(store, cid), value, False))
    if not e["fields"]:
        e["description"] = "No Quantum Star posts yet."
    return reply([e], f"{site()}/#/quantumstars" if site() else None)


PHASE_COLOR = {"combat": RED, "final": RED, "short_break": GOLD, "long_break": 0x5B8DEF, "done": 0x3BA55D}


def _mins(seconds: int) -> str:
    m = max(1, round(seconds / 60))
    return f"{m} minute{'s' * (m != 1)}" + (f" ({m // 60}h {m % 60:02d}m)" if m >= 60 else "")


def _bar(done: int, total: int, width: int = 12) -> str:
    filled = round(width * done / total) if total else 0
    return "▰" * filled + "▱" * (width - filled)


def _chunks(title: str, lines: list[str]) -> list[dict[str, Any]]:
    """Fields of at most 1024 characters, the first titled, the rest "(cont.)"."""
    out: list[dict[str, Any]] = []
    cur = ""
    for ln in lines:
        if cur and len(cur) + len(ln) + 1 > 1000:
            out.append(field(title if not out else f"{title} (cont.)", cur, True))
            cur = ""
        cur = f"{cur}\n{ln}" if cur else ln
    if cur or not out:
        out.append(field(title if not out else f"{title} (cont.)", cur or "–", True))
    return out


def ice_flareup(store: Any, cid: str, now: datetime) -> bool:
    """Whether the flare-up running now has an ice planet, by the ice boost monitor's record
    (kept for the corps it watches)."""
    ice = (store.ws_boards(iceboost.KEY + cid) or {}).get("ice") or {}
    start, end = _iso(ice.get("start")), _iso(ice.get("end"))
    return bool(start and end and start <= now <= end)


def _iso(v: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(v)) if v else None
    except ValueError:
        return None


def no_unboosted(gates: list[list[Any]]) -> list[list[Any]]:
    """The gates with no unboosted artifact on them (empty, or every artifact boosted), by name."""
    return sorted((g for g in gates if int(g[2]) - int(g[3]) <= 0), key=lambda g: str(g[1]).casefold())


def qsfull_reply(store: Any, cid: str) -> dict[str, Any]:
    """Each jump gate with no unboosted artifacts on it, from the newest post that lists the gates."""
    title = f"🌀 {corp_label(store, cid)} · Gates with no unboosted artifacts"
    url = f"{site()}/#/quantumstars" if site() else None
    events = [e for e in store.quantum_star_events(1000) if e["corporation_id"] == cid]
    post = max(
        (e for e in events if (e.get("details") or {}).get("Gates")), key=lambda e: e["at"], default=None
    )
    if post is None:
        return reply(
            [embed(title, GOLD, "No gate counts yet: they come with the artifact pick-up and drop posts.")],
            url,
        )
    gates = post["details"]["Gates"]
    shown = no_unboosted(gates)
    lines = [
        f"• **{esc(str(name))}** · {boosted} boosted · {arts - boosted} unboosted"
        + (" · *no artifacts*" if arts == 0 else "")
        for _pid, name, arts, boosted in shown
    ]
    asof = when(post["at"])
    head = f"**{len(shown)}** of {len(gates)} gates have no unboosted artifacts. Counts as of {asof}."
    e = embed(
        title,
        RED if shown else GREEN,
        head if shown else f"Every gate has an unboosted artifact. Counts as of {asof}.",
        url,
    )
    e["fields"] = _chunks(f"Gates ({len(shown)})", lines)[:25] if shown else []
    return reply([e], url)


def qsstatus_reply(store: Any, cid: str, schedule: dict[str, Any]) -> dict[str, Any]:
    """The Titans' flare-up right now: the phase (combat, short break, long break), the minutes
    of break left or the bases to go before the next break, bases killed, and each gate member's
    base and, when this flare-up has an ice planet, how many artifacts they've had boosted there."""
    now = datetime.now(UTC)
    raw = next((s for s in store.quantum_star_states() if s["corporation_id"] == cid), None)
    url = f"{site()}/#/quantumstars" if site() else None
    title = f"⚔️ {corp_label(store, cid)} · Quantum Star status"
    if raw is None:
        return reply([embed(title, RED, "No Quantum Star posts yet.")], url)
    qs = quantum.effective(raw, now)
    events = [e for e in store.quantum_star_events(1000) if e["corporation_id"] == cid]
    p = qs_alerts.phase(qs, events, now, schedule)
    ph, count, total = p["phase"], p["count"], p["total"]
    steps = p["steps"]
    if ph in ("waiting", "none"):
        nxt = qs.get("next_flareup_start")
        text = (
            f"🛰️ **No flare-up running.** Next flare-up {when(nxt)} ({when(nxt, 'f')}). Stand ready, Titans."
            if nxt and ph == "waiting"
            else "🛰️ **No flare-up running**, and none is scheduled yet."
        )
        return reply([embed(title, GOLD, text)], url)
    lines: list[str] = []
    if ph == "combat":
        lines.append(
            f"🔥 **COMBAT** · Destroy **{p['need']} more base{'s' * (p['need'] != 1)}** to reach the "
            f"next break at **{p['next_stop']}**, then we break for {control.human(p['next_break_s'])}."
        )
    elif ph in ("short_break", "long_break"):
        label = "SHORT BREAK" if ph == "short_break" else "LONG BREAK"
        icon = "⏸️" if ph == "short_break" else "🛌"
        lines.append(
            f"{icon} **{label}** · **{_mins(p['left_s'])}** left · battle resumes "
            f"{when(p['resume'].isoformat())} ({when(p['resume'].isoformat(), 't')}). Hold your fire, Titans."
        )
    elif ph == "final":
        to_go = f" · **{p['need']}** to go" if p.get("need") else ""
        lines.append(f"⚡ **FINAL PUSH** · Defeat every remaining base{to_go}!")
    else:
        lines.append("✅ **All bases destroyed!** Outstanding work, Titans. 🌌")
    shown_total = total or count
    lines.append(
        f"\n💥 **Bases killed: {count}/{shown_total}**  {_bar(count, shown_total)}" if shown_total else ""
    )
    if p.get("end"):
        lines.append(f"⏳ Flare-up ends {when(p['end'].isoformat())} ({when(p['end'].isoformat(), 'f')})")
    plan_txt = " · ".join(
        ("✅ " if count >= n else "▫️ ") + f"{n} → {control.human(int(r.total_seconds()))}" for n, r in steps
    )
    e = embed(title, PHASE_COLOR.get(ph, RED), "\n".join(x for x in lines if x), url)
    brand = welcome.asset_url("ws-brand.png")
    if brand:
        e["thumbnail"] = {"url": brand}
    e["fields"] = [field("🗺️ Battle plan (bases down → break)", plan_txt + " · then the final push", False)]
    flare = next((f for f in quantum.flareups(events, cid, now, qs) if f["status"] == "running"), None)
    members = [m for m in (flare or {}).get("members") or [] if m["gate"]]
    if members:
        standing = [m for m in members if m["base"] != "defeated"]
        beaten = sorted((m for m in members if m["base"] == "defeated"), key=lambda m: m["name"].casefold())

        boosted = sum(m["boosted"] for m in members)
        ice = boosted > 0 or ice_flareup(store, cid, now)

        def line(m: dict[str, Any], mark: str) -> str:
            return f"{mark} {esc(m['name'])}" + (f" · 🧊 {m['boosted']}" if ice else "")

        e["fields"] += _chunks(f"🛡️ Base still standing ({len(standing)})", [line(m, "🛡️") for m in standing])
        e["fields"] += _chunks(f"✅ Base defeated ({len(beaten)})", [line(m, "✅") for m in beaten])
        if ice:
            e["fields"].append(
                field(
                    "🧊 Ice planet", f"**{boosted}** artifacts boosted in all · 🧊 by a name: theirs", False
                )
            )
    e["fields"] = e["fields"][:25]
    return reply([e], url)


def rse_reply(store: Any, pid: str | None, top: bool) -> dict[str, Any]:
    season = rse_board.season_on(date.today())
    rows = [r for r in store.red_star_event_players(rse_event_for_season(season), 2000) if r["points"] > 0]
    rows.sort(key=lambda r: -r["points"])
    _sat, sun, _next = rse_board.season_dates(season)
    e = embed(f"🏆 Red Star Event · season {season}", RED, f"Ends {sun:%a %b} {sun.day}")
    shown = rows[:10] if top or not pid else []
    if shown:
        e["fields"] = [
            field(
                "Top 10",
                "\n".join(
                    f"`#{i:>2}` **{esc(r['name'])}** · {n(r['points'])}" for i, r in enumerate(shown, 1)
                ),
                False,
            )
        ]
    if pid:
        mine = next(((i, r) for i, r in enumerate(rows, 1) if r["player_id"] == pid), None)
        e.setdefault("fields", []).append(
            field(
                "You",
                f"Rank **#{mine[0]}** · **{n(mine[1]['points'])}** points"
                if mine
                else "No points yet this season",
                False,
            )
        )
        if mine and mine[0] > 40 and len(rows) >= 40:
            e["fields"].append(field("Top 40 cutoff", f"{n(rows[39]['points'])} points", False))
    url = rse_board.text_url(season)
    return reply([e], url, "Full standings (text)")


# ---------------------------------------------------------------- tech and inactivity


def tech_reply(store: Any, discord_id: str, tech: list[dict[str, Any]], display: str) -> dict[str, Any]:
    links = [v for v in store.player_links(discord_id) if v["status"] == "approved"]
    recs = [(v["player_name"], ws_ops.tech_for(v["player_name"], discord_id, tech)) for v in links] or [
        (display, ws_ops.tech_for(display, discord_id, tech))
    ]
    transports = store.ws_boards("transports") or {}
    e = embed(f"🧩 Tech: {display}", BLUE)
    e["fields"] = []
    for name, t in recs:
        if not ws_ops.has_tech(t):
            e["fields"].append(field(name, "No tech entered at https://tech.tsl.rocks yet.", False))
            continue
        mods = " · ".join(f"{label} **{int(t.get(k) or 0)}**" for k, label in ws_ops.MODULES)  # type: ignore[union-attr]
        pid = next((v["player_id"] for v in links if v["player_name"] == name), None)
        bay = int(t.get("cargobay") or 0)  # type: ignore[union-attr]
        e["fields"].append(
            field(name, mods + "\n" + ws_ops.cargo_text(bay, transports.get(pid) if pid else None), False)
        )
    return reply([e])


ROSTER_FRESH = timedelta(days=30)  # a Quantum Star gate list this recent is the corp's roster
RECENT = timedelta(days=60)  # without one: who ran a Red Star for the corp lately


def current_members(store: Any, now: datetime) -> list[dict[str, Any]]:
    """Who is in our corps now. The game's Quantum Star gate-member list is the corp's own
    roster; a corp without a recent one falls back to members seen in the last 60 days."""
    from .handlers.api import featured_ids

    states = {s["corporation_id"]: s for s in store.quantum_star_states()}
    out: list[dict[str, Any]] = []
    for cid in featured_ids():
        known = {m["player_id"]: m for m in store.corp_members(cid)}
        qs = states.get(cid) or {}
        gate = qs.get("gate_members") or []
        fresh = _t(qs.get("updated")) and now - _t(qs.get("updated")) <= ROSTER_FRESH  # type: ignore[operator]
        label = corp_label(store, cid)
        if gate and fresh:
            for g in gate:
                m = known.get(g["player_id"]) or store.get_player(g["player_id"]) or {}
                out.append(
                    {**m, "player_id": g["player_id"], "name": g["name"], "corp": label, "corp_id": cid}
                )
        else:
            for m in known.values():
                last = _t(m.get("last_run_at"))
                if last and now - last <= RECENT:
                    out.append({**m, "corp": label, "corp_id": cid})
    return out


def inactive_reply(store: Any, now: datetime | None = None) -> dict[str, Any]:
    """Our members by how long since we last saw them do anything: a Red Star, a White Star,
    a Quantum Star action or a White Star signup."""
    now = now or datetime.now(UTC)
    seen: dict[str, tuple[str, str]] = {}  # player -> (iso time, what)

    def mark(pid: str | None, at: str | None, what: str) -> None:
        if pid and at and (pid not in seen or at > seen[pid][0]):
            seen[pid] = (at, what)

    members = current_members(store, now)
    for m in members:
        mark(m["player_id"], m.get("last_run_at"), "Red Star")
    ids = [m["player_id"] for m in members]
    for pid in ids:
        ws = store.player_white_stars(pid)["matches"]
        if ws:
            mark(pid, ws[0].get("started_at") or ws[0].get("ended_at"), "White Star")
    for e in store.quantum_star_events(2000):
        for p in e.get("players") or []:
            if p.get("role") == "Player":
                mark(p["player_id"], e["at"], "Quantum Star")
    for e in store.white_star_activity(5000):
        for p in e.get("players") or []:
            mark(p.get("player_id"), e["at"], "White Star")
    rows = []
    for m in members:
        at, what = seen.get(m["player_id"], (None, ""))
        days = (now - _t(at)).days if at and _t(at) else None  # type: ignore[operator]
        rows.append((days if days is not None else 10**6, m, at, what))
    rows.sort(key=lambda r: -r[0])
    inactive = [r for r in rows if r[0] >= INACTIVE_DAYS]
    quiet = [r for r in rows if QUIET_DAYS <= r[0] < INACTIVE_DAYS]

    def line(r: tuple[int, dict[str, Any], str | None, str]) -> str:
        _days, m, at, what = r
        last = f"last {what} {when(at, 'R')}" if at else "never seen"
        return f"**{esc(m['name'])}** ({esc(m['corp'])}) · {last}"

    e = embed(
        "💤 Member activity",
        GREY,
        f"{len(members)} members · inactive = {INACTIVE_DAYS}+ days, "
        f"quiet = {QUIET_DAYS}–{INACTIVE_DAYS - 1}",
    )
    e["fields"] = [
        field(f"Inactive ({len(inactive)})", "\n".join(line(r) for r in inactive[:25]) or "Nobody 🎉", False),
        field(f"Quiet ({len(quiet)})", "\n".join(line(r) for r in quiet[:25]) or "Nobody", False),
    ]
    e["fields"].append(
        field(
            "How this is worked out",
            "Members: the corp's Quantum Star gate list (or, without one, anyone seen in 60 days). "
            "Last seen: their last Red Star, White Star or Quantum Star action. Mining, trading and "
            "Blue Stars aren't in the game's posts, so someone who only does those shows as inactive.",
            False,
        )
    )
    return reply([e])


def latest_season(today: date) -> int:
    """The newest Red Star Event season that has started by `today`."""
    return 28 + (today - RSE_SEASON_28).days // 28


def rseplace_reply(store: Any, opts: dict[str, Any], today: date | None = None) -> dict[str, Any]:
    """Record a corp's leaderboard place (and official score) in one Red Star Event: the game
    doesn't post it, and the monthly digest and the Red Stars page show it."""
    today = today or datetime.now(UTC).date()
    cid = str(opts.get("corp") or "")
    season = int(opts.get("season") or latest_season(today))
    event = rse_event_for_season(season)
    if date.fromisoformat(event) > today:
        return reply([embed("🏅 Not yet", RED, f"Season {season} hasn't started yet.")])
    old: dict[str, Any] = next(
        (r for r in store.red_star_ranks(5000) if r["event"] == event and r.get("corporation_id") == cid), {}
    )
    rank = {
        "event": event,
        "name": old.get("name") or corp_label(store, cid),
        "corporation_id": cid,
        "place": int(opts["place"]),
        "score": int(opts["score"]) if opts.get("score") is not None else old.get("score"),
    }
    store.record_red_star_rank(rank)
    score = f" with **{rank['score']:,}** points" if rank.get("score") else ""
    text = f"{corp_label(store, cid)}: **#{rank['place']}** in season {season}{score}. Saved."
    return reply([embed("🏅 Red Star Event place saved", GREEN, text)])


def unlinked_reply(store: Any, cid: str | None = None, now: datetime | None = None) -> dict[str, Any]:
    """Our members (or one corp's) who haven't linked a Discord account to their game account,
    by corp, with how many have."""
    now = now or datetime.now(UTC)
    linked = store.linked_player_ids()
    by_corp: dict[str, list[dict[str, Any]]] = {}
    for m in current_members(store, now):
        if cid and m["corp_id"] != cid:
            continue
        by_corp.setdefault(m["corp"], []).append(m)
    total = sum(len(v) for v in by_corp.values())
    missing = sum(1 for v in by_corp.values() for m in v if m["player_id"] not in linked)
    e = embed(
        "🔗 Members not linked yet",
        GOLD if missing else GREEN,
        f"**{missing}** of {total} members haven't linked. They can link with `/link`."
        if total
        else "No member list for that corp yet.",
    )
    fields = []
    for corp, members in by_corp.items():
        names = sorted((m["name"] for m in members if m["player_id"] not in linked), key=str.casefold)
        done = len(members) - len(names)
        fields += _chunks(
            f"{corp} · {done}/{len(members)} linked",
            [f"• {esc(n)}" for n in names] or ["Everyone's linked 🎉"],
        )
    e["fields"] = fields[:25]
    return reply([e])


HELP = [
    ("/me", "Your profile card (after /link)"),
    ("/stats @member", "A member's profile card (or right-click them → Apps → Titans stats)"),
    ("/player name", "Any player's profile card; start typing to pick"),
    ("/compare player1 player2", "Two players side by side"),
    ("/corp name", "A corporation: record, White Stars, Quantum Star"),
    ("/vs corp", "Scout an opponent: our record against them"),
    ("/whitestar", "Our White Stars in progress"),
    ("/flareup", "Next Quantum Star flare-ups, and bases left during one"),
    ("/rse [top]", "This Red Star Event season: your rank, or the top 10"),
    ("/tech @member", "A member's key modules and cargo slots"),
    ("/qsstatus", "The Quantum Star flare-up now: phase, bases killed, who's still standing"),
    ("/qsfull", "Quantum Star jump gates with no unboosted artifacts on them"),
    ("/inactive", "Officers: who's been quiet lately"),
    ("/unlinked", "Officers: members who haven't linked their game account"),
    ("/rseplace", "Officers: record a corp's Red Star Event leaderboard place"),
    ("/control", "4H: switch features on and off, set the Quantum Star schedule"),
    ("/link /unlink", "Link your Discord to your in-game player"),
    ("/site", "The website"),
]


def help_reply() -> dict[str, Any]:
    e = embed("🌌 Titans Star Hub commands", RED, "\n".join(f"`{c}` {d}" for c, d in HELP))
    e["fields"] = [
        field("Tip", "Most answers are just for you. Add `share:True` to post one in the channel.", False)
    ]
    return reply([e], site() or None, "Titans Star Hub")


def suggest_corps(store: Any, typed: str) -> list[tuple[str, str]]:
    """Corporation suggestions for autocomplete: ours first, then any we know."""
    corps = store.list_corps()
    ours = [c for c in corps if c["corporation_id"] in featured()]
    if search.fold(typed):
        hits = [c for c in corps if name_key(typed) in name_key(c["name"])]
        hits = hits + [c for c in search.rank(corps, typed, limit=25) if c not in hits]
    else:
        hits = ours
    return [(c["name"], c["corporation_id"]) for c in hits[:25]]
