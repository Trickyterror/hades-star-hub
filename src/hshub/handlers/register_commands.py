"""CloudFormation custom resource: (re)register slash commands on every deploy.

Runs inside AWS so the bot token never leaves Secrets Manager (CI never sees it).
If the token hasn't been set yet, it logs and succeeds so the first deploy works.
"""

from __future__ import annotations

import json
import os
import urllib.parse
from datetime import UTC, datetime, timedelta
from typing import Any

from .. import discord, runtime

API = "https://discord.com/api/v10"


def register(app_id: str, token: str) -> int:
    if not app_id.isdigit():
        raise ValueError("DISCORD_APP_ID must be numeric")
    status, _h, body = runtime.http_request(
        f"{API}/applications/{app_id}/commands",
        method="PUT",
        data=json.dumps(discord.COMMANDS).encode(),
        hdrs={"authorization": f"Bot {token}", "content-type": "application/json"},
        timeout=10.0,
    )
    if status >= 300:
        raise RuntimeError(f"command registration failed: HTTP {status} {body[:200]!r}")
    return status


def _get(path: str, token: str) -> Any:
    status, _h, body = runtime.http_request(
        f"{API}{path}", hdrs={"authorization": f"Bot {token}"}, timeout=10.0
    )
    if status != 200:
        return {"http_status": status}
    return json.loads(body)


def diagnose(app_id: str, token: str) -> dict[str, Any]:
    """What Discord has on record for the bot: app settings, registered commands and
    the servers it's in. Returns no secrets. Invoke with {"diagnose": true}."""
    app = _get("/applications/@me", token)
    commands = _get(f"/applications/{app_id}/commands", token)
    guilds = _get("/users/@me/guilds", token)
    flags = int(app.get("flags", 0)) if isinstance(app, dict) else 0
    return {
        "app": {
            k: app.get(k)
            for k in ("id", "name", "interactions_endpoint_url", "install_params", "integration_types_config")
        }
        if "id" in app
        else app,
        "configured_app_id": app_id,
        # 1<<18 = Message Content intent (100+ servers), 1<<19 = limited (under 100 servers)
        "message_content_intent": bool(flags & ((1 << 18) | (1 << 19))),
        "commands": [
            {k: c.get(k) for k in ("name", "integration_types", "contexts", "default_member_permissions")}
            for c in commands
        ]
        if isinstance(commands, list)
        else commands,
        "guilds": [{"id": g.get("id"), "name": g.get("name")} for g in guilds]
        if isinstance(guilds, list)
        else guilds,
    }


def diagnose_server(guild_id: str, channel_id: str, token: str) -> dict[str, Any]:
    """The server's roles (id and name) and whether the bot can view and post in a channel.
    Invoke with {"diagnose": true, "guild_id": "...", "channel_id": "..."}."""
    if not (guild_id.isdigit() and channel_id.isdigit()):
        return {"error": "guild_id and channel_id must be numeric"}
    roles = _get(f"/guilds/{guild_id}/roles", token)
    me = _get("/users/@me", token)
    member = _get(f"/guilds/{guild_id}/members/{me.get('id')}", token) if "id" in me else me
    channel = _get(f"/channels/{channel_id}", token)
    out: dict[str, Any] = {
        "roles": [
            {"id": r["id"], "name": r["name"], "position": r.get("position"), "managed": r.get("managed")}
            for r in roles
        ]
        if isinstance(roles, list)
        else roles,
        "bot_roles": member.get("roles", []) if isinstance(member, dict) else [],
        "channel": {k: channel.get(k) for k in ("id", "name", "guild_id")} if "id" in channel else channel,
    }
    if isinstance(roles, list) and "roles" in member and "id" in channel:
        by_id = {r["id"]: int(r["permissions"]) for r in roles}
        perms = by_id.get(guild_id, 0)
        for rid in member["roles"]:
            perms |= by_id.get(rid, 0)
        if not perms & (1 << 3):  # administrator overrides every channel setting
            ow = {o["id"]: o for o in channel.get("permission_overwrites", [])}

            def apply(allow: int, deny: int) -> None:
                nonlocal perms
                perms = (perms & ~deny) | allow

            if guild_id in ow:
                apply(int(ow[guild_id]["allow"]), int(ow[guild_id]["deny"]))
            allow = deny = 0
            for rid in member["roles"]:
                if rid in ow:
                    allow |= int(ow[rid]["allow"])
                    deny |= int(ow[rid]["deny"])
            apply(allow, deny)
            if me["id"] in ow:
                apply(int(ow[me["id"]]["allow"]), int(ow[me["id"]]["deny"]))
        out["bot_can"] = {
            "view": bool(perms & ((1 << 10) | (1 << 3))),
            "send": bool(perms & ((1 << 11) | (1 << 3))),
            "embed_links": bool(perms & ((1 << 14) | (1 << 3))),
            "manage_roles": bool(perms & ((1 << 28) | (1 << 3))),
            "manage_nicknames": bool(perms & ((1 << 27) | (1 << 3))),
        }
    return out


