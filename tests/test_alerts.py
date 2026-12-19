"""Alarm changes posted to the officers' channel."""

from __future__ import annotations

import json
from typing import Any

import pytest

from hshub.handlers import alerts

ALARM = {
    "AlarmName": "HadesStarHub-WsOpsErrors-ABC",
    "AlarmDescription": "Kronos threads, the new-member welcome and flare-up alerts",
    "NewStateValue": "ALARM",
    "OldStateValue": "OK",
    "NewStateReason": "Threshold Crossed: 1 datapoint [6.0] was >= the threshold (5.0).",
    "StateChangeTime": "2026-12-19T00:40:00.000+0000",
}


def test_messages() -> None:
    text = alerts.message(ALARM)
    assert text is not None and text.startswith("🚨 **Titans Star Hub problem:** Kronos threads")
    assert "<t:" in text
    ok = alerts.message({**ALARM, "NewStateValue": "OK", "OldStateValue": "ALARM"})
    assert ok is not None and ok.startswith("✅ **Recovered:** Kronos threads")
    assert alerts.message({**ALARM, "NewStateValue": "OK", "OldStateValue": "INSUFFICIENT_DATA"}) is None


def test_handler_posts_each_change(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str, Any]] = []

    class Rest:
        def __init__(self, _token: str) -> None: ...

        def call(self, method: str, path: str, payload: Any = None) -> tuple[int, Any]:
            calls.append((method, path, payload))
            return 200, {}

    monkeypatch.setattr(alerts, "Rest", Rest)
    monkeypatch.setattr(alerts.runtime, "secret", lambda _k: "token")
    monkeypatch.setenv("ALERT_CHANNEL_ID", "1218971925045575842")
    event = {"Records": [{"Sns": {"Message": json.dumps(ALARM)}}, {"Sns": {"Message": "not json"}}]}
    assert alerts.handler(event, None) == {"posted": 1}
    ((_method, path, body),) = calls
    assert path == "/channels/1218971925045575842/messages" and body["allowed_mentions"] == {"parse": []}
