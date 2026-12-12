"""Red Star totals per corp and Red Star Event scores (runs against memory and DynamoDB)."""

from __future__ import annotations

from typing import Any

import pytest

from hshub.handlers.api import route
from hshub.models import parse_red_star_event
from hshub.store import red_star_event_id
from test_store_contract import AFBOMBERS, KITTIES, MENEMYR, TITANS, ingest

EVENT = "2026-12-05"  # every run in the fixture ended on Sunday 6 December 2026


def test_event_id_is_the_weekends_saturday() -> None:
    assert red_star_event_id("2026-12-05T00:19:38.000000Z") == EVENT  # Saturday
    assert red_star_event_id("2026-12-06T23:59:59.000000Z") == EVENT  # Sunday
    assert red_star_event_id("2026-12-07T00:05:00.000000Z") == EVENT  # a run that spilled past midnight
    assert red_star_event_id("2026-12-12T08:00:00.000000Z") == "2026-12-12"


def test_corp_red_star_totals(store: Any, redstar_events: list[dict[str, Any]]) -> None:
    ingest(store, redstar_events)
    t = store.corp_red_star_stats(TITANS)
    assert (t["runs"], t["dark"], t["event_runs"]) == (8, 8, 8)
    assert t["levels"] == {"DRS12": 1, "DRS11": 1, "DRS10": 4, "DRS7": 2}  # highest level first
    assert t["event_points"] == 6776 + 16596 + 33336 + 69520 + 24456 + 6804 + 32706 + 91500
    assert (t["best"]["points"], t["best"]["label"]) == (91500, "DRS12")
    k = store.corp_red_star_stats(KITTIES)
    assert (k["runs"], k["event_points"], k["best"]["points"]) == (2, 107304 + 60144, 107304)
    assert store.corp_red_star_stats("0" * 64) is None


def test_replay_counts_each_run_once(store: Any, redstar_events: list[dict[str, Any]]) -> None:
    ingest(store, redstar_events)
    before = (store.corp_red_star_stats(TITANS), store.red_star_events(10))
    for e in redstar_events:  # replays, and an aggregation retry, must not add anything
        store.record_red_star_event(parse_red_star_event(e))
    assert (store.corp_red_star_stats(TITANS), store.red_star_events(10)) == before


def test_event_scores_for_corps_and_players(store: Any, redstar_events: list[dict[str, Any]]) -> None:
    ingest(store, redstar_events)
    rows = {r["corporation_id"]: r for r in store.red_star_events(10)}
    assert {r["event"] for r in rows.values()} == {EVENT} and len(rows) == 3
    assert (rows[TITANS]["runs"], rows[TITANS]["best_points"]) == (8, 91500)
    assert rows[KITTIES]["points"] == 167448
    players = store.red_star_event_players(EVENT, 3)
    assert [(p["player_id"], p["points"], p["runs"]) for p in players] == [
        (AFBOMBERS, 167448, 2),
        (players[1]["player_id"], 91500, 1),
        (players[2]["player_id"], 69520, 1),
    ]
    assert players[0]["name"] == "Afbombers" and players[0]["corporation_id"] == KITTIES
    menemyr = [p for p in store.red_star_event_players(EVENT, 100) if p["player_id"] == MENEMYR]
    assert menemyr[0]["points"] == 24456 + 32706
    assert store.red_star_event_players("2026-11-07", 10) == []


def test_runs_without_event_points_count_but_score_nothing(
    store: Any, redstar_events: list[dict[str, Any]]
) -> None:
    ended = next(e for e in redstar_events if e["EventType"] == "RedStarEnded")
    store.record_red_star_event(parse_red_star_event({**ended, "RSEventPoints": 0}))
    s = store.corp_red_star_stats(ended["Corporation"]["CorporationID"])
    assert (s["runs"], s["event_points"], s["event_runs"], s["best"]) == (1, 0, 0, None)
    assert store.red_star_events(10) == []


def test_api_red_stars_page(
    store: Any, redstar_events: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    ingest(store, redstar_events)
    monkeypatch.setenv("FEATURED_CORP_IDS", f"{TITANS},{KITTIES},{'1' * 64}")
    status, body = route("/api/redstars", {}, store)
    assert status == 200
    assert [c["corporation_id"] for c in body["corps"]] == [
        TITANS,
        KITTIES,
    ]  # config order; no-data corp skipped
    assert body["corps"][0]["name"].startswith("Ƭιтαηѕ")
    [ev] = body["events"]
    assert (ev["event"], ev["ends"], ev["runs"]) == (EVENT, "2026-12-06", 11)
    assert [c["corporation_id"] for c in ev["corps"]][:2] == [TITANS, KITTIES]  # highest score first
    assert ev["points"] == sum(c["points"] for c in ev["corps"])
    assert body["next_event_expected"] == "2027-01-02"

    status, body = route(f"/api/redstars/events/{EVENT}", {}, store)
    assert status == 200 and body["players"][0]["corporation_name"] == "three kitties"
    assert route("/api/redstars/events/2026-11-07", {}, store)[0] == 404
    assert route("/api/redstars/events/not-a-date", {}, store)[0] == 404


def test_api_red_stars_page_empty(store: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FEATURED_CORP_IDS", raising=False)
    assert route("/api/redstars", {}, store) == (
        200,
        {"corps": [], "events": [], "next_event_expected": None},
    )
