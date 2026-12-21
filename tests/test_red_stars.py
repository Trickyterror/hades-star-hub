"""Red Star totals per corp and Red Star Event scores (runs against memory and DynamoDB)."""

from __future__ import annotations

from typing import Any

import pytest

from hshub.handlers.api import route
from hshub.models import parse_red_star_event
from hshub.store import red_star_event_id, rse_event_for_season, rse_season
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
    assert (body["next_event_expected"], body["next_season_expected"]) == ("2027-01-02", 59)
    assert ev["season"] == 58
    top = ev["top_players"]  # the season's three highest-scoring members
    assert [(p["player_id"], p["points"]) for p in top][:1] == [(AFBOMBERS, 167448)]
    assert [p["points"] for p in top] == [167448, 91500, 69520] and top[0]["name"] == "Afbombers"

    status, body = route(f"/api/redstars/events/{EVENT}", {}, store)
    assert status == 200 and body["players"][0]["corporation_name"] == "three kitties"
    assert route("/api/redstars/events/2026-11-07", {}, store)[0] == 404
    assert route("/api/redstars/events/not-a-date", {}, store)[0] == 404


def test_api_red_stars_page_empty(store: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FEATURED_CORP_IDS", raising=False)
    assert route("/api/redstars", {}, store) == (
        200,
        {
            "corps": [],
            "in_progress": [],
            "events": [],
            "next_event_expected": None,
            "next_season_expected": None,
        },
    )


DARK_MONARCHS = "Dark Monarchs"


def test_seasons_follow_the_four_week_cycle() -> None:
    assert rse_season("2024-08-17") == 28
    assert rse_season(EVENT) == 58
    assert rse_season("2025-03-29") == 36
    assert rse_season("2026-12-06") is None  # not an event Saturday
    assert rse_event_for_season(51) == "2026-05-23"


def test_players_share_a_runs_points(store: Any, redstar_events: list[dict[str, Any]]) -> None:
    ingest(store, redstar_events)
    two = [p for p in store.red_star_event_players(EVENT, 100) if p["points"] == 33336 // 2]
    assert len(two) == 2 and {p["runs"] for p in two} == {1}  # the DRS10 run two players did together
    corp_total = next(r for r in store.red_star_events(10) if r["corporation_id"] == TITANS)["points"]
    titans_players = [p for p in store.red_star_event_players(EVENT, 100) if p["corporation_id"] == TITANS]
    assert sum(p["points"] for p in titans_players) == corp_total  # shares add up to the corp's score
    [hist] = store.player_red_star_events(MENEMYR)
    assert (hist["event"], hist["season"], hist["points"], hist["runs"]) == (EVENT, 58, 24456 + 32706, 2)


def _import_sample(store: Any) -> None:
    store.record_red_star_rank(
        {"event": EVENT, "corporation_id": TITANS, "name": "Titans", "place": 18, "score": 281694}
    )
    store.record_red_star_rank(
        {"event": "2025-03-29", "corporation_id": TITANS, "name": "Titans", "place": 27, "score": 4716376}
    )
    store.record_red_star_rank(
        {"event": "2025-03-29", "corporation_id": None, "name": DARK_MONARCHS, "place": 81, "score": 1605938}
    )
    store.record_imported_player_event(
        {
            "event": "2025-03-29",
            "player_id": MENEMYR,
            "name": "Menemyr",
            "corporation_id": TITANS,
            "points": 1234.5,
            "runs": 3,
        }
    )
    store.record_imported_player_event(
        {
            "event": "2025-03-29",
            "player_id": None,
            "name": "Old Timer",
            "corporation_id": TITANS,
            "points": 99,
            "runs": 1,
        }
    )


def test_imported_places_scores_and_players(
    store: Any, redstar_events: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    ingest(store, redstar_events)
    _import_sample(store)
    _import_sample(store)  # re-importing replaces, never adds
    monkeypatch.setenv("FEATURED_CORP_IDS", f"{TITANS},{KITTIES}")
    _, body = route("/api/redstars", {}, store)
    assert [e["season"] for e in body["events"]] == [58, 36]
    latest, early = body["events"]
    assert [(c["corporation_id"], c["place"]) for c in latest["corps"]][:2] == [(TITANS, 18), (KITTIES, None)]
    assert early["runs"] is None  # before the channel: official scores only
    assert [(c["name"], c["place"], c["points"]) for c in early["corps"]] == [
        ("Ƭιтαηѕ Ф тєʀʀσƦ", 27, 4716376),
        (DARK_MONARCHS, 81, 1605938),
    ]
    status, ev = route("/api/redstars/events/2025-03-29", {}, store)
    assert status == 200 and [(p["name"], p["points"], p["player_id"]) for p in ev["players"]] == [
        ("Menemyr", 1234, MENEMYR),  # rounded for display
        ("Old Timer", 99, None),
    ]
    assert [e["season"] for e in store.player_red_star_events(MENEMYR)] == [58, 36]


def test_members_tab(
    store: Any, redstar_events: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    ingest(store, redstar_events)
    _import_sample(store)
    monkeypatch.setenv("FEATURED_CORP_IDS", f"{TITANS},{KITTIES}")
    status, body = route("/api/members", {}, store)
    assert status == 200
    assert [s["season"] for s in body["seasons"]] == [58, 36]
    by_name = {p["name"]: p for p in body["players"]}
    m = by_name["Menemyr"]
    assert m["member"] and m["red_stars"] == 2 and m["corporation_id"] == TITANS
    ends = [
        e["Timestamp"]
        for e in redstar_events
        if e["EventType"] == "RedStarEnded"
        and any(p["PlayerID"] == MENEMYR for p in e["PlayersWhoContributed"])
    ]
    assert m["last_red_star"][:19] == max(ends)[:19]  # the latest of their finished Red Stars
    assert {ev: v["points"] for ev, v in m["rse"].items()} == {EVENT: 57162, "2025-03-29": 1234}
    old = by_name["Old Timer"]
    assert not old["member"] and old["player_id"] is None and old["rse"]["2025-03-29"]["points"] == 99
    assert by_name["Afbombers"]["corporation_id"] == KITTIES
    crews = [
        [p["PlayerID"] for p in e["PlayersWhoContributed"]]
        for e in redstar_events
        if e["EventType"] == "RedStarEnded"
        and any(p["PlayerID"] == MENEMYR for p in e["PlayersWhoContributed"])
    ]
    assert m.get("solo_red_stars", 0) == sum(len(c) == 1 for c in crews)
    assert m.get("solo_red_stars", 0) + m.get("shared_red_stars", 0) == len(crews)

    status, body = route(f"/api/players/{MENEMYR}", {}, store)
    assert [e["season"] for e in body["red_star_events"]] == [58, 36]
    p = body["player"]
    assert (p["solo_runs"], p["shared_runs"]) == (m.get("solo_red_stars", 0), m.get("shared_red_stars", 0))
    assert (
        sum(s["solo_runs"] + s["shared_runs"] for s in p["stats"].values())
        == p["solo_runs"] + p["shared_runs"]
    )


def test_combined_seasons_are_labelled(store: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FEATURED_CORP_IDS", TITANS)
    for season, ev, score in ((35, "2025-03-01", 1491206), (36, "2025-03-29", 4716376)):
        store.record_red_star_rank(
            {"event": ev, "corporation_id": None, "name": "Titans", "place": season, "score": score}
        )
    store.record_imported_player_event(
        {
            "event": "2025-03-29",
            "player_id": MENEMYR,
            "name": "Menemyr",
            "points": 10,
            "runs": 1,
            "covers_from": 35,
        }
    )
    [row] = store.red_star_event_players("2025-03-29", 10)
    assert (row["season"], row["covers_from"]) == (36, 35)
    _, body = route("/api/members", {}, store)
    s36, s35 = body["seasons"]
    assert (s36["season"], s36["players_from_season"], s36["players_in"]) == (36, 35, None)
    assert (s35["season"], s35["players_from_season"], s35["players_in"]) == (35, None, "2025-03-29")


def test_red_stars_running_now(store: Any, redstar_events: list[dict[str, Any]]) -> None:
    from datetime import UTC, datetime, timedelta

    from hshub.handlers.api import red_stars_running

    start = next(e for e in redstar_events if e["EventType"] == "RedStarStarted")
    ingest(store, [start])
    cid = start["Corporation"]["CorporationID"]
    t0 = datetime.strptime(start["Timestamp"][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=UTC)
    (run,) = red_stars_running(store, [cid], {cid: "Corp"}, t0 + timedelta(minutes=5))
    assert run["status"] == "running" and run["corporation_name"] == "Corp"
    assert red_stars_running(store, [cid], {}, t0 + timedelta(hours=3)) == []  # never heard it end
    ingest(store, redstar_events)  # its end arrives
    assert red_stars_running(store, [cid], {}, t0 + timedelta(minutes=5)) == []
