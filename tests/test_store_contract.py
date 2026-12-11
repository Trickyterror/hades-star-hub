"""Behaviour every Store implementation must have (runs against memory and DynamoDB)."""

from __future__ import annotations

from typing import Any

from hshub.models import parse_red_star_event, parse_white_star_match
from test_models import WS, WS_KEY

TITANS = "61696db57416971a365d3034c85eb5815c9ff04c0fbe5fa4be99689883df54af"
KITTIES = "04ae72b5736fbdc80a2fe9e4c2baaad3258a1e0ef0acc8122295fb64d6b3d292"
MENEMYR = "c499eecfd90a28cf5627400e0b0cd474c6dbc06dc570111d81f337169d0b2197"
AFBOMBERS = "0968515d6db987a061785e0826e9de75eadf38d4ddc7cda982d1d375186efd33"


def ingest(store: Any, events: list[dict[str, Any]]) -> int:
    return sum(store.record_red_star_event(parse_red_star_event(e)) for e in events)


def test_ingest_and_replay_is_idempotent(store: Any, redstar_events: list[dict[str, Any]]) -> None:
    assert ingest(store, redstar_events) == 24
    before = store.get_player(MENEMYR)
    assert ingest(store, redstar_events) == 0
    assert store.get_player(MENEMYR) == before


def test_durations_match_the_game_embeds(store: Any, redstar_events: list[dict[str, Any]]) -> None:
    ingest(store, redstar_events)
    runs = store.corp_runs(TITANS, 50)
    # The game's own embeds said: DRS11 22m46s, DRS10 9m58s, others 9m59s.
    by_points = {r["points"]: r["duration_s"] for r in runs if r["duration_s"] is not None}
    assert round(by_points[69520]) == 22 * 60 + 46
    assert round(by_points[24456]) == 9 * 60 + 58
    assert round(by_points[16596]) == 9 * 60 + 59


def test_runs_newest_first_and_running_status(store: Any, redstar_events: list[dict[str, Any]]) -> None:
    ingest(store, redstar_events)
    runs = store.corp_runs(TITANS, 50)
    starts = [r["started_at"] or r["ended_at"] for r in runs]
    assert starts == sorted(starts, reverse=True)
    assert runs[0]["status"] == "running"  # last DRS12 start has no end yet
    assert len(store.corp_runs(TITANS, 3)) == 3


def test_player_stats(store: Any, redstar_events: list[dict[str, Any]]) -> None:
    ingest(store, redstar_events)
    p = store.get_player(MENEMYR)
    assert p["name"] == "Menemyr"
    assert p["total_runs"] == 2
    drs10 = p["stats"]["DRS10"]
    assert drs10["runs"] == 2
    assert drs10["avg_points"] == round((24456 + 32706) / 2)
    assert drs10["best_points"] == 32706
    assert 595 < drs10["avg_duration_s"] < 600


def test_out_of_order_start_still_timed(store: Any, redstar_events: list[dict[str, Any]]) -> None:
    # Afbombers' first DRS12: deliver the end before the start.
    afb = [e for e in redstar_events if e["StarSystemID"].startswith("0dd1819b")]
    ended, started = afb if afb[0]["EventType"] == "RedStarEnded" else afb[::-1]
    store.record_red_star_event(parse_red_star_event(ended))
    assert store.get_player(AFBOMBERS)["stats"]["DRS12"]["avg_duration_s"] is None
    store.record_red_star_event(parse_red_star_event(started))
    s = store.get_player(AFBOMBERS)["stats"]["DRS12"]
    assert s["runs"] == 1
    assert round(s["avg_duration_s"]) == 599


def test_end_without_start_counts_but_is_untimed(store: Any, redstar_events: list[dict[str, Any]]) -> None:
    store.record_red_star_event(parse_red_star_event(redstar_events[0]))  # orphan DRS7 end
    zaw = store.find_player("zawajiri")[0]["player_id"]
    s = store.get_player(zaw)["stats"]["DRS7"]
    assert (s["runs"], s["avg_duration_s"], s["avg_points"]) == (1, None, 6776)


def test_corps_members_and_lookup(store: Any, redstar_events: list[dict[str, Any]]) -> None:
    ingest(store, redstar_events)
    names = [c["name"] for c in store.list_corps()]
    assert names == sorted(names, key=str.casefold) and len(names) == 3
    members = store.corp_members(KITTIES)
    assert {m["name"] for m in members} == {"Afbombers", "QuantumKnight"}
    assert members[0]["name"] == "Afbombers"  # most runs first
    assert store.find_corp("THREE KITTIES")[0]["corporation_id"] == KITTIES
    assert len(store.find_player("Ƭʀιƈӄʏ Ф ᴛɛʀʀօƦ")) == 1  # decorative Unicode round-trips
    assert store.find_player("nobody") == []


def test_white_star_matches(store: Any, redstar_events: list[dict[str, Any]]) -> None:
    m = parse_white_star_match(WS_KEY, WS)
    assert store.record_white_star_match(m) is True
    assert store.record_white_star_match(m) is False
    c2 = WS["Corporation2Id"]
    corp = store.get_corp(c2)
    assert corp["white_star_record"] == {"win": 1, "loss": 0, "draw": 0}
    assert corp["tracked"] is False  # only seen via White Stars: not listed on the site
    hist = store.corp_white_stars(c2, 10)
    assert hist[0]["result"] == "win" and hist[0]["opponent_name"] == "Eretria"
    assert store.get_corp(WS["Corporation1Id"])["white_star_record"]["loss"] == 1
    assert store.recent_white_stars(5)[0]["match_id"] == WS_KEY
    assert all(c["corporation_id"] != c2 for c in store.list_corps())


def test_white_star_keeps_webhook_emblem(store: Any, redstar_events: list[dict[str, Any]]) -> None:
    ingest(store, redstar_events)
    ws = dict(
        WS, Corporation1Id=TITANS, Corporation1Name="Ƭιтαηѕ Ф тєʀʀσƦ", DateEnded="2026-12-09T10:00:00.0Z"
    )
    store.record_white_star_match(parse_white_star_match(WS_KEY, ws))
    corp = store.get_corp(TITANS)
    assert corp["symbol_idx"] == 9 and corp["tracked"] is True


def test_state_roundtrip(store: Any) -> None:
    assert store.get_state("x") is None
    store.set_state("x", "2026-12-01T00:00:00+00:00")
    assert store.get_state("x") == "2026-12-01T00:00:00+00:00"


def test_leases(store: Any) -> None:
    assert store.acquire_lease("poll#1", "a", ttl_s=60, now=1000) is True
    assert store.acquire_lease("poll#1", "b", ttl_s=60, now=1030) is False  # held by a
    assert store.acquire_lease("poll#1", "a", ttl_s=60, now=1030) is True  # re-entrant for the owner
    assert store.acquire_lease("poll#2", "b", ttl_s=60, now=1030) is True  # other names independent
    store.release_lease("poll#1", "b")  # not the owner: no effect
    assert store.acquire_lease("poll#1", "b", ttl_s=60, now=1040) is False
    store.release_lease("poll#1", "a")
    assert store.acquire_lease("poll#1", "b", ttl_s=60, now=1040) is True
    assert store.acquire_lease("poll#1", "c", ttl_s=60, now=1200) is True  # b's lease expired
