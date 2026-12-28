"""Kronos match threads: from the game's posts to the messages, roles and highlights."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest

from hshub import ws_ops
from hshub.channel_events import process
from hshub.handlers.ws_ops import MAX_ATTEMPTS, Sender, run_due

T = "61696db57416971a365d3034c85eb5815c9ff04c0fbe5fa4be99689883df54af"
ENEMY = "e" * 64
WID = "a" * 64
ROLE, CHANNEL, GUILD = "900", "800", "700"
P = [(f"{i:064x}", f"Pilot {i}") for i in range(1, 4)]
TITANS = {"CorporationID": T, "CorporationName": "Ƭιтαηѕ Ф тєʀʀσƦ"}


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = [{"corp": T, "slot": 0, "name": "Kronos", "role": ROLE, "channel": CHANNEL}]
    monkeypatch.setenv("WS_THREADS", json.dumps(cfg))


def started(slot: int = 0, corp: dict[str, Any] = TITANS, wid: str = WID) -> dict[str, Any]:
    return {
        "EventType": "WhiteStarStarted",
        "WhiteStarID": wid,
        "Corporation": corp,
        "Opponent": {"CorporationID": ENEMY, "CorporationName": "Italian Warrior"},
        "OurParticipants": [{"PlayerID": pid, "PlayerName": n} for pid, n in P],
        "OpponentParticipants": [{"PlayerID": "f" * 64, "PlayerName": "Foe"}],
        "Slot": slot,
        "IsUnderdog": False,
        "StartTime": "2026-12-15T22:40:04Z",
        "ScheduledEndTime": "2026-12-20T22:40:04Z",
        "SolarSystemId": 5476003464282112,
        "Timestamp": "2026-12-15T22:40:04Z",
    }


def live(etype: str, ts: str, **fields: Any) -> dict[str, Any]:
    return {"EventType": etype, "WhiteStarID": WID, "Corporation": TITANS, "Timestamp": ts, **fields}


class FakeRest:
    def __init__(self, fail: set[str] | None = None) -> None:
        self.calls: list[tuple[str, str, dict[str, Any] | None]] = []
        self.fail = fail or set()

    def call(
        self, method: str, path: str, payload: dict[str, Any] | None = None
    ) -> tuple[int, dict[str, Any]]:
        self.calls.append((method, path, payload))
        if any(f in path for f in self.fail):
            return 403, {"code": 50013}
        return 200, {"id": "555"} if path.endswith("/threads") else {}

    def posts(self) -> list[dict[str, Any]]:
        return [p for m, path, p in self.calls if m == "POST" and path.endswith("/messages") and p]


TECH = [
    {"userId": "u1", "alt": "Pilot 1", "chainray": 12, "rocketlauncher": 11, "leap": 12, "genesis": 15,
     "enrich": 15, "vengeance": 13, "cargobay": 14},
    {"userId": "u2", "alt": "Somebody Else", "chainray": 0},
]  # fmt: skip


def linked(store: Any) -> None:
    store.set_link("u1", "one", P[0][0], P[0][1], "officer", "2026-12-01T00:00:00Z")
    store.set_link("u2", "two", P[1][0], P[1][1], "officer", "2026-12-01T00:00:00Z")


def send(store: Any, rest: FakeRest, when: str) -> dict[str, int]:
    return run_due(store, Sender(store, rest, GUILD, tech=lambda: TECH), datetime.fromisoformat(when))


def test_only_our_kronos_starts_are_followed(store: Any) -> None:
    process(store, started(slot=1, wid="1" * 64))  # Gaia
    process(store, started(corp={"CorporationID": "b" * 64, "CorporationName": "Other"}, wid="2" * 64))
    assert store.ops_due("2030-01-01", 10) == []
    process(store, started())
    ops = store.ops_due("2030-01-01", 10)
    assert sorted(o["kind"] for o in ops) == [
        "say",
        "ships",
        "start",
    ]  # the thread, and "the battle has begun"


def test_a_whole_kronos_match(store: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    linked(store)
    process(store, started())
    rest = FakeRest()
    assert send(store, rest, "2026-12-15T22:41:00+00:00")["done"] == 1
    method, path, body = rest.calls[0]
    assert (method, path) == ("POST", f"/channels/{CHANNEL}/threads")
    assert body is not None and body["name"] == "WS#1 Kronos vs Italian Warrior Dec 15, 2026"
    roles = [(m, p) for m, p, _ in rest.calls if "/roles/" in p]
    assert roles == [
        ("PUT", f"/guilds/{GUILD}/members/u1/roles/{ROLE}"),
        ("PUT", f"/guilds/{GUILD}/members/u2/roles/{ROLE}"),
    ]
    welcome, tech, missing, unlinked = rest.posts()
    assert welcome["content"].startswith(f"<@&{ROLE}> Welcome team!")
    assert welcome["allowed_mentions"] == {"parse": [], "roles": [ROLE]}
    lines = tech["embeds"][0]["description"].split("\n")
    assert lines[:2] == ["• **Pilot 1**", "• **Pilot 2**"]  # the roster: names only, no modules
    assert tech["embeds"][0]["title"].startswith("Roster (")
    assert missing["content"].startswith("<@u2> please enter your tech") and missing["allowed_mentions"][
        "users"
    ] == ["u2"]
    assert "Pilot 3" in unlinked["content"]

    # The match: an enemy ship and one of ours destroyed, both sides score.
    process(
        store,
        live(
            "WhiteStarShipDestroyed",
            "2026-12-16T10:00:00Z",
            IsOurShip=False,
            Player={"PlayerID": "f" * 64, "PlayerName": "Foe"},
            ShipType="Battleship",
            ShipLevel=6,
        ),
    )
    process(
        store,
        live(
            "WhiteStarShipDestroyed",
            "2026-12-16T11:00:00Z",
            IsOurShip=True,
            Player={"PlayerID": P[0][0], "PlayerName": "Pilot 1"},
            ShipType="Transport",
            ShipLevel=5,
        ),
    )
    process(
        store,
        live(
            "WhiteStarRelicDelivered",
            "2026-12-16T12:00:00Z",
            OurScore=6,
            OpponentScore=0,
            OurRelicsDelivered=1,
            OpponentRelicsDelivered=0,
        ),
    )
    process(store, live("WhiteStarRelicDelivered", "2026-12-16T13:00:00Z", OurScore=6, OpponentScore=4,
                        OurRelicsDelivered=1, OpponentRelicsDelivered=1))  # fmt: skip
    rest = FakeRest()
    send(store, rest, "2026-12-16T13:01:00+00:00")
    said = [
        p["content"] for p in rest.posts() if ws_ops.BEGUN not in p["content"]
    ]  # the battle began at 10:40
    assert (
        said[0].startswith("🎯 Enemy **Foe**'s battleship (L6) destroyed!") and "<t:1797480000:R>" in said[0]
    )
    assert said[1].startswith("💥 **Pilot 1**'s transport (L5) was destroyed.")
    assert said[2] == "🎉 We scored! Great work, team: **6–0**."
    assert said[3] == "🚨 Italian Warrior put points on the board: **6–4**. Stay sharp!"
    assert all(
        p["allowed_mentions"] == {"parse": []} for p in rest.posts() if ws_ops.BEGUN not in p["content"]
    )

    # 18 hours later: ready to come back.
    rest = FakeRest()
    send(store, rest, "2026-12-17T05:00:30+00:00")
    assert [p["content"] for p in rest.posts()] == [
        "⚠️ Enemy **Foe**'s battleship can come back in now.",
        "✅ **Pilot 1**'s transport is ready to come back in.",
    ]

    # Nova: highlights now, the role comes off a day later; a reminder after nova is skipped.
    process(store, live("WhiteStarEnded", "2026-12-17T08:00:00Z", OurScore=30, OpponentScore=12, Result="Win",
                        Opponent={"CorporationID": ENEMY, "CorporationName": "Italian Warrior"},
                        XPGained=100, StartTime="2026-12-15T22:40:04Z"))  # fmt: skip
    monkeypatch.setenv("SITE_URL", "https://site.example")
    rest = FakeRest()
    send(store, rest, "2026-12-17T08:01:00+00:00")
    (nova,) = rest.posts()
    lines = nova["content"].split("\n")
    assert lines[0] == "🌟 **Nova!** 🏆 **Kronos** beat **Italian Warrior** **30–12** (by 18)!"
    assert lines[1] == "📊 First time we've met **Italian Warrior**."
    assert "Most destroyed enemy: **Foe** (1 time)" in nova["content"]
    assert "Enemy ships destroyed: 1 · 💥 Ships we lost: 1" in nova["content"]
    assert f"📈 Full match stats: <https://site.example/#/whitestar/{WID}/{T}>" in lines
    assert ("PATCH", "/channels/555") in [(m, p) for m, p, _ in rest.calls]  # archived
    rest = FakeRest()
    send(store, rest, "2026-12-18T08:01:00+00:00")
    assert [(m, p) for m, p, _ in rest.calls] == [
        ("DELETE", f"/guilds/{GUILD}/members/u1/roles/{ROLE}"),
        ("DELETE", f"/guilds/{GUILD}/members/u2/roles/{ROLE}"),
    ]
    assert store.ops_due("2030-01-01", 10) == []


def test_enemy_copies_and_unfollowed_stars_are_ignored(store: Any) -> None:
    process(store, started())
    enemy_copy = live("WhiteStarRelicDelivered", "2026-12-16T12:00:00Z", OurScore=1, OpponentScore=0)
    enemy_copy["Corporation"] = {"CorporationID": ENEMY, "CorporationName": "Italian Warrior"}
    process(store, enemy_copy)
    assert sorted(o["kind"] for o in store.ops_due("2030-01-01", 10)) == ["say", "ships", "start"]


def test_messages_wait_for_the_thread_and_failures_retry(store: Any) -> None:
    process(store, started())
    process(store, live("WhiteStarRelicDelivered", "2026-12-15T23:00:00Z", OurScore=1, OpponentScore=0))
    rest = FakeRest(fail={"/threads"})  # e.g. no permission to create threads yet
    stats = send(store, rest, "2026-12-15T23:03:00+00:00")  # the score post waits 2 minutes
    assert stats == {"done": 0, "retry": 2, "dropped": 0}
    rest = FakeRest()
    stats = send(store, rest, "2026-12-16T00:00:00+00:00")
    assert stats["done"] == 2
    assert rest.posts()[-1]["content"] == "🎉 We scored! Great work, team: **1–0**."


def test_gives_up_after_many_attempts(store: Any) -> None:
    process(store, started())
    rest = FakeRest(fail={"/threads"})
    for day in range(1, MAX_ATTEMPTS + 2):
        send(store, rest, f"2027-01-{day:02d}T00:00:00+00:00")
    assert store.ops_due("2030-01-01", 10) == []


def test_tech_matching() -> None:
    tech = [
        {"userId": "u1", "alt": "Main"},
        {"userId": "u1", "alt": "Ƭʀιƈӄʏ"},
        {"userId": "u9", "alt": "Solo"},
    ]
    assert ws_ops.tech_for("tricky", "u1", tech) is tech[1]  # by name, styled or not
    assert ws_ops.tech_for("Renamed", "u9", tech) is tech[2]  # their only record
    assert ws_ops.tech_for("Renamed", "u1", tech) is None  # several: can't tell which


def test_thread_name_and_number(store: Any) -> None:
    state = {"team": "Kronos", "opponent": "x" * 120, "started_at": "2026-12-16T03:00:00+00:00"}
    assert (
        ws_ops.thread_name(253, state).startswith("WS#253 Kronos vs xxx")
        and len(ws_ops.thread_name(253, state)) == 100
    )
    assert (
        ws_ops.thread_name(1, {**state, "opponent": "A"}) == "WS#1 Kronos vs A Dec 15, 2026"
    )  # Arizona date
    assert datetime(2026, 12, 15, tzinfo=UTC)  # keep imports honest


def test_cargo_slots() -> None:
    assert ws_ops.cargo_text(14, 7) == "Cargo **86** slots (TS7 60 + Cargo Bay 14 26)"
    assert ws_ops.cargo_text(1, 1) == "Cargo **2** slots (TS1 1 + Cargo Bay 1 1)"
    assert ws_ops.cargo_text(0, 5) == "Cargo **6** slots (TS5 6 + Cargo Bay 0 0)"
    assert ws_ops.cargo_text(0, None) == "no Cargo Bay"


def test_transport_level_comes_from_live_posts(store: Any) -> None:
    process(store, started())
    for ts, level in (("2026-12-16T01:00:00Z", 5), ("2026-12-16T02:00:00Z", 6)):
        pilot = {"PlayerID": P[0][0], "PlayerName": "Pilot 1"}
        warp = live(
            "WhiteStarShipWarpedOut", ts, IsOurShip=True, ShipType="Transport", ShipLevel=level, Player=pilot
        )
        process(store, warp)
    levels = ws_ops.transport_levels(store.white_star_activity(100))
    assert levels == {P[0][0]: 6}  # the latest seen
    text, _ = ws_ops.tech_lines(
        {"players": [{"player_id": P[0][0], "name": "Pilot 1"}]}, {P[0][0]: "u1"}, TECH, levels
    )
    assert text.endswith("📦44 (TS6+CB14)")
    assert ws_ops.cargo_short(0, 5) == "📦6 (TS5)" and ws_ops.cargo_short(0, None) == ""


def test_game_return_time_and_who_got_the_kill(store: Any) -> None:
    process(store, started())
    me = {"PlayerID": P[0][0], "PlayerName": "Pilot 1"}
    foe = {"PlayerID": "f" * 64, "PlayerName": "Foe"}
    process(
        store,
        live(
            "WhiteStarShipDestroyed",
            "2026-12-16T10:00:00Z",
            IsOurShip=False,
            Player=foe,
            ShipType="Battleship",
            ShipLevel=6,
            ReturnTime="2026-12-17T04:00:00Z",  # the game's, not 18 hours
            LastDamagedBy=me,
        ),
    )
    process(
        store,
        live(
            "WhiteStarShipDestroyed",
            "2026-12-16T11:00:00Z",
            IsOurShip=True,
            Player=me,
            ShipType="Transport",
            ShipLevel=5,
            LastDamagedBy=foe,
        ),
    )
    ops = [o for o in store.ops_due("2027-01-01T00:00:00Z", 50) if o["kind"] == "say"]
    texts = [o["data"]["text"] for o in ops]
    back = int(datetime(2026, 12, 17, 4, tzinfo=UTC).timestamp())
    assert (
        f"🎯 **Pilot 1** destroyed enemy **Foe**'s battleship (L6)! They can bring it back <t:{back}:R>"
        in texts[0]
    )
    assert any(o["key"].startswith("2026-12-17T04:00:00") for o in ops)  # the return reminder
    assert "💥 **Pilot 1**'s transport (L5) was destroyed by enemy **Foe**." in texts[-1] or any(
        "destroyed by enemy **Foe**" in t for t in texts
    )
    state = store.ws_boards(ws_ops.STATE_PREFIX + WID)
    assert state["killers"] == {"Pilot 1": 1}
    assert "⚔️ Top guns: 🥇 **Pilot 1** (1)" in ws_ops.highlights(state)
    three = ws_ops.highlights({**state, "killers": {"a": 1, "b": 5, "c": 3, "d": 3}})
    assert "🥇 **b** (5) · 🥈 **c** (3) · 🥉 **d** (3)" in three


def test_transport_levels_from_the_live_file(store: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from hshub import whitestar
    from hshub.models import parse_live_feed

    monkeypatch.setenv("FEATURED_CORP_IDS", T)

    def side(n: int, cid: str, players: Any) -> dict[str, Any]:
        return {f"Corporation{n}Id": cid, f"Corporation{n}Name": "X", f"Corporation{n}Players": players}

    feed, rejected = parse_live_feed(
        {
            "Updated": "2026-12-17T16:28:00Z",
            "Matches": [
                {
                    "SolarSystemId": 1,
                    "StartTime": "2026-12-15T14:49:29Z",
                    "ScheduledEndTime": "2026-12-20T14:49:29Z",
                    "Ended": False,
                    **side(
                        1,
                        ENEMY,
                        [{"PlayerID": "f" * 64, "Ships": [{"ShipType": "Transport", "ShipLevel": 5}]}],
                    ),
                    **side(
                        2,
                        T,
                        [
                            {
                                "PlayerID": P[0][0],
                                "PlayerName": "Pilot 1",
                                "Ships": [
                                    {"ShipType": "Battleship", "ShipLevel": 6},
                                    {"ShipType": "Transport", "ShipLevel": 4},
                                ],
                            },
                            {"PlayerID": "bad"},
                            {"PlayerID": P[1][0], "Ships": [{"ShipType": "Transport", "ShipLevel": True}]},
                        ],
                    ),
                }
            ],
        }
    )
    assert rejected == 0
    assert whitestar.save_transports(store, feed) == 1
    assert store.ws_boards(whitestar.TRANSPORTS_KEY) == {P[0][0]: 4}  # ours only, valid only
    assert whitestar.save_transports(store, feed) == 0  # nothing new


def test_player_module_usage(store: Any) -> None:
    from hshub.ws_activity import module_usage

    me = {"PlayerID": P[0][0], "PlayerName": "Pilot 1"}

    def post(kind: str, ts: str, ship: str, mods: list[dict[str, Any]], wid: str = WID) -> None:
        fields = {"IsOurShip": True, "Player": me, "ShipType": ship, "ShipLevel": 6, "Modules": mods}
        process(store, live(f"WhiteStarShip{kind}", ts, WhiteStarID=wid, **fields))

    def mod(name: str, level: int, qt: str | None = None, ql: int = 0) -> dict[str, Any]:
        return {"Name": name, "Level": level, "QuantumType": qt, "QuantumLevel": ql}

    other = "9" * 64
    post(
        "WarpedIn", "2026-12-16T09:00:00Z", "Battleship", [mod("ChainRay", 12), mod("AlphaShield", 12)], other
    )
    post(
        "Destroyed",
        "2026-12-16T10:00:00Z",
        "Battleship",
        [mod("ChainRay", 12), mod("AlphaShield", 12)],
        other,
    )
    post(
        "Destroyed",
        "2026-12-17T10:00:00Z",
        "Battleship",
        [mod("ChainRay", 13), mod("RocketDrone", 13, "Dark", 1)],
    )
    post("WarpedOut", "2026-12-17T11:00:00Z", "Transport", [mod("Teleport", 14), {"Name": "x y"}])
    use = module_usage(store.white_star_activity(100), P[0][0])
    assert use["ships_seen"] == 3 and use["since"].startswith("2026-12-16T09:00")  # trips, not posts
    rows = [(r["ship"], r["module"], r["times"], r["level"], r.get("quantum")) for r in use["modules"]]
    assert rows == [
        ("Battleship", "ChainRay", 2, 13, None),  # in 2 White Stars, at its latest level
        ("Battleship", "RocketDrone", 1, 13, "Dark"),
        ("Battleship", "AlphaShield", 1, 12, None),
        ("Transport", "Teleport", 1, 14, None),
    ]
    assert module_usage(store.white_star_activity(100), P[1][0])["modules"] == []


def test_match_page(store: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from hshub.handlers import api

    monkeypatch.setenv("WS_CORPS", json.dumps([{"id": T, "slots": ["Kronos", "Gaia"]}]))
    process(store, started())
    me = {"PlayerID": P[0][0], "PlayerName": "Pilot 1"}
    foe = {"PlayerID": "f" * 64, "PlayerName": "Foe"}
    for ts, ours, owner, by in (
        ("2026-12-16T10:00:00Z", False, foe, me),
        ("2026-12-16T11:00:00Z", False, foe, me),
        ("2026-12-16T12:00:00Z", True, me, foe),
    ):
        process(
            store,
            live(
                "WhiteStarShipDestroyed",
                ts,
                IsOurShip=ours,
                Player=owner,
                ShipType="Battleship",
                ShipLevel=6,
                LastDamagedBy=by,
            ),
        )
    process(
        store,
        live(
            "WhiteStarRelicDelivered",
            "2026-12-16T13:00:00Z",
            OurRelicsDelivered=1,
            OpponentRelicsDelivered=0,
            OurScore=3,
            OpponentScore=0,
        ),
    )
    status, body = api.route(f"/api/whitestars/{WID}/{T}", {}, store)
    assert status == 200
    m = body["match"]
    assert (m["team_name"], m["opponent_name"], m["ended_at"]) == ("Kronos", "Italian Warrior", None)
    assert m["scheduled_end"] == "2026-12-20T22:40:04Z"
    top = m["players"][0]
    assert (top["name"], top["kills"], top["lost"], top["lost_ships"]) == ("Pilot 1", 2, 1, {"Battleship": 1})
    assert top["kill_ships"] == {"Battleship": 2}
    assert [p["name"] for p in m["players"]] == ["Pilot 1", "Pilot 2", "Pilot 3"]
    assert m["enemies"] == [{"player_id": "f" * 64, "name": "Foe", "kills": 1, "lost": 2}]
    assert m["totals"] == {"kills": 2, "lost": 1, "relics": {"ours": 1, "theirs": 0}}
    assert m["grid"] == {"kills": {P[0][0]: {"f" * 64: 2}}, "losses": {P[0][0]: {"f" * 64: 1}}}
    assert len(body["activity"]) == 4
    assert api.route(f"/api/whitestars/{'0' * 64}/{T}", {}, store)[0] == 404


def test_relics_credited_to_the_transport_that_warped_out(store: Any) -> None:
    from hshub.ws_match import relic_credits

    me = {"PlayerID": P[0][0], "PlayerName": "Pilot 1"}
    you = {"PlayerID": P[1][0], "PlayerName": "Pilot 2"}

    def relic(ts: str, ours: int, theirs: int, score: int, opp: int) -> dict[str, Any]:
        return live(
            "WhiteStarRelicDelivered",
            ts,
            OurRelicsDelivered=ours,
            OpponentRelicsDelivered=theirs,
            OurScore=score,
            OpponentScore=opp,
        )

    def out(ts: str, who: dict[str, str], ship: str = "Transport", ours: bool = True) -> dict[str, Any]:
        return live("WhiteStarShipWarpedOut", ts, IsOurShip=ours, Player=who, ShipType=ship, ShipLevel=5)

    posts = [
        relic("2026-12-17T20:06:04Z", 2, 0, 2, 0), out("2026-12-17T20:06:04Z", me),
        relic("2026-12-17T22:57:04Z", 3, 0, 5, 0),  # no transport beside it
        relic("2026-12-18T04:49:34Z", 0, 1, 5, 1), out("2026-12-18T04:49:34Z", you, ours=False),  # theirs
        out("2026-12-18T08:40:30Z", you, "Battleship"), out("2026-12-18T08:40:34Z", you),
        relic("2026-12-18T08:40:34Z", 2, 0, 9, 1),
    ]  # fmt: skip
    for p in posts:
        process(store, p)
    acts = [e for e in store.white_star_activity(100) if e["white_star_id"] == WID]
    credits = [(c["player"] and c["player"]["name"], c["relics"], c["points"]) for c in relic_credits(acts)]
    assert credits == [("Pilot 1", 2, 2), (None, 3, 3), ("Pilot 2", 2, 4)]


def test_closing_post_record_and_runs() -> None:
    state = {"white_star_id": WID, "team": "Kronos", "opponent": "Internationals", "score": [14, 9]}
    match = {"team": "A", "opponent_id": ENEMY}

    def row(
        i: int, result: str, team: str = "A", opp: str | None = ENEMY, name: str = "Internationals"
    ) -> dict[str, Any]:
        return {"match_id": f"m{i}", "ended_at": f"2026-12-{i:02d}T00:00:00Z", "result": result, "team": team,
                "opponent_id": opp, "opponent_name": name}  # fmt: skip

    history = [
        row(1, "loss"),  # vs them
        row(3, "win", opp=None, name="INTERNATIONALS"),  # from the sheet: no id, same name
        row(5, "loss", opp="x" * 64, name="Someone"),
        row(7, "win", opp="x" * 64, name="Someone"),
        row(8, "win", team="B", opp="y" * 64, name="Other"),
        {**row(9, "win"), "match_id": WID},  # this match
    ]
    lines = ws_ops.result_lines(state, match, history)
    assert lines[0] == "🌟 **Nova!** 🏆 **Kronos** beat **Internationals** **14–9** (by 5)!"
    assert (
        lines[1] == "📊 Against **Internationals**: 2–1–0 all time (won–lost–drawn) · "
        "our 2nd win in a row against them."
    )
    assert lines[2] == "🔥 Kronos's run: 2 wins in a row."  # Gaia's win on the 8th isn't Kronos's
    assert lines[3] == "📈 Kronos's record now: **3–2–0** (won–lost–drawn)."  # A's rows only
    lost = ws_ops.result_lines({**state, "score": [9, 9]}, match, history[:-1])  # not recorded yet
    assert lost[0] == "🌟 **Nova!** **Kronos** drew with **Internationals** **9–9**."
    assert lost[-1] == "📈 Kronos's record now: **2–2–1** (won–lost–drawn)."  # counts this draw
    assert len(lost) == 3


def test_thread_name_has_the_year_and_the_opening_has_the_opponents_record() -> None:
    state = {"white_star_id": "w" * 8, "team": "Kronos", "opponent": "Sample Corp B", "opponent_id": "b" * 64,
             "started_at": "2026-12-22T04:27:05+00:00"}  # fmt: skip
    assert ws_ops.thread_name(242, state) == "WS#242 Kronos vs Sample Corp B Dec 21, 2026"
    theirs = [{"match_id": "1", "result": "win"}, {"match_id": "2", "result": "loss"},
              {"match_id": "3", "result": "win"}, {"match_id": "w" * 8, "result": None}]  # fmt: skip
    ours = [
        {"match_id": "9", "result": "win", "opponent_id": "b" * 64, "opponent_name": "Sample Corp B"},
        {"match_id": "8", "result": "loss", "opponent_id": "c" * 64, "opponent_name": "Other"},
    ]
    lines = ws_ops.opponent_lines(state, theirs, ours)
    assert lines == [
        "📊 **Sample Corp B's White Star record:** **2** wins · **1** loss (last 3 we've seen)",
        "⚔️ **Us vs Sample Corp B:** **1** win · **0** losses",
    ]
    assert ws_ops.opponent_lines(state, [], [])[1] == "⚔️ First time we meet **Sample Corp B**."


def test_old_modules_post_becomes_the_roster(store: Any) -> None:
    class IdRest(FakeRest):
        def call(
            self, method: str, path: str, payload: dict[str, Any] | None = None
        ) -> tuple[int, dict[str, Any]]:
            super().call(method, path, payload)
            return 200, {"id": "555" if path.endswith("/threads") else "777"}

    linked(store)
    process(store, started())
    rest = IdRest()
    sender = Sender(store, rest, GUILD, tech=lambda: TECH)
    run_due(store, sender, datetime.fromisoformat("2026-12-15T22:41:00+00:00"))
    roster = next(p for p in rest.posts() if p.get("embeds"))["embeds"][0]
    assert roster["description"].startswith("• **Pilot 1**") and "📦" not in roster["description"]
    assert not [o for o in store.ops_due("2030-01-01", 50) if o["kind"] == "modules"]  # no module edits
    wid = started()["WhiteStarID"]
    assert sender.state(wid) is not None
    assert sender.run({"kind": "modules", "data": {"wid": wid}, "key": "k", "attempts": 0})
    method, path, body = rest.calls[-1]
    assert (method, path) == ("PATCH", "/channels/555/messages/777")
    assert body is not None and body["embeds"][0]["title"].startswith("Roster")


def test_server_emoji_stand_in_for_module_names() -> None:
    emojis = [
        {"name": "miner_05_Genesis", "id": "101"},
        {"name": "weapon_ChainRay", "id": "102"},
        {"name": "Transport_01_CargoBayExtension", "id": "103"},
        {"name": "party_parrot", "id": "104", "animated": True},
    ]
    icons = ws_ops.emoji_icons(emojis)
    assert icons == {
        "genesis": "<:miner_05_Genesis:101>",
        "chainray": "<:weapon_ChainRay:102>",
        "cargobay": "<:Transport_01_CargoBayExtension:103>",
    }
    state = {"players": [{"player_id": P[0][0], "name": "Pilot 1"}]}
    text, _ = ws_ops.tech_lines(state, {P[0][0]: "u1"}, TECH, {P[0][0]: 6}, icons)
    assert text == (
        "**Pilot 1** <:weapon_ChainRay:102>12 RL11 LP12 <:miner_05_Genesis:101>15 EN15 VG13"
        " · 📦44 (TS6+<:Transport_01_CargoBayExtension:103>14)"
    )
    assert ws_ops.module_key(icons) == (
        "RL Rocket Launcher · LP Leap · EN Enrich · VG Vengeance · 📦 cargo slots · TS transport level"
    )


def test_twelve_hours_in_the_team_hears_the_battle_has_begun(store: Any) -> None:
    linked(store)
    process(store, started())
    rest = FakeRest()
    send(store, rest, "2026-12-15T22:41:00+00:00")  # the thread opens
    begun = [o for o in store.ops_due("2030-01-01", 50) if o["data"].get("text") == ws_ops.BEGUN]
    assert len(begun) == 1  # 12 hours after the start
    assert send(store, rest, "2026-12-16T10:30:00+00:00")["done"] == 0  # not yet
    send(store, rest, "2026-12-16T10:45:00+00:00")
    post = rest.posts()[-1]
    assert post["content"] == f"<@&{ROLE}> {ws_ops.BEGUN}"
    assert post["allowed_mentions"] == {"parse": [], "roles": [ROLE]}


def test_prep_over_names_who_is_short_a_ship(store: Any) -> None:
    from hshub.whitestar import SHIPS_PREFIX

    linked(store)
    process(store, started())
    rest = FakeRest()
    send(store, rest, "2026-12-15T22:41:00+00:00")  # the thread opens
    state = Sender(store, rest, GUILD).state(started()["WhiteStarID"])
    assert state is not None
    ids = [p["player_id"] for p in state["players"]]
    ships = {ids[0]: ["Battleship", "Transport"], ids[1]: ["Miner"]}  # Pilot 2 has no battleship
    store.ws_save_boards(SHIPS_PREFIX + state["corporation_id"],
                         {"matches": [{"start": state["started_at"], "players": ships}]})  # fmt: skip
    send(store, rest, "2026-12-16T10:45:00+00:00")
    warn = next(p for p in rest.posts() if p.get("content", "").startswith("⚠️ Prep is over"))
    total = len(ids)
    assert warn["content"].splitlines()[0] == (
        f"⚠️ Prep is over and we're short: **1/{total}** battleships · **2/{total}** support ships."
    )
    assert "• <@u2> – no battleship" in warn["content"]
    assert "• **Pilot 3** – no battleship or support ship" in warn["content"]
    assert warn["allowed_mentions"] == {"parse": [], "users": ["u2"]}


def test_no_warning_when_everyone_has_both_ships() -> None:
    state = {"started_at": "2026-12-15T22:40:04+00:00", "players": [{"player_id": "a", "name": "A"}]}
    full = [{"start": "2026-12-15T22:40:04+00:00", "players": {"a": ["Battleship", "Miner"]}}]
    assert ws_ops.missing_ships(state, full) == ([], 1, 1)
    assert ws_ops.missing_ships(state, []) is None  # the feed hasn't shown the match


def test_a_ship_destroyed_too_late_to_return_is_out_for_the_match(store: Any) -> None:
    process(store, started())
    me = {"PlayerID": P[0][0], "PlayerName": "Pilot 1"}
    process(store, live("WhiteStarShipDestroyed", "2026-12-20T10:00:00Z", IsOurShip=True, Player=me,
                        ShipType="Battleship", ShipLevel=6, ReturnTime="2026-12-21T04:00:00Z"))  # fmt: skip
    ops = [o for o in store.ops_due("2027-01-01T00:00:00Z", 50) if o["kind"] == "say"]
    texts = [o["data"]["text"] for o in ops]
    assert any("It's out for the rest of the match." in t for t in texts)
    assert not any("ready to come back in" in t for t in texts)  # no return reminder


def test_the_score_post_credits_the_transport_that_warped_out_with_it(store: Any) -> None:
    process(store, started())
    pilot = {"PlayerID": P[0][0], "PlayerName": "Pilot 1"}
    process(store, live("WhiteStarRelicDelivered", "2026-12-16T12:00:00Z", OurScore=3, OpponentScore=0,
                        OurRelicsDelivered=1, OpponentRelicsDelivered=0))  # fmt: skip
    process(store, live("WhiteStarShipWarpedOut", "2026-12-16T12:00:00Z", IsOurShip=True, Player=pilot,
                        ShipType="Transport", ShipLevel=6))  # fmt: skip
    rest = FakeRest()
    send(store, rest, "2026-12-16T12:05:00+00:00")
    said = [p.get("content") for p in rest.posts()]
    assert "🎉 We scored! **Pilot 1**'s transport delivered for **+3**. Great work, team: **3–0**." in said