def cut(s: Any, n: int = 2500) -> Any:
    return s[:n] if isinstance(s, str) else s


def read_channel(channel_id: str, token: str, limit: int = 300) -> dict[str, Any]:
    """Every message in a channel (up to `limit`), oldest first: id, time, full text, and its
    attachments and embeds. No author IDs. Invoke with {"read_channel": true, "channel_id": "..."}."""
    if not channel_id.isdigit():
        return {"error": "channel_id must be numeric"}
    out: list[dict[str, Any]] = []
    before = ""
    while len(out) < max(1, min(limit, 1000)):
        page = _get(f"/channels/{channel_id}/messages?limit=100{before}", token)
        if not isinstance(page, list):
            return {"error": page, "messages": out[::-1]}
        if not page:
            break
        for m in page:
            out.append({
                "id": m.get("id"),
                "at": m.get("timestamp"),
                "content": m.get("content") or "",
                "attachments": [
                    {"name": a.get("filename"), "type": a.get("content_type"), "url": a.get("url"),
                     "width": a.get("width"), "height": a.get("height")}
                    for a in m.get("attachments") or []
                ],
                "embeds": [
                    {"title": e.get("title"), "description": e.get("description"),
                     "image": (e.get("image") or {}).get("url")}
                    for e in m.get("embeds") or []
                ],
            })  # fmt: skip
        before = f"&before={page[-1]['id']}"
        if len(page) < 100:
            break
    return {"messages": out[::-1]}


def role_members(guild_id: str, role: str, token: str) -> dict[str, Any]:
    """The server's members holding a role, named or by ID: user ID, display name, join date.
    For officers' activity reports. Invoke with {"role_members": true, "guild_id", "role"}."""
    if not guild_id.isdigit():
        return {"error": "guild_id must be numeric"}
    roles = _get(f"/guilds/{guild_id}/roles", token)
    if not isinstance(roles, list):
        return {"error": roles}
    want = next((r for r in roles if r["id"] == role or r["name"].casefold() == role.casefold()), None)
    if want is None:
        return {"error": "no such role", "roles": sorted(r["name"] for r in roles)}
    out, after = [], "0"
    while True:
        page = _get(f"/guilds/{guild_id}/members?limit=1000&after={after}", token)
        if not isinstance(page, list):
            return {"error": page}
        for m in page:
            if want["id"] in m.get("roles", []):
                u = m.get("user") or {}
                name = m.get("nick") or u.get("global_name") or u.get("username")
                out.append(
                    {
                        "user_id": u.get("id"),
                        "name": name,
                        "joined_at": m.get("joined_at"),
                        "bot": bool(u.get("bot")),
                    }
                )
        if len(page) < 1000:
            break
        after = page[-1]["user"]["id"]
    return {"role": want["name"], "members": out}


def text_channels(guild_id: str, token: str) -> dict[str, Any]:
    """The server's text channels and active threads (id, name), for channel_authors."""
    chans = _get(f"/guilds/{guild_id}/channels", token)
    threads = _get(f"/guilds/{guild_id}/threads/active", token)
    if not isinstance(chans, list):
        return {"error": chans}
    out = [{"id": c["id"], "name": c.get("name")} for c in chans if c.get("type") in (0, 5, 15)]
    out += [{"id": t["id"], "name": t.get("name")} for t in (threads or {}).get("threads", [])]
    return {"channels": out}


