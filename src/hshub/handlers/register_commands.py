"""CloudFormation custom resource: (re)register slash commands on every deploy.

Runs inside AWS so the bot token never leaves Secrets Manager (CI never sees it).
If the token hasn't been set yet, it logs and succeeds so the first deploy works.
"""

from __future__ import annotations

import json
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


def handler(event: dict[str, Any], _ctx: Any) -> dict[str, Any]:
    if event.get("diagnose"):
        token = runtime.secret("BOT_TOKEN_SECRET_ARN")
        if token is None:
            return {"error": "bot token not set"}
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
