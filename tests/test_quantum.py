"""Quantum Star posts: flare-up status per corp and the activity log."""

from __future__ import annotations

import json
from typing import Any

import pytest

from hshub.channel_events import process
from hshub.handlers.api import route
from hshub.models import PayloadError, parse_webhook_white_star
from hshub.quantum import details_of, parse_quantum_star
from test_store_contract import TITANS

QS_ID = "d" * 64


def schedule(ts: str, nxt: str, rushed: int = 0, members: int = 3, **extra: Any) -> dict[str, Any]:
    return {
        "InFlareup": False,
        "NextFlareupStart": nxt,
        "CurrentFlareupEnd": None,
        "FlareupLengthSeconds": 86400,
        "HoursRushedThisRound": rushed,
        "GateMembers": [{"PlayerID": f"{i:064x}", "PlayerName": f"Pilot {i}"} for i in range(1, members + 1)],
        "QuantumStarID": QS_ID,
        "Corporation": {"CorporationID": TITANS, "CorporationName": "Ƭιтαηѕ Ф тєʀʀσƦ", "SymbolIdx": 9},
        "EventType": "QuantumStarFlareupSchedule",
        "Timestamp": ts,
        **extra,
    }


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FEATURED_CORP_IDS", TITANS)
    monkeypatch.setenv("CORP_DISPLAY_NAMES", json.dumps({TITANS: "Titans o Terror"}))


def test_schedule_post_sets_the_corps_status(store: Any) -> None:
    assert (
        process(store, schedule("2026-12-14T15:32:45.6358738Z", "2026-12-20T17:22:44.6358738Z", rushed=72))
        == "new"
    )
    assert (
        process(store, schedule("2026-12-14T15:32:45.6358738Z", "2026-12-20T17:22:44.6358738Z", rushed=72))
        == "duplicate"
    )
    (s,) = store.quantum_star_states()
    assert (s["corporation_id"], s["hours_rushed"], s["flareup_length_s"], len(s["gate_members"])) == (
        TITANS,
        72,
        86400,
        3,
    )
    assert s["next_flareup_start"].startswith("2026-12-20T17:22:44")


def test_an_older_post_never_replaces_a_newer_status(store: Any) -> None:
    process(store, schedule("2026-12-14T15:00:00Z", "2026-12-20T00:00:00Z", rushed=72))
    process(store, schedule("2026-12-13T15:00:00Z", "2026-12-25T00:00:00Z", rushed=0))
    assert store.quantum_star_states()[0]["hours_rushed"] == 72
    assert len(store.quantum_star_events(10)) == 2


def test_other_quantum_posts_are_logged_with_their_simple_fields(store: Any) -> None:
    post = {
        "EventType": "QuantumStarFlareupEnded",
        "Timestamp": "2026-12-21T17:22:44Z",
        "Corporation": {"CorporationID": TITANS, "CorporationName": "Ƭιтαηѕ"},
        "QuantumStarID": QS_ID,
        "BasesNotDestroyed": [{"Name": "Base A"}, {"Name": "Base B"}],
        "Secret": {"nested": {"deep": 1}},
        "Note": "x" * 500,
    }
    assert process(store, post) == "new"
    (e,) = store.quantum_star_events(5)
    assert e["event_type"] == "QuantumStarFlareupEnded"
    assert e["details"]["BasesNotDestroyed"] == ["Base A", "Base B"]
    assert "Secret" not in e["details"] and len(e["details"]["Note"]) == 200
    assert store.quantum_star_states() == []  # not a status post


def test_bad_quantum_posts_are_rejected() -> None:
    with pytest.raises(PayloadError):
        parse_quantum_star(
            {**schedule("2026-12-14T15:00:00Z", "2026-12-20T00:00:00Z"), "QuantumStarID": "nope"}
        )
    with pytest.raises(PayloadError):
        parse_quantum_star({**schedule("2026-12-14T15:00:00Z", "2026-12-20T00:00:00Z"), "Corporation": None})
    assert details_of({"Weird Key!": 1, "Ok": 2}) == {"Ok": 2}


def test_quantum_stars_endpoint(store: Any) -> None:
    process(store, schedule("2026-12-14T15:00:00Z", "2026-12-20T00:00:00Z", rushed=72))
    status, body = route("/api/quantumstars", {}, store)
    assert status == 200
    (c,) = body["corps"]
    assert c["name"] == "Titans o Terror" and c["hours_rushed"] == 72 and len(c["gate_members"]) == 3
    assert body["events"][0]["corporation_name"] == "Titans o Terror"


def test_white_star_end_posts_read_the_new_fields() -> None:
    ev = parse_webhook_white_star(
        {
            "EventType": "WhiteStarEnded",
            "WhiteStarID": "a" * 64,
            "Corporation": {"CorporationID": TITANS, "CorporationName": "T"},
            "Opponent": {"CorporationID": "b" * 64, "CorporationName": "O"},
            "Timestamp": "2026-12-15T08:00:00Z",
            "OurScore": 30,
            "OpponentScore": 10,
            "XPGained": 100,
            "StartTime": "2026-12-10T08:00:00Z",
            "DurationSeconds": 432000,
            "Margin": 20,
            "Result": "Win",
            "SolarSystemId": "18446744073709551",
        }
    )
    assert ev.start_time is not None and ev.start_time.day == 10
    assert ev.solar_system_id == "18446744073709551"
