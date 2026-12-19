"""The Discord commands: their definitions, the hand-off to the worker, and the answers."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest

from hshub import commands, discord
from hshub.handlers import commands_worker, interactions
from test_store_contract import KITTIES, MENEMYR, TITANS, ingest

GUILD, OFFICER_ROLE = "1215955043170258954", "111111111111111111"
ALICE, BOB = "300000000000000001", "300000000000000002"


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    monkeypatch.setenv("DISCORD_GUILD_ID", GUILD)
    monkeypatch.setenv("OFFICER_ROLE_IDS", OFFICER_ROLE)
    monkeypatch.setenv("FEATURED_CORP_IDS", f"{TITANS},{KITTIES}")
    monkeypatch.setenv("SITE_URL", "https://site.example")
    monkeypatch.setenv("COMMANDS_WORKER", "worker-fn")
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(interactions, "invoke_worker", lambda _f, req: sent.append(req) or True)
    return sent


def test_command_definitions_follow_discords_rules() -> None:
    names = [c["name"] for c in discord.COMMANDS]
    assert len(names) == len(set(names))
    for c in discord.COMMANDS:
        if c.get("type") == 2:  # a user (right-click) command: no description or options
            assert "description" not in c and "options" not in c and len(c["name"]) <= 32
            continue
        assert c["name"] == c["name"].lower() and 1 <= len(c["name"]) <= 32
        assert 1 <= len(c["description"]) <= 100
        opts = c.get("options", [])
        required = [o.get("required", False) for o in opts]
        assert required == sorted(required, reverse=True)  # required options first
        assert all(len(o["description"]) <= 100 and o["name"] == o["name"].lower() for o in opts)


def interaction(
    name: str, opts: dict[str, Any], uid: str = ALICE, roles: list[str] | None = None, **data: Any
) -> dict[str, Any]:
    return {
        "type": discord.APPLICATION_COMMAND,
        "guild_id": GUILD,
        "application_id": "1580750277252878538",
        "token": "fake-interaction-token",
        "member": {"user": {"id": uid, "username": "al"}, "roles": roles or []},
        "data": {"name": name, "options": [{"name": k, "value": v} for k, v in opts.items()], **data},
    }


def test_slow_commands_say_thinking_and_hand_off(_env: list[dict[str, Any]]) -> None:
    r = interactions.defer("whitestar", interaction("whitestar", {}))
    assert r == {"type": 5, "data": {"flags": discord.EPHEMERAL}}
    shared = interactions.defer("flareup", interaction("flareup", {"share": True}))
    assert shared == {"type": 5, "data": {}}
    req = _env[0]
    assert (req["name"], req["user"], req["app_id"]) == ("whitestar", ALICE, "1580750277252878538")
    who = {"users": {BOB: {"username": "bob"}}}
    interactions.defer("Titans stats", interaction("Titans stats", {}, type=2, target_id=BOB, resolved=who))
    assert (_env[-1]["target"], _env[-1]["target_name"]) == (BOB, "bob")


def test_inactive_is_for_officers(_env: list[dict[str, Any]]) -> None:
    r = interactions.defer("inactive", interaction("inactive", {}))
    assert "Only officers" in r["data"]["content"] and not _env
    r = interactions.defer("inactive", interaction("inactive", {"share": True}, roles=[OFFICER_ROLE]))
    assert r == {"type": 5, "data": {"flags": discord.EPHEMERAL}}  # never shared


def test_server_only_commands(_env: list[dict[str, Any]]) -> None:
    r = interactions.defer("me", {**interaction("me", {}), "guild_id": "999"})
    assert "corp's Discord server" in r["data"]["content"]


def test_worker_not_reachable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(interactions, "invoke_worker", lambda _f, _r: False)
    r = interactions.defer("whitestar", interaction("whitestar", {}))
    assert "couldn't look that up" in r["data"]["content"]


def test_help() -> None:
    r = commands.help_reply()
    assert "/whitestar" in r["embeds"][0]["description"] and r["components"][0]["components"][0]["url"]


def ask(store: Any, name: str, opts: dict[str, Any] | None = None, **kw: Any) -> dict[str, Any]:
    return commands_worker.answer(
        store, {"name": name, "opts": opts or {}, "user": ALICE, **kw}, tech=lambda: []
    )


def blob(r: dict[str, Any]) -> str:
    return json.dumps(r, ensure_ascii=False)


def test_answers(store: Any, redstar_events: list[dict[str, Any]]) -> None:
    ingest(store, redstar_events)
    card = ask(store, "player", {"name": MENEMYR})
    e = card["embeds"][0]
    assert e["title"] == "🛡️ Menemyr" and e["url"] == f"https://site.example/#/player/{MENEMYR}"
    assert [f["name"] for f in e["fields"]][:5] == [
        "⚔️ White Stars",
        "🎯 Kills",
        "🔷 Relics",
        "💥 Ships lost",
        "🔴 Red Stars",
    ]
    assert "run" in next(f for f in e["fields"] if f["name"] == "🔴 Red Stars")["value"]
    assert card["components"][0]["components"][0]["style"] == 5  # link button

    assert "haven't linked" in blob(ask(store, "me"))
    store.set_link(ALICE, "Al", MENEMYR, "Menemyr", BOB, "2026-12-18T00:00:00Z")
    assert "🛡️ Menemyr" in blob(ask(store, "me"))
    assert "🛡️ Menemyr" in blob(ask(store, "Titans stats", target=ALICE))
    assert "hasn't linked" in blob(ask(store, "stats", target=BOB))

    both = ask(store, "compare", {"player1": MENEMYR, "player2": MENEMYR})
    assert both["embeds"][0]["title"] == "⚖️ Menemyr vs Menemyr" and len(both["embeds"][0]["fields"]) == 2
    assert "couldn't find" in blob(ask(store, "compare", {"player1": MENEMYR, "player2": "nobody"}))

    corp = ask(store, "corp", {"name": TITANS})
    assert corp["embeds"][0]["title"].startswith("🏛️ ")
    assert "Scouting" in ask(store, "vs", {"corp": KITTIES})["embeds"][0]["title"]
    assert "couldn't find that corporation" in blob(ask(store, "vs", {"corp": "zzzz nobody"}))
    assert ask(store, "whitestar")["embeds"][0]["title"] == "⚔️ White Stars in progress"
    assert ask(store, "flareup")["embeds"][0]["title"] == "🔥 Quantum Star flare-ups"
    rse = ask(store, "rse", {"top": True})
    assert rse["embeds"][0]["title"].startswith("🏆 Red Star Event · season")
    tech = ask(store, "tech", target=ALICE, target_name="Al")
    assert "No tech entered" in blob(tech)
    inactive = commands.inactive_reply(store, datetime(2030, 1, 1, tzinfo=UTC))
    names = [f["name"] for f in inactive["embeds"][0]["fields"]]
    assert names[0].startswith("Inactive (") and names[1].startswith("Quiet (")


def test_corp_suggestions(store: Any, redstar_events: list[dict[str, Any]]) -> None:
    ingest(store, redstar_events)
    ours = commands.suggest_corps(store, "")
    assert {cid for _n, cid in ours} <= {TITANS, KITTIES} and ours
    assert any(cid == KITTIES for _n, cid in commands.suggest_corps(store, "kitt"))
