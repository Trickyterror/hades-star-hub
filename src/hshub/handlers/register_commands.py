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


def handler(event: dict[str, Any], _ctx: Any) -> dict[str, Any]:
    if event.get("RequestType") == "Delete":
        return {"PhysicalResourceId": event.get("PhysicalResourceId", "discord-commands")}
    token = runtime.secret("BOT_TOKEN_SECRET_ARN")
    app_id = runtime.env("DISCORD_APP_ID")
    if token is None or app_id == "0":
        runtime.log_event("commands_skipped", reason="bot token or app id not configured yet")
    else:
        runtime.log_event("commands_registered", status=register(app_id, token))
    return {"PhysicalResourceId": "discord-commands"}
