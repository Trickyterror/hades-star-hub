"""White Star signups: member panel, officer tools, cycles and the channel's boards."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from hshub import discord
from hshub import ws_signups as ws
from hshub.handlers import ws_signups as h
from test_store_contract import KITTIES, TITANS

GUILD, OFFICER_ROLE = "1215955043170258954", "1299379273442000926"
NEBULAE = "bf2f9c50afbe2077dd734f484504f5167ee53a4c7f5315b9ab1cb0ee5620a39f"
RAPTOR = "5964326e22b48ad60773cb2b0c3bc3650edca9d8e23962ec4ac9981c052d2b7b"
SUNDAY = datetime(2026, 12, 13, 17, 0, tzinfo=UTC)  # Sunday 10:00 in Arizona
CHANNEL = "1581715297914716240"


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.setenv("DISCORD_GUILD_ID", GUILD)
    monkeypatch.setenv("WS_OFFICER_ROLE_IDS", f"{OFFICER_ROLE},1348022778422366378")
    monkeypatch.setenv("WS_UTC_OFFSET", "-07:00")
    monkeypatch.setenv(
        "WS_CORPS",
        json.dumps(
            [
                {"id": TITANS, "slots": ["Kronos", "Gaia"]},
                {"id": KITTIES, "slots": ["WS1", "WS2"]},
                {"id": NEBULAE, "slots": ["WS1", "WS2"]},
                {"id": RAPTOR, "slots": ["WS1", "WS2"], "hidden": [True, True]},
            ]
        ),
    )
    clock = {"now": SUNDAY}
    monkeypatch.setattr(h, "now_utc", lambda: clock["now"])
    monkeypatch.setattr(h, "trigger_refresh", lambda: None)
    return clock


def act(
    store: Any,
    custom_id: str,
    uid: str = "500000000000000001",
    *roles: str,
    values: list[str] | None = None,
    perms: str = "0",
    ephemeral: bool = False,
    **data: Any,
) -> dict[str, Any]:
    interaction = {
        "type": discord.MESSAGE_COMPONENT,
        "guild_id": GUILD,
        "member": {
            "user": {"id": uid, "username": f"user{uid[-2:]}"},
            "roles": list(roles),
            "permissions": perms,
        },
        "data": {"custom_id": custom_id, "values": values or [], **data},
        "message": {"flags": discord.EPHEMERAL if ephemeral else 0},
    }
    return h.handle(store, interaction)


def content(reply: dict[str, Any]) -> str:
    """Everything a panel says: its text and its card (title, description, fields)."""
    data = reply["data"]
    parts = [str(data.get("content", ""))]
    for e in data.get("embeds") or []:
        parts += [e.get("title", ""), e.get("description", "")]
        parts += [f"{f['name']}: {f['value']}" for f in e.get("fields", [])]
    return "\n".join(p for p in parts if p)


def signups(store: Any, cid: str = TITANS, n: int = 1) -> list[dict[str, Any]]:
    st = h.slots_for(store, h.corp_cfg(cid), h.now_utc())[n - 1]  # type: ignore[arg-type]
    return ws.ordered(store.ws_signups(cid, n, st["cycle"]))


# ------------------------------------------------------------------ dates and cycles


def test_default_start_is_tuesday_morning_arizona() -> None:
    assert ws.iso(ws.default_start(SUNDAY)) == "2026-12-15T15:00:00Z"  # Tue 08:00 at UTC-7
    tue = datetime(2026, 12, 15, 15, 0, tzinfo=UTC)
    assert ws.default_start(tue) == tue
    assert ws.iso(ws.default_start(tue + timedelta(minutes=1))) == "2026-12-22T15:00:00Z"


def test_only_the_game_starts_a_white_star(store: Any, _env: dict[str, Any]) -> None:
    for i in range(3):
        act(store, f"ws:pw:{TITANS}", f"50000000000000000{i}", values=["1"])
    _env["now"] = datetime(2026, 12, 15, 15, 1, tzinfo=UTC)  # Tuesday morning: no start post yet
    kronos = h.slots_for(store, h.corp_cfg(TITANS), h.now_utc())[0]  # type: ignore[arg-type]
    assert kronos.get("running_cycle") is None and kronos["cycle"] == 1  # not in progress
    board = json.dumps(h.board_for(store, h.corp_cfg(TITANS), h.now_utc()))  # type: ignore[arg-type]
    assert "Ready to launch **any time**" in board and "IN PROGRESS" not in board
    _game_start(store, 0, "2026-12-15T16:00:00Z")
    _env["now"] = datetime(2026, 12, 15, 16, 5, tzinfo=UTC)
    kronos = h.slots_for(store, h.corp_cfg(TITANS), h.now_utc())[0]  # type: ignore[arg-type]
    assert (kronos["running_cycle"], kronos["cycle"]) == (1, 2)
    assert signups(store) == []  # a fresh list for the next one
    assert len(store.ws_signups(TITANS, 1, 1)) == 3  # the running roster is kept
    board = h.board_for(store, h.corp_cfg(TITANS), h.now_utc())  # type: ignore[arg-type]
    names = [f["name"] for f in board["embeds"][0]["fields"]]  # type: ignore[index]
    assert "🌌 KRONOS · IN PROGRESS" in names
    assert "Launches after" in json.dumps(board)
    _env["now"] = datetime(2026, 12, 20, 16, 1, tzinfo=UTC)  # 5 days later
    kronos = h.slots_for(store, h.corp_cfg(TITANS), h.now_utc())[0]  # type: ignore[arg-type]
    assert kronos.get("running_cycle") is None and kronos.get("next_start") is None  # any time


# ------------------------------------------------------------------ members


def test_member_signs_up_with_no_typing(store: Any) -> None:
    first = act(store, f"ws:su:{TITANS}")
    assert first["data"]["flags"] == discord.EPHEMERAL and "pick the White Star" in content(first)
    options = [o["value"] for o in first["data"]["components"][0]["components"][0]["options"]]
    assert options == ["1", "2", "any"]
    r = act(store, f"ws:pw:{TITANS}", values=["2"])
    assert r["type"] == discord.UPDATE_MESSAGE and "**Gaia** · 🚀 roster" in content(r)
    act(store, f"ws:pa:{TITANS}", values=["8"])
    r = act(store, f"ws:lt:{TITANS}")
    assert "**8/10 · Very active**" in content(r) and "⭐ Lead: **Yes**" in content(r)
    [row] = signups(store, n=2)
    assert (row["availability"], row["lead"], row["place"]) == (8, True, "roster")
    r = act(store, f"ws:pw:{TITANS}", values=["1"])  # change of mind: moves, keeps choices
    assert (
        "**Kronos** · 🚀 roster" in content(r)
        and signups(store, n=2) == []
        and signups(store)[0]["availability"] == 8
    )
    assert "withdrawn" in content(act(store, f"ws:wd:{TITANS}"))
    assert signups(store) == []


def test_roster_then_bench_then_full(store: Any) -> None:
    for i in range(ws.ROSTER_SIZE + ws.BENCH_SIZE):
        act(store, f"ws:pw:{TITANS}", f"5{i:017d}", values=["1"])
    rows = signups(store)
    assert [r["place"] for r in rows].count("roster") == 10 and [r["place"] for r in rows].count("bench") == 5
    assert "full" in content(act(store, f"ws:pw:{TITANS}", "599999999999999999", values=["1"]))
    # "either" goes where there's room
    r = act(store, f"ws:pw:{TITANS}", "599999999999999999", values=["any"])
    assert "**Gaia** · 🚀 roster" in content(r)


def test_availability_needs_a_signup_first(store: Any) -> None:
    assert "Pick a White Star first" in content(act(store, f"ws:pa:{TITANS}", values=["5"]))


def test_only_in_our_server(store: Any) -> None:
    r = h.handle(
        store, {"guild_id": "1", "member": {"user": {"id": "1"}}, "data": {"custom_id": f"ws:su:{TITANS}"}}
    )
    assert "isn't recognised" in content(r)


# ------------------------------------------------------------------ officers


def test_officer_tools_need_a_role_or_admin(store: Any) -> None:
    assert "Only officers" in content(act(store, f"ws:of:{TITANS}"))
    assert "Officer tools" in content(act(store, f"ws:of:{TITANS}", "1", OFFICER_ROLE))
    assert "Officer tools" in content(act(store, f"ws:of:{TITANS}", "1", perms=str(1 << 3)))  # server admin
    assert "Only officers" in content(act(store, f"ws:mv:{TITANS}:500000000000000001", values=["1b"]))


def test_officer_moves_and_edits_members(store: Any) -> None:
    member = "500000000000000007"
    act(store, f"ws:pw:{TITANS}", member, values=["1"])
    panel = act(
        store,
        f"ws:mu:{TITANS}",
        "1",
        OFFICER_ROLE,
        values=[member],
        resolved={"users": {member: {"username": "seven"}}},
    )
    assert "Kronos roster" in content(panel)
    r = act(store, f"ws:mv:{TITANS}:{member}", "1", OFFICER_ROLE, values=["2b"])
    assert "Moved to Gaia bench" in content(r)
    assert signups(store) == [] and signups(store, n=2)[0]["place"] == "bench"
    act(store, f"ws:ma:{TITANS}:{member}", "1", OFFICER_ROLE, values=["3"])
    act(store, f"ws:ml:{TITANS}:{member}", "1", OFFICER_ROLE)
    row = signups(store, n=2)[0]
    assert (row["availability"], row["lead"]) == (3, True)
    # an officer can add someone who never signed up
    act(store, f"ws:mv:{TITANS}:500000000000000008", "1", OFFICER_ROLE, values=["1r"])
    assert signups(store)[0]["discord_id"] == "500000000000000008"
    assert "Removed" in content(act(store, f"ws:mv:{TITANS}:{member}", "1", OFFICER_ROLE, values=["rm"]))


def test_officer_picks_the_start_from_menus(store: Any, _env: dict[str, Any]) -> None:
    _env["now"] = datetime(2026, 12, 16, 19, 5, tzinfo=UTC)  # Wed 12:05 Arizona
    modal = act(store, f"ws:sd:{TITANS}:1", "1", OFFICER_ROLE)
    assert modal["type"] == h.MODAL
    day, hour, minute = (c["component"] for c in modal["data"]["components"])
    assert [o["value"] for o in day["options"]] == [f"2026-12-{d}" for d in range(16, 23)]  # 7 days
    assert day["options"][0]["label"] == "Wed Dec 16" and day["options"][0]["default"]
    assert (
        len(hour["options"]) == 24
        and hour["options"][12]["label"] == "12 PM"
        and hour["options"][12]["default"]
    )
    assert [o["label"] for o in minute["options"]] == [":00", ":15", ":30", ":45"] and minute["options"][1][
        "default"
    ]

    def submit(d: str, hh: str, mm: str) -> str:
        def sel(cid: str, v: str) -> dict[str, Any]:
            return {"type": 18, "component": {"type": 3, "custom_id": cid, "values": [v]}}

        return content(
            act(
                store,
                f"ws:sm:{TITANS}:1",
                "1",
                OFFICER_ROLE,
                components=[sel("day", d), sel("hour", hh), sel("minute", mm)],
            )
        )

    assert "now starts" in submit("2026-12-16", "19", "30")
    assert h.slots_for(store, h.corp_cfg(TITANS), h.now_utc())[0]["next_start"] == "2026-12-17T02:30:00Z"  # type: ignore[arg-type]
    _game_start(store, 0, "2026-12-17T02:30:00Z")  # the game started it: runs until the 22nd
    _env["now"] = datetime(2026, 12, 17, 3, 0, tzinfo=UTC)
    assert "can't start before" in submit("2026-12-20", "08", "00")
    assert "now starts" in submit("2026-12-21", "20", "00")  # after it finishes (21st 19:30 Arizona)
    day = act(store, f"ws:sd:{TITANS}:1", "1", OFFICER_ROLE)["data"]["components"][0]["component"]
    assert day["options"][0]["value"] == "2026-12-21"  # days start when the running one ends


def test_hiding(store: Any) -> None:
    assert h.board_for(store, h.corp_cfg(RAPTOR), h.now_utc()) is None  # type: ignore[arg-type]
    assert "closed" in content(act(store, f"ws:su:{RAPTOR}"))
    act(store, f"ws:hd:{RAPTOR}:1", "1", OFFICER_ROLE)
    board = h.board_for(store, h.corp_cfg(RAPTOR), h.now_utc())  # type: ignore[arg-type]
    assert board is not None and len(board["embeds"][0]["fields"]) == 1  # WS1 only
    r = act(store, f"ws:su:{RAPTOR}")
    assert [o["value"] for o in r["data"]["components"][0]["components"][0]["options"]] == ["1"]


# ------------------------------------------------------------------ the channel


class FakeRest(h.Rest):
    def __init__(self) -> None:
        super().__init__("token")
        self.messages: dict[str, dict[str, Any]] = {}
        self.calls: list[tuple[str, str]] = []
        self.n = 0

    def call(
        self, method: str, path: str, payload: dict[str, Any] | None = None
    ) -> tuple[int, dict[str, Any]]:
        self.calls.append((method, path))
        mid = path.rsplit("/", 1)[-1]
        if method == "POST":
            self.n += 1
            self.messages[str(self.n)] = payload or {}
            return 200, {"id": str(self.n)}
        if mid not in self.messages:
            return 404, {}
        if method == "PATCH":
            self.messages[mid] = payload or {}
        if method == "DELETE":
            del self.messages[mid]
        return 200, {}

    def titles(self) -> list[str]:
        out = []
        for _, m in sorted(self.messages.items(), key=lambda kv: int(kv[0])):
            title = m["embeds"][0]["title"] if m.get("embeds") else m.get("content", "").split("\n")[0]
            out.append(
                "header"
                if "WHITE STAR COMMAND" in title
                else title.removeprefix("## ").removeprefix("🪐 ").split("  ·  Level")[0]
            )
        return out


def test_channel_boards_in_order_and_kept_current(store: Any, redstar_events: list[dict[str, Any]]) -> None:
    from test_store_contract import ingest

    ingest(store, redstar_events)  # gives Titans and three kitties their names
    rest = FakeRest()
    h.sync_boards(store, rest, CHANNEL, h.now_utc())
    assert rest.titles() == [
        "header",
        "Ƭιтαηѕ Ф тєʀʀσƦ",
        "three kitties",
        "Nebulae Traders",
    ]  # Raptor hidden
    rest.calls.clear()
    h.sync_boards(store, rest, CHANNEL, h.now_utc())
    assert rest.calls == []  # nothing changed, nothing sent
    act(store, f"ws:pw:{KITTIES}", values=["1"])
    h.sync_boards(store, rest, CHANNEL, h.now_utc())
    assert [c[0] for c in rest.calls] == ["PATCH"]  # only the kitties board
    # showing Raptor adds its board at the end; hiding three kitties re-posts the boards after it
    act(store, f"ws:hd:{RAPTOR}:2", "1", OFFICER_ROLE)
    act(store, f"ws:hd:{KITTIES}:1", "1", OFFICER_ROLE)
    act(store, f"ws:hd:{KITTIES}:2", "1", OFFICER_ROLE)
    h.sync_boards(store, rest, CHANNEL, h.now_utc())
    assert rest.titles() == ["header", "Ƭιтαηѕ Ф тєʀʀσƦ", "Nebulae Traders", "Unknown corporation"]
    # someone deleted the header: everything is posted again, in order
    del rest.messages[min(rest.messages, key=int)]
    store_state = store.ws_boards(CHANNEL)
    store_state["header"]["hash"] = "stale"
    store.ws_save_boards(CHANNEL, store_state)
    h.sync_boards(store, rest, CHANNEL, h.now_utc())
    assert rest.titles() == ["header", "Ƭιтαηѕ Ф тєʀʀσƦ", "Nebulae Traders", "Unknown corporation"]


def test_boards_fall_back_to_text_without_embed_permission(store: Any) -> None:
    class NoEmbeds(FakeRest):
        def call(
            self, method: str, path: str, payload: dict[str, Any] | None = None
        ) -> tuple[int, dict[str, Any]]:
            if payload and payload.get("embeds"):
                self.calls.append((method, path))
                return 403, {"message": "Missing Permissions", "code": 50013}
            return super().call(method, path, payload)

    rest = NoEmbeds()
    act(store, f"ws:pw:{TITANS}", values=["1"])
    h.sync_boards(store, rest, CHANNEL, h.now_utc())
    boards = [m for m in rest.messages.values() if "Roster" in m.get("content", "")]
    assert len(boards) == 3 and all("embeds" not in m for m in boards)
    assert "**⚔️ KRONOS**" in boards[0]["content"]
    assert "Roster 1/10" in boards[0]["content"] and len(boards[0]["content"]) <= 2000
    assert boards[0]["components"]  # the buttons are still there


def test_board_shows_every_place(store: Any) -> None:
    act(store, f"ws:pw:{TITANS}", values=["1"])
    act(store, f"ws:pa:{TITANS}", values=["7"])
    board = h.board_for(store, h.corp_cfg(TITANS), h.now_utc())  # type: ignore[arg-type]
    kronos = board["embeds"][0]["fields"][0]["value"]  # type: ignore[index]
    assert "1️⃣ user01 `▰▰▰▰▰▰▰▱▱▱`" in kronos and "🔟 ▫️ *open*" in kronos
    assert kronos.count("*open*") == ws.ROSTER_SIZE - 1 and "Bench" not in kronos  # no bench until needed
    for i in range(ws.ROSTER_SIZE):  # fill the roster: the 11th goes to the bench, which now shows
        act(store, f"ws:pw:{TITANS}", f"6{i:017d}", values=["1"])
    board = h.board_for(store, h.corp_cfg(TITANS), h.now_utc())  # type: ignore[arg-type]
    kronos = board["embeds"][0]["fields"][0]["value"]  # type: ignore[index]
    assert "**🛰️ Bench 1/5**" in kronos and "🅑5 ▫️ *open*" in kronos
    assert len(kronos) <= 1024


def test_availability_levels_each_have_a_description(store: Any) -> None:
    act(store, f"ws:pw:{TITANS}", values=["1"])
    r = act(store, f"ws:su:{TITANS}")
    menu = r["data"]["components"][1]["components"][0]
    assert [o["value"] for o in menu["options"]] == [str(n) for n in range(10, 0, -1)]
    descriptions = [o["description"] for o in menu["options"]]
    assert len(set(descriptions)) == 10 and all(descriptions)


def test_done_closes_the_panel(store: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    dismissed: list[str] = []
    monkeypatch.setattr(h, "dismiss_later", lambda i: dismissed.append(i["data"]["custom_id"]))
    act(store, f"ws:pw:{TITANS}", values=["1"])
    r = act(store, f"ws:dn:{TITANS}")
    assert r["type"] == discord.UPDATE_MESSAGE and r["data"]["components"] == []
    assert "all set" in content(r) and dismissed == [f"ws:dn:{TITANS}"]
    assert len(signups(store)) == 1  # Done doesn't change the signup


def test_unhide_button_for_hidden_corps(store: Any) -> None:
    rest = FakeRest()
    h.sync_boards(store, rest, CHANNEL, h.now_utc())
    header = next(m for m in rest.messages.values() if "WHITE STAR COMMAND" in m["embeds"][0]["title"])
    unhide = [
        c["custom_id"]
        for row in header["components"]
        for c in row["components"]
        if c["custom_id"].startswith("ws:uh")
    ]
    assert unhide == [f"ws:uh:{RAPTOR}"]
    assert "Only officers" in content(act(store, f"ws:uh:{RAPTOR}"))
    assert "visible again" in content(act(store, f"ws:uh:{RAPTOR}", "1", OFFICER_ROLE))
    h.sync_boards(store, rest, CHANNEL, h.now_utc())
    header = next(m for m in rest.messages.values() if "WHITE STAR COMMAND" in m["embeds"][0]["title"])
    assert len(header["components"]) == 1  # no hidden corps left
    assert rest.titles()[-1] == "Unknown corporation"  # Raptor's board is back, last


def test_dismiss_deletes_the_panel(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(h.time, "sleep", lambda s: None)
    monkeypatch.setattr(
        h.runtime, "http_request", lambda url, **kw: calls.append((kw["method"], url)) or (204, {}, b"")
    )
    assert h.tick({"dismiss": {"app_id": "1580750277252878538", "token": "fake-token"}}, None) == {
        "dismissed": True
    }
    assert calls == [
        (
            "DELETE",
            "https://discord.com/api/v10/webhooks/1580750277252878538/fake-token/messages/@original",
        )
    ]
    h.tick({"dismiss": {"app_id": "x", "token": "../../evil"}}, None)
    assert len(calls) == 1  # malformed ids are ignored


def test_nameplate_above_each_board(store: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WS_ASSET_URL", "https://site.example/assets")
    board = h.board_for(store, h.corp_cfg(TITANS), h.now_utc())
    plate, main = board["embeds"]  # type: ignore[index]
    assert plate["image"]["url"].startswith("https://site.example/assets/ws-name-titans.png?v=")
    assert plate["color"] == main["color"] and "title" not in main
    assert "_title" not in ws.sendable(board)  # type: ignore[arg-type]
    text = ws.as_text(board)  # type: ignore[arg-type]
    assert text["content"].startswith("## 🪐 ") and "embeds" not in text


def _game_start(store: Any, slot: int, start: str, wid: str = "f" * 64) -> None:
    from hshub.models import parse_webhook_white_star

    store.record_webhook_white_star(
        parse_webhook_white_star(
            {
                "EventType": "WhiteStarStarted",
                "WhiteStarID": wid,
                "Corporation": {"CorporationID": TITANS, "CorporationName": "Titans o Terror"},
                "Opponent": {"CorporationID": "e" * 64, "CorporationName": "Internationals"},
                "OurParticipants": [],
                "OpponentParticipants": [],
                "Slot": slot,
                "StartTime": start,
                "Timestamp": start,
            }
        )
    )


def test_game_start_post_sets_the_end_and_next_launch(store: Any, _env: dict[str, Any]) -> None:
    for i in range(2):
        act(store, f"ws:pw:{TITANS}", f"50000000000000000{i}", values=["1"])
    _game_start(store, 0, "2026-12-14T20:00:00Z")  # Kronos started Monday, before the planned Tuesday
    _env["now"] = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
    kronos, gaia = h.slots_for(store, h.corp_cfg(TITANS), h.now_utc())  # type: ignore[arg-type]
    assert (kronos["running_cycle"], kronos["cycle"]) == (1, 2)  # its signups are the running roster
    assert kronos["running_start"] == "2026-12-14T20:00:00Z"
    assert kronos["next_start"] == "2026-12-19T20:00:00Z"  # 5 days after the game's start
    assert gaia.get("running_start") is None  # Gaia hasn't started
    board = h.board_for(store, h.corp_cfg(TITANS), h.now_utc())  # type: ignore[arg-type]
    end = int(datetime(2026, 12, 19, 20, tzinfo=UTC).timestamp())
    assert f"Ends <t:{end}:f>" in json.dumps(board)
    # Unchanged on the next look; the board's own plan doesn't move it back.
    _env["now"] = datetime(2026, 12, 16, 10, 0, tzinfo=UTC)
    kronos = h.slots_for(store, h.corp_cfg(TITANS), h.now_utc())[0]  # type: ignore[arg-type]
    assert (kronos["running_cycle"], kronos["running_start"]) == (1, "2026-12-14T20:00:00Z")


def test_a_white_star_the_board_started_without_the_game_is_undone(store: Any, _env: dict[str, Any]) -> None:
    act(store, f"ws:pw:{TITANS}", "500000000000000001", values=["2"])  # signed up for Gaia
    _env["now"] = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
    gaia = h.slots_for(store, h.corp_cfg(TITANS), h.now_utc())[1]  # type: ignore[arg-type]
    # What the old schedule left behind: Gaia "started" Tuesday with no start from the game.
    gaia.update(
        running_cycle=1, running_start="2026-12-15T15:00:00Z", cycle=2, next_start="2026-12-22T15:00:00Z"
    )
    assert h.save_slot(store, gaia)
    gaia = h.slots_for(store, h.corp_cfg(TITANS), h.now_utc())[1]  # type: ignore[arg-type]
    assert gaia["cycle"] == 1 and gaia.get("running_start") is None and gaia.get("next_start") is None
    assert len(store.ws_signups(TITANS, 2, 1)) == 1  # the signup is for the next launch again
