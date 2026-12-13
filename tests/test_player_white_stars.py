"""Each player's White Star record: from the channel's participants and from imported matches."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from hshub.handlers.api import route
from hshub.models import UNNAMED, parse_webhook_white_star
from test_channel_white_stars import EV, TITANS

PLAYERS = [p["PlayerID"] for p in EV["ws_started"]["OurParticipants"]]
OLD_HAND = "a" * 64


def record(store: Any, *names: str) -> None:
    for n in names:
        store.record_webhook_white_star(parse_webhook_white_star(EV[n]))


def test_channel_white_star_counts_for_each_player(store: Any) -> None:
    record(store, "ws_started", "ws_ended")  # Titans lost 3-27
    ws = store.player_white_stars(PLAYERS[0])
    assert ws["record"] == {"win": 0, "loss": 1, "draw": 0}
    [m] = ws["matches"]
    assert (m["score"], m["opponent_score"], m["result"], m["opponent_name"]) == (
        3,
        27,
        "loss",
        "Grunthal Gang",
    )
    assert set(store.players_white_star_records(PLAYERS)) == set(PLAYERS)


def test_end_before_start_still_counts_players_once(store: Any) -> None:
    record(store, "ws_ended")
    assert store.player_white_stars(PLAYERS[0])["record"] == {
        "win": 0,
        "loss": 0,
        "draw": 0,
    }  # no players yet
    record(store, "ws_started", "ws_ended", "ws_started")  # the start arrives, then replays
    assert store.player_white_stars(PLAYERS[0])["record"] == {"win": 0, "loss": 1, "draw": 0}


def _imported(**kw: Any) -> dict[str, Any]:
    m = {
        "white_star_id": "sheet-Y1-42-A",
        "corporation_id": TITANS,
        "corporation_name": "Ƭιтαηѕ Ф тєʀʀσƦ",
        "opponent_id": None,
        "opponent_name": "Helion Prime",
        "our_score": 15,
        "opponent_score": 4,
        "started_at": None,
        "ended_at": None,
        "period": "Year 1",
        "order": "00042",
        "players": [{"player_id": PLAYERS[0], "name": "Known"}, {"player_id": None, "name": "Left long ago"}],
    }
    return {**m, **kw}


def test_imported_white_stars_count_for_corp_and_known_players(store: Any) -> None:
    record(store, "ws_started", "ws_ended")
    assert store.record_imported_white_star(_imported()) is True
    assert store.record_imported_white_star(_imported()) is False  # re-import: nothing added
    dated = _imported(
        white_star_id="sheet-Y2-84-A",
        period=None,
        order="",
        started_at="2025-03-10T00:00:00.000000Z",
        ended_at="2025-03-15T00:00:00.000000Z",
        our_score=24,
        opponent_score=28,
        opponent_name="SQPT",
    )
    assert store.record_imported_white_star(dated) is True
    assert store.get_corp(TITANS)["white_star_record"] == {"win": 1, "loss": 2, "draw": 0}
    ws = store.player_white_stars(PLAYERS[0])
    assert ws["record"] == {"win": 1, "loss": 2, "draw": 0}
    # newest first; the undated Year 1 match last
    assert [(m["opponent_name"], m["period"], m["source"]) for m in ws["matches"]] == [
        ("Grunthal Gang", None, "channel"),
        ("SQPT", None, "import"),
        ("Helion Prime", "Year 1", "import"),
    ]
    # the corp's history lists dated matches only
    assert [w["opponent_name"] for w in store.corp_white_stars(TITANS, 10)] == ["Grunthal Gang", "SQPT"]


def test_api_player_and_members(store: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    record(store, "ws_started", "ws_ended")
    store.record_imported_white_star(_imported())
    monkeypatch.setenv("FEATURED_CORP_IDS", TITANS)
    status, body = route(f"/api/players/{PLAYERS[0]}", {}, store)
    assert status == 200 and body["white_stars"]["record"] == {"win": 1, "loss": 1, "draw": 0}
    _, body = route("/api/members", {}, store)
    by_id = {p["player_id"]: p for p in body["players"]}
    assert by_id[PLAYERS[0]]["white_stars"] == {"win": 1, "loss": 1, "draw": 0}
    assert by_id[PLAYERS[1]]["white_stars"] == {"win": 0, "loss": 1, "draw": 0}


def test_a_name_of_invisible_characters_does_not_drop_the_message() -> None:
    ev = copy.deepcopy(EV["ws_started"])
    ev["OpponentParticipants"][0]["PlayerName"] = "\u200b\u202d\u202d\u200b"  # seen in a real message
    ev["OurParticipants"][1]["PlayerName"] = "\u200b"
    s = parse_webhook_white_star(ev)
    assert s.our_participants[1].name == UNNAMED and len(s.opponent_participants) == 10


def test_a_corp_less_end_goes_to_the_corp_of_its_start(store: Any) -> None:
    from hshub.channel_events import process

    start, end = copy.deepcopy(EV["ws_started"]), copy.deepcopy(EV["ws_ended"])
    end.pop("Corporation")  # the oldest webhook format: no corp, and an end names no players
    assert process(store, end) == "unattributed"  # nothing known about this White Star yet
    assert process(store, start) == "new"
    assert process(store, end) == "new"
    assert store.get_corp(TITANS)["white_star_record"] == {"win": 0, "loss": 1, "draw": 0}
    assert store.player_white_stars(PLAYERS[0])["record"] == {"win": 0, "loss": 1, "draw": 0}


def test_corp_white_star_history_endpoint(store: Any) -> None:
    for i in range(30):  # more than the corp page's 25
        store.record_imported_white_star(
            _imported(
                white_star_id=f"sheet-Y2-{i}-A",
                period=None,
                ended_at=f"2025-{1 + i % 12:02d}-{1 + i:02d}T00:00:00.000000Z",
            )
        )
    status, body = route(f"/api/corps/{TITANS}/whitestars", {"limit": "2000"}, store)
    assert status == 200 and len(body["whitestars"]) == 30
    ends = [w["ended_at"] for w in body["whitestars"]]
    assert ends == sorted(ends, reverse=True)  # newest first
    assert route(f"/api/corps/{'0' * 64}/whitestars", {}, store)[1] == {"whitestars": []}
