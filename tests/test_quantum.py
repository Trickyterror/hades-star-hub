"""Quantum Star posts: flare-up status per corp and the activity log."""

from __future__ import annotations

import json
from typing import Any

import pytest

from hshub import quantum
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


def test_rushes_and_artifacts_keep_who(store: Any) -> None:
    corp = {"CorporationID": TITANS, "CorporationName": "Ƭιтαηѕ"}
    heiping = {"PlayerID": "a" * 64, "PlayerName": "Heiping"}
    for ts, hours, crystals in (("2026-12-14T21:00:00Z", 24, 1334), ("2026-12-15T01:00:00Z", 8, 223)):
        process(store, {"EventType": "QuantumStarFlareupRushed", "Timestamp": ts, "Corporation": corp,
                        "QuantumStarID": QS_ID, "Player": heiping, "Hours": hours, "CrystalsSpent": crystals,
                        "HoursRushedThisRound": 96, "NextFlareupStart": "2026-12-19T17:22:51Z"})  # fmt: skip
    pickup = {
        "EventType": "QuantumStarArtifactPickedUp",
        "Timestamp": "2026-12-15T02:00:00Z",
        "Corporation": corp,
        "QuantumStarID": QS_ID,
        "ArtifactType": "Weapon",
        "ArtifactLevel": 10,
        "Player": {"PlayerID": "b" * 64, "PlayerName": "ElGabe"},
        "GateOwner": {"PlayerID": "c" * 64, "PlayerName": "Wags"},
    }
    process(store, pickup)
    pick = store.quantum_star_events(1)[0]
    assert [(p["role"], p["name"]) for p in pick["players"]] == [("Player", "ElGabe"), ("GateOwner", "Wags")]
    assert pick["details"] == {"ArtifactType": "Weapon", "ArtifactLevel": 10}
    # a new member seen only in Quantum Star posts can be found (for /link) as one of ours
    assert [p["corporation_id"] for p in store.find_player("ElGabe")] == [TITANS]
    assert "Wags" in {m["name"] for m in store.corp_members(TITANS)}
    process(store, schedule("2026-12-15T03:00:00Z", "2026-12-19T17:22:51Z", rushed=96))
    _, body = route("/api/quantumstars", {}, store)
    (rush,) = body["corps"][0]["rushes"]
    assert (rush["name"], rush["hours"], rush["crystals"], rush["times"]) == ("Heiping", 32, 1557, 2)
    from hshub.handlers.api import corp_quantum_star

    section = corp_quantum_star(store, TITANS)
    assert (
        section is not None and section["status"]["rushes"][0]["hours"] == 32 and len(section["events"]) == 4
    )


def test_rushes_count_only_this_round(store: Any) -> None:
    from hshub.handlers.api import round_rushes

    def ev(t: str, at: str, name: str = "", hours: int = 0) -> dict[str, Any]:
        players = [{"role": "Player", "player_id": name * 64 if name else "", "name": name}] if name else []
        return {
            "corporation_id": TITANS,
            "event_type": t,
            "at": at,
            "players": players,
            "details": {"Hours": hours},
        }

    events = [  # newest first
        ev("QuantumStarFlareupRushed", "3", "a", 8),
        ev("QuantumStarFlareupEnded", "2"),
        ev("QuantumStarFlareupRushed", "1", "b", 24),
    ]
    assert [r["name"] for r in round_rushes(events, TITANS)] == ["a"]


def test_flareup_ended_keeps_hydrogen_left_and_moves_the_next_flareup() -> None:
    from hshub.handlers import api
    from hshub.store import MemoryStore

    corp = {"CorporationID": "c" * 64, "CorporationName": "Sample Corp A"}
    store = MemoryStore()
    store.record_quantum_star_event(
        quantum.parse_quantum_star(
            {
                "EventType": "QuantumStarFlareupSchedule",
                "Corporation": corp,
                "Timestamp": "2026-12-17T10:00:00Z",
                "InFlareup": True,
                "CurrentFlareupEnd": "2026-12-17T16:40:38Z",
                "NextFlareupStart": "2026-12-17T10:00:00Z",
                "GateMembers": [],
            }
        )
    )
    ev = quantum.parse_quantum_star(
        {
            "EventType": "QuantumStarFlareupEnded",
            "FlareupEnd": "2026-12-17T16:40:38.5881225Z",
            "NextFlareupStart": "2026-12-27T16:40:38.5881225Z",
            "BasesNotDestroyed": [],
            "HydrogenRemaining": [
                {"Player": {"PlayerID": "a" * 64, "PlayerName": "Aurora"}, "Hydrogen": 58500},
                {"Player": {"PlayerID": "b" * 64, "PlayerName": "Cygnus"}, "Hydrogen": 60000},
                {"Player": {"PlayerID": "nope"}, "Hydrogen": 1},
            ],
            "Corporation": corp,
            "Timestamp": "2026-12-17T16:40:38.5881225Z",
        }
    )
    assert [r["name"] for r in ev.entry()["hydrogen"]] == ["Cygnus", "Aurora"]  # most first
    assert "HydrogenRemaining" not in ev.details
    store.record_quantum_star_event(ev)
    status = api.corp_quantum_star(store, "c" * 64)["status"]  # type: ignore[index]
    assert status["in_flareup"] is False and status["next_flareup_start"].startswith("2026-12-27T16:40:38")
    assert [r["hydrogen"] for r in status["last_flareup"]["hydrogen"]] == [60000, 58500]


