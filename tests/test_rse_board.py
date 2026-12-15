"""The Red Star Event leaderboard in Discord."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from typing import Any

import pytest

from hshub import rse_board
from hshub.handlers import rse_board as job
from hshub.store import player_event_view

T, K = "1" * 64, "2" * 64


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WS_ASSET_URL", "https://site.example/assets")
    monkeypatch.setenv("WS_CORPS", json.dumps([{"id": T, "art": "titans"}, {"id": K, "art": "kitties"}]))
    monkeypatch.setenv("CORP_DISPLAY_NAMES", json.dumps({T: "Titans o Terror", K: "Three Kitties"}))


def rows(n: int) -> list[dict[str, Any]]:
    return [
        player_event_view(
            {
                "event": "2026-12-05",
                "player_id": f"{i:064x}",
                "name": f"Pilot {i}",
                "points": 10_000 - i,
                "runs": 3,
                "corporation_id": K,
                f"rc_{T}": 2,
                f"rc_{K}": 1,
                "rl_DRS12": 2,
                "rl_RS11": 1,
            }
        )
        for i in range(1, n + 1)
    ]


def test_seasons() -> None:
    assert rse_board.season_on(date(2026, 12, 5)) == 58
    assert rse_board.season_on(date(2027, 1, 1)) == 58
    assert rse_board.season_on(date(2027, 1, 2)) == 59
    assert rse_board.season_dates(58) == (date(2026, 12, 5), date(2026, 12, 6), date(2027, 1, 2))


def test_main_corp_is_where_they_ran_most() -> None:
    (r,) = rows(1)
    assert r["corp_runs"] == {T: 2, K: 1} and r["main_corporation_id"] == T
    old = player_event_view({"event": "2024-08-17", "name": "x", "points": 1, "corporation_id": K})
    assert old["main_corporation_id"] == K  # no counts yet: their corp


def test_layout_top_40_then_divider_then_the_rest() -> None:
    out = rse_board.payloads(58, rows(130), {T: "Titans o Terror", K: "Three Kitties"}, final=False)
    header, top = out[0]["embeds"]
    assert header["title"] == "RED STAR EVENT · SEASON 58" and "Live tally" in header["description"]
    assert header["image"]["url"].startswith("https://site.example/assets/rse-banner.png")
    text = top["description"]
    assert text.startswith("🥇 **Pilot 1**  🥈 **Pilot 2**  🥉 **Pilot 3**")
    block = text.split("```")[1].strip("\n").split("\n")
    assert block[0].split() == ["#", "MEMBER", "POINTS", "RS", "CORP", "LEVEL"]
    body = block[2:]
    assert len(body) == 40 and body[0].split() == ["1", "Pilot", "1", "9,999", "3", "Titans", "DRS12"]
    assert len({len(x) for x in body}) == 1  # every row the same width: even columns
    assert "TOP 40 CUTOFF" in text.split("```")[-1]
    rest = [e for p in out[1:] for e in p["embeds"]]
    assert rest[0]["title"].startswith("RANKS 41–")
    assert sum(len(e["description"].split("```")[1].strip("\n").split("\n")) - 2 for e in rest) == 90
    for p in out:  # within Discord's limits, and never pings anyone
        assert all(len(e.get("description", "")) <= 4096 for e in p["embeds"])
        assert sum(len(e.get("description", "")) + len(e.get("title", "")) for e in p["embeds"]) <= 6000
        assert p["allowed_mentions"] == {"parse": []}


def test_columns_stay_even_for_wide_and_long_names() -> None:
    names = ["Ƭʀιƈӄʏ Ф ᴛɛʀʀօƦ", "三 kitty 三三三三三三三三三", "x" * 40, "back`tick`s", "Zoë"]
    out = rse_board.payloads(
        58, [{**r, "name": n} for r, n in zip(rows(5), names, strict=True)], {}, final=True
    )
    block = out[0]["embeds"][1]["description"].split("```")[1].strip("\n").split("\n")[2:]
    assert len({rse_board.width(x) for x in block}) == 1
    assert "`" not in "".join(block)


def test_main_level_is_the_level_run_most() -> None:
    r = player_event_view(
        {"event": "2026-12-05", "name": "x", "points": 1, "rl_RS10": 2, "rl_DRS10": 2, "rl_RS9": 1}
    )
    assert r["main_level"] == "DRS10"  # ties go to the higher level
    assert player_event_view({"event": "2026-12-05", "name": "x", "points": 1})["main_level"] is None


def test_empty_and_final() -> None:
    (p,) = rse_board.payloads(59, [], {}, final=True)
    assert "Final standings" in p["embeds"][0]["description"]
    assert "No event points yet" in p["embeds"][1]["description"]


class FakeRest:
    def __init__(self) -> None:
        self.messages: dict[str, dict[str, Any]] = {}
        self.calls: list[str] = []
        self.next = 100

    def call(
        self, method: str, path: str, payload: dict[str, Any] | None = None
    ) -> tuple[int, dict[str, Any]]:
        self.calls.append(method)
        mid = path.rsplit("/", 1)[-1]
        if method == "POST":
            self.next += 1
            self.messages[str(self.next)] = payload or {}
            return 200, {"id": str(self.next)}
        if mid not in self.messages:
            return 404, {}
        if method == "PATCH":
            self.messages[mid] = payload or {}
        else:
            del self.messages[mid]
        return 200, {}


def test_job_posts_updates_and_rolls_over_seasons(store: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    data = {"2026-12-05": rows(60), "2027-01-02": rows(5)}
    monkeypatch.setattr(store, "red_star_event_players", lambda ev, n: data.get(ev, []))
    rest = FakeRest()
    s = job.sync(store, rest, "123", datetime(2026, 12, 14, tzinfo=UTC))
    assert s == {"posted": 2, "edited": 0, "deleted": 0}
    assert job.sync(store, rest, "123", datetime(2026, 12, 14, 0, 3, tzinfo=UTC))["edited"] == 0  # unchanged
    data["2026-12-05"] = rows(61)
    assert job.sync(store, rest, "123", datetime(2026, 12, 14, 0, 6, tzinfo=UTC))["edited"] >= 1
    # A new season: last season's board becomes final and stays; the new one goes below it.
    s = job.sync(store, rest, "123", datetime(2027, 1, 2, 1, tzinfo=UTC))
    assert len(rest.messages) == 3
    old = [m for m in rest.messages.values() if "SEASON 58" in json.dumps(m, ensure_ascii=False)]
    assert old and "Final standings" in old[0]["embeds"][0]["description"]
    new = [m for m in rest.messages.values() if "SEASON 59" in json.dumps(m, ensure_ascii=False)]
    assert new and "Live tally" in new[0]["embeds"][0]["description"]
    state = store.ws_boards("rse-123")
    assert state["current"] == 59 and state["seasons"]["58"]["final"] is True


def test_job_reposts_a_deleted_board(store: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(store, "red_star_event_players", lambda ev, n: rows(3))
    rest = FakeRest()
    job.sync(store, rest, "123", datetime(2026, 12, 14, tzinfo=UTC))
    rest.messages.clear()  # someone deleted it
    monkeypatch.setattr(store, "red_star_event_players", lambda ev, n: rows(4))
    job.sync(store, rest, "123", datetime(2026, 12, 14, 0, 3, tzinfo=UTC))
    assert len(rest.messages) == 1 and "Pilot 4" in json.dumps(rest.messages, ensure_ascii=False)
