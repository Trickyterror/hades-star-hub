"""Welcoming new members of the Discord server (Titans o Terror and its sister corps).

When someone joins, Discord posts a join message in the recruitment channel. The bot answers it
with a Titan-branded welcome and asks what brings them here:

- **I joined one of our corps**: they pick ToT, 3K, NT or RA, get the corp's welcome (important
  channels, how to link their in-game player, how to enter their tech) and the officers get an
  Approve/Decline request in their channel. Approving gives the Titans Members role and the corp's.
- **Visiting from another corp**: they say which corp they're from, get the Guest role and a
  nickname tagged with it ("Tricky [Titans]"), the artifact market, Red Star searches and Red Star
  roles (pick them here, or in the roles channel), and a ping to 4H.
- **Something else**: they're asked how we can help, and 4H is pinged.

This module builds the messages and reads the buttons; handlers/welcome.py talks to Discord.
Config comes from the WELCOME environment variable (infra/cdk.json "welcome").
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

from . import settings

BRAND = "Titans Star Hub · Ф Titans o Terror"
RED, GOLD, GREEN, BLUE = 0xD62830, 0xF0B232, 0x3BA55D, 0x5B8DEF
ACTION_ROW, BUTTON, STRING_SELECT, TEXT_INPUT = 1, 2, 3, 4
MODAL = 9
NICK_MAX = 32  # Discord's nickname limit
CORP_MAX = 20
PRIMARY, SECONDARY, SUCCESS, DANGER = 1, 2, 3, 4
JOIN_MESSAGE = 7  # Discord's "user joined" system message
NONE = "none"  # the Red Star menu's "no roles" choice
ART_VERSION = "1"  # bump when web/assets/welcome-banner.png changes (Discord caches by URL)


def config() -> dict[str, Any]:
    """{"channel", "approval_channel", "guest_role", "member_role", "helper_role",
    "approver_roles": [...], "drs_roles": {"DRS12": id, ...}, "corps": [{"key", "name", "role",
    "id"}], "channels": {"rules", "history", "ws_signup", "drs_roles", "rs_search",
    "art_market", "chat"}}; {} when not configured."""
    try:
        raw = json.loads(settings.get("WELCOME", "{}"))
    except ValueError:
        return {}
    need = ("channel", "approval_channel", "guest_role", "member_role", "helper_role", "corps")
    return raw if isinstance(raw, dict) and all(raw.get(k) for k in need) else {}


def asset_url(name: str) -> str | None:
    base = os.environ.get("WS_ASSET_URL", "").rstrip("/")
    return f"{base}/{name}?v={ART_VERSION}" if base.startswith("https://") else None


def ch(cfg: dict[str, Any], key: str) -> str:
    cid = str(cfg.get("channels", {}).get(key, ""))
    return f"<#{cid}>" if cid.isdigit() else ""


def corp(cfg: dict[str, Any], key: str) -> dict[str, Any] | None:
    return next((c for c in cfg["corps"] if c["key"] == key), None)


def _embed(title: str, description: str, color: int, *, banner: bool = False) -> dict[str, Any]:
    e: dict[str, Any] = {"title": title, "description": description[:4000], "color": color}
    e["footer"] = {"text": BRAND}
    icon = asset_url("ws-brand.png")
    if icon:
        e["thumbnail"] = {"url": icon}
        e["footer"]["icon_url"] = icon
    art = asset_url("welcome-banner.png")
    if banner and art:
        e["image"] = {"url": art}
    return e


def _button(label: str, custom_id: str, style: int = SECONDARY, emoji: str = "") -> dict[str, Any]:
    b: dict[str, Any] = {"type": BUTTON, "style": style, "label": label, "custom_id": custom_id}
    if emoji:
        b["emoji"] = {"name": emoji}
    return b


def _row(*components: dict[str, Any]) -> dict[str, Any]:
    return {"type": ACTION_ROW, "components": list(components)}


def drs_menu(cfg: dict[str, Any], uid: str) -> list[dict[str, Any]]:
    """A menu to pick Red Star roles (DRS12 down to DRS7); [] if none are configured."""
    roles = cfg.get("drs_roles") or {}
    if not roles:
        return []
    return [
        _row(
            {
                "type": STRING_SELECT,
                "custom_id": f"wel:d:{uid}",
                "placeholder": "🔴 Pick your Red Star roles (DRS levels you run)",
                "min_values": 1,
                "max_values": len(roles),
                "options": [
                    {
                        "label": "No Red Star roles",
                        "value": NONE,
                        "description": "I don't want Red Star pings",
                        "emoji": {"name": "🚫"},
                    },
                    *({"label": name, "value": name, "emoji": {"name": "🔴"}} for name in roles),
                ],
            }
        )
    ]


# ---------------------------------------------------------------- the welcome


def welcome(cfg: dict[str, Any], uid: str, join_message_id: str | None = None) -> dict[str, Any]:
    """The reply to a join message: who we are and what brings them here."""
    corps = " · ".join(f"**{c['name']}**" for c in cfg["corps"])
    payload: dict[str, Any] = {
        "content": f"<@{uid}>",
        "allowed_mentions": {"users": [uid], "parse": []},
        "embeds": [
            _embed(
                "🚀 Welcome aboard, Commander!",
                f"You've docked at the home of the **Titans**: {corps}.\n\n"
                "Before we plot your course, **what brings you to our Discord?**",
                RED,
                banner=True,
            )
        ],
        "components": [
            _row(
                _button("I joined one of our corps", f"wel:m:{uid}", PRIMARY, "🛡️"),
                _button("Visiting from another corp", f"wel:v:{uid}", SECONDARY, "🛸"),
                _button("Something else", f"wel:o:{uid}", SECONDARY, "📡"),
            )
        ],
    }
    if join_message_id:
        payload["message_reference"] = {"message_id": join_message_id, "fail_if_not_exists": False}
    return payload


def pick_corp(cfg: dict[str, Any], uid: str) -> dict[str, Any]:
    """The welcome, now asking which corp they joined."""
    return {
        "embeds": [
            _embed(
                "🛡️ Which corporation did you join?",
                f"<@{uid}>, welcome to the fleet! Pick your corporation below.",
                RED,
                banner=True,
            )
        ],
        "components": [
            _row(*[_button(c["key"], f"wel:c:{c['key']}:{uid}", PRIMARY) for c in cfg["corps"]][:5]),
            _row(_button("Back", f"wel:b:{uid}", SECONDARY, "↩️")),
        ],
        "allowed_mentions": {"parse": []},
    }


def change_row(uid: str) -> dict[str, Any]:
    """Back to the first question, from any answer."""
    return _row(_button("Change my answer", f"wel:b:{uid}", SECONDARY, "↩️"))


def back(cfg: dict[str, Any], uid: str) -> dict[str, Any]:
    p = welcome(cfg, uid)
    p.pop("content", None)
    p["allowed_mentions"] = {"parse": []}
    return p


def member_welcome(cfg: dict[str, Any], uid: str, key: str, site_url: str = "") -> dict[str, Any]:
    """Their corp's welcome, the important channels and their first steps."""
    c = corp(cfg, key) or {"name": key}
    lines = [
        f"<@{uid}>, welcome to **{c['name']}**! We're proud to have you as part of the Titans "
        "and can't wait to fly with you. Here's your star chart:",
    ]
    channels = [
        ("📜", "Rules", ch(cfg, "rules")),
        ("🏛️", "Our history", ch(cfg, "history")),
        ("⚔️", "White Star signups", ch(cfg, "ws_signup")),
        ("🔴", "Red Star roles", ch(cfg, "drs_roles")),
        ("🔭", "Find Red Star companions", ch(cfg, "rs_search")),
        ("💎", "Trade artifacts (Titan Art Market)", ch(cfg, "art_market")),
        ("☕", "Chit chat", ch(cfg, "chat")),
    ]
    chart = "\n".join(f"{e} **{label}**: {where}" for e, label, where in channels if where)
    page = f"\n🌐 **Corp page**: <{site_url}/#/corp/{c['id']}>" if site_url and c.get("id") else ""
    steps = (
        "**1. Titans Members role**: an officer will approve it shortly. ⏳\n"
        "**2. Link your in-game player**: type `/link` here, start typing your in-game name and "
        "pick it from the list. An officer approves it, and then your White Star and Red Star "
        "stats show up on the website and in `/me`.\n"
        "**3. Enter your tech**: go to **https://tech.tsl.rocks**, log in with **this Discord "
        "account**, and fill in your module levels (chain ray, rocket launcher, leap, genesis, "
        "enrich, vengeance, cargo bay and the rest). Our White Star battle plans use them.\n"
        "**4. Red Star roles**: pick the DRS levels you run below, so you're pinged for runs."
    )
    return {
        "embeds": [
            _embed(f"🛡️ Welcome to {c['name']}!", "\n".join(lines) + "\n\n" + chart + page, RED, banner=True),
            {"title": "🧭 Your first steps", "description": steps, "color": GOLD},
        ],
        "components": [*drs_menu(cfg, uid), change_row(uid)],
        "allowed_mentions": {"parse": []},
    }


