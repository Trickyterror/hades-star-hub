"""The 4H control panel: feature switches and the Quantum Star schedule, kept in the table so a
change takes effect within a minute without a deploy.

Settings live under one key (store.ws_boards("control")); anything not set takes its default.
"""

from __future__ import annotations

import os
import re
from datetime import UTC, datetime
from typing import Any

from .discord import esc

KEY = "control"
# feature key -> (label, what it does); all on unless 4H switch one off
FEATURES: dict[str, tuple[str, str]] = {
    "welcome": ("🚀 New-member welcome", "Welcome posts in #recruitment, roles and approvals"),
    "ws_threads": ("🛡️ Kronos threads", "Match threads, ship timers, scoring and nova posts"),
    "qs_alerts": ("🔥 Flare-up alerts", "Warnings and the battle plan in the Quantum Star channel"),
    "rse_board": ("🏆 RSE scoreboard", "The live Red Star Event scoreboard"),
    "ws_boards": ("⚔️ White Star signup boards", "Keeping the signup boards up to date"),
    "failure_alerts": ("🚨 Failure alerts", "Problem and recovery posts in Horsemen-family"),
    "weekly_digest": ("📡 Weekly digest", "Monday's summary of the week in announcements"),
    "monthly_digest": ("🗓️ Monthly digest", "The month's highlights on the 1st, in announcements"),
    "ice_boost": ("🧊 Ice boost monitor", "The ice planet boost post (testing)"),
    "scoreboard": ("📺 Kronos scoreboard", "The live White Star scoreboard post (testing)"),
}
DEFAULT_STEPS = [(8, 3600), (16, 3600), (24, 8 * 3600), (32, 3600)]  # (bases down, break seconds)
DEFAULT_WARNINGS = [4 * 3600, 15 * 60]  # before a flare-up begins
DEFAULT_LAST_CALL = 3600  # before a flare-up ends
MAX_STEPS = 10


def role_ids() -> set[str]:
    return {r for r in os.environ.get("CONTROL_ROLE_IDS", "").split(",") if r.isdigit()}


def load(store: Any) -> dict[str, Any]:
    raw = store.ws_boards(KEY) or {}
    return raw if isinstance(raw, dict) else {}


def enabled(store: Any, feature: str, settings: dict[str, Any] | None = None) -> bool:
    try:
        s = settings if settings is not None else load(store)
    except Exception:
        return True  # never let a settings read stop a feature
    return bool((s.get("features") or {}).get(feature, True))


def qs_plan(settings: dict[str, Any]) -> dict[str, Any]:
    """The flare-up battle plan: steps [(bases down, break seconds)], warnings (seconds before
    the start, longest first) and the last call (seconds before the end)."""
    q = settings.get("qs_plan") or {}
    steps = [(int(a), int(b)) for a, b in q.get("steps") or DEFAULT_STEPS]
    warns = sorted((int(w) for w in q.get("warnings") or DEFAULT_WARNINGS), reverse=True)
    last = int(q.get("last_call", DEFAULT_LAST_CALL))
    return {"steps": steps, "warnings": warns, "last_call": last}


# ---------------------------------------------------------------- reading and writing durations

_DUR = re.compile(r"^\s*(?:(\d+)\s*h)?\s*(?:(\d+)\s*m)?\s*$", re.I)


def parse_duration(text: str) -> int:
    """'1h', '30m', '1h30m', '8h' -> seconds."""
    m = _DUR.match(text or "")
    if not m or not (m.group(1) or m.group(2)):
        raise ValueError(f"'{text.strip()}' isn't a time like 1h, 30m or 1h30m")
    return int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60


