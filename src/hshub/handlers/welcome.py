"""The new-member welcome's Discord side (messages in hshub/welcome.py).

poll() runs every minute with the White Star ops job: it answers new join messages in the
recruitment channel. handle() answers the welcome's buttons and menus, inside Discord's three
seconds, so its Discord calls are short and few.
"""

from __future__ import annotations

import json
import os
from typing import Any

from .. import discord, runtime, welcome
from .ws_signups import Rest, modal_values

API = "https://discord.com/api/v10"
STATE = "welcome"  # the last join message seen (store.ws_boards)
QUICK_S = 1.2  # each Discord call made while answering a button


# ---------------------------------------------------------------- joins


def poll(store: Any, rest: Rest, cfg: dict[str, Any]) -> int:
    """Welcome everyone who joined since the last look. Returns how many were welcomed."""
    channel = cfg["channel"]
    state = store.ws_boards(STATE) or {}
    after = state.get("after")
    path = f"/channels/{channel}/messages?limit=50" + (f"&after={after}" if after else "")
    status, body = rest.call("GET", path)
    msgs: Any = body
    if status != 200 or not isinstance(msgs, list):
        runtime.log_event("welcome_read_failed", status=status)
        return 0
    msgs = sorted(msgs, key=lambda m: int(m["id"]))
    if not msgs:
        return 0
    if after is None:  # first run: start from now, don't welcome old joins
        store.ws_save_boards(STATE, {"after": msgs[-1]["id"]})
        return 0
    done = 0
    for m in msgs:
        user = m.get("author") or {}
        if (
            m.get("type") == welcome.JOIN_MESSAGE
            and not user.get("bot")
            and str(user.get("id", "")).isdigit()
        ):
            uid = str(user["id"])
            s, b = rest.call("POST", f"/channels/{channel}/messages", welcome.welcome(cfg, uid, m["id"]))
            if s >= 300:
                runtime.log_event("welcome_post_failed", status=s, error=json.dumps(b)[:300])
                break  # try again next minute, from this join
            done += 1
        store.ws_save_boards(STATE, {"after": m["id"]})
    if done:
        runtime.log_event("welcomed", count=done)
    return done


# ---------------------------------------------------------------- buttons


def _quick(method: str, path: str, payload: dict[str, Any] | None = None) -> tuple[int, Any]:
    token = runtime.secret("BOT_TOKEN_SECRET_ARN")
    if token is None:
        return 0, None
    status, _h, body = runtime.http_request(
        f"{API}{path}",
        method=method,
        data=json.dumps(payload).encode() if payload is not None else None,
        hdrs={
            "authorization": f"Bot {token}",
            "content-type": "application/json",
            "x-audit-log-reason": "Titans Star Hub welcome",
        },
        timeout=QUICK_S,
    )
    try:
        parsed = json.loads(body) if body else None
    except ValueError:
        parsed = None
    if status >= 300:
        runtime.log_event("welcome_call_failed", method=method, status=status)
    return status, parsed


def _add_role(guild: str, uid: str, role: str) -> bool:
    return _quick("PUT", f"/guilds/{guild}/members/{uid}/roles/{role}")[0] in (200, 204)


def _presser(interaction: dict[str, Any]) -> tuple[str, str, list[str]]:
    member = interaction.get("member") or {}
    user = member.get("user") or interaction.get("user") or {}
    name = member.get("nick") or user.get("global_name") or user.get("username") or "?"
    return str(user.get("id", "")), str(name), [str(r) for r in member.get("roles") or []]


def _update(payload: dict[str, Any]) -> dict[str, Any]:
    return {"type": discord.UPDATE_MESSAGE, "data": payload}


