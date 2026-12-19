"""Post CloudWatch alarm changes (via the Alerts SNS topic) to the officers' Discord channel.

ALARM posts what is failing and since when; OK posts that it recovered. The alarm's own
description says, in plain words, which part of the hub it watches.
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Any

from .. import control, runtime
from .ws_signups import Rest


def message(alarm: dict[str, Any]) -> str | None:
    """The Discord text for one alarm state change, or None for one not worth posting."""
    state = alarm.get("NewStateValue")
    what = str(alarm.get("AlarmDescription") or alarm.get("AlarmName") or "A Titans Star Hub job")[:300]
    when = ""
    try:
        t = datetime.fromisoformat(str(alarm.get("StateChangeTime", "")).replace("Z", "+00:00"))
        when = f" (<t:{int(t.timestamp())}:f>)"
    except ValueError:
        pass
    if state == "ALARM":
        reason = str(alarm.get("NewStateReason") or "")[:300]
        return (
            f"🚨 **Titans Star Hub problem:** {what} is failing{when}.\n"
            f"-# {reason}\n"
            "-# It's retried automatically; this message is a heads-up. A ✅ follows when it recovers."
        )
    if state == "OK" and alarm.get("OldStateValue") == "ALARM":
        return f"✅ **Recovered:** {what} is working again{when}."
    return None


def handler(event: dict[str, Any], _ctx: Any) -> dict[str, int]:
    channel = os.environ.get("ALERT_CHANNEL_ID", "")
    token = runtime.secret("BOT_TOKEN_SECRET_ARN")
    if token is None or not channel.isdigit():
        return {"skipped": 1}
    try:
        on = control.enabled(runtime.store(), "failure_alerts")
    except Exception:
        on = True  # if the switch can't be read, still say something is wrong
    if not on:
        return {"skipped": 1}
    rest = Rest(token)
    posted = 0
    for record in event.get("Records") or []:
        try:
            alarm = json.loads(record["Sns"]["Message"])
        except (KeyError, TypeError, ValueError):
            continue
        text = message(alarm)
        if not text:
            continue
        status, body = rest.call(
            "POST",
            f"/channels/{channel}/messages",
            {"content": text[:2000], "allowed_mentions": {"parse": []}},
        )
        if status >= 300:
            runtime.log_event("alert_post_failed", status=status, error=json.dumps(body)[:300])
            raise RuntimeError("alert not posted")  # SNS retries the delivery
        posted += 1
    return {"posted": posted}