def visit_modal(uid: str) -> dict[str, Any]:
    """Asks a visitor which corp they're from."""
    box = {
        "type": TEXT_INPUT,
        "custom_id": "corp",
        "label": "Your corporation's name",
        "style": 1,
        "min_length": 1,
        "max_length": CORP_MAX,
        "required": True,
        "placeholder": "e.g. Titans",
    }
    return {
        "type": MODAL,
        "data": {
            "custom_id": f"wel:g:{uid}",
            "title": "🛸 Which corp are you visiting from?",
            "components": [_row(box)],
        },
    }


_TAG = re.compile(r"\s*\[[^\[\]]*\]\s*$")


def clean_corp(text: str) -> str:
    """A corp name safe to show in a nickname: no brackets, mentions or markdown, one line."""
    text = re.sub(r"[\[\]<>@#`*_~|\\]", "", text)
    return " ".join(text.split())[:CORP_MAX].strip()


def untagged(name: str) -> str:
    """A nickname without a trailing "[Corp]" tag."""
    return _TAG.sub("", name).strip()


def guest_nick(name: str, corp_name: str) -> str:
    """Their name tagged with their corp, within Discord's 32 characters: "Tricky [Titans]"."""
    tag = f" [{corp_name}]"
    base = untagged(name)[: NICK_MAX - len(tag)].rstrip() or "Guest"
    return f"{base}{tag}"[:NICK_MAX]


