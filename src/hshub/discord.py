"""Discord interactions: signature verification, command definitions, rendering."""

from __future__ import annotations

import re
import time
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .models import star_label

MAX_SKEW_S = 300
PING, APPLICATION_COMMAND, MESSAGE_COMPONENT, AUTOCOMPLETE = 1, 2, 3, 4
PONG, CHANNEL_MESSAGE, UPDATE_MESSAGE, AUTOCOMPLETE_RESULT = 1, 4, 7, 8
BUTTON, ACTION_ROW, SUCCESS, DANGER = 2, 1, 3, 4
EPHEMERAL = 1 << 6
NO_MENTIONS: dict[str, list[str]] = {"parse": []}

SHARE = {
    "type": 5,
    "name": "share",
    "description": "Post the answer in the channel (default: just you)",
    "required": False,
}


def _player_opt(name: str, description: str, required: bool = True) -> dict[str, Any]:
    return {"type": 3, "name": name, "description": description, "required": required,
            "autocomplete": True, "max_length": 100}  # fmt: skip


def _corp_opt(name: str, description: str) -> dict[str, Any]:
    return {"type": 3, "name": name, "description": description, "required": True,
            "autocomplete": True, "max_length": 100}  # fmt: skip


SERVER = [0]  # server channels only
COMMANDS: list[dict[str, Any]] = [
    {
        "name": "player",
        "description": "A player's profile card (start typing to pick)",
        "options": [_player_opt("name", "In-game name: pick from the list as you type"), SHARE],
    },
    {
        "name": "corp",
        "description": "A corporation: White Star record, matches in progress, Quantum Star",
        "options": [_corp_opt("name", "Corporation: pick from the list as you type"), SHARE],
    },
    {"name": "site", "description": "Link to the stats website"},
    {"name": "help", "description": "What the Titans Star Hub bot can do"},
    {
        "name": "link",
        "description": "Link your Discord account to your in-game player (an officer approves it)",
        "contexts": SERVER,  # approval needs the server's officer roles
        "options": [
            _player_opt("player", "Your in-game name (pick from the list)"),
            {
                "type": 6,
                "name": "member",
                "description": "Officers: link this member directly",
                "required": False,
            },
        ],
    },
    {
        "name": "unlink",
        "description": "Remove your link (or one account's); officers can unlink a member",
        "contexts": SERVER,
        "options": [
            _player_opt("player", "Only this game account (default: all of them)", required=False),
            {"type": 6, "name": "member", "description": "Officers: unlink this member", "required": False},
        ],
    },
    {
        "name": "me",
        "description": "Your profile card (after /link)",
        "contexts": SERVER,
        "options": [
            _player_opt("account", "One of your linked accounts (default: your main)", required=False),
            SHARE,
        ],
    },
    {
        "name": "stats",
        "description": "A server member's profile card (they need to have linked their player)",
        "contexts": SERVER,
        "options": [{"type": 6, "name": "member", "description": "The member", "required": True}, SHARE],
    },
    {
        "name": "compare",
        "description": "Two players side by side",
        "options": [_player_opt("player1", "First player"), _player_opt("player2", "Second player"), SHARE],
    },
    {
        "name": "whitestar",
        "description": "Our White Stars in progress",
        "options": [SHARE],
    },
    {
        "name": "flareup",
        "description": "Next Quantum Star flare-ups, and bases left during one",
        "options": [SHARE],
    },
    {
        "name": "rse",
        "description": "This Red Star Event season: your rank and points, or the top 10",
        "contexts": SERVER,
        "options": [{"type": 5, "name": "top", "description": "Show the top 10", "required": False}, SHARE],
    },
    {
        "name": "vs",
        "description": "Scout an opponent: our record against them and their recent results",
        "options": [_corp_opt("corp", "Opponent corporation: pick from the list as you type"), SHARE],
    },
    {
        "name": "tech",
        "description": "A member's key modules and cargo slots (from tech.tsl.rocks)",
        "contexts": SERVER,
        "options": [
            {"type": 6, "name": "member", "description": "The member (default: you)", "required": False},
            SHARE,
        ],
    },
    {
        "name": "inactive",
        "description": "Officers: members we haven't seen in a Red Star, White Star or Quantum Star lately",
        "contexts": SERVER,
        "default_member_permissions": "0",  # hidden except to admins; allow officer roles in Server Settings
    },
    {
        "name": "qsstatus",
        "description": "Quantum Star now: phase, break time left, bases killed, who's still standing",
        "contexts": SERVER,
        "options": [
            {
                "type": 3,
                "name": "corp",
                "description": "Which corporation (default: Titans o Terror)",
                "required": False,
                "choices": [
                    {
                        "name": "Titans o Terror",
                        "value": "61696db57416971a365d3034c85eb5815c9ff04c0fbe5fa4be99689883df54af",
                    },
                    {
                        "name": "Three Kitties",
                        "value": "04ae72b5736fbdc80a2fe9e4c2baaad3258a1e0ef0acc8122295fb64d6b3d292",
                    },
                    {
                        "name": "Nebulae Traders",
                        "value": "bf2f9c50afbe2077dd734f484504f5167ee53a4c7f5315b9ab1cb0ee5620a39f",
                    },
                    {
                        "name": "Raptor Armada",
                        "value": "5964326e22b48ad60773cb2b0c3bc3650edca9d8e23962ec4ac9981c052d2b7b",
                    },
                ],
            }
        ],
    },
    {
        "name": "rseplace",
        "description": "Officers: record a corp's leaderboard place in a Red Star Event",
        "contexts": SERVER,
        "default_member_permissions": "0",
        "options": [
            {
                "type": 3,
                "name": "corp",
                "description": "Which corporation",
                "required": True,
                "choices": [
                    {
                        "name": "Titans o Terror",
                        "value": "61696db57416971a365d3034c85eb5815c9ff04c0fbe5fa4be99689883df54af",
                    },
                    {
                        "name": "Three Kitties",
                        "value": "04ae72b5736fbdc80a2fe9e4c2baaad3258a1e0ef0acc8122295fb64d6b3d292",
                    },
                    {
                        "name": "Nebulae Traders",
                        "value": "bf2f9c50afbe2077dd734f484504f5167ee53a4c7f5315b9ab1cb0ee5620a39f",
                    },
                    {
                        "name": "Raptor Armada",
                        "value": "5964326e22b48ad60773cb2b0c3bc3650edca9d8e23962ec4ac9981c052d2b7b",
                    },
                ],
            },
            {
                "type": 4,
                "name": "place",
                "description": "Its place on the leaderboard",
                "required": True,
                "min_value": 1,
                "max_value": 5000,
            },
            {
                "type": 4,
                "name": "season",
                "description": "Which season (default: the latest)",
                "required": False,
                "min_value": 1,
                "max_value": 999,
            },
            {
                "type": 4,
                "name": "score",
                "description": "Its official score, if you have it",
                "required": False,
                "min_value": 0,
            },
        ],
    },
    {
        "name": "unlinked",
        "description": "Officers: members who haven't linked their game account yet",
        "default_member_permissions": "0",
        "contexts": SERVER,
        "options": [
            {
                "type": 3,
                "name": "corp",
                "description": "Which corporation (default: all of ours)",
                "required": False,
                "choices": [
                    {
                        "name": "Titans o Terror",
                        "value": "61696db57416971a365d3034c85eb5815c9ff04c0fbe5fa4be99689883df54af",
                    },
                    {
                        "name": "Three Kitties",
                        "value": "04ae72b5736fbdc80a2fe9e4c2baaad3258a1e0ef0acc8122295fb64d6b3d292",
                    },
                    {
                        "name": "Nebulae Traders",
                        "value": "bf2f9c50afbe2077dd734f484504f5167ee53a4c7f5315b9ab1cb0ee5620a39f",
                    },
                    {
                        "name": "Raptor Armada",
                        "value": "5964326e22b48ad60773cb2b0c3bc3650edca9d8e23962ec4ac9981c052d2b7b",
                    },
                ],
            }
        ],
    },
    {
        "name": "qsfull",
        "description": "Quantum Star: jump gates with no unboosted artifacts on them",
        "contexts": SERVER,
        "options": [
            {
                "type": 3,
                "name": "corp",
                "description": "Which corporation (default: Titans o Terror)",
                "required": False,
                "choices": [
                    {
                        "name": "Titans o Terror",
                        "value": "61696db57416971a365d3034c85eb5815c9ff04c0fbe5fa4be99689883df54af",
                    },
                    {
                        "name": "Three Kitties",
                        "value": "04ae72b5736fbdc80a2fe9e4c2baaad3258a1e0ef0acc8122295fb64d6b3d292",
                    },
                    {
                        "name": "Nebulae Traders",
                        "value": "bf2f9c50afbe2077dd734f484504f5167ee53a4c7f5315b9ab1cb0ee5620a39f",
                    },
                    {
                        "name": "Raptor Armada",
                        "value": "5964326e22b48ad60773cb2b0c3bc3650edca9d8e23962ec4ac9981c052d2b7b",
                    },
                ],
            }
        ],
    },
    {
        "name": "control",
        "description": "4H: switch the bot's features on and off, and set the Quantum Star schedule",
        "contexts": SERVER,
        "default_member_permissions": "0",  # hidden except to admins; allow 4H in Server Settings
    },
    {"name": "Titans stats", "type": 2, "contexts": SERVER},  # right-click a member → Apps
]