def channel_authors(channels: list[str], days: int, token: str) -> dict[str, Any]:
    """Who posted in these channels in the last `days` days: user ID -> [messages, last post time].
    Channels the bot can't read are listed apart. Keep each call to a handful of channels."""
    cutoff = (datetime.now(UTC) - timedelta(days=max(1, min(days, 90)))).isoformat()
    tally: dict[str, list[Any]] = {}
    unreadable = []
    for ch in channels[:15]:
        if not ch.isdigit():
            continue
        before = ""
        while True:
            page = _get(f"/channels/{ch}/messages?limit=100{before}", token)
            if not isinstance(page, list):
                unreadable.append(ch)
                break
            old = False
            for m in page:
                if m.get("timestamp", "") < cutoff:
                    old = True
                    break
                a = m.get("author") or {}
                if a.get("bot") or not a.get("id"):
                    continue
                t = tally.setdefault(a["id"], [0, ""])
                t[0] += 1
                t[1] = max(t[1], m.get("timestamp", ""))
            if old or len(page) < 100:
                break
            before = f"&before={page[-1]['id']}"
    return {"authors": tally, "unreadable": unreadable}


def peek_layout(channel_id: str, token: str, limit: int) -> dict[str, Any]:
    """How a channel's latest messages are laid out (to match another bot's look): text, embed
    titles, descriptions, fields and whether they have images; no authors' ids.
    Invoke with {"peek": true, "channel_id": "...", "limit": 3}."""
    if not channel_id.isdigit():
        return {"error": "channel_id must be numeric"}
    msgs = _get(f"/channels/{channel_id}/messages?limit={max(1, min(limit, 5))}", token)
    if not isinstance(msgs, list):
        return {"error": msgs}
    return {
        "messages": [
            {
                "bot": bool(m.get("author", {}).get("bot")),
                "content": cut(m.get("content")),
                "embeds": [
                    {
                        "title": cut(e.get("title"), 200),
                        "description": cut(e.get("description")),
                        "fields": [
                            {
                                "name": cut(f.get("name"), 200),
                                "value": cut(f.get("value"), 1100),
                                "inline": f.get("inline"),
                            }
                            for f in e.get("fields", [])
                        ],
                        "image": bool(e.get("image")),
                        "thumbnail": bool(e.get("thumbnail")),
                        "footer": cut((e.get("footer") or {}).get("text"), 200),
                        "color": e.get("color"),
                    }
                    for e in m.get("embeds", [])
                ],
                "attachments": [a.get("filename") for a in m.get("attachments", [])],
                "components": len(m.get("components", [])),
            }
            for m in msgs
        ]
    }


TSL_TECH_URL = "https://api.tsl.rocks/tech"


def shape(v: Any, depth: int = 0) -> Any:
    """The structure of a JSON value with a sample of its contents (lists: count + first 2)."""
    if isinstance(v, dict):
        return {k: shape(x, depth + 1) for k, x in list(v.items())[:60]} if depth < 4 else "{...}"
    if isinstance(v, list):
        return {"count": len(v), "first": [shape(x, depth + 1) for x in v[:2]]} if depth < 4 else "[...]"
    return v if not isinstance(v, str) else v[:80]


def peek_tech() -> dict[str, Any]:
    """The tsl.rocks tech API's format (invoke with {"peek_tech": true}); token from Secrets Manager."""
    token = runtime.secret("TSL_TOKEN_SECRET_ARN")
    if token is None:
        return {"error": "tsl token not set"}
    status, _h, body = runtime.http_request(
        f"{TSL_TECH_URL}?token={urllib.parse.quote(token)}", timeout=15.0, max_bytes=5_000_000
    )
    try:
        data = json.loads(body)
    except ValueError:
        return {"status": status, "text": body[:500].decode("utf-8", "replace")}
    return {"status": status, "bytes": len(body), "shape": shape(data)}