def guest_welcome(
    cfg: dict[str, Any], uid: str, role_ok: bool, corp_name: str = "", nick: str = "", nick_ok: bool = True
) -> dict[str, Any]:
    role = (
        "You now have the **Guest** role." if role_ok else "Someone from 4H will give you the **Guest** role."
    )
    if nick and nick_ok:
        role += f" Your nickname here is now **{nick}**, so everyone knows you fly with **{corp_name}**."
    elif nick:
        role += (
            f" Please set your server nickname to **{nick}** (click your name → Edit Server Profile), "
            "so everyone knows which corp you fly with."
        )
    body = (
        f"<@{uid}>, welcome, traveller! {role} Make yourself at home:\n\n"
        f"💎 **Titan Art Market**: trade artifacts in {ch(cfg, 'art_market')}\n"
        f"🔭 **Red Star searches**: team up with others for Red Stars in {ch(cfg, 'rs_search')}\n"
        f"🔴 **Red Star roles**: pick the DRS levels you run below, or in {ch(cfg, 'drs_roles')}, "
        "so you're pinged when a run is forming.\n\n"
        "Someone from **4H** can help you or answer any questions."
    )
    return {
        "embeds": [_embed("🛸 Welcome, visitor!", body, BLUE, banner=True)],
        "components": [*drs_menu(cfg, uid), change_row(uid)],
        "allowed_mentions": {"parse": []},
    }