def test_artifact_boost_keeps_the_yield_bonus() -> None:
    ev = quantum.parse_quantum_star(
        {
            "Player": {"PlayerID": "a" * 64, "PlayerName": "Aurora"},
            "ArtifactType": "Shield",
            "ArtifactLevel": 6,
            "YieldBonusBefore": 25,
            "YieldBonusAfter": 50,
            "QuantumStarID": "b" * 64,
            "Corporation": {"CorporationID": "c" * 64, "CorporationName": "Sample Corp A"},
            "EventType": "QuantumStarArtifactBoosted",
            "Timestamp": "2026-12-17T16:19:36.4420167Z",
        }
    )
    assert ev.details["YieldBonusBefore"] == 25 and ev.details["YieldBonusAfter"] == 50


def test_flareups_from_posts() -> None:
    from datetime import UTC, datetime

    corp = {"CorporationID": "c" * 64, "CorporationName": "Sample Corp A"}
    a, b = {"PlayerID": "a" * 64, "PlayerName": "Aurora"}, {"PlayerID": "b" * 64, "PlayerName": "Cygnus"}

    def post(etype: str, ts: str, **f: Any) -> dict[str, Any]:
        return quantum.parse_quantum_star(
            {"EventType": etype, "Corporation": corp, "Timestamp": ts, **f}
        ).entry()

    events = [
        post("QuantumStarFlareupSchedule", "2026-12-10T08:00:00Z", InFlareup=False, NextFlareupStart="2026-12-17T10:00:00Z", GateMembers=[]),  # noqa: E501
        post("QuantumStarFlareupRushed", "2026-12-12T08:00:00Z", Player=a, Hours=10, CrystalsSpent=500, HoursRushedThisRound=10, NextFlareupStart="2026-12-17T00:00:00Z"),  # noqa: E501
        post("QuantumStarFlareupRushed", "2026-12-13T08:00:00Z", Player=b, Hours=4, CrystalsSpent=0, HoursRushedThisRound=14, NextFlareupStart="2026-12-16T20:00:00Z"),  # noqa: E501
        post("QuantumStarFlareupSchedule", "2026-12-16T21:00:00Z", InFlareup=True, CurrentFlareupEnd="2026-12-17T16:40:00Z", NextFlareupStart="2026-12-16T20:00:00Z", GateMembers=[]),  # noqa: E501
        post("QuantumStarArtifactPickedUp", "2026-12-17T01:00:00Z", Player=a, GateOwner=b, ArtifactType="Shield", ArtifactLevel=6),  # noqa: E501
        post(
            "QuantumStarFlareupEnded", "2026-12-17T16:40:38Z", FlareupEnd="2026-12-17T16:40:38Z",
            NextFlareupStart="2026-12-27T16:40:38Z", BasesNotDestroyed=[],
            HydrogenRemaining=[{"Player": a, "Hydrogen": 58500}, {"Player": b, "Hydrogen": 60000}],
        ),
        post("QuantumStarFlareupSchedule", "2026-12-27T17:00:00Z", InFlareup=True, CurrentFlareupEnd="2026-12-28T09:00:00Z", NextFlareupStart="2026-12-27T16:40:38Z", GateMembers=[]),  # noqa: E501
    ]  # fmt: skip
    now = datetime(2026, 12, 27, 18, 0, tzinfo=UTC)
    new, old = quantum.flareups(list(reversed(events)), "c" * 64, now)
    assert (new["id"], new["status"], new["rushes"], new["hydrogen"]) == ("202612280900", "running", [], [])
    assert new["start"].startswith("2026-12-27T16:40:38")
    assert (old["id"], old["status"], old["ended_post"]) == ("202612171640", "ended", True)
    assert old["start"].startswith("2026-12-16T20:00:00")  # the last start announced for it
    assert [(r["name"], r["hours"]) for r in old["rushes"]] == [("Aurora", 10), ("Cygnus", 4)]
    assert [h["hydrogen"] for h in old["hydrogen"]] == [60000, 58500]
    assert [e["event_type"] for e in old["during"]] == ["QuantumStarArtifactPickedUp"]
    assert quantum.flareups(events, "d" * 64, now) == []


