"""White Star events from the corp channel, and crediting early corp-less events."""

from __future__ import annotations

import copy
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from hshub.channel_events import process
from hshub.handlers.api import route
from hshub.models import PayloadError, parse_red_star_event, parse_webhook_white_star, parse_white_star_match

EV: dict[str, Any] = json.loads((Path(__file__).parent / "fixtures/channel_events.json").read_text("utf-8"))
TITANS = "61696db57416971a365d3034c85eb5815c9ff04c0fbe5fa4be99689883df54af"
WID = EV["ws_started"]["WhiteStarID"]
DURING = datetime(2026, 12, 3, tzinfo=UTC)  # between the fixture's start (1 Dec) and end (6 Dec)


def record(store: Any, *names: str) -> list[bool]:
    return [store.record_webhook_white_star(parse_webhook_white_star(EV[n])) for n in names]


# ----------------------------------------------------------------------------- parsing
def test_parse_started_and_ended() -> None:
    s, e = parse_webhook_white_star(EV["ws_started"]), parse_webhook_white_star(EV["ws_ended"])
    assert s.started and s.corporation.corporation_id == TITANS and len(s.our_participants) == 10
    assert (e.our_score, e.opponent_score, e.xp_gained) == (3, 27, 40)
    assert e.opponent.name == "Grunthal Gang"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("WhiteStarID", "nope"),
        ("OurScore", -1),
        ("OurScore", "3"),
        ("Opponent", None),
        ("EventType", "Other"),
    ],
)
def test_bad_white_star_fields_rejected(field: str, value: Any) -> None:
    ev = copy.deepcopy(EV["ws_ended"])
    ev[field] = value
    with pytest.raises(PayloadError):
        parse_webhook_white_star(ev)


# --------------------------------------------------------------------- storage contract
def test_counted_once_and_preferred_over_public_feed(store: Any) -> None:
    # A public-feed match for the same corp: superseded once channel results exist.
    store.record_white_star_match(
        parse_white_star_match(
            "0123b128-bd00-4da2-84ba-19373002d8eb",
            {
                "Corporation1Name": "Ƭιтαηѕ Ф тєʀʀσƦ",
                "Corporation1Id": TITANS,
                "Corporation2Name": "X",
                "Corporation2Id": "b" * 64,
                "Corporation1Score": 50,
                "Corporation2Score": 1,
                "DateEnded": "2026-12-06T16:52:48Z",
            },
        )
    )
    assert store.get_corp(TITANS)["white_star_source"] == "public"
    assert record(store, "ws_started", "ws_ended") == [True, True]
    assert record(store, "ws_started", "ws_ended") == [False, False]  # replays
    corp = store.get_corp(TITANS)
    assert corp["white_star_record"] == {"win": 0, "loss": 1, "draw": 0}
    assert (corp["white_star_xp"], corp["white_star_source"], corp["tracked"]) == (40, "channel", True)
    [w] = store.corp_white_stars(TITANS, 10)
    assert (w["score"], w["opponent_score"], w["result"], w["xp_gained"]) == (3, 27, "loss", 40)
    assert w["opponent_name"] == "Grunthal Gang" and len(w["participants"]) == 10
    assert store.get_corp(EV["ws_ended"]["Opponent"]["CorporationID"])["tracked"] is False


def test_end_before_start_still_counted_once(store: Any) -> None:
    record(store, "ws_ended")
    assert store.get_corp(TITANS)["white_star_record"]["loss"] == 1
    record(store, "ws_started")
    corp = store.get_corp(TITANS)
    assert corp["white_star_record"] == {"win": 0, "loss": 1, "draw": 0} and corp["white_star_xp"] == 40
    [w] = store.corp_white_stars(TITANS, 10)
    assert w["started_at"].startswith("2026-12-01") and len(w["participants"]) == 10


def test_in_progress_from_channel(store: Any) -> None:
    record(store, "ws_started")
    [a] = store.corp_channel_active_white_stars(TITANS, now=DURING)
    assert a["opponent"]["name"] == "Grunthal Gang" and a["scheduled_end"].startswith("2026-12-06T16:52:48")
    assert store.corp_channel_active_white_stars(TITANS, now=datetime(2026, 12, 20, tzinfo=UTC)) == []
    assert store.corp_white_stars(TITANS, 10) == []  # not finished yet
    record(store, "ws_ended")
    assert store.corp_channel_active_white_stars(TITANS, now=DURING) == []