def other_welcome(uid: str) -> dict[str, Any]:
    return {
        "embeds": [
            _embed(
                "📡 How can we help you?",
                f"<@{uid}>, tell us here what you're looking for. Someone from **4H** will be with you soon.",
                BLUE,
                banner=True,
            )
        ],
        "components": [change_row(uid)],
        "allowed_mentions": {"parse": []},
    }


def helper_ping(cfg: dict[str, Any], uid: str, kind: str, corp_name: str = "") -> dict[str, Any]:
    """A short message pinging 4H (an edited message doesn't notify, so this is a new one)."""
    role = cfg["helper_role"]
    where = f"**{corp_name}**" if corp_name else "another corp"
    text = {
        "v": f"<@&{role}>: <@{uid}> is visiting from {where}. Could someone say hello and "
        "help with any questions?",
        "o": f"<@&{role}>: <@{uid}> needs a hand. Someone will be with you soon, <@{uid}>!",
    }[kind]
    return {"content": text, "allowed_mentions": {"roles": [role], "users": [uid], "parse": []}}


def approval_request(cfg: dict[str, Any], uid: str, name: str, key: str) -> dict[str, Any]:
    """For the officers: approve the Titans Members role (and the corp's)."""
    c = corp(cfg, key) or {"name": key}
    return {
        "embeds": [
            {
                "title": "🛡️ New member: approve Titans Members?",
                "description": f"<@{uid}> (**{name}**) joined the server and says they joined "
                f"**{c['name']}**.\n\nApproving gives them the **Titans Members** role and the "
                f"**{key}** role. Officers, First Officers, Horsemen and 4H can approve.",
                "color": GOLD,
                "footer": {"text": BRAND},
            }
        ],
        "components": [
            _row(
                _button("Approve", f"wel:a:{key}:{uid}", SUCCESS, "✅"),
                _button("Decline", f"wel:x:{key}:{uid}", DANGER, "✖️"),
            )
        ],
        "allowed_mentions": {"parse": []},
    }


def approved_note(cfg: dict[str, Any], uid: str, key: str) -> dict[str, Any]:
    c = corp(cfg, key) or {"name": key}
    return {
        "content": f"<@{uid}>",
        "embeds": [
            _embed(
                "🎉 You're officially a Titan!",
                f"Welcome to **{c['name']}**, <@{uid}>. You now have the **Titans Members** role. "
                "If you haven't yet, `/link` your in-game player and enter your tech at "
                "https://tech.tsl.rocks. See you among the stars! 🌌",
                GREEN,
            )
        ],
        "allowed_mentions": {"users": [uid], "parse": []},
    }


# ---------------------------------------------------------------- buttons

_ID = re.compile(r"^wel:([mvgobdcax]):(?:([A-Za-z0-9]{1,8}):)?(\d{5,25})$")


def parse(custom_id: str) -> tuple[str, str, str] | None:
    """(action, corp key or "", member id) from a welcome button or menu."""
    m = _ID.match(custom_id)
    return (m.group(1), m.group(2) or "", m.group(3)) if m else None


def drs_roles_after(cfg: dict[str, Any], current: list[str], picked: list[str]) -> list[str]:
    """A member's roles with their Red Star roles set to exactly those picked."""
    drs = {str(v) for v in (cfg.get("drs_roles") or {}).values()}
    if NONE in picked:  # "No Red Star roles" wins over anything picked with it
        picked = []
    want = [str(cfg["drs_roles"][p]) for p in picked if p in (cfg.get("drs_roles") or {})]
    return [r for r in current if r not in drs] + want