def _post(t: str, at: str, pid: str, name: str, **details: Any) -> dict[str, Any]:
    return {
        "event_type": f"QuantumStar{t}",
        "corporation_id": "c" * 64,
        "at": at,
        "players": [{"role": "Player", "player_id": pid, "name": name}],
        "details": details,
    }


def test_a_flareup_that_began_without_a_new_schedule_post_is_on_with_members() -> None:
    from datetime import UTC, datetime

    a, b, c = "a" * 64, "b" * 64, "e" * 64
    state = {
        "corporation_id": "c" * 64,
        "in_flareup": False,
        "next_flareup_start": "2026-12-19T17:23:27Z",
        "flareup_length_s": 86400,
        "gate_members": [{"player_id": a, "name": "Aurora"}, {"player_id": b, "name": "Cygnus"}],
    }
    events = [
        _post("BaseDestroyed", "2026-12-19T22:00:00Z", a, "Aurora", ArtifactsMadeQuantum=25),
        _post("BaseDestroyed", "2026-12-19T22:01:00Z", a, "Aurora", ArtifactsMadeQuantum=25),  # twice
        _post(
            "ArtifactBoosted", "2026-12-19T23:00:00Z", b, "Cygnus", YieldBonusBefore=100, YieldBonusAfter=200
        ),
        _post(
            "ArtifactBoosted", "2026-12-19T23:05:00Z", b, "Cygnus", YieldBonusBefore=50, YieldBonusAfter=75
        ),
        _post("ShipmentLoaded", "2026-12-19T23:10:00Z", c, "Lyra", Credits=590981),
        _post("ArtifactPickedUp", "2026-12-19T23:20:00Z", a, "Aurora", Boosted=False),
        _post("ArtifactDropped", "2026-12-19T23:30:00Z", a, "Aurora", Boosted=False),
    ]
    now = datetime(2026, 12, 20, 2, 0, tzinfo=UTC)
    (f,) = quantum.flareups(events, "c" * 64, now, state)
    assert f["status"] == "running" and f["estimated_end"] and f["end"].startswith("2026-12-20T17:23:27")
    assert f["start"].startswith("2026-12-19T17:23:27")
    rows = {r["name"]: r for r in f["members"]}
    assert rows["Aurora"]["base"] == "defeated" and rows["Aurora"]["made_quantum"] == 25
    assert rows["Aurora"]["picked_up"] == 1 and rows["Aurora"]["dropped"] == 1
    assert rows["Cygnus"]["base"] == "standing" and rows["Cygnus"]["boosted"] == 2
    assert rows["Cygnus"]["yield_gain"] == 125
    assert [(b["before"], b["after"]) for b in rows["Cygnus"]["boosts"]] == [(100, 200), (50, 75)]
    assert rows["Lyra"]["base"] == "unknown" and rows["Lyra"]["credits"] == 590981  # not on the gate list
    t = f["totals"]
    assert (t["defeated"], t["standing"], t["bases"], t["boosted"], t["credits"]) == (1, 1, 2, 2, 590981)
    assert [r["name"] for r in f["members"]][:1] == ["Cygnus"]  # still standing first

    on = quantum.effective(state, now)
    assert (
        on["in_flareup"]
        and on["current_flareup_end"].startswith("2026-12-20T17:23:27")
        and on["end_estimated"]
    )
    assert quantum.effective(state, datetime(2026, 12, 19, 17, 0, tzinfo=UTC)) is state  # not yet
    assert not quantum.effective(state, datetime(2026, 12, 21, tzinfo=UTC)).get("in_flareup")  # over


def test_ended_flareup_counts_the_games_bases_not_destroyed() -> None:
    rows, totals = quantum.flareup_members(
        [_post("BaseDestroyed", "2026-12-17T12:00:00Z", "a" * 64, "Aurora", ArtifactsMadeQuantum=20)],
        None,
        [{"player_id": "b" * 64, "name": "Cygnus", "hydrogen": 500}],
        ["Cygnus", "Vega"],
        [],
        True,
    )
    assert {r["name"]: r["base"] for r in rows} == {"Aurora": "defeated", "Cygnus": "standing"}
    assert (totals["defeated"], totals["standing"], totals["bases"], totals["hydrogen"]) == (1, 2, 3, 500)


