"""Which of a corp's two White Star teams played each match (Kronos/Gaia for Titans, WS1/WS2).

The tracking workbook tagged matches A or B; scripts/tag_ws_teams.py stored that as `team`.
Newer matches are worked out here: a team is mostly the same players from one White Star to the
next, so an untagged match goes to the team whose recent roster it shares most players with,
and two matches started together are always different teams.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

from . import settings
from .store import name_key

TEAMS = ("A", "B")
MIN_SHARED = 3
TOGETHER = timedelta(days=2)


def team_names(corp_id: str) -> tuple[str, str]:
    """The corp's names for its teams, from the signup config (["Kronos", "Gaia"])."""
    try:
        corps = json.loads(settings.get("WS_CORPS", "[]"))
    except ValueError:
        corps = []
    for c in corps if isinstance(corps, list) else []:
        if isinstance(c, dict) and c.get("id") == corp_id and len(c.get("slots") or []) == 2:
            return str(c["slots"][0]), str(c["slots"][1])
    return "WS1", "WS2"


def _when(m: dict[str, Any]) -> datetime | None:
    t = m.get("started_at") or m.get("ended_at")
    if not t:
        return None
    w = datetime.fromisoformat(str(t)[:19])
    return w if m.get("started_at") else w - timedelta(days=5)


def fill_teams(matches: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Copies of the matches (one corp's), each with `team` "A", "B" or None."""
    out = [dict(m) for m in matches]
    dated = sorted((m for m in out if _when(m)), key=lambda m: (_when(m), m["match_id"]))
    rosters: dict[str, set[str]] = {t: set() for t in TEAMS}
    last: dict[str, list[set[str]]] = {t: [] for t in TEAMS}
    for m in dated:
        names = {name_key(n) for n in m.get("participants") or []}
        if m.get("team") not in TEAMS:
            m["team"] = None
            shared = {t: len(names & rosters[t]) for t in TEAMS}
            best = max(TEAMS, key=lambda t: shared[t])
            other = "B" if best == "A" else "A"
            if shared[best] >= MIN_SHARED and shared[best] > shared[other]:
                m["team"] = best
        if m["team"] and names:
            last[m["team"]] = [*last[m["team"]][-1:], names]  # the team's last two rosters
            rosters[m["team"]] = set().union(*last[m["team"]])
    # Two of a corp's White Stars launched together are its two teams.
    for i, m in enumerate(dated):
        for n in dated[i + 1 :]:
            if _when(n) - _when(m) > TOGETHER:  # type: ignore[operator]
                break
            if bool(m["team"]) != bool(n["team"]):
                known, unknown = (m, n) if m["team"] else (n, m)
                unknown["team"] = "B" if known["team"] == "A" else "A"
    for m in out:
        m.setdefault("team", None)
    return out


def team_records(corp_id: str, matches: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each team's name, record and longest winning streak (matches with a team already)."""
    names = dict(zip(TEAMS, team_names(corp_id), strict=True))
    out = []
    for t in TEAMS:
        rows = sorted((m for m in matches if m.get("team") == t), key=lambda m: m.get("ended_at") or "")
        rec = {r: sum(1 for m in rows if m["result"] == r) for r in ("win", "loss", "draw")}
        out.append(
            {"team": t, "name": names[t], **rec, "played": len(rows), "best_streak": best_streak(rows)}
        )
    return out


def best_streak(rows: list[dict[str, Any]]) -> int:
    best = run = 0
    for m in rows:
        run = run + 1 if m["result"] == "win" else 0
        best = max(best, run)
    return best