# ------------------------------------------------------------- early corp-less events
def test_early_red_star_credited_by_its_players(store: Any, redstar_events: list[dict[str, Any]]) -> None:
    # The player in the early run is known (from a later-format message) to be in Titans.
    known = copy.deepcopy(
        next(
            e
            for e in redstar_events
            if e["Corporation"]["CorporationID"] == TITANS and e["EventType"] == "RedStarEnded"
        )
    )
    player = EV["early_rs_ended"]["PlayersWhoContributed"][0]
    known["PlayersWhoContributed"] = [player]
    store.record_red_star_event(parse_red_star_event(known))
    assert process(store, EV["early_rs_started"]) == "new"
    assert process(store, EV["early_rs_ended"]) == "new"
    assert process(store, EV["early_rs_ended"]) == "duplicate"
    runs = {r["star_system_id"]: r for r in store.corp_runs(TITANS, 50)}
    early = runs[EV["early_rs_ended"]["StarSystemID"]]
    assert early["label"] == "DRS8" and early["status"] == "ended" and early["duration_s"]


def test_unknowable_corp_is_skipped(store: Any) -> None:
    assert process(store, EV["early_ws_ended"]) == "unattributed"  # no corp and no players
    assert process(store, EV["early_rs_ended"]) == "unattributed"  # players unknown so far
    assert process(store, {"EventType": "SomethingNew"}) == "unsupported"


def test_channel_events_flow_through_process(store: Any) -> None:
    assert process(store, EV["ws_started"]) == "new"
    assert process(store, EV["ws_ended"]) == "new"
    assert process(store, EV["ws_ended"]) == "duplicate"


# ------------------------------------------------------------------------------- API
def test_featured_uses_channel_record_and_in_progress(store: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    record(store, "ws_started")
    monkeypatch.setenv("FEATURED_CORP_IDS", TITANS)
    monkeypatch.setattr("hshub.store.datetime", _FrozenDatetime)
    monkeypatch.setattr("hshub.handlers.api.now_utc", lambda: _FrozenDatetime.now(UTC))
    if "hshub.dynamo" in sys.modules:  # only loaded when the DynamoDB backend runs (CI)
        monkeypatch.setattr(sys.modules["hshub.dynamo"], "datetime", _FrozenDatetime)
    status, body = route("/api/featured", {}, store)
    assert status == 200 and body["featured"][0]["active"][0]["opponent"]["name"] == "Grunthal Gang"
    # The White Stars page's "In progress" list shows it too, not just the corp card.
    status, body = route("/api/whitestars/active", {}, store)
    assert status == 200 and [w["opponent"]["name"] for w in body["whitestars"]] == ["Grunthal Gang"]
    assert body["whitestars"][0]["corporation"]["corporation_id"] == TITANS


class _FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz: Any = None) -> _FrozenDatetime:
        return cls(2026, 12, 3, tzinfo=UTC)


def test_two_tracked_corps_fighting_each_other(store: Any) -> None:
    """Both corps' channels post the same White Star (same WhiteStarID), each from its own
    side. Each corp must get its own result; neither side may overwrite the other."""
    kitties = {
        "CorporationID": "04ae72b5736fbdc80a2fe9e4c2baaad3258a1e0ef0acc8122295fb64d6b3d292",
        "CorporationName": "three kitties",
    }
    titans = EV["ws_ended"]["Corporation"]
    ours = dict(EV["ws_ended"], Opponent=kitties, OurScore=21, OpponentScore=3, XPGained=500)
    theirs = dict(
        EV["ws_ended"], Corporation=kitties, Opponent=titans, OurScore=3, OpponentScore=21, XPGained=40
    )
    assert process(store, ours) == "new"
    assert process(store, theirs) == "new"  # not a duplicate of Titans' message
    assert store.get_corp(TITANS)["white_star_record"] == {"win": 1, "loss": 0, "draw": 0}
    k = store.get_corp(kitties["CorporationID"])
    assert k["white_star_record"] == {"win": 0, "loss": 1, "draw": 0} and k["white_star_xp"] == 40
    [w] = store.corp_white_stars(kitties["CorporationID"], 5)
    assert (w["score"], w["opponent_score"], w["opponent_name"]) == (3, 21, titans["CorporationName"])


