"""The 4H control panel: switches, the Quantum Star schedule, and who may use it."""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

import pytest

from hshub import control, discord, qs_alerts
from hshub.handlers import interactions
from hshub.store import MemoryStore
from test_qs_alerts import START, Run, down, flaring, waiting

GUILD, FOUR_H, OTHER = "1215955043170258954", "1448473352527151295", "111111111111111111"
ME = "300000000000000001"


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISCORD_GUILD_ID", GUILD)
    monkeypatch.setenv("CONTROL_ROLE_IDS", FOUR_H)


def who(*roles: str) -> dict[str, Any]:
    return {"guild_id": GUILD, "member": {"user": {"id": ME, "username": "al"}, "roles": list(roles)}}


def press(store: Any, custom_id: str, *roles: str, **data: Any) -> dict[str, Any]:
    return interactions.control_press(
        store, {**who(*roles), "data": {"custom_id": custom_id, **data}}, custom_id
    )


def test_durations_and_steps() -> None:
    assert [control.parse_duration(x) for x in ("1h", "30m", "1h30m", " 8h ")] == [3600, 1800, 5400, 28800]
    assert control.fmt_duration(5400) == "1h30m" and control.human(5400) == "1 hour 30 minutes"
    assert control.parse_steps("8 1h, 16 1h\n24 8h; 32 1h") == [
        (8, 3600),
        (16, 3600),
        (24, 28800),
        (32, 3600),
    ]
    for bad in ("", "8", "16 1h, 8 1h", "8 1h, 8 2h", "8 99h", "eight 1h", "8 soon"):
        with pytest.raises(ValueError):
            control.parse_steps(bad)


def test_only_4h(_env: None) -> None:
    store = MemoryStore()
    r = interactions.dispatch("control", {}, store, "", {**who(OTHER), "data": {}})
    assert "for the 4H role" in r["data"]["content"]
    assert "for the 4H role" in press(store, "ctl:t:welcome", OTHER)["data"]["content"]
    assert control.enabled(store, "welcome")  # nothing changed
    panel = interactions.dispatch("control", {}, store, "", {**who(FOUR_H), "data": {}})
    assert panel["data"]["flags"] == discord.EPHEMERAL
    assert panel["data"]["embeds"][0]["title"] == "🎛️ Titans Star Hub control panel"


def test_switches(_env: None) -> None:
    store = MemoryStore()
    r = press(store, "ctl:t:qs_alerts", FOUR_H)
    assert r["type"] == discord.UPDATE_MESSAGE
    assert not control.enabled(store, "qs_alerts") and control.enabled(store, "welcome")
    assert "🔴 **🔥 Flare-up alerts**" in r["data"]["embeds"][0]["description"]
    labels = [b["label"] for row in r["data"]["components"] for b in row["components"]]
    assert "Flare-up alerts: off" in labels
    changes = r["data"]["embeds"][0]["fields"][1]["value"]
    assert f"<@{ME}> turned 🔥 Flare" in changes and changes.endswith("alerts off")
    press(store, "ctl:t:qs_alerts", FOUR_H)
    assert control.enabled(store, "qs_alerts")
    assert "Unknown feature" in press(store, "ctl:t:nope", FOUR_H)["data"]["content"]


def test_schedule_form(_env: None) -> None:
    store = MemoryStore()
    modal = press(store, "ctl:qs", FOUR_H)
    assert modal["type"] == 9 and modal["data"]["custom_id"] == "ctl:qsm"
    boxes = [row["components"][0] for row in modal["data"]["components"]]
    assert [b["value"] for b in boxes] == ["8 1h, 16 1h, 24 8h, 32 1h", "4h, 15m", "1h"]

    def submit(steps: str, warns: str, last: str) -> dict[str, Any]:
        rows = [{"type": 1, "components": [{"type": 4, "custom_id": k, "value": v}]}
                for k, v in (("steps", steps), ("warnings", warns), ("last", last))]  # fmt: skip
        return press(store, "ctl:qsm", FOUR_H, components=rows)

    assert "Not saved: Base counts must go up" in submit("16 1h, 8 1h", "4h", "1h")["data"]["content"]
    r = submit("10 30m, 20 6h", "2h, 10m", "")
    assert r["type"] == discord.UPDATE_MESSAGE
    plan = control.qs_plan(control.load(store))
    assert plan == {"steps": [(10, 1800), (20, 21600)], "warnings": [7200, 600], "last_call": 0}
    assert "**10** bases down → **30m** break" in json.dumps(r["data"], ensure_ascii=False)
    press(store, "ctl:qr", FOUR_H)
    assert control.qs_plan(control.load(store))["steps"] == control.DEFAULT_STEPS


def test_alerts_follow_the_saved_schedule() -> None:
    sched = {"steps": [(4, 1800), (8, 7200)], "warnings": [7200, 600], "last_call": 0}
    r = Run()

    def tick(now: Any, qs: dict[str, Any]) -> list[str]:
        due, r.alert = qs_alerts.plan(r.alert, qs, r.events, now, "", sched)
        r.alert["sent"] = sorted(set(r.alert["sent"]) | {m["key"] for m in due})
        r.posted += due
        return [m["key"] for m in due]

    assert tick(START - timedelta(hours=3), waiting()) == []
    assert tick(START - timedelta(hours=1, minutes=59), waiting()) == ["warn7200"]
    assert "**Flare-up in 2 hours**" in r.posted[-1]["content"]
    assert tick(START - timedelta(minutes=9), waiting()) == ["warn600"]
    assert tick(START + timedelta(minutes=1), waiting()) == ["start"]
    assert "first **4 bases**, then we break for 30 minutes" in r.posted[-1]["content"]
    t = START + timedelta(hours=1)
    r.events += [down(i, t) for i in range(4)]
    assert tick(t + timedelta(minutes=1), flaring()) == ["break0"]
    assert tick(t + timedelta(minutes=30), flaring()) == ["resume0"]
    assert "next 4 bases (8 in all)" in r.posted[-1]["content"]
    r.events += [down(i, t + timedelta(hours=1)) for i in range(4, 8)]
    assert tick(t + timedelta(hours=1, minutes=1), flaring()) == ["break1"]
    assert "Break for 2 hours." in r.posted[-1]["content"]
    assert tick(t + timedelta(hours=3), flaring()) == ["resume1"]
    assert "Final push" in r.posted[-1]["content"]


def test_switched_off_features_stay_quiet(monkeypatch: pytest.MonkeyPatch) -> None:
    from hshub.handlers import rse_board

    store = MemoryStore()
    control.toggle(store, "rse_board", ME)
    monkeypatch.setenv("RSE_CHANNEL_ID", "123")
    monkeypatch.setattr(rse_board.runtime, "secret", lambda _k: "token")
    monkeypatch.setattr(rse_board.runtime, "store", lambda: store)
    assert rse_board.tick({}, None) == {"skipped": "switched off on the control panel"}
