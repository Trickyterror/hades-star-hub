"""The live White Star scoreboard: ships that are out, the win chance, and the empty state."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from hshub import scoreboard

NOW = datetime(2026, 12, 24, 20, 0, tzinfo=UTC)


def destroyed(pid: str, kind: str, back: datetime, level: int = 6) -> dict[str, Any]:
    return {"event_type": "WhiteStarShipDestroyed", "white_star_id": "w",
            "players": [{"role": "Player", "player_id": pid, "name": "x"}],
            "details": {"ShipType": kind, "ShipLevel": level, "ReturnTime": back.isoformat()}}  # fmt: skip


def test_destroyed_ships_show_struck_through_until_theyre_back() -> None:
    posts = [
        destroyed("a", "Battleship", NOW + timedelta(hours=5)),
        destroyed("b", "Miner", NOW - timedelta(hours=1)),
        destroyed("c", "Battleship", NOW - timedelta(hours=2)),  # back, but not put back in yet
        destroyed("c", "Transport", NOW + timedelta(hours=3)),
    ]
    out = scoreboard.out_ships(posts, "w", NOW)
    assert sorted(out) == [("a", "Battleship"), ("c", "Transport")]
    roster = {
        "a": {"name": "Aurora", "ships": [["Transport", 6]]},
        "b": {"name": "Cygnus", "ships": [["Battleship", 7], ["Miner", 5]]},
        "c": {"name": "Draco", "ships": []},
        "d": {"name": "Eris", "ships": [["Battleship", 6]]},
    }
    no_time = {**destroyed("a", "Miner", NOW), "at": (NOW - timedelta(hours=1)).isoformat()}
    del no_time["details"]["ReturnTime"]  # the game's last 18 hours: no return time
    gone = scoreboard.roster_lines(
        {"a": {"name": "Aurora", "ships": [["Battleship", 6]]}},
        scoreboard.destroyed_ships([no_time], "w"),
        NOW,
        NOW + timedelta(hours=10),
    )
    assert gone == ["**Aurora** ┃ 🔴 BS6  ~~🟣 MN6~~ 💀 out for the match"]
    late = scoreboard.roster_lines(
        roster, scoreboard.destroyed_ships(posts, "w"), NOW, NOW + timedelta(hours=4)
    )
    assert late[0].startswith("**Aurora** ┃ ~~🔴 BS6~~ 💀 out for the match")  # back after the end
    lines = scoreboard.roster_lines(roster, scoreboard.destroyed_ships(posts, "w"), NOW)
    a_back = int((NOW + timedelta(hours=5)).timestamp())
    c_back = int((NOW + timedelta(hours=3)).timestamp())
    assert lines == [
        f"**Aurora** ┃ ~~🔴 BS6~~ 💀 <t:{a_back}:R>  🟡 TS6",
        "**Cygnus** ┃ 🔴 BS7  🟣 MN5",
        f"**Draco** ┃ 🔴 BS6 ⏸️ not back in  ~~🟡 TS6~~ 💀 <t:{c_back}:R>",  # both losses show
        "**Eris** ┃ 🔴 BS6  🟡🟣 ⏸️ not in",
    ]


def test_win_chance_follows_the_lead_and_the_clock() -> None:
    even = scoreboard.win_chance(10, 10, 0.5, 6.0, 6.0, 0.5, 0.5)
    assert abs(even - 0.5) < 1e-9
    ahead_early = scoreboard.win_chance(14, 10, 0.9, 6.0, 6.0, 0.5, 0.5)
    ahead_late = scoreboard.win_chance(14, 10, 0.05, 6.0, 6.0, 0.5, 0.5)
    assert 0.5 < ahead_early < ahead_late <= 0.97  # the same lead counts for more near the end
    stronger = scoreboard.win_chance(10, 10, 0.8, 7.0, 5.0, 0.7, 0.4)
    assert stronger > 0.6  # higher battleships and a better record help while there's time left
    rows = [{"result": "win"}, {"result": "loss"}, {"result": "win", "match_id": "w"}]
    assert scoreboard.record(rows, "w") == (1, 1, 0)  # the running match doesn't count


def test_no_running_match_says_so() -> None:
    class Store:
        def corp_channel_active_white_stars(self, _cid: str) -> list[dict[str, Any]]:
            return []

    cfg = {"channel": "1", "corp": "c", "team": "A", "name": "Kronos"}
    body = scoreboard.build(Store(), cfg, NOW)
    assert "No Kronos White Star running right now" in body["embeds"][0]["description"]


def test_ships_lost_or_never_sent_lower_the_win_chance() -> None:
    full = {str(i): {"name": f"P{i}", "ships": [["Battleship", 6], ["Transport", 6]]} for i in range(10)}
    lost = [["Miner", 6]]  # their battleship is out
    short = {
        str(i): {"name": f"P{i}", "ships": lost if i < 4 else [["Battleship", 6], ["Miner", 6]]}
        for i in range(10)
    }
    r_full, r_short = scoreboard.readiness(full, 10), scoreboard.readiness(short, 10)
    assert (r_full["bs"], r_full["support"], r_full["ready"]) == (10, 10, 1.0)
    assert (r_short["bs"], r_short["support"]) == (6, 10) and round(r_short["ready"], 3) == 0.733
    even = scoreboard.win_chance(10, 10, 0.5, 6.0, 6.0, 0.5, 0.5, r_full["ready"], r_short["ready"])
    assert even > 0.6  # the other side is missing 4 battleships


def test_slots_give_the_site_each_ships_state() -> None:
    posts = [
        destroyed("a", "Battleship", NOW + timedelta(hours=5)),
        destroyed("b", "Miner", NOW - timedelta(hours=1)),
    ]
    roster = {"a": {"name": "Aurora", "ships": [["Transport", 6]]}, "b": {"name": "Cygnus", "ships": []}}
    rows = scoreboard.slots(roster, scoreboard.destroyed_ships(posts, "w"), NOW, NOW + timedelta(hours=10))
    assert [(r["name"], r["battleship"]["state"], r["support"]["state"]) for r in rows] == [
        ("Aurora", "out", "in"),
        ("Cygnus", "none", "back"),
    ]
    assert rows[0]["support"] == {"state": "in", "type": "Transport", "level": 6, "back": None}