def welcome_test(event: dict[str, Any], token: str) -> dict[str, Any]:
    """Admin-only: {"welcome_test": "<discord user id>", "asset_url": "https://site/assets"} posts
    the new-member welcome for that member in the recruitment channel (as if they had joined).
    {"welcome_cleanup": "<user id>", "after": "<message id>"} deletes the bot's own welcome
    messages about that member, posted after that message, in the recruitment and approval
    channels."""
    from .. import welcome

    cfg = welcome.config()
    if not cfg:
        return {"error": "welcome not configured"}
    hdrs = {"authorization": f"Bot {token}", "content-type": "application/json"}
    if event.get("welcome_test"):
        uid = str(event["welcome_test"])
        base = str(event.get("asset_url", ""))
        if not uid.isdigit():
            return {"error": "welcome_test must be a numeric user id"}
        if base.startswith("https://"):
            os.environ["WS_ASSET_URL"] = base
        status, _h, body = runtime.http_request(
            f"{API}/channels/{cfg['channel']}/messages",
            method="POST",
            data=json.dumps(welcome.welcome(cfg, uid)).encode(),
            hdrs=hdrs,
        )
        msg = json.loads(body) if status < 300 else {}
        return {
            "status": status,
            "message_id": msg.get("id"),
            "error": None if status < 300 else body[:300].decode(),
        }
    uid, after = str(event.get("welcome_cleanup", "")), str(event.get("after", ""))
    if not (uid.isdigit() and after.isdigit()):
        return {"error": "welcome_cleanup needs a user id and after (a message id)"}
    me = _get("/users/@me", token).get("id")
    deleted = 0
    for channel in (cfg["channel"], cfg["approval_channel"]):
        msgs = _get(f"/channels/{channel}/messages?limit=50&after={int(after) - 1}", token)
        for m in msgs if isinstance(msgs, list) else []:
            if m.get("author", {}).get("id") == me and uid in json.dumps(m):
                status, _h, _b = runtime.http_request(
                    f"{API}/channels/{channel}/messages/{m['id']}", method="DELETE", hdrs=hdrs
                )
                deleted += status < 300
    return {"deleted": deleted}


def handler(event: dict[str, Any], _ctx: Any) -> dict[str, Any]:
    if event.get("welcome_test") or event.get("welcome_cleanup"):
        token = runtime.secret("BOT_TOKEN_SECRET_ARN")
        if token is None:
            return {"error": "bot token not set"}
        return welcome_test(event, token)
    if event.get("peek_tech"):
        return peek_tech()
    if event.get("peek"):
        token = runtime.secret("BOT_TOKEN_SECRET_ARN")
        if token is None:
            return {"error": "bot token not set"}
        return peek_layout(str(event.get("channel_id", "")), token, int(event.get("limit", 3)))
    if event.get("read_channel"):  # a whole text channel, oldest first, for copying onto the site
        token = runtime.secret("BOT_TOKEN_SECRET_ARN")
        if token is None:
            return {"error": "bot token not set"}
        return read_channel(str(event.get("channel_id", "")), token, int(event.get("limit", 300)))
    if event.get("role_members") or event.get("text_channels") or event.get("channel_authors"):
        token = runtime.secret("BOT_TOKEN_SECRET_ARN")
        if token is None:
            return {"error": "bot token not set"}
        if event.get("role_members"):
            return role_members(str(event.get("guild_id", "")), str(event.get("role", "")), token)
        if event.get("text_channels"):
            return text_channels(str(event.get("guild_id", "")), token)
        return channel_authors(
            [str(c) for c in event.get("channels") or []], int(event.get("days", 30)), token
        )
    if event.get("emojis"):  # the server's custom emoji names, and which modules they match
        token = runtime.secret("BOT_TOKEN_SECRET_ARN")
        if token is None:
            return {"error": "bot token not set"}
        from .. import ws_ops

        found = _get(f"/guilds/{event.get('guild_id', '')}/emojis", token)
        found = found if isinstance(found, list) else []
        return {"names": sorted(e.get("name", "") for e in found), "modules": ws_ops.emoji_icons(found)}
    if event.get("diagnose"):
        token = runtime.secret("BOT_TOKEN_SECRET_ARN")
        if token is None:
            return {"error": "bot token not set"}
        if event.get("guild_id"):
            return diagnose_server(str(event["guild_id"]), str(event.get("channel_id", "")), token)
        return diagnose(runtime.env("DISCORD_APP_ID"), token)
    if event.get("RequestType") == "Delete":
        return {"PhysicalResourceId": event.get("PhysicalResourceId", "discord-commands")}
    token = runtime.secret("BOT_TOKEN_SECRET_ARN")
    app_id = runtime.env("DISCORD_APP_ID")
    if token is None or app_id == "0":
        runtime.log_event("commands_skipped", reason="bot token or app id not configured yet")
    else:
        runtime.log_event("commands_registered", status=register(app_id, token))
    return {"PhysicalResourceId": "discord-commands"}