def handle(store: Any, interaction: dict[str, Any], site_url: str = "") -> dict[str, Any]:
    cfg = welcome.config()
    guild = os.environ.get("DISCORD_GUILD_ID", "")
    parsed = welcome.parse(str(interaction.get("data", {}).get("custom_id", "")))
    if not cfg or parsed is None or str(interaction.get("guild_id", "")) != guild:
        return discord.message("That button isn't recognised.", ephemeral=True)
    action, key, uid = parsed
    who, who_name, roles = _presser(interaction)
    approver = any(r in {str(x) for x in cfg.get("approver_roles", [])} for r in roles)
    runtime.log_event("welcome_button", action=action, self=who == uid)

    if action in ("a", "x"):  # the officers' approval
        if not approver:
            return discord.message(
                "Only Officers, First Officers, Horsemen and 4H can approve new members.", ephemeral=True
            )
        corp = welcome.corp(cfg, key)
        if corp is None:
            return discord.message("That corporation isn't configured.", ephemeral=True)
        if action == "x":
            return discord.update(
                f"✖️ <@{uid}>'s request to join **{corp['name']}** was declined by <@{who}>."
            )
        ok = _add_role(guild, uid, cfg["member_role"])
        corp_ok = not corp.get("role") or _add_role(guild, uid, str(corp["role"]))
        if not ok:
            return discord.message(
                "I couldn't give the Titans Members role. Check that my role (ToTxBoT) is above it "
                "and I have Manage Roles, or give it by hand.",
                ephemeral=True,
            )
        _quick("POST", f"/channels/{cfg['channel']}/messages", welcome.approved_note(cfg, uid, key))
        extra = "" if corp_ok else f" (I couldn't give the **{key}** role; please add it by hand.)"
        return discord.update(
            f"✅ <@{uid}> is now a **Titans Member** of **{corp['name']}**. Approved by <@{who}>.{extra}"
        )

    if who != uid and not approver:
        return discord.message(
            f"These buttons are for <@{uid}>. Welcome to you too, though! 🚀", ephemeral=True
        )

    if action == "m":
        return _update(welcome.pick_corp(cfg, uid))
    if action == "b":  # change their answer: a visitor going back gives up the Guest role and tag
        if who != uid or cfg["guest_role"] in roles:
            _quick("DELETE", f"/guilds/{guild}/members/{uid}/roles/{cfg['guest_role']}")
            name = who_name if who == uid else _member_name(guild, uid)
            if welcome.untagged(name) != name:
                _quick("PATCH", f"/guilds/{guild}/members/{uid}", {"nick": welcome.untagged(name) or None})
        return _update(welcome.back(cfg, uid))
    if action == "c":
        if welcome.corp(cfg, key) is None:
            return discord.message("That corporation isn't configured.", ephemeral=True)
        name = who_name if who == uid else _member_name(guild, uid)
        posted = (
            _quick(
                "POST",
                f"/channels/{cfg['approval_channel']}/messages",
                welcome.approval_request(cfg, uid, name, key),
            )[0]
            < 300
        )
        runtime.log_event("welcome_member", corp=key, posted=posted)
        return _update(welcome.member_welcome(cfg, uid, key, site_url))
    if action == "v":  # first, which corp are they from?
        return welcome.visit_modal(uid)
    if action == "g":  # the answer: Guest role, "Name [Corp]" nickname, and 4H says hello
        got = modal_values(interaction.get("data", {}))
        corp_name = welcome.clean_corp(got.get("corp", ""))
        if not corp_name:
            return discord.message("Please type your corporation's name.", ephemeral=True)
        ok = _add_role(guild, uid, cfg["guest_role"])
        nick = welcome.guest_nick(who_name if who == uid else _member_name(guild, uid), corp_name)
        nick_ok = _quick("PATCH", f"/guilds/{guild}/members/{uid}", {"nick": nick})[0] < 300
        _quick("POST", f"/channels/{cfg['channel']}/messages", welcome.helper_ping(cfg, uid, "v", corp_name))
        runtime.log_event("welcome_guest", nick_ok=nick_ok)
        return _update(welcome.guest_welcome(cfg, uid, ok, corp_name, nick, nick_ok))
    if action == "o":
        _quick("POST", f"/channels/{cfg['channel']}/messages", welcome.helper_ping(cfg, uid, "o"))
        return _update(welcome.other_welcome(uid))
    if action == "d":
        picked = [str(v) for v in interaction.get("data", {}).get("values") or []]
        if welcome.NONE in picked:
            picked = []
        if who == uid:
            current = roles
        else:
            s, member = _quick("GET", f"/guilds/{guild}/members/{uid}")
            if s != 200 or not isinstance(member, dict):
                return discord.message("I couldn't look up their roles. Please try again.", ephemeral=True)
            current = [str(r) for r in member.get("roles") or []]
        s, _b = _quick(
            "PATCH",
            f"/guilds/{guild}/members/{uid}",
            {"roles": welcome.drs_roles_after(cfg, current, picked)},
        )
        if s >= 300:
            return discord.message(
                "I couldn't set the Red Star roles. Please pick them in the roles channel, or ask 4H.",
                ephemeral=True,
            )
        whose = "Your" if who == uid else f"<@{uid}>'s"
        shown = ", ".join(f"**{p}**" for p in picked) or "none"
        return discord.message(f"🔴 {whose} Red Star roles: {shown}.", ephemeral=True)
    return discord.message("That button isn't recognised.", ephemeral=True)


def _member_name(guild: str, uid: str) -> str:
    s, member = _quick("GET", f"/guilds/{guild}/members/{uid}")
    if s != 200 or not isinstance(member, dict):
        return "?"
    user = member.get("user") or {}
    return str(member.get("nick") or user.get("global_name") or user.get("username") or "?")
