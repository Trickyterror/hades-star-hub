"""Settings that are too big for Lambda's 4 KB of environment variables.

The stack writes them to hshub_config.json in the code bundle. An environment variable of the
same name still wins (tests set those).
"""

from __future__ import annotations

import json
import os
from functools import cache
from pathlib import Path
from typing import Any

FILE = Path(__file__).resolve().parent.parent / "hshub_config.json"
NAMES = (
    "WELCOME", "WS_CORPS", "WS_THREADS", "QS_ALERTS", "CORP_DISPLAY_NAMES", "FEATURED_CORP_IDS",
    "DIGEST", "MONTHLY_DIGEST", "ICE_BOOST", "SCOREBOARD",
)  # fmt: skip


@cache
def _file() -> dict[str, Any]:
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def get(name: str, default: str = "") -> str:
    """The setting: its environment variable if set, else the bundled file's value."""
    value = os.environ.get(name)
    if value is not None:
        return value
    v = _file().get(name)
    return v if isinstance(v, str) else default