def verify(
    public_key_hex: str, signature_hex: str, timestamp: str, body: bytes, now: float | None = None
) -> bool:
    """Verify Discord's Ed25519 request signature and reject stale timestamps."""
    try:
        ts = int(timestamp)
        if abs((now if now is not None else time.time()) - ts) > MAX_SKEW_S:
            return False
        key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key_hex))
        key.verify(bytes.fromhex(signature_hex), timestamp.encode() + body)
        return True
    except (InvalidSignature, ValueError):
        return False


_MD = re.compile(r"([\\*_~`|>#\[\]()-])")


def esc(text: str) -> str:
    """Escape Discord markdown in names chosen by players."""
    return _MD.sub(r"\\\1", text)


def fmt_duration(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    s = round(seconds)
    return f"{s // 60}m{s % 60:02d}s"


def message(content: str, ephemeral: bool = False) -> dict[str, Any]:
    data: dict[str, Any] = {"content": content[:2000], "allowed_mentions": NO_MENTIONS}
    if ephemeral:
        data["flags"] = EPHEMERAL
    return {"type": CHANNEL_MESSAGE, "data": data}


def autocomplete(choices: list[tuple[str, str]]) -> dict[str, Any]:
    """Up to 25 (label, value) suggestions for an autocomplete option."""
    return {
        "type": AUTOCOMPLETE_RESULT,
        "data": {"choices": [{"name": n[:100], "value": v[:100]} for n, v in choices[:25]]},
    }


def update(content: str) -> dict[str, Any]:
    """Replace the message a button was pressed on, removing its buttons."""
    return {
        "type": UPDATE_MESSAGE,
        "data": {"content": content[:2000], "components": [], "allowed_mentions": NO_MENTIONS},
    }


def link_request_message(
    discord_id: str,
    discord_name: str,
    player: dict[str, Any],
    corp_name: str | None,
    site_url: str,
    already: list[str] | None = None,
) -> dict[str, Any]:
    """The officers' approval message, with Approve and Reject buttons. Mentions render as
    names but ping nobody (allowed_mentions is empty)."""
    pid = player["player_id"]
    lines = [
        f"🔗 **Link request** from <@{discord_id}> ({esc(discord_name)})",
        f"In-game player: **{esc(player['name'])}**"
        + (f" · {esc(corp_name)}" if corp_name else "")
        + f" · {player.get('total_runs', 0):,} Red Stars tracked",
    ]
    if already:
        lines.append(
            "Already linked: " + ", ".join(f"**{esc(n)}**" for n in already) + " (this would be an alt)"
        )
    if site_url:
        lines.append(f"<{site_url}/#/player/{pid}>")
    return {
        "content": "\n".join(lines)[:2000],
        "allowed_mentions": NO_MENTIONS,
        "components": [
            {
                "type": ACTION_ROW,
                "components": [
                    {
                        "type": BUTTON,
                        "style": SUCCESS,
                        "label": "Approve",
                        "custom_id": f"lk:a:{discord_id}:{pid}",
                    },
                    {
                        "type": BUTTON,
                        "style": DANGER,
                        "label": "Reject",
                        "custom_id": f"lk:r:{discord_id}:{pid}",
                    },
                ],
            }
        ],
    }


_LINK_BUTTON = re.compile(r"^lk:([ar]):(\d{5,25}):([0-9a-f]{64})$")


def parse_link_button(custom_id: str) -> tuple[str, str, str] | None:
    """(action 'a'|'r', discord user id, player id) from an approval button, or None."""
    m = _LINK_BUTTON.match(custom_id or "")
    return (m.group(1), m.group(2), m.group(3)) if m else None


def options(interaction: dict[str, Any]) -> dict[str, Any]:
    return {o["name"]: o.get("value") for o in interaction.get("data", {}).get("options", []) or []}


def render_player(p: dict[str, Any], level: int | None, dark: bool) -> str:
    lines = [f"**{esc(p['name'])}**  ·  total stars tracked: {p.get('total_runs', 0)}"]
    stats: dict[str, dict[str, Any]] = p.get("stats", {})
    if level is not None:
        label = star_label(level, dark)
        stats = {label: stats[label]} if label in stats else {}
        if not stats:
            lines.append(f"No {label} runs tracked yet.")
    for label, s in sorted(
        stats.items(), key=lambda kv: (kv[0].startswith("D"), int(re.sub(r"\D", "", kv[0])))
    ):
        pts = f"{s['avg_points']:,}" if s.get("avg_points") is not None else "-"
        best = f"{s['best_points']:,}" if s.get("best_points") is not None else "-"
        lines.append(
            f"`{label:>5}`  runs {s['runs']:>4}  ·  avg {fmt_duration(s['avg_duration_s'])}"
            f"  ·  avg pts {pts}  ·  best {best}"
        )
    return "\n".join(lines)


def _unix(iso_ts: str) -> int:
    from datetime import datetime

    return int(datetime.fromisoformat(iso_ts.replace("Z", "+00:00")).timestamp())


def render_corp(
    c: dict[str, Any],
    whitestars: list[dict[str, Any]],
    site_url: str,
    live: list[dict[str, Any]] | None = None,
) -> str:
    rec = c.get("white_star_record", {})
    level = f"  ·  level {c['level']}" if c.get("level") is not None else ""
    lines = [
        f"**{esc(c['name'])}**{level}",
        f"White Stars: {rec.get('win', 0)}W / {rec.get('loss', 0)}L / {rec.get('draw', 0)}D",
    ]
    for w in [x for x in (live or []) if not x.get("ended")]:
        opp = w["opponent"]
        opp_level = f" (L{opp['level']})" if opp.get("level") is not None else ""
        # <t:...:R> renders as a live relative time in each reader's own timezone.
        lines.append(f"In progress vs {esc(opp['name'])}{opp_level}, ends <t:{_unix(w['scheduled_end'])}:R>")
    for w in whitestars:
        lines.append(
            f"{w['ended_at'][:10]}  {w['result'].upper():<4}  {w['score']}–{w['opponent_score']}"
            f"  vs {esc(w['opponent_name'])}" + (f"  (+{w['xp_gained']} XP)" if w.get("xp_gained") else "")
        )
    if c.get("tracked") and site_url:
        lines.append(f"{site_url}/#/corp/{c['corporation_id']}")
    return "\n".join(lines)
