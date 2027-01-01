"""Flare-up alerts: warnings, the base-count breaks, the final push and the last call."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from hshub import qs_alerts

START = datetime(2026, 12, 19, 17, 0, tzinfo=UTC)
END = START + timedelta(hours=48)
MEMBERS = [{"player_id": f"{i:064x}", "name": f"P{i}", "discord_id": f"9{i:03d}"} for i in range(1, 41)]


def iso(d: datetime) -> str:
    return d.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def waiting() -> dict[str, Any]:
    return {
        "in_flareup": False,
        "next_flareup_start": iso(START),
        "flareup_length_s": 48 * 3600,
        "gate_members": MEMBERS,
    }


def flaring() -> dict[str, Any]:
    return {**waiting(), "in_flareup": True, "current_flareup_end": iso(END)}


def down(i: int, at: datetime) -> dict[str, Any]:
    return {
        "event_type": qs_alerts.BASE_DESTROYED,
        "at": iso(at),
        "players": [{"role": "Player", "player_id": MEMBERS[i]["player_id"], "name": MEMBERS[i]["name"]}],
    }


class Run:
    """Ticks the planner like the minute job: whatever is due is posted and marked sent."""

    def __init__(self) -> None:
        self.alert: dict[str, Any] = {}
        self.events: list[dict[str, Any]] = []
        self.posted: list[dict[str, Any]] = []

    def tick(self, now: datetime, qs: dict[str, Any]) -> list[str]:
        due, self.alert = qs_alerts.plan(self.alert, qs, self.events, now, "777")
        self.alert["sent"] = sorted(set(self.alert["sent"]) | {m["key"] for m in due})  # posted
        self.posted += due
        return [m["key"] for m in due]


def test_a_whole_flareup() -> None:
    r = Run()
    assert r.tick(START - timedelta(hours=5), waiting()) == []
    assert r.tick(START - timedelta(hours=3, minutes=59), waiting()) == ["4h"]
    assert r.tick(START - timedelta(hours=3), waiting()) == []  # once
    assert r.tick(START - timedelta(minutes=14), waiting()) == ["15m"]
    assert r.posted[0]["roles"] == ["777"] and r.posted[0]["content"].startswith(
        "<@&777> 🛰️ **Flare-up in 4 hours**"
    )

    # It begins (no schedule post yet: the start time and length say so).
    assert r.tick(START + timedelta(minutes=1), waiting()) == ["start"]
    t = START + timedelta(hours=2)
    r.events += [down(i, t + timedelta(minutes=i)) for i in range(8)]
    eighth = t + timedelta(minutes=7)
    assert r.tick(t + timedelta(minutes=10), flaring()) == ["break0"]
    assert f"Battle resumes <t:{qs_alerts.ts(eighth + timedelta(hours=1))}:t>" in r.posted[-1]["content"]
    assert r.tick(eighth + timedelta(minutes=59), flaring()) == []
    assert r.tick(eighth + timedelta(hours=1), flaring()) == ["resume0"]
    assert "next 8 bases (16 in all)" in r.posted[-1]["content"]

    t = eighth + timedelta(hours=3)
    r.events += [down(i, t + timedelta(minutes=i)) for i in range(8, 16)]
    assert r.tick(t + timedelta(minutes=20), flaring()) == ["break1"]
    t2 = t + timedelta(minutes=15)
    assert r.tick(t2 + timedelta(hours=1), flaring()) == ["resume1"]

    t = t2 + timedelta(hours=2)
    r.events += [down(i, t) for i in range(16, 24)]
    assert r.tick(t + timedelta(minutes=1), flaring()) == ["break2"]
    assert "Break for 8 hours." in r.posted[-1]["content"]
    assert r.tick(t + timedelta(hours=7), flaring()) == []
    assert r.tick(t + timedelta(hours=8), flaring()) == ["resume2"]

    t = t + timedelta(hours=9)
    r.events += [down(i, t) for i in range(24, 32)]
    assert r.tick(t + timedelta(minutes=1), flaring()) == ["break3"]
    assert r.tick(t + timedelta(hours=1), flaring()) == ["resume3"]
    final = r.posted[-1]
    assert "Final push: defeat all remaining bases!" in final["content"] and "P33" in final["content"]
    assert final["users"] == [m["discord_id"] for m in MEMBERS[32:]]  # the 8 still standing

    r.events += [down(i, t + timedelta(hours=2)) for i in range(32, 38)]
    assert r.tick(END - timedelta(minutes=59), flaring()) == ["lastcall"]
    assert r.posted[-1]["users"] == ["9039", "9040"]
    r.events += [down(i, END - timedelta(minutes=30)) for i in range(38, 40)]
    assert r.tick(END - timedelta(minutes=20), flaring()) == ["all"]
    assert r.tick(END + timedelta(minutes=10), flaring()) == []

    # Half an hour after it ends, the next round starts clean.
    nxt = {**waiting(), "next_flareup_start": iso(END + timedelta(days=10))}
    assert r.tick(END + timedelta(days=10) - timedelta(hours=3), nxt) == ["4h"]


def test_joining_mid_flareup_doesnt_replay_old_steps() -> None:
    r = Run()
    t = START + timedelta(hours=1)
    r.events += [down(i, t + timedelta(hours=i // 8 * 3)) for i in range(20)]
    # 20 down already, first two breaks long over: only the start and nothing stale.
    assert r.tick(START + timedelta(hours=12), flaring()) == ["start"]
    assert "break0" in r.alert["sent"] and "resume1" in r.alert["sent"]


def test_late_warning_skips_the_four_hour_one() -> None:
    r = Run()
    assert r.tick(START - timedelta(minutes=10), waiting()) == ["15m"]
    assert "4h" in r.alert["sent"]


def test_configs(monkeypatch: Any) -> None:
    monkeypatch.setenv("QS_ALERTS", '[{"corp": "c", "channel": "123"}, {"corp": "d", "channel": "x"}]')
    assert qs_alerts.configs() == [{"corp": "c", "channel": "123", "role": ""}]
    monkeypatch.setenv("QS_ALERTS", "nope")
    assert qs_alerts.configs() == []


def test_minute_job_posts_and_remembers(monkeypatch: Any) -> None:
    from hshub import quantum
    from hshub.handlers.ws_ops import run_qs_alerts
    from hshub.store import MemoryStore

    cid = "c" * 64
    monkeypatch.setenv("QS_ALERTS", f'[{{"corp": "{cid}", "channel": "555", "role": "777"}}]')
    store = MemoryStore()
    store.record_quantum_star_event(
        quantum.parse_quantum_star(
            {
                "EventType": "QuantumStarFlareupSchedule",
                "Corporation": {"CorporationID": cid, "CorporationName": "Titans"},
                "Timestamp": iso(START - timedelta(days=1)),
                "InFlareup": False,
                "NextFlareupStart": iso(START),
                "FlareupLengthSeconds": 48 * 3600,
                "GateMembers": [],
            }
        )
    )

    class Rest:
        def __init__(self, status: int = 200) -> None:
            self.status, self.calls = status, []  # type: ignore[var-annotated]

        def call(self, method: str, path: str, payload: Any = None, files: Any = None) -> tuple[int, Any]:
            self.calls.append((method, path, payload))
            return self.status, {}

    failing = Rest(500)
    assert run_qs_alerts(store, failing, START - timedelta(hours=3)) == 0  # retried next minute
    rest = Rest()
    assert run_qs_alerts(store, rest, START - timedelta(hours=3)) == 1
    ((_m, path, body),) = rest.calls
    assert path == "/channels/555/messages" and body["allowed_mentions"] == {
        "parse": [],
        "users": [],
        "roles": ["777"],
    }
    assert store.ws_boards(qs_alerts.STATE_PREFIX + cid)["sent"] == ["4h"]
    assert run_qs_alerts(store, rest, START - timedelta(hours=2)) == 0

    # a second channel added later starts where the first is: nothing past is repeated there
    two = f'[{{"corp": "{cid}", "channel": "555"}}, {{"corp": "{cid}", "channel": "666"}}]'
    monkeypatch.setenv("QS_ALERTS", two)
    rest = Rest()
    assert run_qs_alerts(store, rest, START - timedelta(hours=2)) == 0
    assert run_qs_alerts(store, rest, START - timedelta(minutes=10)) == 2
    assert sorted(c[1] for c in rest.calls) == ["/channels/555/messages", "/channels/666/messages"]
    assert store.ws_boards(qs_alerts.STATE_PREFIX + cid + ":666")["sent"] == ["15m", "4h"]


def test_phase_follows_the_battle_plan() -> None:
    qs = waiting()
    assert qs_alerts.phase(qs, [], START - timedelta(hours=1))["phase"] == "waiting"
    qs = flaring()
    t = START + timedelta(hours=1)
    p = qs_alerts.phase(qs, [down(i, t) for i in range(5)], t + timedelta(minutes=5))
    assert (p["phase"], p["need"], p["next_stop"], p["count"]) == ("combat", 3, 8, 5)
    downs = [down(i, t) for i in range(8)] + [down(0, t + timedelta(minutes=1))]  # a base posted twice
    p = qs_alerts.phase(qs, downs, t + timedelta(minutes=20))
    assert (p["phase"], p["count"], p["left_s"]) == ("short_break", 8, 40 * 60)
    downs = [down(i, t) for i in range(24)]
    p = qs_alerts.phase(qs, downs, t + timedelta(hours=2))
    assert p["phase"] == "long_break" and p["left_s"] == 6 * 3600
    p = qs_alerts.phase(qs, [down(i, t) for i in range(33)], t + timedelta(hours=3))
    assert p["phase"] == "final"


def test_wrapup_posts_corp_totals_once() -> None:
    end = "2026-12-20T17:23:27Z"
    flare = {
        "id": "202612201723", "status": "ended", "end": end, "ended_post": None, "rushed_hours": 96,
        "totals": {"defeated": 35, "bases": 36, "boosted": 76, "yield_gain": 21000, "shipments": 72,
                   "credits": 10822327, "made_quantum": 712, "picked_up": 26, "dropped": 30},
    }  # fmt: skip
    t0 = datetime(2026, 12, 20, 17, 23, 27, tzinfo=UTC)
    assert not qs_alerts.wrapup_due(flare, {}, t0 + timedelta(minutes=40))  # waiting for the ended post
    assert qs_alerts.wrapup_due({**flare, "ended_post": {"x": 1}}, {}, t0 + timedelta(minutes=5))
    assert qs_alerts.wrapup_due(flare, {}, t0 + timedelta(hours=1, minutes=1))
    assert not qs_alerts.wrapup_due(flare, {"end": "2026-12-20T17:30:00Z"}, t0 + timedelta(hours=2))
    assert not qs_alerts.wrapup_due(flare, {}, t0 + timedelta(hours=9))  # too long ago
    text = qs_alerts.wrapup(flare, "Titans o Terror", "https://x/#/flareup/c/1")
    assert "**35/36** bases defeated" in text and "**76** ice planet boosts" in text
    assert "**72** red planet shipments delivered · **10.8M** credits" in text


def test_qsstatus_shows_the_ice_planet_only_in_an_ice_planet_flare_up() -> None:
    from hshub import commands, iceboost

    now = datetime(2026, 12, 26, 18, 0, tzinfo=UTC)

    class Store:
        def __init__(self, ice: dict[str, Any] | None) -> None:
            self.ice = ice

        def ws_boards(self, key: str) -> dict[str, Any] | None:
            assert key == iceboost.KEY + "c"
            return {"ice": self.ice} if self.ice else None

    running = {
        "start": (now - timedelta(hours=2)).isoformat(),
        "end": (now + timedelta(hours=20)).isoformat(),
    }
    later = {"start": (now + timedelta(days=9)).isoformat(), "end": (now + timedelta(days=10)).isoformat()}
    assert commands.ice_flareup(Store(running), "c", now)
    assert not commands.ice_flareup(Store(later), "c", now)  # the ice planet is next time
    assert not commands.ice_flareup(Store(None), "c", now)


def test_a_full_jump_gate_pings_its_owner_once_until_it_isnt_full() -> None:
    from hshub import quantum

    a, b = "a" * 64, "b" * 64
    gates = quantum.gates_of([
        {"GateOwner": {"PlayerID": a, "PlayerName": "Aurora"}, "Artifacts": 8, "BoostedArtifacts": 8},
        {"GateOwner": {"PlayerID": b, "PlayerName": "Cygnus"}, "Artifacts": 8, "BoostedArtifacts": 2},
        {"GateOwner": {"PlayerID": "not-an-id", "PlayerName": "x"}, "Artifacts": 8, "BoostedArtifacts": 8},
    ])  # fmt: skip
    assert gates == [[a, "Aurora", 8, 8], [b, "Cygnus", 8, 2]]
    now = datetime(2026, 12, 26, 18, 0, tzinfo=UTC)
    post = {"at": (now - timedelta(minutes=5)).isoformat(), "details": {"Gates": gates}}
    full = qs_alerts.full_gates([post], now)
    assert full == [[a, "Aurora", 8, 8]]
    due, pinged = qs_alerts.gate_pings([], full, {a: "123"})
    assert [m["users"] for m in due] == [["123"]] and "<@123>" in due[0]["content"]
    assert qs_alerts.gate_pings(pinged, full, {a: "123"})[0] == []  # once
    assert qs_alerts.gate_pings(pinged, [], {})[1] == []  # swapped out: pings again next time
    unlinked, _ = qs_alerts.gate_pings([], full, {a: None})
    assert unlinked[0]["users"] == [] and "**Aurora**" in unlinked[0]["content"]
    old = {**post, "at": (now - timedelta(days=3)).isoformat()}
    assert qs_alerts.full_gates([old], now) is None


def test_qsfull_lists_gates_with_no_unboosted_artifacts() -> None:
    from hshub import commands

    cid = "c" * 64
    gates = [
        ["a" * 64, "Zed", 8, 8],  # all boosted
        ["b" * 64, "Aurora", 4, 4],  # only 4, all boosted
        ["d" * 64, "Cygnus", 0, 0],  # empty
        ["e" * 64, "Draco", 8, 7],  # one unboosted: not listed
    ]

    class Store:
        def quantum_star_events(self, _n: int) -> list[dict[str, Any]]:
            return [
                {"corporation_id": cid, "at": "2026-12-26T19:00:00Z", "details": {"Gates": gates}},
                {"corporation_id": cid, "at": "2026-12-25T19:00:00Z", "details": {"Gates": []}},
            ]

        def list_corps(self, *_a: Any, **_k: Any) -> list[dict[str, Any]]:
            return []

    assert [g[1] for g in commands.no_unboosted(gates)] == ["Aurora", "Cygnus", "Zed"]
    e = commands.qsfull_reply(Store(), cid)
    body = json.dumps(e, ensure_ascii=False)
    assert "**Aurora** · 4 boosted · 0 unboosted" in body and "Draco" not in body
    assert "*no artifacts*" in body and "3** of 4 gates" in body


def test_unlinked_lists_members_without_a_link_by_corp(monkeypatch: Any) -> None:
    from hshub import commands

    members = [
        {"player_id": "a", "name": "Zed", "corp": "Titans", "corp_id": "t"},
        {"player_id": "b", "name": "aurora", "corp": "Titans", "corp_id": "t"},
        {"player_id": "c", "name": "Cygnus", "corp": "Kitties", "corp_id": "k"},
    ]
    monkeypatch.setattr(commands, "current_members", lambda _s, _n: members)

    class Store:
        def linked_player_ids(self) -> set[str]:
            return {"c"}

    e = commands.unlinked_reply(Store())
    body = json.dumps(e, ensure_ascii=False)
    assert "**2** of 3 members" in body and "Titans · 0/2 linked" in body and "Kitties · 1/1 linked" in body
    assert body.index("aurora") < body.index("Zed")  # by name, any case
    only = json.dumps(commands.unlinked_reply(Store(), "k"), ensure_ascii=False)
    assert "Zed" not in only and "Everyone's linked" in only


def test_rseplace_saves_a_corps_place_and_keeps_its_score() -> None:
    from datetime import date

    from hshub import commands
    from hshub.store import rse_event_for_season

    class Store:
        def __init__(self) -> None:
            self.ranks: list[dict[str, Any]] = [
                {
                    "event": rse_event_for_season(58),
                    "name": "Titans",
                    "corporation_id": "t",
                    "place": None,
                    "score": 7,
                }
            ]

        def red_star_ranks(self, _n: int) -> list[dict[str, Any]]:
            return self.ranks

        def record_red_star_rank(self, rank: dict[str, Any]) -> None:
            self.ranks = [rank]

        def list_corps(self, *_a: Any, **_k: Any) -> list[dict[str, Any]]:
            return []

    st = Store()
    today = date(2027, 1, 1)
    assert commands.latest_season(today) == 58
    commands.rseplace_reply(st, {"corp": "t", "place": 21}, today)
    assert st.ranks[0] == {
        "event": rse_event_for_season(58),
        "name": "Titans",
        "corporation_id": "t",
        "place": 21,
        "score": 7,
    }
    e = commands.rseplace_reply(st, {"corp": "t", "place": 3, "season": 60}, today)
    assert "hasn't started" in json.dumps(e) and st.ranks[0]["place"] == 21
