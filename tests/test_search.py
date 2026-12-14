"""Styled names are found by plain letters."""

from __future__ import annotations

from typing import Any

import pytest

from hshub.handlers import api
from hshub.search import fold, rank


@pytest.mark.parametrize(
    ("name", "plain"),
    [
        ("Ƭʀιƈӄʏ Ф ᴛɛʀʀօƦ", "trickyoterror"),
        ("Ƭιтαηѕ Ф тєʀʀσƦ", "titansoterror"),
        ("𝕿𝖍𝖔𝖗", "thor"),
        ("ＮＥＯ", "neo"),
        ("Zoë", "zoe"),
        ("plain_Name 42", "plainname42"),
    ],
)
def test_fold(name: str, plain: str) -> None:
    assert fold(name) == plain


def test_rank_prefers_exact_then_prefix_and_needs_every_word() -> None:
    ps = [{"name": "Ƭʀιƈӄʏ Ф ᴛɛʀʀօƦ"}, {"name": "Tricky"}, {"name": "xTricky"}, {"name": "Other"}]
    assert [p["name"] for p in rank(ps, "tricky")] == ["Tricky", "Ƭʀιƈӄʏ Ф ᴛɛʀʀօƦ", "xTricky"]
    assert [p["name"] for p in rank(ps, "tricky terror")] == ["Ƭʀιƈӄʏ Ф ᴛɛʀʀօƦ"]
    assert rank(ps, "  ") == []


def test_player_search_endpoint_finds_styled_names(store: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FEATURED_CORP_IDS", "c" * 64)
    monkeypatch.setattr(
        store,
        "corp_members",
        lambda cid: [{"player_id": "p" * 64, "name": "Ƭʀιƈӄʏ Ф ᴛɛʀʀօƦ", "total_runs": 3}],
    )
    api._SEARCH_CACHE.update(at=0.0, players=[])
    status, body = api.route("/api/players", {"name": "Tricky"}, store)
    assert status == 200 and [p["name"] for p in body["players"]] == ["Ƭʀιƈӄʏ Ф ᴛɛʀʀօƦ"]
    assert api.route("/api/players", {"name": " "}, store)[0] == 400
