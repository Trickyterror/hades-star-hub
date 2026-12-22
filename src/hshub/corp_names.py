"""How the hub names our corps, and in what order it lists them.

The game's names can be stylised (Ƭιтαηѕ Ф тєʀʀσƦ); CORP_DISPLAY_NAMES maps corporation ids to
the names the corp uses (Titans o Terror). Every website response passes through display()
so a corp is called the same everywhere: corp pages, White Star opponents, players' corps.
"""

from __future__ import annotations

import json
from typing import Any

from . import settings
from .store import name_key

_NAME_KEYS = ("name", "corporation_name", "opponent_name")


def display_names() -> dict[str, str]:
    try:
        raw = json.loads(settings.get("CORP_DISPLAY_NAMES", "{}"))
    except ValueError:
        return {}
    return {str(k): str(v) for k, v in raw.items()} if isinstance(raw, dict) else {}


def display(obj: Any, by_id: dict[str, str] | None = None, by_name: dict[str, str] | None = None) -> Any:
    """Replace our corps' names with their display names, anywhere in a response.

    A dict's name is replaced when its corporation (or opponent) id is one of ours, or, for
    names stored without an id (imported matches), when the name is one of ours.
    """
    if by_id is None:
        by_id = display_names()
        if not by_id:
            return obj
    if by_name is None:
        by_name = {}
    if isinstance(obj, list):
        return [display(x, by_id, by_name) for x in obj]
    if not isinstance(obj, dict):
        return obj
    out = {k: display(v, by_id, by_name) for k, v in obj.items()}
    cid, oid = obj.get("corporation_id"), obj.get("opponent_id")
    if isinstance(obj.get("name"), str) and cid in by_id and "player_id" not in obj:
        by_name[name_key(obj["name"])] = by_id[cid]
        out["name"] = by_id[cid]
    if isinstance(obj.get("corporation_name"), str) and cid in by_id:
        out["corporation_name"] = by_id[cid]
    if isinstance(obj.get("opponent_name"), str) and oid in by_id:
        out["opponent_name"] = by_id[oid]
    for k in _NAME_KEYS:  # names without an id we recognise
        v = out.get(k)
        if k != "name" and isinstance(v, str) and name_key(v) in by_name:
            out[k] = by_name[name_key(v)]
    return out


def known_names(store: Any) -> dict[str, str]:
    """name_key(game name) -> display name, for our corps the hub knows."""
    by_id = display_names()
    out = {}
    for c in store.list_corps():
        if c["corporation_id"] in by_id:
            out[name_key(c["name"])] = by_id[c["corporation_id"]]
    return out


def ordered(corps: list[dict[str, Any]], first: list[str]) -> list[dict[str, Any]]:
    """Our corps first, in the configured order; any others after, by name."""
    rank = {cid: i for i, cid in enumerate(first)}
    return sorted(
        corps, key=lambda c: (rank.get(c["corporation_id"], len(rank)), name_key(c.get("name", "")))
    )


def find_by_display_name(query: str) -> str | None:
    """The corporation id whose display name this is (e.g. "titans o terror")."""
    key = name_key(query)
    return next((cid for cid, n in display_names().items() if name_key(n) == key), None)