def fmt_duration(seconds: int) -> str:
    h, m = divmod(int(seconds) // 60, 60)
    return (f"{h}h" if h else "") + (f"{m}m" if m else "") or "0m"


def human(seconds: int) -> str:
    """3600 -> '1 hour', 900 -> '15 minutes', 5400 -> '1 hour 30 minutes'."""
    h, m = divmod(int(seconds) // 60, 60)
    parts = [f"{h} hour{'s' if h != 1 else ''}"] if h else []
    parts += [f"{m} minute{'s' if m != 1 else ''}"] if m else []
    return " ".join(parts) or "0 minutes"


def parse_steps(text: str) -> list[tuple[int, int]]:
    """'8 1h, 16 1h, 24 8h, 32 1h' -> [(8, 3600), ...]: bases down in total, then the break."""
    steps = []
    for part in [p for p in re.split(r"[,\n;]+", text or "") if p.strip()]:
        bits = part.split()
        if len(bits) != 2 or not bits[0].isdigit():
            raise ValueError(f"'{part.strip()}' should be a base count and a break, like 8 1h")
        steps.append((int(bits[0]), parse_duration(bits[1])))
    if not steps:
        raise ValueError("Give at least one step, like 8 1h")
    if len(steps) > MAX_STEPS:
        raise ValueError(f"At most {MAX_STEPS} steps")
    counts = [b for b, _ in steps]
    if counts != sorted(set(counts)) or counts[0] < 1:
        raise ValueError("Base counts must go up, like 8, 16, 24, 32")
    if any(not 0 < d <= 48 * 3600 for _, d in steps):
        raise ValueError("Each break must be between 1 minute and 48 hours")
    return steps


def parse_times(text: str, what: str, upto: int) -> list[int]:
    out = [parse_duration(p) for p in re.split(r"[,\n;]+", text or "") if p.strip()]
    if len(out) > 4 or any(not 0 < t <= upto for t in out):
        raise ValueError(f"{what}: up to 4 times, each under {fmt_duration(upto)}")
    return out


def save_plan(store: Any, steps_text: str, warn_text: str, last_text: str, who: str) -> dict[str, Any]:
    """Check and save a new Quantum Star schedule; raises ValueError with a readable reason."""
    steps = parse_steps(steps_text)
    warnings = parse_times(warn_text, "Warnings", 24 * 3600)
    last = parse_times(last_text, "Last call", 24 * 3600) if last_text.strip() else [0]
    if len(last) != 1:
        raise ValueError("Last call: one time, like 1h (or blank for none)")
    settings = load(store)
    settings["qs_plan"] = {"steps": steps, "warnings": warnings, "last_call": last[0]}
    stamp(settings, who, "changed the Quantum Star schedule")
    store.ws_save_boards(KEY, settings)
    return settings


def toggle(store: Any, feature: str, who: str) -> dict[str, Any]:
    settings = load(store)
    feats = dict(settings.get("features") or {})
    feats[feature] = not feats.get(feature, True)
    settings["features"] = feats
    stamp(settings, who, f"turned {FEATURES[feature][0]} {'on' if feats[feature] else 'off'}")
    store.ws_save_boards(KEY, settings)
    return settings


def reset_plan(store: Any, who: str) -> dict[str, Any]:
    settings = load(store)
    settings.pop("qs_plan", None)
    stamp(settings, who, "reset the Quantum Star schedule")
    store.ws_save_boards(KEY, settings)
    return settings


def stamp(settings: dict[str, Any], who: str, what: str) -> None:
    log = list(settings.get("log") or [])[-9:]
    log.append({"at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "who": who, "what": what})
    settings["log"] = log


# ---------------------------------------------------------------- the panel


def plan_text(plan: dict[str, Any]) -> str:
    lines = []
    for i, (bases, rest) in enumerate(plan["steps"]):
        then = (
            "then finish every remaining base"
            if i == len(plan["steps"]) - 1
            else f"then on to {plan['steps'][i + 1][0]}"
        )
        lines.append(f"**{bases}** bases down → **{fmt_duration(rest)}** break, {then}")
    warns = ", ".join(fmt_duration(w) for w in plan["warnings"]) or "none"
    last = fmt_duration(plan["last_call"]) if plan["last_call"] else "none"
    return (
        "\n".join(lines) + f"\nWarnings before it begins: **{warns}** · Last call before the end: **{last}**"
    )


def panel(store: Any) -> dict[str, Any]:
    """The panel message: each feature with its switch, the schedule, and the latest changes."""
    s = load(store)
    rows = "\n".join(
        f"{'🟢' if enabled(store, k, s) else '🔴'} **{label}**: {desc}"
        for k, (label, desc) in FEATURES.items()
    )
    log = s.get("log") or []
    history = "\n".join(
        f"<t:{int(datetime.strptime(x['at'], '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=UTC).timestamp())}:R> "
        f"<@{x['who']}> {esc(x['what'])}"
        for x in reversed(log[-5:])
    )
    embed = {
        "title": "🎛️ Titans Star Hub control panel",
        "color": 0xD62830,
        "description": rows,
        "fields": [
            {"name": "🔥 Quantum Star schedule", "value": plan_text(qs_plan(s))[:1024], "inline": False},
            {"name": "Recent changes", "value": (history or "None yet")[:1024], "inline": False},
        ],
        "footer": {"text": "Only 4H can use this panel. Changes apply within a minute."},
    }
    buttons = [
        {
            "type": 2,
            "style": 3 if enabled(store, k, s) else 4,
            "label": f"{label.split(' ', 1)[1]}: {'on' if enabled(store, k, s) else 'off'}"[:80],
            "custom_id": f"ctl:t:{k}",
        }
        for k, (label, _d) in FEATURES.items()
    ]
    rows_ = [{"type": 1, "components": buttons[i : i + 3]} for i in range(0, len(buttons), 3)]
    rows_.append(
        {
            "type": 1,
            "components": [
                {
                    "type": 2,
                    "style": 1,
                    "label": "Edit Quantum Star schedule",
                    "custom_id": "ctl:qs",
                    "emoji": {"name": "🔥"},
                },
                {"type": 2, "style": 2, "label": "Reset schedule", "custom_id": "ctl:qr"},
                {"type": 2, "style": 2, "label": "Refresh", "custom_id": "ctl:r", "emoji": {"name": "🔄"}},
            ],
        }
    )
    return {"embeds": [embed], "components": rows_, "allowed_mentions": {"parse": []}}


def plan_modal(store: Any) -> dict[str, Any]:
    plan = qs_plan(load(store))
    steps = ", ".join(f"{b} {fmt_duration(r)}" for b, r in plan["steps"])

    def box(cid: str, label: str, value: str, hint: str, required: bool = True) -> dict[str, Any]:
        return {
            "type": 1,
            "components": [
                {
                    "type": 4,
                    "custom_id": cid,
                    "label": label[:45],
                    "style": 1,
                    "value": value[:400],
                    "placeholder": hint[:100],
                    "required": required,
                    "max_length": 400,
                }
            ],
        }

    return {
        "type": 9,  # MODAL
        "data": {
            "custom_id": "ctl:qsm",
            "title": "Quantum Star schedule",
            "components": [
                box("steps", "Breaks: bases down then break", steps, "8 1h, 16 1h, 24 8h, 32 1h"),
                box(
                    "warnings",
                    "Warnings before the flare-up",
                    ", ".join(fmt_duration(w) for w in plan["warnings"]),
                    "4h, 15m",
                ),
                box(
                    "last",
                    "Last call before it ends (blank = none)",
                    fmt_duration(plan["last_call"]) if plan["last_call"] else "",
                    "1h",
                    required=False,
                ),
            ],
        },
    }
