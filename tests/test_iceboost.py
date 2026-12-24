"""The ice planet boost monitor: planets, allowances, extras with notes, and the free-for-all."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from hshub import iceboost

CID = "c" * 64
CFG = {"corp": CID, "channel": "1", "capacity": 80, "each": 2, "per_ice": 65, "start_planets": 61}
START = datetime(2026, 12, 30, 17, 24, tzinfo=UTC)
END = START + timedelta(hours=24)


def gate(n: int) -> list[dict[str, Any]]:
    return [{"player_id": f"{i:064x}", "name": f"Pilot {i}"} for i in range(n)]


def state(n: int = 35) -> dict[str, Any]:
    return {"corporation_id": CID, "in_flareup": False, "next_flareup_start": START.isoformat(),
            "flareup_length_s": 86400, "gate_members": gate(n)}  # fmt: skip


def flare_with_bases(count: int, at: datetime) -> list[dict[str, Any]]:
    return [{"members": [{"base_down_at": (at + timedelta(minutes=i)).isoformat()} for i in range(count)]}]


def boost(pid: str, at: datetime) -> dict[str, Any]:
    return {"corporation_id": CID, "event_type": "QuantumStarArtifactBoosted", "at": at.isoformat(),
            "players": [{"role": "Player", "player_id": pid, "name": "x"}]}  # fmt: skip


def test_65_planets_put_the_ice_planet_on_the_next_flareup() -> None:
    t0 = datetime(2026, 12, 24, 9, tzinfo=UTC)
    d = iceboost.advance({"planets": 61, "since": t0.isoformat()}, state(), [], CFG, t0)
    assert d["planets"] == 61 and d["ice"] is None
    d = iceboost.advance(
        d, state(), flare_with_bases(6, t0 + timedelta(hours=1)), CFG, t0 + timedelta(hours=2)
    )
    assert d["ice"]["start"] == START.isoformat() and d["planets"] == 2  # 67: 2 carry over
    d = iceboost.advance(d, state(36), [], CFG, START + timedelta(minutes=1))
    assert d["ice"]["gates"] == 36  # locked in when it starts
    d = iceboost.advance(d, state(30), [], CFG, START + timedelta(hours=2))
    assert d["ice"]["gates"] == 36  # stays locked
    d = iceboost.advance({**d, "extras": {"x": {"n": 1}}}, state(), [], CFG, END + timedelta(hours=1))
    assert d["ice"] is None and d["extras"] == {} and d["last_ice"]["gates"] == 36  # over: start again


def test_allowances_extras_notes_and_who_is_over() -> None:
    s = state(35)
    ice = {"start": START.isoformat(), "end": END.isoformat(), "gates": 35}
    data = {"planets": 3, "ice": ice}
    p0, p1 = s["gate_members"][0], s["gate_members"][1]
    v = iceboost.view(data, s, {}, CFG, START - timedelta(hours=1))
    assert (v["default_total"], v["extra_total"], v["assignable"], v["phase"]) == (70, 0, 10, "upcoming")
    data, msg = iceboost.assign(data, v, p1, 2, "Carried the last flare-up", "4h-user", START)
    assert "now has **2** extra boosts" in msg
    v = iceboost.view(data, s, {}, CFG, START)
    assert v["assignable"] == 8
    again, msg = iceboost.assign(data, v, p0, 9, "", "4h-user", START)
    assert again is data and "can have at most **8** extra boosts: only **8** are left to assign" in msg
    more, msg = iceboost.assign(data, v, p1, 10, "", "4h-user", START)  # their own 2 count back: 10 is fine
    assert more is not data and "now has **10** extra boosts" in msg
    used = iceboost.usage(
        [boost(p0["player_id"], START + timedelta(hours=h)) for h in (1, 2, 3)]  # 3 before the last hour
        + [boost(p1["player_id"], END - timedelta(minutes=30)) for _ in range(5)],  # free-for-all
        CID, ice,
    )  # fmt: skip
    v = iceboost.view(data, s, used, CFG, END - timedelta(minutes=20))
    rows = {r["name"]: r for r in v["rows"]}
    assert rows["Pilot 0"]["over"] == 1 and rows["Pilot 0"]["allowed"] == 2
    assert rows["Pilot 1"]["over"] == 0 and rows["Pilot 1"]["used"] == 5  # last hour: anything goes
    assert (v["phase"], v["used_total"], v["left"]) == ("free", 8, 72)
    post = iceboost.render(v)["embeds"][0]
    text = post["description"] + "".join(f["value"] for f in post["fields"])
    assert "Free-for-all" in text and "**Pilot 0** 3/2 (+1 over)" in text
    assert "**Pilot 1** +2 · Carried the last flare-up" in text
    assert "**35/40** gates × 2 = **70** + **2** extra = **72/80** (locked in)" in post["description"]


def test_counting_view_before_the_ice_planet() -> None:
    v = iceboost.view({"planets": 61}, state(), {}, CFG, datetime(2026, 12, 24, tzinfo=UTC))
    text = iceboost.render(v)["embeds"][0]["description"]
    assert "Bases destroyed: **61/65**" in text and "after **4** more" in text
    assert "**35/40** gates × 2 = **70**" in text and "Left for 4H to assign: **10**" in text


def test_only_4h_can_press() -> None:
    from hshub.handlers import interactions
    from hshub.store import MemoryStore

    i = {"guild_id": "1", "member": {"user": {"id": "9"}, "roles": ["123"]}, "data": {"custom_id": "ice:a"}}
    r = interactions.ice_press(MemoryStore(), i, "ice:a")
    assert "Only 4H" in r["data"]["content"]


def test_member_menus_split_into_halves_of_at_most_25() -> None:
    assert [len(h) for h in iceboost.gate_halves(state(35))] == [18, 17]
    assert [len(h) for h in iceboost.gate_halves(state(20))] == [20]
    assert iceboost.gate_halves(None) == []


def test_iceboost_command_suggests_gate_members_and_gives_extras(monkeypatch: Any) -> None:
    import json

    from hshub.handlers import interactions
    from hshub.store import MemoryStore

    monkeypatch.setenv("ICE_BOOST", json.dumps({"corp": CID, "channel": "1"}))
    monkeypatch.setenv("CONTROL_ROLE_IDS", "44")
    monkeypatch.setenv("DISCORD_GUILD_ID", "1")
    store = MemoryStore()
    store.qs_states[CID] = {**state(3), "updated": "2026-12-24T00:00:00Z"}
    hints = interactions.suggest_gate(store, "lot 2")["data"]["choices"]
    assert hints == [{"name": "Pilot 2", "value": f"{2:064x}"}]
    who = {"guild_id": "1", "member": {"user": {"id": "9", "username": "al"}, "roles": ["44"]}}
    r = interactions.iceboost_command(store, {"member": f"{2:064x}", "extra": 1, "note": "Top courier"}, who)
    assert "**Pilot 2** now has **1** extra boost" in r["data"]["content"]
    saved = store.ws_boards(iceboost.KEY + CID)
    assert saved["extras"][f"{2:064x}"]["note"] == "Top courier"
    no = interactions.iceboost_command(store, {"member": "x", "extra": 1}, {**who, "member": {"roles": []}})
    assert "Only 4H" in no["data"]["content"]
