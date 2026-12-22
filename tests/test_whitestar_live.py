"""Live White Star feed: parsing, storage contract (memory + DynamoDB), polling, rendering."""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from hshub.discord import render_corp
from hshub.handlers.api import route
from hshub.models import PayloadError, iso, parse_live_feed, parse_live_white_star
from hshub.whitestar import LIVE_STATE_KEY, poll_live

FEED: dict[str, Any] = json.loads((Path(__file__).parent / "fixtures/whitestar_live.json").read_text("utf-8"))
WARRIORS = "aaacc8b26e6209bf7a83cf7f4c3e88b0b942eb94b54ed741a0a52820e01ff121"
RED_WARZ = "c7240e787cda67ba11d04e20b73fac16cd42f5835f864bad3ac0be91d6138078"
ACORP = "3eda8cbd868dfad3c893d9c3d0ab790208429f05ebb7c0a9f24eaa3109439729"
T1 = "2026-12-11T20:44:01.357312Z"


def record_all(store: Any, feed: dict[str, Any], updated: str = T1) -> int:
    parsed, _ = parse_live_feed(feed)
    return sum(store.record_live_white_star(m, updated) for m in parsed.matches)


# ----------------------------------------------------------------------------- parsing
def test_fixture_parses() -> None:
    feed, rejected = parse_live_feed(FEED)
    assert rejected == 0 and len(feed.matches) == 4
    assert iso(feed.updated) == T1
    m = feed.matches[0]
    assert m.solar_system_id == "5137001298788352" and not m.ended
    assert (m.side1.level, m.side1.xp, m.side1.badge.shape if m.side1.badge else None) == (8, 2173, 52)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("SolarSystemId", "51x7"),
        ("SolarSystemId", -1),
        ("SolarSystemId", True),
        ("Ended", "no"),
        ("ScheduledEndTime", "2026-12-01T00:00:00Z"),
        ("Corporation1Id", "x"),
        ("Corporation1Badge", {"Symbol": "a"}),
        ("Corporation2Level", -3),
    ],
)
def test_bad_live_match_rejected(field: str, value: Any) -> None:
    m = copy.deepcopy(FEED["Matches"][0])
    m[field] = value
    with pytest.raises(PayloadError):
        parse_live_white_star(m)


def test_one_bad_match_does_not_block_feed() -> None:
    feed = copy.deepcopy(FEED)
    feed["Matches"][1]["Corporation1Id"] = "nope"
    parsed, rejected = parse_live_feed(feed)
    assert rejected == 1 and len(parsed.matches) == 3


def test_bad_feed_shape_rejected() -> None:
    for bad in ([], {"Updated": "2026-12-11T00:00:00Z"}, {"Updated": "x", "Matches": []}):
        with pytest.raises(PayloadError):
            parse_live_feed(bad)


# ------------------------------------------------------------------- storage contract
def test_active_and_per_corp_views(store: Any) -> None:
    assert record_all(store, FEED) == 4
    active = store.active_white_stars(10)
    assert {w["solar_system_id"] for w in active} == {"5137001298788352", "5168691983417344"}
    mine = store.corp_live_white_stars(WARRIORS, 10)
    assert len(mine) == 3
    assert all(w["corporation"]["corporation_id"] == WARRIORS for w in mine)  # own perspective
    assert [w["start_time"] for w in mine] == sorted((w["start_time"] for w in mine), reverse=True)
    assert mine[0]["opponent"]["name"] == "acorp" and mine[0]["opponent"]["level"] == 16


def test_replay_and_stale_feeds_do_not_overwrite(store: Any) -> None:
    record_all(store, FEED)
    assert record_all(store, FEED) == 0  # same Updated stamp: nothing changes
    later = copy.deepcopy(FEED)
    later["Matches"][0]["Ended"] = True
    assert record_all(store, later, "2026-12-11T21:00:00.000000Z") == 4
    assert all(w["solar_system_id"] != "5137001298788352" for w in store.active_white_stars(10))
    assert record_all(store, FEED, "2026-12-11T20:00:00.000000Z") == 0  # older snapshot ignored
    assert all(w["solar_system_id"] != "5137001298788352" for w in store.active_white_stars(10))


