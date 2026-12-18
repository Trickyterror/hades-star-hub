"""Kronos/Gaia: team inference, team records and the home page overview."""

from __future__ import annotations

import json
from typing import Any

import pytest

from hshub import ws_teams
from hshub.handlers.api import route
from test_store_contract import TITANS, ingest

KRONOS = [f"k{i}" for i in range(10)]
GAIA = [f"g{i}" for i in range(10)]


def _m(
    mid: str, day: int, players: list[str], result: str = "win", team: str | None = None
) -> dict[str, Any]:
    return {
        "match_id": mid,
        "started_at": f"2026-11-{day:02d}T08:00:00Z",
        "ended_at": f"2026-11-{day + 5:02d}T08:00:00Z",
        "participants": players,
        "result": result,
        "team": team,
    }


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WS_CORPS", json.dumps([{"id": TITANS, "slots": ["Kronos", "Gaia"], "art": "titans"}]))
    monkeypatch.setenv("FEATURED_CORP_IDS", TITANS)


def test_untagged_matches_follow_their_roster() -> None:
    rows = [
        _m("1", 1, KRONOS, team="A"),
        _m("2", 1, GAIA, team="B"),
        _m("3", 8, [*KRONOS[:7], "new1", "new2", "new3"]),
        _m("4", 8, [*GAIA[2:], "x", "y"], result="loss"),
    ]
    teams = {m["match_id"]: m["team"] for m in ws_teams.fill_teams(rows)}
    assert teams == {"1": "A", "2": "B", "3": "A", "4": "B"}


def test_a_match_launched_with_a_known_one_is_the_other_team() -> None:
    rows = [_m("1", 1, KRONOS, team="A"), _m("2", 1, ["nobody", "we", "know"])]
    assert [m["team"] for m in ws_teams.fill_teams(rows)] == ["A", "B"]


def test_no_guess_without_evidence() -> None:
    rows = [_m("1", 1, KRONOS, team="A"), _m("2", 20, ["strangers"])]
    assert ws_teams.fill_teams(rows)[1]["team"] is None


def test_team_records_and_streaks() -> None:
    rows = ws_teams.fill_teams(
        [
            _m("1", 1, KRONOS, team="A"),
            _m("2", 8, KRONOS, team="A"),
            _m("3", 15, KRONOS, result="loss", team="A"),
            _m("4", 1, GAIA, result="draw", team="B"),
        ]
    )
    kronos, gaia = ws_teams.team_records(TITANS, rows)
    assert (kronos["name"], kronos["win"], kronos["loss"], kronos["best_streak"]) == ("Kronos", 2, 1, 2)
    assert (gaia["name"], gaia["draw"], gaia["played"]) == ("Gaia", 1, 1)
    assert ws_teams.team_names("0" * 64) == ("WS1", "WS2")


def test_overview_and_monthly_red_stars(store: Any, redstar_events: list[dict[str, Any]]) -> None:
    ingest(store, redstar_events)
    status, body = route("/api/overview", {}, store)
    assert status == 200
    titans = body["corps"][0]
    assert titans["corporation_id"] == TITANS and titans["art"] == "titans"
    by_month = titans["red_stars"]["by_month"]
    assert by_month and sum(by_month.values()) == titans["red_stars"]["runs"]
    assert all(len(k) == 7 and k[4] == "-" for k in by_month)
    assert [t["name"] for t in titans["teams"]] == ["Kronos", "Gaia"]
    assert titans["live_whitestars"] == [] and titans["quantum_star"] is None  # nothing running
    assert all("participant_ids" not in w for c in body["corps"] for w in c["live_whitestars"])
    _, corp = route(f"/api/corps/{TITANS}", {}, store)
    assert corp["art"] == "titans" and [t["name"] for t in corp["teams"]] == ["Kronos", "Gaia"]


def test_member_highlights(store: Any, redstar_events: list[dict[str, Any]]) -> None:
    from hshub.handlers.api import _member_highlights

    ingest(store, redstar_events)
    rows = [
        {
            **_m(str(i), 1 + i, KRONOS[:2], result="win" if i != 2 else "loss"),
            "corporation_id": TITANS,
            "participant_ids": ["id-k0", "id-k1"],
        }
        for i in range(5)
    ]
    out = _member_highlights(store, rows, [])
    assert out["most_white_stars"]["played"] == 5
    assert out["longest_win_streak"]["best_streak"] == 2
    assert out["best_win_rate"] is None  # nobody has played 20
    _, body = route("/api/overview", {}, store)
    assert "participant_ids" not in json.dumps(route(f"/api/corps/{TITANS}", {}, store)[1])
    assert set(body["members"]) >= {
        "most_white_stars",
        "longest_win_streak",
        "most_rse_points",
        "most_red_stars",
    }


def test_one_copy_per_live_match() -> None:
    from hshub.handlers.api import one_per_match

    def row(start: str, upd: str, sid: int = 1) -> dict[str, Any]:
        return {
            "solar_system_id": sid,
            "start_time": start,
            "feed_updated": upd,
            "corporation": {"corporation_id": "c"},
        }

    rows = [row("t1", "u1"), row("t2", "u3"), row("t3", "u2"), row("t9", "u1", sid=2)]
    assert [(w["start_time"], w["solar_system_id"]) for w in one_per_match(rows)] == [("t2", 1), ("t9", 2)]
