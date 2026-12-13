"""Our corps are shown by their display names, and listed in our order."""

from __future__ import annotations

import json
from typing import Any

import pytest

from hshub.handlers.api import route
from hshub.handlers.interactions import dispatch
from test_store_contract import KITTIES, TITANS, ingest

NEBULAE = "bf2f9c50afbe2077dd734f484504f5167ee53a4c7f5315b9ab1cb0ee5620a39f"
SHOWN = {TITANS: "Titans o Terror", KITTIES: "Three Kitties", NEBULAE: "Nebulae Traders"}


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CORP_DISPLAY_NAMES", json.dumps(SHOWN))
    monkeypatch.setenv("FEATURED_CORP_IDS", f"{TITANS},{KITTIES},{NEBULAE}")


def test_corps_list_uses_display_names_in_our_order(store: Any, redstar_events: list[dict[str, Any]]) -> None:
    ingest(store, redstar_events)
    _, body = route("/api/corps", {}, store)
    names = [c["name"] for c in body["corporations"]]
    assert names[:3] == ["Titans o Terror", "Three Kitties", "Nebulae Traders"]


def test_names_change_everywhere_but_players_keep_theirs(
    store: Any, redstar_events: list[dict[str, Any]]
) -> None:
    ingest(store, redstar_events)
    _, body = route("/api/members", {}, store)
    text = json.dumps(body, ensure_ascii=False)
    assert "Ƭιтαηѕ" not in text and "three kitties" not in text
    assert [c["name"] for c in body["corporations"]] == [
        "Titans o Terror",
        "Three Kitties",
        "Nebulae Traders",
    ]
    menemyr = next(p for p in body["players"] if p["name"] == "Menemyr")  # a player's name is untouched
    assert menemyr["corporation_name"] == "Titans o Terror"
    _, corp = route(f"/api/corps/{TITANS}", {}, store)
    assert corp["corporation"]["name"] == "Titans o Terror"


def test_names_without_an_id_are_recognised(store: Any, redstar_events: list[dict[str, Any]]) -> None:
    from hshub import corp_names

    ingest(store, redstar_events)
    shown = corp_names.display(
        {"opponent_name": "three kitties", "opponent_id": None}, by_name=corp_names.known_names(store)
    )
    assert shown["opponent_name"] == "Three Kitties"


def test_discord_corp_command_accepts_the_display_name(
    store: Any, redstar_events: list[dict[str, Any]]
) -> None:
    ingest(store, redstar_events)
    reply = dispatch("corp", {"name": "titans o terror"}, store, "https://site")
    assert "Titans o Terror" in reply["data"]["content"]


def test_without_display_names_nothing_changes(
    store: Any, redstar_events: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CORP_DISPLAY_NAMES")
    ingest(store, redstar_events)
    _, body = route(f"/api/corps/{TITANS}", {}, store)
    assert body["corporation"]["name"] == "Ƭιтαηѕ Ф тєʀʀσƦ"
