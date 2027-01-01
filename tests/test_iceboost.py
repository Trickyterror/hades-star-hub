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
    more, msg = iceboost.assign(data, v, p1, 10, "", "4h-user", START)  # their 2 count back: 10 is fine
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


def test_button_picker_pages_then_form_gives_extras(monkeypatch: Any) -> None:
    import json

    from hshub.handlers import interactions
    from hshub.store import MemoryStore

    monkeypatch.setenv("ICE_BOOST", json.dumps({"corp": CID, "channel": "1"}))
    monkeypatch.setenv("CONTROL_ROLE_IDS", "44")
    monkeypatch.setenv("DISCORD_GUILD_ID", "1")
    store = MemoryStore()
    store.qs_states[CID] = {**state(35), "updated": "2026-12-24T00:00:00Z"}
    who = {"guild_id": "1", "member": {"user": {"id": "9", "username": "al"}, "roles": ["44"]}}

    def press(cid: str, **data: Any) -> dict[str, Any]:
        return interactions.ice_press(store, {**who, "data": {"custom_id": cid, **data}}, cid)

    first = press("ice:a")
    assert first["data"]["flags"] == 64  # only the 4H member sees the picker
    (menu,) = first["data"]["components"][0]["components"]
    assert len(menu["options"]) == 25 and "page 1 of 2" in first["data"]["content"]
    nxt = press("ice:pg:1")
    assert len(nxt["data"]["components"][0]["components"][0]["options"]) == 10
    pid = menu["options"][3]["value"]
    form = press("ice:pick", values=[pid])
    assert form["type"] == 9 and form["data"]["custom_id"] == f"ice:am:{pid}"
    rows = [
        {"type": 1, "components": [{"type": 4, "custom_id": "n", "value": "2"}]},
        {"type": 1, "components": [{"type": 4, "custom_id": "note", "value": "Top courier"}]},
    ]
    done = press(f"ice:am:{pid}", components=rows)
    assert done["type"] == 7 and "now has **2** extra boosts" in done["data"]["content"]
    assert store.ws_boards(iceboost.KEY + CID)["extras"][pid]["note"] == "Top courier"
    again = press("ice:pick", values=[pid])  # the form opens with what they have
    assert [r["components"][0].get("value") for r in again["data"]["components"]] == ["2", "Top courier"]
    no = interactions.ice_press(store, {**who, "member": {"roles": []}, "data": {}}, "ice:a")
    assert "Only 4H" in no["data"]["content"]


def test_removing_and_resetting_extra_boosts() -> None:
    data = {
        "extras": {"a": {"n": 2, "name": "Zed", "note": "carried the gate"}, "b": {"n": 1, "name": "Aurora"}}
    }
    pick = iceboost.removal_picker(data)
    opts = pick["components"][0]["components"][0]["options"]
    assert [o["label"] for o in opts] == ["Aurora · +1", "Zed · +2"] and opts[1][
        "description"
    ] == "carried the gate"
    assert "**2** members have **3** extra boosts" in pick["content"]
    assert pick["components"][1]["components"][0]["custom_id"] == "ice:ra"
    assert iceboost.removal_picker({})["content"] == "No one has extra boosts right now."
    ask = iceboost.reset_confirm(data)
    assert "all **3** extra boosts from **2** members" in ask["content"]
    assert [b["custom_id"] for b in ask["components"][0]["components"]] == ["ice:ray", "ice:rn"]


def test_boosts_in_a_running_flare_up_make_it_the_ice_planet_one() -> None:
    now = datetime(2027, 1, 1, 20, 0, tzinfo=UTC)
    start, end = now - timedelta(hours=4), now + timedelta(hours=20)
    running = [
        {"status": "running", "start": start.isoformat(), "end": end.isoformat(), "totals": {"boosted": 18}}
    ]
    wrong = {
        "start": (now + timedelta(days=5)).isoformat(),
        "end": (now + timedelta(days=6)).isoformat(),
        "gates": None,
    }
    d = iceboost.advance({"planets": 21, "since": now.isoformat(), "ice": wrong}, state(), running, CFG, now)
    assert (d["ice"]["start"], d["ice"]["end"], d["ice"]["gates"]) == (start.isoformat(), end.isoformat(), 35)
    assert d["planets"] == 21  # the count was already used up when next week was picked
    d = iceboost.advance({"planets": 63, "since": now.isoformat()}, state(), running, CFG, now)
    assert d["ice"]["start"] == start.isoformat() and d["planets"] == 0  # found by the boosts
    quiet = [{**running[0], "totals": {"boosted": 0}}]
    assert (
        iceboost.advance({"planets": 63, "since": now.isoformat()}, state(), quiet, CFG, now)["ice"] is None
    )
