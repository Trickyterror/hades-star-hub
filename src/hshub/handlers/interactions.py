"""POST /discord/interactions: Discord slash commands over HTTP (no always-on bot)."""

from __future__ import annotations

import json
import os
import time
from datetime import UTC, datetime
from typing import Any

from .. import commands, control, corp_names, discord, iceboost, runtime, search
from ..models import HEX64
from ..store import name_key
from . import welcome as welcome_handler
from . import ws_signups
from .api import active_white_stars_for, featured_ids

MAX_BODY = 64 * 1024
API = "https://discord.com/api/v10"
MEMBER_CACHE_S = 300  # player-name suggestions use a list of our corps' members this fresh
_members: tuple[float, list[dict[str, Any]]] = (0.0, [])


def handler(event: dict[str, Any], _ctx: Any) -> dict[str, Any]:
    h = runtime.headers(event)
    try:
        body = runtime.body_bytes(event, MAX_BODY)
    except ValueError:
        return runtime.respond(413)
    if not discord.verify(
        runtime.env("DISCORD_PUBLIC_KEY"),
        h.get("x-signature-ed25519", ""),
        h.get("x-signature-timestamp", ""),
        body,
    ):
        return runtime.respond(401, {"message": "invalid request signature"})

    interaction = json.loads(body)
    kind = interaction.get("type")
    if kind == discord.PING:
        return runtime.respond(200, {"type": discord.PONG})
    store = runtime.store()
    try:
        if kind == discord.AUTOCOMPLETE:
            focused: dict[str, Any] = next(
                (o for o in interaction.get("data", {}).get("options", []) if o.get("focused")), {}
            )
            if focused.get("name") in ("corp",) or interaction.get("data", {}).get("name") == "corp":
                typed = str(focused.get("value", ""))
                return runtime.respond(200, discord.autocomplete(commands.suggest_corps(store, typed)))
            if interaction.get("data", {}).get("name") == "me":
                return runtime.respond(200, suggest_own_accounts(store, interaction))
            return runtime.respond(200, suggest_players(store, interaction))
        custom_id = str(interaction.get("data", {}).get("custom_id", ""))
        if kind in (discord.MESSAGE_COMPONENT, ws_signups.MODAL_SUBMIT) and custom_id.startswith("ws:"):
            runtime.log_event("ws", action=custom_id[:5])
            return runtime.respond(200, ws_signups.handle(store, interaction))
        if kind in (discord.MESSAGE_COMPONENT, ws_signups.MODAL_SUBMIT) and custom_id.startswith("ice:"):
            return runtime.respond(200, ice_press(store, interaction, custom_id))
        if kind in (discord.MESSAGE_COMPONENT, ws_signups.MODAL_SUBMIT) and custom_id.startswith("ctl:"):
            return runtime.respond(200, control_press(store, interaction, custom_id))
        if kind in (discord.MESSAGE_COMPONENT, ws_signups.MODAL_SUBMIT) and custom_id.startswith("wel:"):
            return runtime.respond(
                200, welcome_handler.handle(store, interaction, os.environ.get("SITE_URL", ""))
            )
        if kind == discord.MESSAGE_COMPONENT:
            runtime.log_event("button", custom_id=custom_id[:8])
            return runtime.respond(200, press_link_button(store, interaction))
        if kind != discord.APPLICATION_COMMAND:
            return runtime.respond(400)
        name = interaction.get("data", {}).get("name")
        runtime.log_event("command", name=name)
        if name in DEFERRED:
            return runtime.respond(200, defer(name, interaction))
        reply = dispatch(
            name, discord.options(interaction), store, os.environ.get("SITE_URL", ""), interaction
        )
    except Exception:
        runtime.log.exception("interaction failed")
        reply = discord.message("Something went wrong. Please try again later.", ephemeral=True)
    return runtime.respond(200, reply)


