"""POST /discord/interactions: Discord slash commands over HTTP (no always-on bot)."""

from __future__ import annotations

import json
import os
from typing import Any

from .. import discord, runtime
from .api import active_white_stars_for

MAX_BODY = 64 * 1024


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
    if interaction.get("type") == discord.PING:
        return runtime.respond(200, {"type": discord.PONG})
    if interaction.get("type") != discord.APPLICATION_COMMAND:
        return runtime.respond(400)

    name = interaction.get("data", {}).get("name")
    runtime.log_event("command", name=name)
    try:
        reply = dispatch(name, discord.options(interaction), runtime.store(), os.environ.get("SITE_URL", ""))
    except Exception:
        runtime.log.exception("command failed")
        reply = discord.message("Something went wrong. Please try again later.", ephemeral=True)
    return runtime.respond(200, reply)


def dispatch(name: str | None, opts: dict[str, Any], store: Any, site_url: str) -> dict[str, Any]:
    if name == "site":
        return discord.message(site_url or "The website isn't configured yet.", ephemeral=True)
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
        corps = store.find_corp(query)
        if not corps:
            return discord.message(f"No corporation named **{discord.esc(query)}** found.", ephemeral=True)
        cid = corps[0]["corporation_id"]
        corp = store.get_corp(cid) or corps[0]
        live = active_white_stars_for(store, cid)
        return discord.message(discord.render_corp(corp, store.corp_white_stars(cid, 5), site_url, live))
    return discord.message("Unknown command.", ephemeral=True)
