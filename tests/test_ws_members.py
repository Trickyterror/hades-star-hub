"""Member White Star stats and the live White Star feed."""

from __future__ import annotations

import json
from typing import Any

import pytest

from hshub import ws_match
from hshub.channel_events import process
from hshub.handlers.api import route, ws_member_stats
from hshub.models import PayloadError
from hshub.ws_activity import is_ws_activity, parse_ws_activity
from test_store_contract import TITANS

WID = "a" * 64
P1, P2 = "1" * 64, "2" * 64


def post(
    etype: str = "WhiteStarShipDestroyed", ts: str = "2026-12-14T18:00:00Z", **fields: Any
) -> dict[str, Any]:
    return {
        "EventType": etype,
        "Timestamp": ts,
        "Corporation": {"CorporationID": TITANS, "CorporationName": "Ƭιтαηѕ"},
        "WhiteStarID": WID,
        **fields,
    }


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FEATURED_CORP_IDS", TITANS)
    monkeypatch.setenv("WS_CORPS", json.dumps([{"id": TITANS, "slots": ["Kronos", "Gaia"], "art": "titans"}]))


def test_only_new_white_star_post_types_are_activity() -> None:
    assert is_ws_activity("WhiteStarShipDestroyed") and is_ws_activity("WhiteStarRelicsDelivered")
    assert not is_ws_activity("WhiteStarStarted") and not is_ws_activity("WhiteStarEnded")
    assert not is_ws_activity("RedStarStarted") and not is_ws_activity("WhiteStar")


def test_live_posts_are_stored_with_their_players(store: Any) -> None:
    raw = post(
        Player={"PlayerID": P1, "PlayerName": "Pilot One"},
        DestroyedBy=[{"PlayerID": P2, "PlayerName": "Pilot Two"}],
        ShipType="Battleship",
    )
    assert process(store, raw) == "new" and process(store, raw) == "duplicate"
    # Same second and type but a different post (deliveries sent together): kept too.
    assert process(store, {**raw, "ShipType": "Miner"}) == "new"
    (a, b) = store.white_star_activity(10)
    assert {p["role"] for p in a["players"]} == {"Player", "DestroyedBy"}
    assert {a["details"]["ShipType"], b["details"]["ShipType"]} == {"Battleship", "Miner"}
    assert "Player" not in a["details"] or isinstance(a["details"]["Player"], str)


def test_scores_on_relic_posts(store: Any) -> None:
    process(
        store,
        post(
            "WhiteStarRelicsDelivered",
            Player={"PlayerID": P1, "PlayerName": "A"},
            OurScore=12,
            OpponentScore=3,
        ),
    )
    (e,) = store.white_star_activity(1)
    assert (e["our_score"], e["opponent_score"]) == (12, 3)
    _, body = route("/api/whitestars/activity", {}, store)
    assert body["activity"][0]["event_type"] == "WhiteStarRelicsDelivered"


def test_bad_live_posts_rejected() -> None:
    with pytest.raises(PayloadError):
        parse_ws_activity(post(WhiteStarID="nope"))
    with pytest.raises(PayloadError):
        parse_ws_activity({**post(), "Corporation": None})


def _match(mid: str, day: int, result: str, ids: list[str], team: str | None = None) -> dict[str, Any]:
    return {
        "match_id": mid,
        "corporation_id": TITANS,
        "ended_at": f"2026-11-{day:02d}T00:00:00Z",
        "started_at": None,
        "result": result,
        "team": team,
        "participants": [f"n{i}" for i in ids],
        "participant_ids": ids,
    }


def test_member_stats(store: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [
        _match("1", 1, "win", [P1, P2], "A"),
        _match("2", 8, "win", [P1], "A"),
        _match("3", 15, "loss", [P1, P2], "B"),
        _match("4", 22, "win", [P1], "A"),
    ]
    monkeypatch.setattr(store, "corp_white_stars", lambda cid, n: list(reversed(rows)))
    n1, foe = {"PlayerID": P1, "PlayerName": "n1"}, {"PlayerID": "f" * 64, "PlayerName": "Foe"}
    process(store, post(IsOurShip=True, Player=n1, ShipType="Miner"))  # lost
    for ts, ship in (("2026-12-17T01:00:00Z", "Battleship"), ("2026-12-17T02:00:00Z", "Transport")):
        process(store, post(ts=ts, IsOurShip=False, Player=foe, ShipType=ship, LastDamagedBy=n1))
    process(
        store,
        post(
            "WhiteStarShipWarpedOut", "2026-12-17T03:00:00Z", IsOurShip=True, Player=n1, ShipType="Transport"
        ),
    )
    process(
        store,
        post(
            "WhiteStarRelicDelivered",
            "2026-12-17T03:00:00Z",
            OurRelicsDelivered=2,
            OpponentRelicsDelivered=0,
            OurScore=2,
            OpponentScore=0,
        ),
    )
    out = ws_member_stats(store)
    p1 = next(p for p in out["players"] if p["player_id"] == P1)
    assert (p1["played"], p1["win"], p1["loss"], p1["best_streak"], p1["streak"]) == (4, 3, 1, 2, 1)
    assert p1["teams"] == {"Kronos": 3, "Gaia": 1}
    assert p1["combat"] == {
        "kills": 2, "kills_by": {"Battleship": 1, "Transport": 1}, "relics": 2, "points": 2, "lost": 1
    }  # fmt: skip
    per = ws_match.combat_totals(store.white_star_activity(5000))[P1]["matches"]
    assert sum(m["kills"] for m in per.values()) == 2 and sum(m["points"] for m in per.values()) == 2
    assert out["kill_types"] == ["Battleship", "Transport", "Miner", "Flagship"]
    assert out["team_names"] == ["Kronos", "Gaia"]
    assert out["players"][0]["player_id"] == P1  # most played first
