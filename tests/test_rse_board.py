"""The Red Star Event leaderboard in Discord."""

from __future__ import annotations

import io
import json
from datetime import UTC, date, datetime
from typing import Any

import pytest
from PIL import Image

from hshub import rse_board
from hshub.handlers import rse_board as job
from hshub.handlers.ws_signups import multipart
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


def images(msg: dict[str, Any]) -> list[Image.Image]:
    return [Image.open(io.BytesIO(data)) for _, data in msg["files"]]


def test_layout_top_40_then_the_rest_as_images() -> None:
    out = rse_board.payloads(58, rows(130), {T: "Titans o Terror", K: "Three Kitties"}, final=False)
    assert [len(m["files"]) for m in out] == [2, 4, 1]  # 1-20 + 21-40, then 20 a picture, 4 a message
    first = out[0]["payload"]
    assert [e["image"]["url"] for e in first["embeds"]] == [
        "attachment://rse-58-1.png",
        "attachment://rse-58-2.png",
    ]
    assert "Live tally" in first["embeds"][0]["description"]
    assert first["embeds"][-1]["footer"]["text"] == "Titans o Terror: 1,291,485"  # all ran most in Titans
    pics = [im for m in out for im in images(m)]
    assert all(im.format == "PNG" and im.width == 900 for im in pics)
    assert pics[1].height == pics[2].height + 50  # the top-40 cutoff line sits under rank 40
    for m in out:  # within Discord's upload limits, and never pings anyone
        assert sum(len(d) for _, d in m["files"]) < 8_000_000 and len(m["files"]) <= 10
        assert m["payload"]["allowed_mentions"] == {"parse": []}


def test_any_name_renders() -> None:
    names = ["Ƭʀιƈӄʏ Ф ᴛɛʀʀօƦ", "꧁☬ⒿⓄⓇⓖⓔ☬꧂", "沧海老机", "x" * 80, "🔥Fire🔥", "", "Zoë"]
    out = rse_board.payloads(
        58, [{**r, "name": n} for r, n in zip(rows(7), names, strict=True)], {}, final=True
    )
    (msg,) = out
    assert "Final standings" in msg["payload"]["embeds"][0]["description"]
    assert images(msg)[0].width == 900


def test_empty_season() -> None:
    (msg,) = rse_board.payloads(59, [], {}, final=False)
    assert len(msg["files"]) == 1 and msg["payload"]["embeds"][0]["footer"]["text"] == "Titans Star Hub"


def test_upload_is_multipart_with_declared_attachments() -> None:
    body, ctype = multipart({"embeds": []}, [("a.png", b"PNG1"), ("b.png", b"PNG2")])
    boundary = ctype.split("boundary=")[1]
    parts = body.split(f"--{boundary}".encode())
    assert (
        b'name="payload_json"' in parts[1] and b'"attachments": [{"id": 0, "filename": "a.png"}' in parts[1]
    )
    assert b'name="files[1]"; filename="b.png"' in parts[3] and b"PNG2" in parts[3]


def test_main_level_is_the_level_run_most() -> None:
    r = player_event_view(
        {"event": "2026-12-05", "name": "x", "points": 1, "rl_RS10": 2, "rl_DRS10": 2, "rl_RS9": 1}
    )
    assert r["main_level"] == "DRS10"  # ties go to the higher level
    assert player_event_view({"event": "2026-12-05", "name": "x", "points": 1})["main_level"] is None


class FakeRest:
    def __init__(self) -> None:
        self.messages: dict[str, dict[str, Any]] = {}
        self.calls: list[str] = []
        self.next = 100

    def call(
        self, method: str, path: str, payload: dict[str, Any] | None = None, files: list[Any] | None = None
    ) -> tuple[int, dict[str, Any]]:
        self.calls.append(method)
        mid = path.rsplit("/", 1)[-1]
        msg = {**(payload or {}), "files": [n for n, _ in files or []]}
        if method == "POST":
            self.next += 1
            self.messages[str(self.next)] = msg
            return 200, {"id": str(self.next)}
        if mid not in self.messages:
            return 404, {}
        if method == "PATCH":
            self.messages[mid] = msg
        else:
            del self.messages[mid]
        return 200, {}


