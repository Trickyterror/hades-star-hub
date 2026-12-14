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


# The names the corp asked to be searchable by plain text (by look-alikes, or a nickname).
ASKED = [
    ("48e1055d465f98877354fc523d43219110b60b0e0f3d4608dc7de4e8fdef584f", "ⴸΞΠΦΜ", "Venom"),
    ("5f24c4684565b04e3320a5849880b1fe9ab016b285cc73e78bfac28146e80408", "օք2ʀʊʟɛֆ", "op2rules"),
    ("d5694b3c31b8cb01d38be88cdce447db80a37927b1f9aaf1cb6f75668091107e", "ΦurΦmiσ", "ourmio"),
    ("222d16e39aaaae196b340dec4bf1a17607437101fb819891e96c2e933d8836fd", "N00β", "noob"),
    ("3e64c3c8eff590a413350484afc19421fd2c3d17feed44a87f784a017141b291", "꧁☬ⒿⓄⓇⓖⓔ☬꧂", "jorge"),
    ("c8894e779b044704ef8ec369dd2442415ced3a9b4f34fb32d4daf08673fa6ac2", "༒ঔৣ☬A☬ঔৣ༒", "toast"),
    ("76d68977a587e5c1ee884483a55bf07f04e618c16c24ee3161e0bd667a22d09d", "ĐคƦƦФฬ", "Darrow"),
    ("ab69f7519041a3f767e363333690b15b2cc85e54ba9cd0f0e51c2e0780c180bc", "Eri∅nM¡lk²•⁰", "Erionmilk"),
]


@pytest.mark.parametrize(("pid", "name", "typed"), ASKED)
def test_requested_names_are_searchable(pid: str, name: str, typed: str) -> None:
    others = [{"player_id": "x" * 64, "name": "Someone Else"}]
    assert [p["name"] for p in rank([*others, {"player_id": pid, "name": name}], typed)] == [name]


@pytest.mark.parametrize(
    ("name", "typed"),
    [("օք2ʀʊʟɛֆ", "op2rules"), ("N00β", "noob"), ("ĐคƦƦФฬ", "darrow"), ("Eri∅nM¡lk²•⁰", "erionmilk")],
)
def test_look_alikes_work_without_a_nickname(name: str, typed: str) -> None:
    assert rank([{"player_id": None, "name": name}], typed)