def test_in_progress_shows_opponent_record_and_ours_against_them(store: Any) -> None:
    from hshub.handlers.api import with_opponent_records

    opp = "9" * 64
    store.get_corp = lambda cid: {
        "white_star_record": {"win": 9, "loss": 1, "draw": 0},
        "white_star_source": "public",
    }
    live = [{"opponent": {"corporation_id": opp, "name": "Internationals"}}]
    past = [
        {"opponent_id": opp, "opponent_name": "Internationals", "result": "win"},
        {"opponent_id": None, "opponent_name": "internationals", "result": "loss"},  # imported: by name
        {"opponent_id": "8" * 64, "opponent_name": "Someone", "result": "win"},
    ]
    (w,) = with_opponent_records(store, live, past)
    assert (
        w["opponent_record"] == {"win": 9, "loss": 1, "draw": 0} and w["opponent_record_source"] == "public"
    )
    assert w["head_to_head"] == {"win": 1, "loss": 1, "draw": 0}


def test_start_posts_set_the_team_from_slot(store: Any) -> None:
    from datetime import UTC, datetime, timedelta

    from hshub.models import parse_webhook_white_star

    started = (datetime.now(UTC) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")  # still active
    ended = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    ev = parse_webhook_white_star(
        {
            "EventType": "WhiteStarStarted",
            "WhiteStarID": "d" * 64,
            "Corporation": {"CorporationID": TITANS, "CorporationName": "T"},
            "Opponent": {"CorporationID": "e" * 64, "CorporationName": "O"},
            "OurParticipants": [{"PlayerID": "1" * 64, "PlayerName": "A"}],
            "OpponentParticipants": [],
            "Slot": 1,
            "IsUnderdog": True,
            "Timestamp": started,
        }
    )
    assert (ev.slot, ev.is_underdog) == (1, True)
    store.record_webhook_white_star(ev)
    (row,) = [r for r in store.corp_channel_active_white_stars(TITANS)] or [None]
    from hshub import ws_teams

    end = parse_webhook_white_star(
        {
            "EventType": "WhiteStarEnded",
            "WhiteStarID": "d" * 64,
            "Corporation": {"CorporationID": TITANS, "CorporationName": "T"},
            "Opponent": {"CorporationID": "e" * 64, "CorporationName": "O"},
            "OurScore": 10,
            "OpponentScore": 2,
            "XPGained": 100,
            "Timestamp": ended,
        }
    )
    store.record_webhook_white_star(end)
    (m,) = [m for m in store.corp_white_stars(TITANS, 10) if m["match_id"].startswith("d" * 8)]
    assert m["team"] == "B"  # Gaia, from the game's slot
    assert ws_teams.fill_teams([m])[0]["team"] == "B"
    assert row is not None


def test_a_start_post_with_the_games_start_time_saves(store: Any) -> None:
    """The game's start posts carry StartTime (Dec 2026): the save must still work."""
    from datetime import UTC, datetime, timedelta

    from hshub.models import parse_webhook_white_star

    when = (datetime.now(UTC) - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    ev = parse_webhook_white_star(
        {
            "EventType": "WhiteStarStarted",
            "WhiteStarID": "f" * 64,
            "Corporation": {"CorporationID": TITANS, "CorporationName": "T"},
            "Opponent": {"CorporationID": "e" * 64, "CorporationName": "O"},
            "OurParticipants": [{"PlayerID": "1" * 64, "PlayerName": "A"}],
            "OpponentParticipants": [],
            "Slot": 0,
            "IsUnderdog": False,
            "StartTime": when,
            "Timestamp": when,
        }
    )
    assert ev.start_time is not None
    assert store.record_webhook_white_star(ev)
    assert [r for r in store.corp_channel_active_white_stars(TITANS) if r["white_star_id"] == "f" * 64]