def test_corp_snapshot_newest_wins_regardless_of_order(store: Any) -> None:
    # Record the running match first, then finished ones: the newest snapshot must still win.
    feed = copy.deepcopy(FEED)
    feed["Matches"] = [FEED["Matches"][0], FEED["Matches"][2], FEED["Matches"][1], FEED["Matches"][3]]
    record_all(store, feed)
    w = store.get_corp(WARRIORS)
    assert (w["level"], w["xp"], w["level_as_of"]) == (8, 2173, T1)  # running match: current values
    assert w["tracked"] is False and w["name"] == "Warriors"
    rw = store.get_corp(RED_WARZ)
    assert rw["badge"] == {"symbol": 3, "shape": 6, "color1": 2, "color2": 8}  # current, not the older one
    prog = store.corp_progression(WARRIORS, 10)
    # One point per finished match, newest first (as of each match's end).
    assert [(p["as_of"], p["level"], p["xp"]) for p in prog] == [
        ("2026-12-11T16:26:17.000000Z", 8, 2148),
        ("2026-12-11T16:24:04.000000Z", 7, 1948),
    ]
    assert store.find_corp("acorp")[0]["corporation_id"] == ACORP


def test_same_corp_on_both_sides(store: Any) -> None:
    feed = copy.deepcopy(FEED)
    m = feed["Matches"][0]
    m["Corporation2Id"], m["Corporation2Name"] = m["Corporation1Id"], m["Corporation1Name"]
    feed["Matches"] = [m]
    assert record_all(store, feed) == 1
    assert len(store.corp_live_white_stars(WARRIORS, 10)) == 1


# ------------------------------------------------------------------------------ polling
class FakeFeed:
    def __init__(self, body: dict[str, Any], status: int = 200) -> None:
        self.body, self.status, self.calls = body, status, 0

    def __call__(self, url: str) -> tuple[int, bytes]:
        self.calls += 1
        return self.status, json.dumps(self.body).encode()


def test_poll_live_imports_then_skips_unchanged(store: Any) -> None:
    archived: list[str] = []
    fetch = FakeFeed(FEED)
    stats = poll_live(store, "https://example.test/live.json", fetch, lambda u, b: archived.append(u))
    assert stats == {
        "matches": 4,
        "changed": 4,
        "rejected": 0,
        "skipped_unchanged": 0,
        "transports": 0,
        "ships": 0,
    }
    assert store.get_state(LIVE_STATE_KEY) == T1 and archived == [T1]
    stats = poll_live(store, "https://example.test/live.json", fetch, lambda u, b: archived.append(u))
    assert stats["skipped_unchanged"] == 1 and archived == [T1]


def test_poll_live_http_error_raises(store: Any) -> None:
    with pytest.raises(RuntimeError, match="HTTP 503"):
        poll_live(store, "https://example.test/live.json", FakeFeed(FEED, status=503))
    assert store.get_state(LIVE_STATE_KEY) is None


# ---------------------------------------------------------------------- API + Discord
def test_api_and_discord_show_live(store: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("hshub.handlers.api.now_utc", lambda: datetime(2026, 12, 12, tzinfo=UTC))
    record_all(store, FEED)
    status, body = route("/api/whitestars/active", {"limit": "1"}, store)
    assert status == 200 and len(body["whitestars"]) == 1
    status, body = route(f"/api/corps/{WARRIORS}", {}, store)
    assert status == 200 and len(body["live_whitestars"]) == 1 and body["progression"]  # in progress only
    text = render_corp(store.get_corp(WARRIORS), [], "", store.corp_live_white_stars(WARRIORS, 5))
    assert "level 8" in text and "In progress vs acorp (L16), ends <t:1797362073:R>" in text


def test_a_white_star_past_its_end_is_not_in_progress(store: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    # The live file can drop a finished match without marking it ended.
    record_all(store, FEED)
    monkeypatch.setattr("hshub.handlers.api.now_utc", lambda: datetime(2026, 12, 16, tzinfo=UTC))
    status, body = route("/api/whitestars/active", {}, store)
    assert status == 200 and body["whitestars"] == []
