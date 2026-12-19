"""White Star signups: the buttons, menus and form in the signup channel, and the job that
keeps the channel's boards current and starts each White Star on time.

Members never type: buttons open a private panel with menus. Officers (configured roles, or
server admins) move and edit members, change start dates and hide a corp's White Stars.
Board messages are edited by the job (every minute, and right after a change), so a button
press only has to answer the person who pressed it within Discord's 3 seconds.
"""

from __future__ import annotations

import json
import os
import secrets
import time
from datetime import UTC, datetime
from typing import Any

from .. import control, corp_names, discord, runtime
from .. import ws_signups as ws

API = "https://discord.com/api/v10"
ADMINISTRATOR = 1 << 3
MODAL, MODAL_SUBMIT = 9, 5
MISSING_PERMISSIONS = 50013
TEXT_INPUT = 4


# ------------------------------------------------------------------ shared state


def now_utc() -> datetime:
    return datetime.now(UTC)


def corp_cfg(cid: str) -> ws.CorpCfg | None:
    return next((c for c in ws.corps_config() if c.corporation_id == cid), None)


def game_starts(store: Any, cid: str, now: datetime) -> dict[int, datetime]:
    """When each slot's running White Star really started, from the game's start posts
    (slot 1 = WS1/Kronos = team A, slot 2 = WS2/Gaia = team B)."""
    out: dict[int, datetime] = {}
    try:
        active = store.corp_channel_active_white_stars(cid, now)
    except Exception:
        runtime.log.exception("game starts unavailable")
        return out
    for w in active:
        n = {"A": 1, "B": 2}.get(str(w.get("team")))
        if n is None or not w.get("start_time"):
            continue
        t = datetime.strptime(str(w["start_time"])[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=UTC)
        out[n] = max(out.get(n, t), t)  # the latest start, if two overlap
    return out


def slots_for(store: Any, cfg: ws.CorpCfg, now: datetime) -> list[dict[str, Any]]:
    """Both slots of a corp, created on first use, kept to the game's real start dates and moved
    on to the right cycle."""
    out = []
    starts = game_starts(store, cfg.corporation_id, now)
    for n in (1, 2):
        for _attempt in range(3):
            st = store.ws_slot(cfg.corporation_id, n)
            if st is None:
                st = ws.new_slot(cfg.corporation_id, n, cfg.hidden[n - 1], now)
                if n in starts:
                    ws.follow_game(st, starts[n], now)
                ws.advance(st, now)
            elif not (
                (ws.follow_game(st, starts[n], now) if n in starts else ws.forget_unstarted(st))
                | ws.advance(st, now)
            ):
                break  # nothing to save
            if save_slot(store, st):
                break
            # someone else saved first: read again
        out.append(st)
    return out


def save_slot(store: Any, st: dict[str, Any]) -> bool:
    ok = bool(store.ws_save_slot(st))
    if ok:
        st["version"] += 1
    return ok


def corp_name(store: Any, cid: str) -> str:
    shown = corp_names.display_names().get(cid)
    if shown:
        return shown
    c = store.get_corp(cid)
    return str(c["name"]) if c else "Unknown corporation"


def display_name(store: Any, cid: str, discord_id: str, fallback: str) -> str:
    """The member's in-game name in this corp when they've linked it, else their Discord name."""
    links = [v for v in store.player_links(discord_id) if v["status"] == "approved"]
    for v in links:
        p = store.get_player(v["player_id"])
        if p and p.get("corporation_id") == cid:
            return str(p["name"])
    return str(links[0]["player_name"]) if links else fallback


def find_signup(
    store: Any, cid: str, slots: list[dict[str, Any]], uid: str
) -> tuple[int, dict[str, Any]] | None:
    for st in slots:
        for r in store.ws_signups(cid, st["slot"], st["cycle"]):
            if r["discord_id"] == uid:
                return st["slot"], r
    return None


def trigger_refresh() -> None:
    """Ask the board job to update the channel now (asynchronously; it also runs every minute)."""
    fn = os.environ.get("WS_TICK_FN", "")
    if not fn:
        return
    try:
        import boto3

        client = boto3.client("lambda")  # type: ignore[no-untyped-call]
        client.invoke(FunctionName=fn, InvocationType="Event", Payload=b'{"refresh": true}')
    except Exception:  # the minute schedule catches up
        runtime.log.exception("board refresh trigger failed")


# ------------------------------------------------------------------ permissions


def is_officer(interaction: dict[str, Any]) -> bool:
    member = interaction.get("member") or {}
    roles = {str(r) for r in member.get("roles") or []}
    allowed = {r.strip() for r in os.environ.get("WS_OFFICER_ROLE_IDS", "").split(",") if r.strip()}
    try:
        admin = bool(int(member.get("permissions") or 0) & ADMINISTRATOR)
    except ValueError:
        admin = False
    return admin or bool(roles & allowed)


def in_our_server(interaction: dict[str, Any]) -> bool:
    guild = os.environ.get("DISCORD_GUILD_ID", "")
    return bool(guild) and str(interaction.get("guild_id", "")) == guild


def invoker(interaction: dict[str, Any]) -> tuple[str, str]:
    member = interaction.get("member") or {}
    user = member.get("user") or interaction.get("user") or {}
    return str(user.get("id", "")), str(
        member.get("nick") or user.get("global_name") or user.get("username") or "?"
    )


# ------------------------------------------------------------------ responses


def panel(
    content: str, components: list[dict[str, Any]], *, update: bool, embed: dict[str, Any] | None = None
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "content": content[:2000],
        "components": components,
        "allowed_mentions": discord.NO_MENTIONS,
    }
    data["embeds"] = [embed] if embed else []
    if update:
        return {"type": discord.UPDATE_MESSAGE, "data": data}
    return {"type": discord.CHANNEL_MESSAGE, "data": {**data, "flags": discord.EPHEMERAL}}


def note(text: str) -> dict[str, Any]:
    return discord.message(text, ephemeral=True)


def _slot_line(cfg: ws.CorpCfg, st: dict[str, Any], rows: list[dict[str, Any]]) -> str:
    name = cfg.slots[st["slot"] - 1]
    roster = sum(1 for r in rows if r["place"] == "roster")
    bench = sum(1 for r in rows if r["place"] == "bench")
    hidden = " · **hidden**" if st.get("hidden") else ""
    return (
        f"**{name}**: next {ws.launch_text(st, short=True)} · roster {roster}/{ws.ROSTER_SIZE}"
        f" · bench {bench}/{ws.BENCH_SIZE}{hidden}"
    )


# ------------------------------------------------------------------ member panel


def card(
    cfg: ws.CorpCfg, title: str, description: str, fields: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """A small branded card for private panels."""
    embed: dict[str, Any] = {
        "author": {"name": ws.BRAND, **({"icon_url": u} if (u := ws.asset_url("ws-brand.png")) else {})},
        "title": title[:256],
        "description": description[:4000],
        "color": ws.color_of(cfg),
        "fields": fields or [],
    }
    emblem = ws.asset_url(f"ws-{cfg.art}.png")
    if emblem:
        embed["thumbnail"] = {"url": emblem}
    return embed


def member_panel(store: Any, cfg: ws.CorpCfg, uid: str, *, update: bool, notice: str = "") -> dict[str, Any]:
    cid = cfg.corporation_id
    slots = slots_for(store, cfg, now_utc())
    visible = [st for st in slots if not st.get("hidden")]
    mine = find_signup(store, cid, slots, uid)
    title = f"🪐 {corp_name(store, cid)} · White Star signup"
    done = ("Done", ws.SUCCESS, f"ws:dn:{cid}")
    if not visible:
        return panel(
            "", [], update=update, embed=card(cfg, title, "🔒 This corp's signups are closed right now.")
        )
    choices = [
        (
            f"⚔️ {cfg.slots[st['slot'] - 1]}: "
            + (
                f"launches {ws.format_local(st['next_start'])} ({ws.tz_label()})"
                if st.get("next_start")
                else "ready to launch any time"
            ),
            str(st["slot"]),
        )
        for st in visible
    ]
    if len(visible) > 1:
        choices.append(("🎲 Either one: wherever there's room", "any"))
    note_line = f"\n\n{notice}" if notice else ""
    if mine is None:
        desc = (
            "**Step 1:** pick the White Star you want to fly. Then set availability and whether you'd lead."
        )
        return panel(
            "",
            [ws.select(f"ws:pw:{cid}", "🚀 Which White Star?", choices), ws.buttons(done)],
            update=update,
            embed=card(cfg, title, desc + note_line),
        )
    n, row = mine
    avail = row.get("availability")
    level = (
        f"**{avail}/10 · {ws.AVAILABILITY_LEVELS[avail][0]}**\n{ws.bar(avail)}"
        if avail
        else "⚠️ *not set yet*"
    )
    where = "🚀 roster" if row["place"] == "roster" else "🛰️ bench"
    fields: list[dict[str, Any]] = [
        {
            "name": "⚔️ White Star",
            "value": f"**{cfg.slots[n - 1]}** · {where}",
            "inline": True,
        },
        {"name": "⭐ Lead", "value": "**Yes**" if row.get("lead") else "No", "inline": True},
        {"name": "📶 Availability", "value": level, "inline": False},
    ]
    desc = "Change anything below; it saves as you go. Press **Done** when you're finished."
    return panel(
        "",
        [
            ws.select(f"ws:pw:{cid}", "Change White Star", choices, str(n)),
            ws.availability_select(f"ws:pa:{cid}", avail),
            ws.buttons(
                (
                    "Lead: yes ⭐" if row.get("lead") else "I'd like to lead",
                    ws.PRIMARY if row.get("lead") else ws.SECONDARY,
                    f"ws:lt:{cid}",
                ),
                ("Withdraw", ws.DANGER, f"ws:wd:{cid}"),
                done,
            ),
        ],
        update=update,
        embed=card(cfg, title, desc + note_line, fields),
    )


def dismiss_later(interaction: dict[str, Any]) -> None:
    """Delete the private panel a moment after answering (the board job does it)."""
    fn = os.environ.get("WS_TICK_FN", "")
    app, token = str(interaction.get("application_id", "")), str(interaction.get("token", ""))
    if not fn or not app.isdigit() or not token:
        return
    try:
        import boto3

        client = boto3.client("lambda")  # type: ignore[no-untyped-call]
        payload = json.dumps({"dismiss": {"app_id": app, "token": token}}).encode()
        client.invoke(FunctionName=fn, InvocationType="Event", Payload=payload)
    except Exception:  # the panel just stays; members can dismiss it themselves
        runtime.log.exception("dismiss trigger failed")


def choose_slot(store: Any, cfg: ws.CorpCfg, uid: str, name: str, want: str) -> str:
    """Sign up for (or move to) a slot. Returns a note for the member."""
    cid = cfg.corporation_id
    slots = slots_for(store, cfg, now_utc())
    visible = [st for st in slots if not st.get("hidden")]
    mine = find_signup(store, cid, slots, uid)
    if want == "any":
        if mine and any(st["slot"] == mine[0] for st in visible):
            return ""
        by_room = sorted(
            visible,
            key=lambda st: (
                ws.place_for(store.ws_signups(cid, st["slot"], st["cycle"]), "roster") is None,
                st.get("next_start") or "",
            ),
        )
        target = by_room[0] if by_room else None
    else:
        target = next((st for st in visible if str(st["slot"]) == want), None)
    if target is None:
        return "That White Star isn't open for signups."
    if mine and mine[0] == target["slot"]:
        return ""
    rows = store.ws_signups(cid, target["slot"], target["cycle"])
    place = ws.place_for(rows)
    if place is None:
        return f"**{cfg.slots[target['slot'] - 1]}** is full (roster and bench). Ask an officer."
    keep = mine[1] if mine else {}
    if mine:
        old = next(st for st in slots if st["slot"] == mine[0])
        store.ws_delete_signup(cid, old["slot"], old["cycle"], uid)
    store.ws_put_signup(
        cid,
        target["slot"],
        target["cycle"],
        {
            "discord_id": uid,
            "name": name,
            "availability": keep.get("availability"),
            "lead": bool(keep.get("lead")),
            "place": place,
            "signed_at": ws.iso(now_utc()),
        },
    )
    fix_overflow(store, cid, target)
    return "" if place == "roster" else "The roster is full, so you're on the bench for now."


def fix_overflow(store: Any, cid: str, st: dict[str, Any]) -> None:
    """If two people took the last roster place at once, the later one goes to the bench."""
    rows = ws.ordered(store.ws_signups(cid, st["slot"], st["cycle"]))
    roster = [r for r in rows if r["place"] == "roster"]
    for r in roster[ws.ROSTER_SIZE :]:
        store.ws_put_signup(cid, st["slot"], st["cycle"], {**r, "place": "bench"})


def update_mine(store: Any, cfg: ws.CorpCfg, uid: str, **changes: Any) -> bool:
    slots = slots_for(store, cfg, now_utc())
    mine = find_signup(store, cfg.corporation_id, slots, uid)
    if mine is None:
        return False
    n, row = mine
    st = next(s for s in slots if s["slot"] == n)
    store.ws_put_signup(cfg.corporation_id, n, st["cycle"], {**row, **changes})
    return True


def withdraw(store: Any, cfg: ws.CorpCfg, uid: str) -> bool:
    slots = slots_for(store, cfg, now_utc())
    mine = find_signup(store, cfg.corporation_id, slots, uid)
    if mine is None:
        return False
    st = next(s for s in slots if s["slot"] == mine[0])
    return bool(store.ws_delete_signup(cfg.corporation_id, mine[0], st["cycle"], uid))


# ------------------------------------------------------------------ officer panels


def corp_picker(store: Any) -> dict[str, Any]:
    opts = [(corp_name(store, c.corporation_id), c.corporation_id) for c in ws.corps_config()]
    return panel(
        "**Officer tools**: pick a corporation.", [ws.select("ws:ocs", "Corporation", opts)], update=False
    )


def corp_panel(store: Any, cfg: ws.CorpCfg, *, update: bool, notice: str = "") -> dict[str, Any]:
    cid = cfg.corporation_id
    slots = slots_for(store, cfg, now_utc())
    lines = [f"**Officer tools · {corp_name(store, cid)}**"]
    if notice:
        lines.append(notice)
    for st in slots:
        lines.append(_slot_line(cfg, st, store.ws_signups(cid, st["slot"], st["cycle"])))
    lines.append("Pick a member to move them or change their choices.")
    s1, s2 = cfg.slots

    def hide(st: dict[str, Any]) -> str:
        return ("🔓 Show " if st.get("hidden") else "🙈 Hide ") + cfg.slots[st["slot"] - 1]

    return panel(
        "\n".join(lines),
        [
            {
                "type": discord.ACTION_ROW,
                "components": [
                    {
                        "type": ws.USER_SELECT,
                        "custom_id": f"ws:mu:{cid}",
                        "placeholder": "Member to move or edit",
                    }
                ],
            },
            ws.buttons(
                (f"🗓️ {s1} start", ws.SECONDARY, f"ws:sd:{cid}:1"),
                (f"🗓️ {s2} start", ws.SECONDARY, f"ws:sd:{cid}:2"),
                (hide(slots[0]), ws.SECONDARY, f"ws:hd:{cid}:1"),
                (hide(slots[1]), ws.SECONDARY, f"ws:hd:{cid}:2"),
            ),
        ],
        update=update,
    )


def member_edit_panel(
    store: Any, cfg: ws.CorpCfg, uid: str, name: str, *, notice: str = ""
) -> dict[str, Any]:
    cid = cfg.corporation_id
    slots = slots_for(store, cfg, now_utc())
    mine = find_signup(store, cid, slots, uid)
    state = "not signed up"
    current = ""
    row: dict[str, Any] = {}
    if mine:
        n, row = mine
        current = f"{n}{row['place'][0]}"
        lead = "yes" if row.get("lead") else "no"
        avail = row.get("availability") or "?"
        state = f"{cfg.slots[n - 1]} {row['place']} · availability {avail}/10 · lead {lead}"
    places = [
        (f"{cfg.slots[n - 1]} {where}", f"{n}{where[0]}") for n in (1, 2) for where in ("roster", "bench")
    ]
    places.append(("Remove from signups", "rm"))
    lines = [f"**Officer tools · {esc(name)}** in {corp_name(store, cid)}: {state}"]
    if notice:
        lines.append(notice)
    return panel(
        "\n".join(lines),
        [
            ws.select(f"ws:mv:{cid}:{uid}", "Move to…", places, current),
            ws.select(
                f"ws:ma:{cid}:{uid}", "Availability", ws.AVAILABILITY, str(row.get("availability") or "")
            ),
            ws.buttons(
                (
                    "Lead: yes" if row.get("lead") else "Lead: no",
                    ws.SUCCESS if row.get("lead") else ws.SECONDARY,
                    f"ws:ml:{cid}:{uid}",
                ),
                ("Back", ws.SECONDARY, f"ws:ob:{cid}"),
            ),
        ],
        update=True,
    )


def esc(text: str) -> str:
    return discord.esc(text)


def officer_move(store: Any, cfg: ws.CorpCfg, uid: str, name: str, where: str) -> str:
    cid = cfg.corporation_id
    slots = slots_for(store, cfg, now_utc())
    mine = find_signup(store, cid, slots, uid)
    if where == "rm":
        if mine:
            st = next(s for s in slots if s["slot"] == mine[0])
            store.ws_delete_signup(cid, mine[0], st["cycle"], uid)
        return "Removed from signups."
    n, place = int(where[0]), {"r": "roster", "b": "bench"}[where[1]]
    target = next(s for s in slots if s["slot"] == n)
    rows = [r for r in store.ws_signups(cid, n, target["cycle"]) if r["discord_id"] != uid]
    if ws.place_for(rows, place) is None:
        return f"{cfg.slots[n - 1]} {place} is full: move someone out first."
    row = (
        mine[1]
        if mine
        else {
            "discord_id": uid,
            "name": name,
            "availability": None,
            "lead": False,
            "signed_at": ws.iso(now_utc()),
        }
    )
    if mine and mine[0] != n:
        old = next(s for s in slots if s["slot"] == mine[0])
        store.ws_delete_signup(cid, mine[0], old["cycle"], uid)
    store.ws_put_signup(cid, n, target["cycle"], {**row, "place": place})
    return f"Moved to {cfg.slots[n - 1]} {place}."


LABEL = 18  # a labelled field in a modal (holds a select menu)


def start_modal(cfg: ws.CorpCfg, st: dict[str, Any]) -> dict[str, Any]:
    """Pick the next start from menus (Discord has no calendar): day, hour, minutes."""
    name = cfg.slots[st["slot"] - 1]
    pick = ws.start_choices(st, now_utc())

    def field(label: str, cid: str, options: list[tuple[str, str, bool]]) -> dict[str, Any]:
        return {
            "type": LABEL,
            "label": label[:45],
            "component": {
                "type": ws.STRING_SELECT,
                "custom_id": cid,
                "required": True,
                "options": [{"label": text, "value": v, "default": on} for v, text, on in options],
            },
        }

    return {
        "type": MODAL,
        "data": {
            "custom_id": f"ws:sm:{cfg.corporation_id}:{st['slot']}",
            "title": f"{name}: next launch"[:45],
            "components": [
                field("Day", "day", pick["days"]),
                field(f"Hour ({ws.tz_label()})", "hour", pick["hours"]),
                field("Minutes", "minute", pick["minutes"]),
            ],
        },
    }


def modal_values(data: dict[str, Any]) -> dict[str, str]:
    """custom_id -> value from a submitted modal: menus in labels, or typed text in rows."""
    out: dict[str, str] = {}
    for top in data.get("components") or []:
        for c in [top.get("component")] if top.get("component") else top.get("components") or []:
            if isinstance(c, dict) and c.get("custom_id"):
                vals = c.get("values")
                out[str(c["custom_id"])] = str(vals[0]) if vals else str(c.get("value", ""))
    return out


def set_start(store: Any, cfg: ws.CorpCfg, n: int, text: str) -> str:
    when = ws.parse_local(text)
    if when is None:
        return "Use the form YYYY-MM-DD HH:MM, for example 2026-12-15 08:00."
    for _attempt in range(3):
        st = slots_for(store, cfg, now_utc())[n - 1]
        floor = ws.earliest_start(st, now_utc())
        if when < floor:
            end = int(floor.timestamp())
            return f"It can't start before <t:{end}:F>, when the current {cfg.slots[n - 1]} finishes."
        st["next_start"] = ws.iso(when)
        if save_slot(store, st):
            return f"{cfg.slots[n - 1]} now starts <t:{int(when.timestamp())}:F>."
    return "Someone else changed it at the same time. Please try again."


def toggle_hidden(store: Any, cfg: ws.CorpCfg, n: int) -> str:
    for _attempt in range(3):
        st = slots_for(store, cfg, now_utc())[n - 1]
        st["hidden"] = not st.get("hidden")
        if save_slot(store, st):
            return f"{cfg.slots[n - 1]} is now {'hidden' if st['hidden'] else 'shown'}."
    return "Someone else changed it at the same time. Please try again."


# ------------------------------------------------------------------ interaction entry points


def handle(store: Any, interaction: dict[str, Any]) -> dict[str, Any]:
    """A button, menu or form from the signup channel (custom ids start with 'ws:')."""
    data = interaction.get("data") or {}
    parts = str(data.get("custom_id", "")).split(":")
    if not in_our_server(interaction) or len(parts) < 2 or parts[0] != "ws":
        return note("That isn't recognised.")
    action = parts[1]
    uid, uname = invoker(interaction)
    values = [str(v) for v in data.get("values") or []]

    if action == "oc":
        return corp_picker(store) if is_officer(interaction) else note("Only officers can use these tools.")
    if action == "ocs":
        if not is_officer(interaction):
            return note("Only officers can use these tools.")
        cfg = corp_cfg(values[0] if values else "")
        return corp_panel(store, cfg, update=True) if cfg else note("Unknown corporation.")

    cfg = corp_cfg(parts[2]) if len(parts) > 2 else None
    if cfg is None:
        return note("That corporation isn't set up for signups.")
    cid = cfg.corporation_id

    # --- members
    if action == "dn":
        dismiss_later(interaction)
        thanks = card(cfg, "✅ You're all set", "Your signup is saved. See you among the stars! 🚀")
        return panel("", [], update=True, embed=thanks)
    if action == "su":
        return member_panel(store, cfg, uid, update=False)
    if action == "wd":
        gone = withdraw(store, cfg, uid)
        trigger_refresh()
        msg = "You've withdrawn from the next White Star." if gone else "You weren't signed up."
        if interaction.get("message", {}).get("flags", 0) & discord.EPHEMERAL:
            return member_panel(store, cfg, uid, update=True, notice=msg)
        return note(msg)
    if action == "pw" and values:
        msg = choose_slot(store, cfg, uid, display_name(store, cid, uid, uname), values[0])
        trigger_refresh()
        return member_panel(store, cfg, uid, update=True, notice=msg)
    if action == "pa" and values and values[0].isdigit() and 1 <= int(values[0]) <= 10:
        ok = update_mine(store, cfg, uid, availability=int(values[0]))
        trigger_refresh()
        return member_panel(store, cfg, uid, update=True, notice="" if ok else "Pick a White Star first.")
    if action == "lt":
        slots = slots_for(store, cfg, now_utc())
        mine = find_signup(store, cid, slots, uid)
        ok = bool(mine) and update_mine(store, cfg, uid, lead=not mine[1].get("lead"))  # type: ignore[index]
        trigger_refresh()
        return member_panel(store, cfg, uid, update=True, notice="" if ok else "Pick a White Star first.")

    # --- officers
    if not is_officer(interaction):
        return note("Only officers can use these tools.")
    if action == "uh":
        for n in (1, 2):
            st = slots_for(store, cfg, now_utc())[n - 1]
            if st.get("hidden"):
                toggle_hidden(store, cfg, n)
        trigger_refresh()
        return note(f"🔓 {corp_name(store, cid)} signups are visible again; its board appears in a moment.")
    if action in ("of", "ob"):
        return corp_panel(store, cfg, update=action == "ob")
    if action == "mu" and values and values[0].isdigit():
        target = values[0]
        resolved = data.get("resolved") or {}
        m = (resolved.get("members") or {}).get(target) or {}
        u = (resolved.get("users") or {}).get(target) or {}
        fallback = str(m.get("nick") or u.get("global_name") or u.get("username") or target)
        return member_edit_panel(store, cfg, target, display_name(store, cid, target, fallback))
    if action in ("mv", "ma", "ml") and len(parts) == 4 and parts[3].isdigit():
        target = parts[3]
        slots = slots_for(store, cfg, now_utc())
        mine = find_signup(store, cid, slots, target)
        name = mine[1]["name"] if mine else display_name(store, cid, target, target)
        msg = ""
        if action == "mv" and values:
            msg = officer_move(store, cfg, target, name, values[0])
        elif action == "ma" and values and values[0].isdigit():
            msg = (
                "Availability saved."
                if update_mine(store, cfg, target, availability=int(values[0]))
                else "Not signed up: move them onto a roster or bench first."
            )
        elif action == "ml":
            msg = (
                "Lead updated."
                if mine and update_mine(store, cfg, target, lead=not mine[1].get("lead"))
                else "Not signed up: move them onto a roster or bench first."
            )
        trigger_refresh()
        return member_edit_panel(store, cfg, target, name, notice=msg)
    if action == "sd" and len(parts) == 4 and parts[3] in ("1", "2"):
        return start_modal(cfg, slots_for(store, cfg, now_utc())[int(parts[3]) - 1])
    if action == "sm" and len(parts) == 4 and parts[3] in ("1", "2"):
        got = modal_values(data)
        text = got.get("start") or f"{got.get('day', '')} {got.get('hour', '')}:{got.get('minute', '')}"
        msg = set_start(store, cfg, int(parts[3]), text)
        trigger_refresh()
        return corp_panel(store, cfg, update=True, notice=msg)
    if action == "hd" and len(parts) == 4 and parts[3] in ("1", "2"):
        msg = toggle_hidden(store, cfg, int(parts[3]))
        trigger_refresh()
        return corp_panel(store, cfg, update=True, notice=msg)
    return note("That isn't recognised.")


# ------------------------------------------------------------------ the board job


class Rest:
    """Discord REST calls for the board job (bot token)."""

    def __init__(self, token: str) -> None:
        self.token = token

    def call(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        files: list[tuple[str, bytes]] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        """A Discord REST call; with files, a multipart upload (they replace the message's)."""
        data: bytes | None
        if files:
            data, ctype = multipart(payload or {}, files)
        else:
            data = json.dumps(payload).encode() if payload is not None else None
            ctype = "application/json"
        for _attempt in range(3):
            status, _h, body = runtime.http_request(
                f"{API}{path}",
                method=method,
                data=data,
                hdrs={"authorization": f"Bot {self.token}", "content-type": ctype},
                timeout=20.0 if files else 8.0,
            )
            if status == 429:  # rate limited: wait as asked, then retry
                try:
                    time.sleep(min(float(json.loads(body).get("retry_after", 1)), 5))
                except ValueError:
                    time.sleep(1)
                continue
            try:
                return status, json.loads(body) if body else {}
            except ValueError:
                return status, {}
        return 429, {}


def multipart(payload: dict[str, Any], files: list[tuple[str, bytes]]) -> tuple[bytes, str]:
    """A Discord message with files: payload_json plus files[n], each attachment declared."""
    boundary = f"hshub{secrets.token_hex(12)}"
    body = {**payload, "attachments": [{"id": i, "filename": name} for i, (name, _) in enumerate(files)]}
    parts = [
        f'--{boundary}\r\nContent-Disposition: form-data; name="payload_json"\r\n'
        f"Content-Type: application/json\r\n\r\n".encode()
        + json.dumps(body).encode()
        + b"\r\n"
    ]
    for i, (name, data) in enumerate(files):
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="files[{i}]"; filename="{name}"\r\n'
            f"Content-Type: image/png\r\n\r\n".encode()
            + data
            + b"\r\n"
        )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def board_for(store: Any, cfg: ws.CorpCfg, now: datetime) -> dict[str, Any] | None:
    """The corp's board, or None when both its White Stars are hidden."""
    slots = slots_for(store, cfg, now)
    if all(st.get("hidden") for st in slots):
        return None
    parts = []
    for st in slots:
        nxt = store.ws_signups(cfg.corporation_id, st["slot"], st["cycle"])
        running = (
            store.ws_signups(cfg.corporation_id, st["slot"], st["running_cycle"])
            if st.get("running_cycle")
            else []
        )
        parts.append((st, nxt, running))
    return ws.board_payload(corp_name(store, cfg.corporation_id), cfg, parts)


def sync_boards(store: Any, rest: Rest, channel: str, now: datetime) -> dict[str, int]:
    """Make the channel show the header and one board per visible corp, in order, current."""
    stats = {"posted": 0, "edited": 0, "deleted": 0}
    state = store.ws_boards(channel) or {"header": None, "boards": []}
    base = f"/channels/{channel}/messages"

    def send(method: str, path: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Send a board; without the Embed Links permission (Discord code 50013), send it as text."""
        status, body = rest.call(method, path, ws.sendable(payload))
        if status == 403 and body.get("code") == MISSING_PERMISSIONS and payload.get("embeds"):
            status, body = rest.call(method, path, ws.sendable(ws.as_text(payload)))
        return status, body

    def post(payload: dict[str, Any]) -> str | None:
        status, body = send("POST", base, payload)
        stats["posted"] += 1
        if status < 300 and "id" in body:
            return str(body["id"])
        # Discord says what it rejected (field paths, no secrets): log it to fix the payload.
        runtime.log_event("ws_post_failed", status=status, error=json.dumps(body)[:800])
        return None

    def delete(mid: str) -> None:
        rest.call("DELETE", f"{base}/{mid}")
        stats["deleted"] += 1

    cfgs = ws.corps_config()
    hidden = [
        (c.corporation_id, corp_name(store, c.corporation_id))
        for c in cfgs
        if all(st.get("hidden") for st in slots_for(store, c, now))
    ]
    header = ws.header_payload(hidden)
    h = state.get("header")
    rebuild = h is None
    if h and h.get("hash") != ws.payload_hash(header):
        status, _ = send("PATCH", f"{base}/{h['id']}", header)
        stats["edited"] += 1
        rebuild = status == 404  # deleted by someone: everything after it must be re-posted
        if not rebuild:
            h["hash"] = ws.payload_hash(header)
    if rebuild:
        if h:
            delete(h["id"])
        for b in state["boards"]:
            delete(b["message_id"])
        mid = post(header)
        state = {"header": {"id": mid, "hash": ws.payload_hash(header)} if mid else None, "boards": []}
        if mid is None:
            store.ws_save_boards(channel, state)
            return stats

    desired = [(cfg, p) for cfg in cfgs if (p := board_for(store, cfg, now)) is not None]
    boards = state["boards"]
    keep = 0
    while (
        keep < min(len(boards), len(desired)) and boards[keep]["corp_id"] == desired[keep][0].corporation_id
    ):
        b, payload = boards[keep], desired[keep][1]
        if b.get("hash") != ws.payload_hash(payload):
            status, body = send("PATCH", f"{base}/{b['message_id']}", payload)
            stats["edited"] += 1
            if status >= 300 and status != 404:
                runtime.log_event("ws_edit_failed", status=status, error=json.dumps(body)[:800])
            if status == 404:
                break  # deleted by someone: re-post it and everything after it
            b["hash"] = ws.payload_hash(payload)
        keep += 1
    for b in boards[keep:]:
        delete(b["message_id"])
    state["boards"] = boards[:keep]
    for cfg, payload in desired[keep:]:
        mid = post(payload)
        if mid is None:
            break
        state["boards"].append(
            {"corp_id": cfg.corporation_id, "message_id": mid, "hash": ws.payload_hash(payload)}
        )
    store.ws_save_boards(channel, state)
    return stats


def dismiss(app_id: str, token: str) -> None:
    """Delete a member's private panel (the interaction's own message; no bot token needed)."""
    if not (app_id.isdigit() and token.replace("-", "").replace("_", "").replace(".", "").isalnum()):
        return
    time.sleep(1.5)  # let them see the confirmation
    runtime.http_request(f"{API}/webhooks/{app_id}/{token}/messages/@original", method="DELETE", timeout=5.0)


def tick(event: dict[str, Any], _ctx: Any) -> dict[str, Any]:
    """Every minute, and on request after a change: advance White Stars and update the boards."""
    if isinstance(event.get("dismiss"), dict):
        d = event["dismiss"]
        dismiss(str(d.get("app_id", "")), str(d.get("token", "")))
        return {"dismissed": True}
    channel = os.environ.get("WS_CHANNEL_ID", "")
    token = runtime.secret("BOT_TOKEN_SECRET_ARN")
    if not channel.isdigit() or token is None:
        return {"skipped": "not configured"}
    store = runtime.store()
    if not control.enabled(store, "ws_boards"):
        return {"skipped": "switched off on the control panel"}
    owner = f"ws-{time.time_ns()}"
    for _attempt in range(10 if event.get("refresh") else 1):
        if store.acquire_lease("ws-boards", owner, 50):
            break
        time.sleep(1)
    else:
        return {"skipped": "busy"}
    try:
        stats = sync_boards(store, Rest(token), channel, now_utc())
        runtime.log_event("ws_boards", **stats)
        return stats
    finally:
        store.release_lease("ws-boards", owner)


handler = tick