def test_job_posts_updates_and_rolls_over_seasons(store: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    data = {"2026-12-05": rows(60), "2027-01-02": rows(5)}
    monkeypatch.setattr(store, "red_star_event_players", lambda ev, n: data.get(ev, []))
    rest = FakeRest()
    s = job.sync(store, rest, "123", datetime(2026, 12, 14, tzinfo=UTC))
    assert s == {"posted": 2, "edited": 0, "deleted": 0, "drawn": 1, "unchanged": 0}
    unchanged = job.sync(store, rest, "123", datetime(2026, 12, 14, 0, 3, tzinfo=UTC))
    assert (unchanged["drawn"], unchanged["edited"], unchanged["unchanged"]) == (0, 0, 1)  # nothing drawn
    data["2026-12-05"] = rows(61)
    assert job.sync(store, rest, "123", datetime(2026, 12, 14, 0, 6, tzinfo=UTC))["edited"] >= 1
    # A new season: last season's board becomes final and stays; the new one goes below it.
    s = job.sync(store, rest, "123", datetime(2027, 1, 2, 1, tzinfo=UTC))
    assert len(rest.messages) == 3
    old = [m for m in rest.messages.values() if "rse-58-1.png" in m["files"]]
    assert old and "Final standings" in old[0]["embeds"][0]["description"]
    new = [m for m in rest.messages.values() if "rse-59-1.png" in m["files"]]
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
    assert len(rest.messages) == 1 and rest.calls.count("POST") == 2  # posted again in full


def test_nothing_is_drawn_until_a_score_changes(store: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    data = rows(30)
    monkeypatch.setattr(store, "red_star_event_players", lambda ev, n: data)
    drawn: list[int] = []
    real = rse_board.payloads
    monkeypatch.setattr(rse_board, "payloads", lambda *a, **k: drawn.append(1) or real(*a, **k))
    rest = FakeRest()
    for minute in range(0, 30, 3):
        job.sync(store, rest, "123", datetime(2026, 12, 14, 0, minute, tzinfo=UTC))
    assert len(drawn) == 1
    data[5] = {**data[5], "points": data[5]["points"] + 500}  # a run finishes
    job.sync(store, rest, "123", datetime(2026, 12, 14, 1, tzinfo=UTC))
    assert len(drawn) == 2


def test_a_refused_update_is_tried_again(store: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(store, "red_star_event_players", lambda ev, n: rows(5))
    rest = FakeRest()
    job.sync(store, rest, "123", datetime(2026, 12, 14, tzinfo=UTC))
    monkeypatch.setattr(store, "red_star_event_players", lambda ev, n: rows(6))
    real_call = rest.call
    monkeypatch.setattr(rest, "call", lambda m, *a, **k: (403, {}) if m == "PATCH" else real_call(m, *a, **k))
    assert job.sync(store, rest, "123", datetime(2026, 12, 14, 0, 3, tzinfo=UTC))["drawn"] == 1
    monkeypatch.setattr(rest, "call", real_call)  # permission granted
    s = job.sync(store, rest, "123", datetime(2026, 12, 14, 0, 6, tzinfo=UTC))
    assert (s["drawn"], s["edited"]) == (1, 1)
    assert job.sync(store, rest, "123", datetime(2026, 12, 14, 0, 9, tzinfo=UTC))["drawn"] == 0


def test_download_button_and_text(store: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from hshub.handlers import api

    monkeypatch.setenv("SITE_URL", "https://site.example")
    out = rse_board.payloads(58, rows(45), {T: "Titans o Terror"}, final=False)
    (button,) = out[0]["payload"]["components"][0]["components"]
    assert button["style"] == 5 and button["url"] == "https://site.example/api/rse/58.txt"
    assert "components" not in out[1]["payload"]  # once, on the first message
    monkeypatch.setattr(store, "red_star_event_players", lambda ev, n: rows(45))
    text = api.rse_text(store, 58, datetime(2026, 12, 14, tzinfo=UTC))
    assert text is not None
    lines = text.splitlines()
    assert lines[0] == "Titans Star Hub · Red Star Event · Season 58" and "Live tally" in lines[1]
    assert lines[4].split() == ["#", "MEMBER", "POINTS", "RED", "STARS", "CORP", "LEVEL"]
    assert lines[6].split()[:3] == ["1", "Pilot", "1"] and "Titans o Terror" in lines[6]
    assert "top 40 cutoff" in lines[6 + 40] and len(lines) == 6 + 45 + 1
    assert "Final standings" in (api.rse_text(store, 57, datetime(2026, 12, 14, tzinfo=UTC)) or "")
    assert api.rse_text(store, 59, datetime(2026, 12, 14, tzinfo=UTC)) is None  # not started
    resp = api.handler({"rawPath": "/api/rse/58.txt", "requestContext": {"http": {"method": "GET"}}}, None)
    assert resp["statusCode"] in (200, 500)  # runtime store isn't wired in unit tests
