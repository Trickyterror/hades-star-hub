"""Answers the slower Discord commands. The interactions handler replies "thinking…" within
Discord's three seconds and invokes this function asynchronously with the request; this builds
the answer and edits it into that reply (the interaction token is good for 15 minutes)."""

from __future__ import annotations

import json
from typing import Any

from .. import commands, control, qs_alerts, runtime
from ..models import HEX64
from ..store import name_key
from .api import featured_ids

API = "https://discord.com/api/v10"


def _player(store: Any, value: Any) -> str | None:
    from .interactions import _player_from_option

    p = _player_from_option(store, value)
    return p["player_id"] if p else None


def answer(store: Any, req: dict[str, Any], tech: Any = None) -> dict[str, Any]:
    """The reply body for one request: {"name", "opts", "user", "target", "target_name"}."""
    name, opts = req["name"], req.get("opts") or {}
    if name == "player":
        pid = _player(store, opts.get("name"))
        return commands.player_reply(store, pid) if pid else commands.text("I couldn't find that player.")
    if name in ("me", "stats", "Titans stats"):
        who = req["user"] if name == "me" else req.get("target") or ""
        links = [v for v in store.player_links(who) if v["status"] == "approved"]
        if not links:
            if name == "me":
                return commands.text("You haven't linked an in-game player yet. Use `/link` to link yours.")
            return commands.text(f"<@{who}> hasn't linked an in-game player yet.")
        pick = opts.get("account")
        chosen = next((v for v in links if pick and v["player_id"] == str(pick)), None)
        if pick and chosen is None:
            chosen = next(
                (v for v in links if name_key(v["player_name"]) == name_key(str(pick))),
                None,
            )
        main = chosen or links[0]
        alts = [v["player_name"] for v in links if v is not main]
        return commands.player_reply(store, main["player_id"], alts)
    if name == "compare":
        a, b = _player(store, opts.get("player1")), _player(store, opts.get("player2"))
        if not a or not b:
            return commands.text("I couldn't find one of those players. Pick each from the list as you type.")
        return commands.compare_reply(store, a, b)
    if name in ("corp", "vs"):
        cid = commands.find_corp_id(store, str(opts.get("name") or opts.get("corp") or ""))
        if not cid:
            return commands.text("I couldn't find that corporation. Pick it from the list as you type.")
        return commands.corp_reply(store, cid) if name == "corp" else commands.vs_reply(store, cid)
    if name == "whitestar":
        return commands.whitestar_reply(store)
    if name == "flareup":
        return commands.flareup_reply(store)
    if name in ("qsstatus", "qsfull"):
        cfgs = qs_alerts.configs()
        picked = str(opts.get("corp") or "")
        cid = picked if HEX64.match(picked) else cfgs[0]["corp"] if cfgs else (featured_ids() or [""])[0]
        if name == "qsfull":
            return commands.qsfull_reply(store, cid)
        return commands.qsstatus_reply(store, cid, control.qs_plan(control.load(store)))
    if name == "rse":
        links = [v for v in store.player_links(req["user"]) if v["status"] == "approved"]
        pid = links[0]["player_id"] if links else None
        return commands.rse_reply(store, pid, bool(opts.get("top")) or pid is None)
    if name == "tech":
        from .ws_ops import fetch_tech

        who = req.get("target") or req["user"]
        return commands.tech_reply(store, who, (tech or fetch_tech)(), req.get("target_name") or "you")
    if name == "inactive":
        return commands.inactive_reply(store)
    if name == "rseplace":
        return commands.rseplace_reply(store, opts)
    if name == "unlinked":
        picked = str(opts.get("corp") or "")
        return commands.unlinked_reply(store, picked if HEX64.match(picked) else None)
    return commands.text("Unknown command.")


def handler(event: dict[str, Any], _ctx: Any) -> dict[str, Any]:
    app, token = str(event.get("app_id", "")), str(event.get("token", ""))
    if not app.isdigit() or not token or len(token) > 500:
        return {"skipped": "bad request"}
    try:
        body = answer(runtime.store(), event)
    except Exception:
        runtime.log.exception("command failed")
        body = commands.text("Something went wrong. Please try again later.")
    status, _h, resp = runtime.http_request(
        f"{API}/webhooks/{app}/{token}/messages/@original",
        method="PATCH",
        data=json.dumps(body).encode(),
        hdrs={"content-type": "application/json"},
        timeout=10.0,
    )
    runtime.log_event("command_answered", name=str(event.get("name"))[:20], status=status)
    if status >= 300:
        runtime.log_event("command_edit_failed", status=status, error=resp[:300].decode(errors="replace"))
    return {"status": status}


__all__ = ["HEX64", "answer", "handler"]
