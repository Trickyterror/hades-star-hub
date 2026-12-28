"""The corp's History and Charter pages on the site, kept in step with their Discord channels.

WsOps reads each channel every few hours (Rest in handlers/ws_ops.py) and saves its posts here;
the site's /api/pages/<name> serves them as entries: an FO's term report (or an amendment) and
the posts that follow it. Only each post's time and text are kept: no author, no Discord IDs
(mentions are taken out of the text)."""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime, timedelta
from typing import Any

from . import settings

PAGES = ("history", "charter")
KEY = "lore:"
EVERY = timedelta(hours=3)
GAP = timedelta(days=3)  # posts further apart than this start a new entry
MAX_POSTS = 500
# A post whose first line says this starts a new entry: a First Officer's term, or an amendment.
STARTS = {
    "history": re.compile(
        r"\b(appointed|elected)\b|created the|first officer report"
        r"|\d+\s*[’']?(st|nd|rd|th)\s+(FO|first officer)\b",
        re.I,
    ),
    "charter": re.compile(r"amendment|charter", re.I),
}


def config() -> dict[str, str]:
    """{"history": channel id, "charter": channel id}; {} when not set up."""
    try:
        cfg = json.loads(settings.get("LORE_PAGES") or "{}")
    except ValueError:
        return {}
    return (
        {k: str(v) for k, v in cfg.items() if k in PAGES and str(v).isdigit()}
        if isinstance(cfg, dict)
        else {}
    )


_MENTION = re.compile(r"<@[!&]?\d+>|<#\d+>|@everyone|@here")
_EMOJI = re.compile(r"<a?:(\w+):\d+>")
_LINK_ID = re.compile(r"https://(?:ptb\.|canary\.)?discord(?:app)?\.com/channels/\S+")


def clean(text: str) -> str:
    """A post's text for the site: mentions, channel links and custom emoji IDs taken out."""
    text = _MENTION.sub("", text or "")
    text = _EMOJI.sub(lambda m: f":{m.group(1)}:", text)
    text = _LINK_ID.sub("", text)
    return re.sub(r"[ \t]+\n", "\n", text).strip()


# Decorative "fonts" made of look-alike letters read badly and screen readers can't say them;
# the charter is written in them. NFKC turns the math-styled letters back into plain ones; these
# are the small capitals and look-alikes it leaves alone.
_SMALL_CAPS = "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘʀꜱᴛᴜᴠᴡʏᴢ"
_LOOKALIKE = str.maketrans(
    {
        **dict(zip(_SMALL_CAPS, "abcdefghijklmnoprstuvwyz", strict=True)),
        "ı": "i", "ι": "i", "ï": "i", "ѕ": "s", "ʂ": "s", "ơ": "o", "σ": "o", "օ": "o", "η": "n",
        "т": "t", "ȶ": "t", "†": "t", "α": "a", "ǟ": "a", "є": "e", "ɛ": "e", "м": "m", "ƈ": "c",
        "ʀ": "r", "ք": "p", "ɦ": "h", "Ƭ": "T", "Ʀ": "R", "Q": "q",
        "꧁": "", "꧂": "", "༺": "", "༻": "",
    }
)  # fmt: skip


def plain(text: str) -> str:
    """Decorative look-alike letters as plain ones (the charter's styled headings and body)."""
    out = unicodedata.normalize("NFKC", text).translate(_LOOKALIKE)
    # A line written all in small capitals comes back all lower case: give it sentences again.
    lines = []
    for line in out.split("\n"):
        if line and line == line.lower() and re.search(r"[a-z]{3}", line):
            line = re.sub(r"(^\s*|[.!?]\s+)([a-z])", lambda m: m.group(1) + m.group(2).upper(), line)
            line = re.sub(r"\bi\b", "I", line)
        lines.append(line)
    return "\n".join(lines)


def posts_of(page: str, messages: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Channel messages (oldest first) as the page keeps them: {"at", "text"}, empty ones left out."""
    out = []
    for m in messages[-MAX_POSTS:]:
        text = clean(str(m.get("content") or ""))
        if page == "charter":
            text = plain(text)
        if text:
            out.append({"at": str(m.get("timestamp") or m.get("at") or ""), "text": text})
    return out


def _t(at: str) -> datetime | None:
    try:
        return datetime.fromisoformat(at.replace("Z", "+00:00"))
    except ValueError:
        return None


TITLE_MAX = 90


def title_of(text: str) -> tuple[str, bool]:
    """An entry's heading from its first line, without markdown or bullets, and whether it's that
    whole line. A long line gives its first sentence, cut short if need be."""
    first = text.strip().split("\n", 1)[0]
    first = re.sub(r"\*\*|__|~~|`", "", re.sub(r"^[#>\s•*\-]+", "", first)).strip(" *")
    if len(first) <= TITLE_MAX:
        return first, True
    sentence = re.split(r"(?<=[.!?])\s", first, maxsplit=1)[0]
    if len(sentence) <= TITLE_MAX:
        return sentence.rstrip("."), False
    return first[:TITLE_MAX].rsplit(" ", 1)[0] + "…", False


def entries(page: str, posts: list[dict[str, str]]) -> list[dict[str, Any]]:
    """Posts grouped into entries, newest first: one starts at a post whose first line opens a
    term or an amendment, or after a quiet gap. {"at", "title", "posts": [text, ...]}."""
    starts = STARTS[page]
    out: list[dict[str, Any]] = []
    last: datetime | None = None
    for p in posts:
        at = _t(p["at"])
        new = (
            not out
            or bool(starts.search(p["text"].split("\n", 1)[0]))
            or (at is not None and last is not None and at - last > GAP)
        )
        if new:
            title, whole = title_of(p["text"])
            out.append({"at": p["at"], "title": title, "whole": whole, "posts": []})
        out[-1]["posts"].append(p["text"])
        last = at or last
    return out[::-1]


def due(saved: dict[str, Any] | None, now: datetime) -> bool:
    at = _t(str((saved or {}).get("at") or ""))
    return at is None or now - at >= EVERY