def test_posts_sharing_a_time_in_one_message_are_all_kept() -> None:
    from hshub.channel_events import process
    from hshub.store import MemoryStore

    store = MemoryStore()
    corp = {"CorporationID": "c" * 64, "CorporationName": "Sample Corp A"}

    def boost(kind: str) -> dict[str, Any]:
        return {
            "EventType": "QuantumStarArtifactBoosted", "Corporation": corp, "QuantumStarID": "b" * 64,
            "Timestamp": "2026-12-20T02:37:38.7320485Z",
            "Player": {"PlayerID": "a" * 64, "PlayerName": "Oxidize"},
            "ArtifactType": kind, "ArtifactLevel": 10, "YieldBonusBefore": 274, "YieldBonusAfter": 548,
        }  # fmt: skip

    from hshub.discord_channel import repeat_in_message

    seen: dict[tuple[str, str], int] = {}
    other = {**boost("Weapon"), "Timestamp": "2026-12-20T02:30:00Z"}  # a different time: no number
    parts = [repeat_in_message(seen, r, r["EventType"]) for r in (other, boost("Support"), boost("Drone"))]
    assert parts == [0, 0, 1]
    assert [process(store, boost(k), n) for n, k in enumerate(["Support", "Drone", "Drone"])] == ["new"] * 3
    assert process(store, boost("Support"), 0) == "duplicate"  # the same post read again
    assert len(store.quantum_star_events(10)) == 3


def test_player_history_lists_each_flareup_with_totals() -> None:
    from datetime import UTC, datetime

    a, b = "a" * 64, "b" * 64
    state = {
        "corporation_id": "c" * 64,
        "in_flareup": False,
        "next_flareup_start": "2026-12-19T17:23:27Z",
        "flareup_length_s": 86400,
        "gate_members": [{"player_id": a, "name": "Aurora"}, {"player_id": b, "name": "Cygnus"}],
    }
    events = [
        _post("BaseDestroyed", "2026-12-19T22:00:00Z", a, "Aurora", ArtifactsMadeQuantum=25),
        _post("ArtifactBoosted", "2026-12-19T23:00:00Z", a, "Aurora", YieldBonusBefore=1, YieldBonusAfter=2),
        _post("ShipmentLoaded", "2026-12-19T23:10:00Z", a, "Aurora", Credits=1000),
    ]
    h = quantum.player_history(events, a, [state], datetime(2026, 12, 20, 2, tzinfo=UTC))
    (row,) = h["flareups"]
    assert row["base"] == "defeated" and row["boosted"] == 1 and row["credits"] == 1000
    assert (h["totals"]["flareups"], h["totals"]["defeated"], h["totals"]["shipments"]) == (1, 1, 1)
    assert (
        quantum.player_history(events, "f" * 64, [state], datetime(2026, 12, 20, tzinfo=UTC))["flareups"]
        == []
    )


def test_flareup_ended_post_schedules_the_next_one_and_keeps_the_members() -> None:
    from hshub.channel_events import process
    from hshub.store import MemoryStore

    store = MemoryStore()
    corp = {"CorporationID": "c" * 64, "CorporationName": "Sample Corp A"}
    schedule = {
        "EventType": "QuantumStarFlareupSchedule", "Corporation": corp, "QuantumStarID": "d" * 64,
        "Timestamp": "2026-12-19T04:50:00Z", "InFlareup": False, "NextFlareupStart": "2026-12-19T17:23:27Z",
        "CurrentFlareupEnd": None, "FlareupLengthSeconds": 86400, "HoursRushedThisRound": 24,
        "GateMembers": [{"PlayerID": "a" * 64, "PlayerName": "Aurora"}],
        "Stations": [{"GateOwner": {"PlayerID": "a" * 64, "PlayerName": "Aurora"}, "Artifacts": 2,
                      "BoostedArtifacts": 0}],
    }  # fmt: skip
    ended = {
        "EventType": "QuantumStarFlareupEnded", "Corporation": corp, "QuantumStarID": "d" * 64,
        "Timestamp": "2026-12-20T17:23:59.3951357Z", "FlareupEnd": "2026-12-20T17:23:59.3951357Z",
        "NextFlareupStart": "2026-12-30T17:23:59.3951357Z", "BasesNotDestroyed": ["Aurora"],
        "HydrogenRemaining": [],
    }  # fmt: skip
    assert process(store, schedule) == "new" and process(store, ended) == "new"
    (s,) = store.quantum_star_states()
    assert s["next_flareup_start"].startswith("2026-12-30T17:23:59") and not s["in_flareup"]
    assert s["gate_members"] == [{"player_id": "a" * 64, "name": "Aurora"}] and s["hours_rushed"] == 0
    process(
        store, {**schedule, "Timestamp": "2026-12-18T00:00:00Z", "NextFlareupStart": "2026-12-19T00:00:00Z"}
    )
    assert store.quantum_star_states()[0]["next_flareup_start"].startswith(
        "2026-12-30"
    )  # older post: no change