def dispatch(
    name: str | None,
    opts: dict[str, Any],
    store: Any,
    site_url: str,
    interaction: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if name == "site":
        return discord.message(site_url or "The website isn't configured yet.", ephemeral=True)
    if name == "control":
        asked = interaction or {}
        _uid, _u, roles = _invoker(asked)
        if not _in_our_server(asked) or not set(roles) & control.role_ids():
            return discord.message("The control panel is for the 4H role.", ephemeral=True)
        return {"type": discord.CHANNEL_MESSAGE, "data": {**control.panel(store), "flags": discord.EPHEMERAL}}
    if name == "help":
        return {
            "type": discord.CHANNEL_MESSAGE,
            "data": {**commands.help_reply(), "flags": discord.EPHEMERAL},
        }
    if name in ("link", "unlink", "me", "stats"):
        return link_command(name, opts, store, site_url, interaction or {})
    query = str(opts.get("name", ""))[:64]
    if name == "player":
        matches = store.find_player(query)
        if not matches:
            return discord.message(
                f"No player named **{discord.esc(query)}** has been seen yet.", ephemeral=True
            )
        level = opts.get("level")
        dark = opts.get("dark")
        out = [
            discord.render_player(
                store.get_player(m["player_id"]) or m,
                int(level) if level is not None else None,
                True if dark is None else bool(dark),
            )
            for m in matches[:3]
        ]
        return discord.message("\n\n".join(out))
    if name == "corp":
        cid = corp_names.find_by_display_name(query)  # "titans o terror" as well as the game's name
        if cid is None:
            corps = store.find_corp(query)
            if not corps:
                return discord.message(
                    f"No corporation named **{discord.esc(query)}** found.", ephemeral=True
                )
            cid = corps[0]["corporation_id"]
        corp = store.get_corp(cid)
        if corp is None:
            return discord.message(f"No corporation named **{discord.esc(query)}** found.", ephemeral=True)
        shown = corp_names.display(
            {"corp": corp, "ws": store.corp_white_stars(cid, 5), "live": active_white_stars_for(store, cid)},
            by_name=corp_names.known_names(store),
        )
        return discord.message(discord.render_corp(shown["corp"], shown["ws"], site_url, shown["live"]))
    return discord.message("Unknown command.", ephemeral=True)


# ---------------------------------------------------------------- the 4H control panel


def _gate(store: Any, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    raw = next((s for s in store.quantum_star_states() if s["corporation_id"] == cfg["corp"]), None)
    return list((raw or {}).get("gate_members") or [])


PAGE = 25  # Discord's most options in one dropdown


def _picker(store: Any, cfg: dict[str, Any], page: int) -> dict[str, Any]:
    """The private member picker: one dropdown of gate members, with buttons to flip pages."""
    names = sorted(_gate(store, cfg), key=lambda m: m["name"].casefold())
    pages = max(1, -(-len(names) // PAGE))
    page = min(max(page, 0), pages - 1)
    shown = names[page * PAGE : (page + 1) * PAGE]
    if not shown:
        return {"content": "No gate members yet.", "components": []}
    span = f"{shown[0]['name'][:15]} – {shown[-1]['name'][:15]}"
    rows: list[dict[str, Any]] = [{"type": 1, "components": [{
        "type": 3, "custom_id": "ice:pick", "placeholder": f"Pick a member ({span})"[:150],
        "options": [{"label": m["name"][:100], "value": m["player_id"]} for m in shown],
    }]}]  # fmt: skip
    if pages > 1:
        rows.append({"type": 1, "components": [
            {"type": 2, "style": 2, "label": "◀ Previous names", "custom_id": f"ice:pg:{page - 1}",
             "disabled": page == 0},
            {"type": 2, "style": 2, "label": "Next names ▶", "custom_id": f"ice:pg:{page + 1}",
             "disabled": page >= pages - 1},
        ]})  # fmt: skip
    text = f"Pick the member to give extra boosts to (page {page + 1} of {pages})." if pages > 1 else (
        "Pick the member to give extra boosts to.")  # fmt: skip
    return {"content": text, "components": rows}


def _modal(custom_id: str, title: str, boxes: list[dict[str, Any]]) -> dict[str, Any]:
    rows = [{"type": 1, "components": [{"type": 4, "required": True, **b}]} for b in boxes]
    return {"type": 9, "data": {"custom_id": custom_id, "title": title, "components": rows}}


def ice_press(store: Any, interaction: dict[str, Any], custom_id: str) -> dict[str, Any]:
    """The ice boost post's buttons, the member picker and the forms. 4H only, on every press."""
    uid, _u, roles = _invoker(interaction)
    if not _in_our_server(interaction) or not set(roles) & control.role_ids():
        return discord.message("Only 4H can change the ice boost monitor.", ephemeral=True)
    cfg = iceboost.config()
    if not cfg:
        return discord.message("The ice boost monitor is off.", ephemeral=True)
    parts = custom_id.split(":")
    action = parts[1] if len(parts) > 1 else ""
    if action == "a":  # open the private picker
        return {
            "type": discord.CHANNEL_MESSAGE,
            "data": {**_picker(store, cfg, 0), "flags": discord.EPHEMERAL},
        }
    if action == "pg":  # flip the picker's page
        page = int(parts[2]) if len(parts) > 2 and parts[2].lstrip("-").isdigit() else 0
        return {"type": discord.UPDATE_MESSAGE, "data": _picker(store, cfg, page)}
    if action == "pick":  # a member picked: ask how many, and why
        values = interaction.get("data", {}).get("values") or []
        member = next((m for m in _gate(store, cfg) if values and m["player_id"] == values[0]), None)
        if member is None:
            return discord.message("That member isn't on the gate list any more.", ephemeral=True)
        cur = ((store.ws_boards(iceboost.KEY + cfg["corp"]) or {}).get("extras") or {}).get(
            member["player_id"]
        ) or {}
        return _modal(f"ice:am:{member['player_id']}", f"Extra boosts: {member['name']}"[:45], [
            {"custom_id": "n", "label": "Extra boosts (0 takes them away)", "style": 1, "max_length": 2,
             "value": str(cur.get("n") or 1)},
            {"custom_id": "note", "label": "Why they earned it", "style": 2, "max_length": 200,
             "required": False, **({"value": cur["note"]} if cur.get("note") else {})},
        ])  # fmt: skip
    if action == "r":  # pick whose extra boosts to take away
        data = store.ws_boards(iceboost.KEY + cfg["corp"]) or {}
        return {
            "type": discord.CHANNEL_MESSAGE,
            "data": {**iceboost.removal_picker(data), "flags": discord.EPHEMERAL},
        }
    if action == "ra":  # reset everyone: ask first
        data = store.ws_boards(iceboost.KEY + cfg["corp"]) or {}
        return {"type": discord.UPDATE_MESSAGE, "data": iceboost.reset_confirm(data)}
    if action == "rn":
        return {"type": discord.UPDATE_MESSAGE, "data": {"content": "Nothing changed.", "components": []}}
    if action == "ray":
        now = iceboost.parse_now()
        data, _v, _body = iceboost.build(store, cfg, now)
        n = len(data.get("extras") or {})
        new = {**data, "extras": {}}
        new.pop("shown", None)
        store.ws_save_boards(iceboost.KEY + cfg["corp"], new)
        runtime.log_event("ice_boost_reset", by=uid, members=n)
        return {
            "type": discord.UPDATE_MESSAGE,
            "data": {
                "content": f"✅ Reset {n} member{'s' * (n != 1)} to the default 2. "
                "The ice boost post updates within a minute.",
                "components": [],
            },
        }
    if action == "rm":
        values = interaction.get("data", {}).get("values") or []
        now = iceboost.parse_now()
        data, v, _body = iceboost.build(store, cfg, now)
        extra = (data.get("extras") or {}).get(values[0] if values else "")
        if not extra:
            return {
                "type": discord.UPDATE_MESSAGE,
                "data": {"content": "They have no extra boosts now.", "components": []},
            }
        member = {"player_id": values[0], "name": extra.get("name") or "That member"}
        new, reply = iceboost.assign(data, v, member, 0, "", uid, now)
        new.pop("shown", None)
        store.ws_save_boards(iceboost.KEY + cfg["corp"], new)
        runtime.log_event("ice_boost_remove", by=uid)
        return {
            "type": discord.UPDATE_MESSAGE,
            "data": {"content": f"✅ {reply} The ice boost post updates within a minute.", "components": []},
        }
    if action == "p":
        return _modal("ice:pm", "Set the base count", [
            {"custom_id": "count", "label": f"Bases destroyed toward the ice planet (of {cfg['per_ice']})",
             "style": 1, "max_length": 3},
        ])  # fmt: skip
    now = iceboost.parse_now()
    got = ws_signups.modal_values(interaction.get("data", {}))
    data, v, _body = iceboost.build(store, cfg, now)
    if action == "am":
        pid = parts[2] if len(parts) > 2 else ""
        member = next((m for m in _gate(store, cfg) if m["player_id"] == pid), None)
        if member is None:
            return discord.message("That member isn't on the gate list any more.", ephemeral=True)
        try:
            n = int(got.get("n", "").strip())
        except ValueError:
            return discord.message("Extra boosts must be a number.", ephemeral=True)
        new, reply = iceboost.assign(data, v, member, n, got.get("note", ""), uid, now)
        if new is data:
            return discord.message(reply, ephemeral=True)
        new.pop("shown", None)  # the post updates on the next minute
        store.ws_save_boards(iceboost.KEY + cfg["corp"], new)
        runtime.log_event("ice_boost_assign", by=uid, n=n)
        return {
            "type": discord.UPDATE_MESSAGE,
            "data": {"content": f"✅ {reply} The ice boost post updates within a minute.", "components": []},
        }
    if action == "pm":
        try:
            count = int(got.get("count", "").strip())
        except ValueError:
            return discord.message("The base count must be a number.", ephemeral=True)
        if not 0 <= count < 1000:
            return discord.message("The base count must be between 0 and 999.", ephemeral=True)
        data = {**data, "planets": count, "since": now.isoformat()}
        runtime.log_event("ice_boost_planets", by=uid, count=count)
        data, _v, body = iceboost.build(store, cfg, now, data)
        data["shown"] = iceboost.shown_hash(body)
        store.ws_save_boards(iceboost.KEY + cfg["corp"], data)
        return {"type": discord.UPDATE_MESSAGE, "data": body}
    return discord.message("Unknown button.", ephemeral=True)


def control_press(store: Any, interaction: dict[str, Any], custom_id: str) -> dict[str, Any]:
    """A switch, the schedule form or its submission. 4H only, checked on every press."""
    uid, _u, roles = _invoker(interaction)
    if not _in_our_server(interaction) or not set(roles) & control.role_ids():
        return discord.message("The control panel is for the 4H role.", ephemeral=True)
    action = custom_id.split(":")[1] if ":" in custom_id else ""
    if action == "t":
        feature = custom_id.split(":", 2)[2]
        if feature not in control.FEATURES:
            return discord.message("Unknown feature.", ephemeral=True)
        control.toggle(store, feature, uid)
        runtime.log_event("control", who=uid, toggled=feature)
    elif action == "qs":
        return control.plan_modal(store)
    elif action == "qr":
        control.reset_plan(store, uid)
        runtime.log_event("control", who=uid, reset="qs_plan")
    elif action == "qsm":
        got = ws_signups.modal_values(interaction.get("data", {}))
        try:
            control.save_plan(store, got.get("steps", ""), got.get("warnings", ""), got.get("last", ""), uid)
        except ValueError as exc:
            return discord.message(f"Not saved: {exc}.", ephemeral=True)
        runtime.log_event("control", who=uid, saved="qs_plan")
    elif action != "r":
        return discord.message("Unknown control.", ephemeral=True)
    return {"type": discord.UPDATE_MESSAGE, "data": control.panel(store)}


# ---------------------------------------------------------------- slower commands

DEFERRED = {"player", "corp", "me", "stats", "Titans stats", "compare", "whitestar", "flareup",
            "rse", "vs", "tech", "inactive", "qsstatus", "qsfull", "unlinked", "rseplace"}  # fmt: skip
PUBLIC = {"qsstatus", "qsfull"}  # everyone in the channel sees the answer
SERVER_ONLY = {"me", "stats", "Titans stats", "rse", "tech", "inactive", "unlinked", "rseplace"}
DEFERRED_REPLY = 5  # "thinking…", edited later


def defer(name: str, interaction: dict[str, Any]) -> dict[str, Any]:
    """Check who may ask, then hand the request to the commands worker and say "thinking…"."""
    opts = discord.options(interaction)
    uid, _uname, roles = _invoker(interaction)
    if name in SERVER_ONLY and not _in_our_server(interaction):
        return discord.message("Use this command in the corp's Discord server.", ephemeral=True)
    if name == "inactive" and not _is_officer(roles):
        return discord.message("Only officers can see the activity list.", ephemeral=True)
    if name == "rseplace" and not _is_officer(roles):
        return discord.message("Only officers can record Red Star Event places.", ephemeral=True)
    if name == "unlinked" and not _is_officer(roles):
        return discord.message("Only officers can see who isn't linked.", ephemeral=True)
    data = interaction.get("data", {})
    target = str(data.get("target_id") or opts.get("member") or "")
    request = {
        "name": name,
        "opts": {k: v for k, v in opts.items() if k not in ("member", "share")},
        "user": uid,
        "target": target,
        "target_name": _resolved_member(interaction, target) if target else "",
        "app_id": str(interaction.get("application_id", "")),
        "token": str(interaction.get("token", "")),
    }
    worker = os.environ.get("COMMANDS_WORKER", "")
    if not worker or not invoke_worker(worker, request):
        return discord.message(
            "I couldn't look that up right now. Please try again in a minute.", ephemeral=True
        )
    private = (not opts.get("share") or name in ("inactive", "unlinked", "rseplace")) and name not in PUBLIC
    return {"type": DEFERRED_REPLY, "data": {"flags": discord.EPHEMERAL} if private else {}}


def invoke_worker(function: str, request: dict[str, Any]) -> bool:
    try:
        import boto3

        boto3.client("lambda").invoke(
            FunctionName=function, InvocationType="Event", Payload=json.dumps(request).encode()
        )
        return True
    except Exception:
        runtime.log.exception("commands worker not invoked")
        return False


def suggest_own_accounts(store: Any, interaction: dict[str, Any]) -> dict[str, Any]:
    uid, _n, _r = _invoker(interaction)
    links = [v for v in store.player_links(uid) if v["status"] == "approved"]
    return discord.autocomplete([(v["player_name"], v["player_id"]) for v in links])


# ---------------------------------------------------------------- linking


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _invoker(interaction: dict[str, Any]) -> tuple[str, str, list[str]]:
    """(user id, display name, role ids) of whoever used the command or pressed the button."""
    member = interaction.get("member") or {}
    user = member.get("user") or interaction.get("user") or {}
    name = member.get("nick") or user.get("global_name") or user.get("username") or "?"
    return str(user.get("id", "")), str(name), [str(r) for r in member.get("roles") or []]


def _in_our_server(interaction: dict[str, Any]) -> bool:
    guild = os.environ.get("DISCORD_GUILD_ID", "")
    return bool(guild) and str(interaction.get("guild_id", "")) == guild


def _is_officer(roles: list[str]) -> bool:
    officer_roles = {r.strip() for r in os.environ.get("OFFICER_ROLE_IDS", "").split(",") if r.strip()}
    return bool(officer_roles & set(roles))


def _resolved_member(interaction: dict[str, Any], user_id: str) -> str:
    """A display name for a member picked in a user option."""
    res = interaction.get("data", {}).get("resolved", {})
    m = (res.get("members") or {}).get(user_id) or {}
    u = (res.get("users") or {}).get(user_id) or {}
    return str(m.get("nick") or u.get("global_name") or u.get("username") or user_id)


def our_members(store: Any) -> list[dict[str, Any]]:
    """Current members of our corps (cached briefly: autocomplete runs on every keystroke)."""
    global _members
    at, cached = _members
    if time.monotonic() - at < MEMBER_CACHE_S and cached:
        return cached
    names = {c["corporation_id"]: c["name"] for c in store.list_corps()}
    out = []
    for cid in featured_ids() or list(names):
        for m in store.corp_members(cid):
            out.append({**m, "corporation_name": names.get(cid)})
    _members = (time.monotonic(), out)
    return out


def suggest_players(store: Any, interaction: dict[str, Any]) -> dict[str, Any]:
    typed = next(
        (str(o.get("value", "")) for o in interaction.get("data", {}).get("options", []) if o.get("focused")),
        "",
    )
    members = our_members(store)
    if search.fold(typed):  # "tricky" finds "Ƭʀιƈӄʏ Ф ᴛɛʀʀօƦ"
        exact = [m for m in members if name_key(typed) in name_key(m["name"])]
        hits = exact + [m for m in search.rank(members, typed, limit=50) if m not in exact]
    else:
        hits = sorted(members, key=lambda m: -m.get("total_runs", 0))
    return discord.autocomplete([(player_label(store, m, members), m["player_id"]) for m in hits])


def player_label(store: Any, m: dict[str, Any], members: list[dict[str, Any]]) -> str:
    """A suggestion's text: name and corp. Two accounts with the same name (one person's main
    and alt, say) also show their Red Star count and whether one is linked, to tell them apart."""
    label = f"{m['name']} · {m.get('corporation_name') or '?'}"
    if sum(1 for x in members if x["name"] == m["name"]) > 1:
        label += f" · {int(m.get('total_runs') or 0):,} Red Stars"
        if store.player_link_holder(m["player_id"]):
            label += " · linked"
    return label


def _player_from_option(store: Any, value: Any) -> dict[str, Any] | None:
    """The player picked from the suggestions (their id), or typed by exact name."""
    value = str(value or "").strip()
    if not HEX64.match(value):
        found = store.find_player(value[:64])
        if len(found) != 1:
            return None
        value = found[0]["player_id"]
    player: dict[str, Any] | None = store.get_player(value)
    return player


def post_approval_request(payload: dict[str, Any]) -> bool:
    """Post the officers' approval message. False if it couldn't be posted."""
    channel = os.environ.get("LINK_CHANNEL_ID", "")
    token = runtime.secret("BOT_TOKEN_SECRET_ARN")
    if not channel.isdigit() or token is None:
        return False
    status, _h, _b = runtime.http_request(
        f"{API}/channels/{channel}/messages",
        method="POST",
        data=json.dumps(payload).encode(),
        hdrs={"authorization": f"Bot {token}", "content-type": "application/json"},
        timeout=2.0,  # Discord wants the interaction answered within 3 seconds
    )
    if status >= 300:
        runtime.log_event("approval_post_failed", status=status)
        return False
    return True


def link_command(
    name: str, opts: dict[str, Any], store: Any, site_url: str, interaction: dict[str, Any]
) -> dict[str, Any]:
    if not _in_our_server(interaction):
        return discord.message("Use this command in the corp's Discord server.", ephemeral=True)
    uid, uname, roles = _invoker(interaction)
    officer = _is_officer(roles)
    target = str(opts.get("member") or "")

    if name == "me" or name == "stats":
        who = uid if name == "me" else target
        links = store.player_links(who)
        approved = [v for v in links if v["status"] == "approved"]
        if not approved:
            if name == "me":
                pending = " Your request is waiting for an officer." if links else ""
                return discord.message(
                    f"You haven't linked an in-game player yet.{pending} Use `/link` to link yours.",
                    ephemeral=True,
                )
            return discord.message(f"<@{who}> hasn't linked an in-game player.", ephemeral=True)
        main = approved[0]  # the primary account
        p = store.get_player(main["player_id"]) or {"name": main["player_name"]}
        text = discord.render_player(p, None, True)
        if len(approved) > 1:
            text += "\nAlts: " + ", ".join(f"**{discord.esc(v['player_name'])}**" for v in approved[1:])
        if site_url:
            text += f"\n<{site_url}/#/player/{main['player_id']}>"
        return discord.message(text)

    if name == "unlink":
        who = target or uid
        if who != uid and not officer:
            return discord.message("Only officers can unlink another member.", ephemeral=True)
        only = None
        if opts.get("player"):
            picked = _player_from_option(store, opts.get("player"))
            if picked is None:
                return discord.message("I couldn't find that player.", ephemeral=True)
            only = picked["player_id"]
        gone = store.unlink(who, only)
        runtime.log_event("unlink", by_officer=who != uid, count=gone)
        whose = "Your" if who == uid else f"<@{who}>'s"
        what = "link was" if gone == 1 else "links were"
        return discord.message(
            f"{whose} {what} removed." if gone else "There was no link to remove.", ephemeral=True
        )

    # /link
    player = _player_from_option(store, opts.get("player"))
    if player is None:
        return discord.message(
            "I couldn't find that player. Pick your name from the list as you type.", ephemeral=True
        )
    pid, pname = player["player_id"], player["name"]
    holder = store.player_link_holder(pid)
    if target:
        if not officer:
            return discord.message("Only officers can link another member.", ephemeral=True)
        if store.set_link(target, _resolved_member(interaction, target), pid, pname, uid, _now()) == "taken":
            return discord.message(
                f"**{discord.esc(pname)}** is already linked to <@{holder}>. Unlink them first.",
                ephemeral=True,
            )
        runtime.log_event("link", direct=True)
        return discord.message(f"Linked <@{target}> to **{discord.esc(pname)}**.", ephemeral=True)

    if holder == uid:
        return discord.message(f"You're already linked to **{discord.esc(pname)}**.", ephemeral=True)
    if holder:
        return discord.message(
            f"**{discord.esc(pname)}** is already linked to another member. Ask an officer if that's wrong.",
            ephemeral=True,
        )
    already = [v["player_name"] for v in store.player_links(uid) if v["status"] == "approved"]
    store.request_link(uid, uname, pid, pname, _now())
    corp = store.get_corp(player.get("corporation_id") or "") if player.get("corporation_id") else None
    posted = post_approval_request(
        discord.link_request_message(uid, uname, player, corp["name"] if corp else None, site_url, already)
    )
    runtime.log_event("link_requested", posted=posted)
    if not posted:
        return discord.message(
            f"Your request to link **{discord.esc(pname)}** is saved, but I couldn't notify the officers. "
            "Please ask one to approve it with `/link member:@you`.",
            ephemeral=True,
        )
    return discord.message(
        f"Thanks! Your request to link **{discord.esc(pname)}** is waiting for an officer to approve it.",
        ephemeral=True,
    )


def press_link_button(store: Any, interaction: dict[str, Any]) -> dict[str, Any]:
    parsed = discord.parse_link_button(str(interaction.get("data", {}).get("custom_id", "")))
    if parsed is None or not _in_our_server(interaction):
        return discord.message("That button isn't recognised.", ephemeral=True)
    action, member_id, pid = parsed
    officer_id, _name, roles = _invoker(interaction)
    if not _is_officer(roles):
        return discord.message("Only officers can approve or reject link requests.", ephemeral=True)
    link = next((v for v in store.player_links(member_id) if v["player_id"] == pid), None)
    pname = link["player_name"] if link else "that player"
    result = store.decide_link(member_id, pid, action == "a", officer_id, _now())
    runtime.log_event("link_decided", result=result)
    if result == "approved":
        return discord.update(
            f"✅ <@{member_id}> is linked to **{discord.esc(pname)}**. Approved by <@{officer_id}>."
        )
    if result == "rejected":
        return discord.update(
            f"❌ <@{member_id}>'s request for **{discord.esc(pname)}** was rejected by <@{officer_id}>."
        )
    if result == "taken":
        holder = store.player_link_holder(pid)
        return discord.message(
            f"**{discord.esc(pname)}** is already linked to <@{holder}>. Unlink them first.", ephemeral=True
        )
    return discord.update(f"ℹ️ This request for <@{member_id}> was already handled or replaced.")
