"""Find players by plain letters, whatever fancy characters their names use.

Hades' Star names are often styled with look-alike characters from other alphabets
("Ƭʀιƈӄʏ Ф ᴛɛʀʀօƦ"). fold() turns a name into plain a-z/0-9 by what each character looks
like, so "tricky" finds that player.
"""

from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any

# Look-alikes by Unicode letter name (Greek, Cyrillic, Armenian, Cherokee, ...).
_BY_NAME = {
    "ALPHA": "a",
    "BETA": "b",
    "GAMMA": "y",
    "DELTA": "d",
    "EPSILON": "e",
    "ZETA": "z",
    "ETA": "n",
    "THETA": "o",
    "IOTA": "i",
    "KAPPA": "k",
    "LAMDA": "a",
    "LAMBDA": "a",
    "MU": "u",
    "NU": "v",
    "XI": "e",
    "OMICRON": "o",
    "PI": "n",
    "RHO": "p",
    "SIGMA": "o",
    "FINAL SIGMA": "c",
    "TAU": "t",
    "UPSILON": "u",
    "PHI": "o",
    "CHI": "x",
    "PSI": "w",
    "OMEGA": "w",
    "A": "a",
    "BE": "b",
    "VE": "b",
    "GHE": "r",
    "DE": "d",
    "IE": "e",
    "IO": "e",
    "ZHE": "x",
    "ZE": "3",
    "I": "i",
    "SHORT I": "n",
    "KA": "k",
    "EL": "n",
    "EM": "m",
    "EN": "h",
    "O": "o",
    "PE": "n",
    "ER": "p",
    "ES": "c",
    "TE": "t",
    "U": "y",
    "EF": "o",
    "HA": "x",
    "TSE": "u",
    "CHE": "4",
    "SHA": "w",
    "SHCHA": "w",
    "HARD SIGN": "b",
    "YERU": "bl",
    "SOFT SIGN": "b",
    "E": "e",
    "YU": "io",
    "YA": "r",
    "DZE": "s",
    "BYELORUSSIAN-UKRAINIAN I": "i",
    "UKRAINIAN IE": "e",
    "IZHITSA": "v",
    "FITA": "o",
    "YI": "i",
    "JE": "j",
    "KOMI DE": "d",
    "SHHA": "h",
    "ABKHASIAN HA": "e",
    "OH": "o",
    "KEH": "p",
    "FEH": "s",
    "VO": "n",
    "SEH": "u",
    "HO": "h",
    "REH": "r",
    "GIM": "q",
    "PEH": "w",
    "JA": "d",
}
_LATIN = re.compile(
    r"^LATIN (?:CAPITAL |SMALL )?LETTER (?:SMALL CAPITAL |CAPITAL |OPEN |TURNED |REVERSED |SCRIPT |DOTLESS |"
    r"CLOSED |STRETCHED |BARRED |INVERTED |SIDEWAYS |MIDDLE-TILDE |LONG )?([A-Z])(?: |$)"
)
_OTHER = re.compile(r"^(?:GREEK|CYRILLIC|ARMENIAN|COPTIC)(?: CAPITAL| SMALL)? LETTER (.+?)(?: WITH .*)?$")
_LATIN_EXTRA = {
    "Ʀ": "r",
    "ʁ": "r",
    "ɐ": "a",
    "ɒ": "a",
    "ɔ": "o",
    "ɵ": "o",
    "ɯ": "m",
    "ʌ": "v",
    "ʍ": "w",
    "ɥ": "h",
    "ʇ": "t",
    "ʞ": "k",
    "ǝ": "e",
    "ə": "e",
    "ɹ": "r",
    "ɟ": "j",
    "ƨ": "s",
    "ß": "ss",
    "ø": "o",
    "ʊ": "u",
    "ʋ": "v",
    "ɩ": "i",
    "ɪ": "i",
    "∅": "o",
    "⌀": "o",
    "¡": "i",
    "∆": "a",
    "€": "e",
    "£": "l",
    "¥": "y",
    "$": "s",
    "@": "a",
    # Thai and CJK characters used for their Latin look
    "ค": "a",
    "ฬ": "w",
    "ร": "s",
    "ท": "n",
    "ภ": "n",
    "ɭ": "l",
    "ץ": "y",
    "ﾑ": "a",
    "乃": "b",
    "ᄃ": "c",
    "刀": "d",
    "乇": "e",
    "ｷ": "f",
    "ﾌ": "j",
    "ズ": "k",
    "ﾶ": "m",
    "尺": "r",
    "丂": "s",
    "ｲ": "t",
    "ﾘ": "y",
    "乙": "z",
    "Ø": "o",
    "æ": "ae",
    "Æ": "ae",
    "œ": "oe",
    "đ": "d",
    "ħ": "h",
    "ł": "l",
    "Ł": "l",
}


@lru_cache(maxsize=4096)
def _char(ch: str) -> str:
    if ch in _LATIN_EXTRA:
        return _LATIN_EXTRA[ch]
    if ch.isascii():
        return ch.lower() if ch.isalnum() else ""
    base = "".join(c for c in unicodedata.normalize("NFKD", ch) if not unicodedata.combining(c))
    if base and base != ch:
        return "".join(_char(c) for c in base)  # fullwidth, math bold, accents, circled ...
    name = unicodedata.name(ch, "")
    m = _LATIN.match(name)
    if m:
        return m.group(1).lower()
    m = _OTHER.match(name)
    if m:
        return _BY_NAME.get(m.group(1), "")
    return ""


def fold(text: str) -> str:
    """Plain lowercase letters and digits that look like `text` ("Ƭʀιƈӄʏ" -> "tricky")."""
    return "".join(_char(c) for c in text or "")


_DIGITS = str.maketrans("013457", "oieast")


def loose(text: str) -> str:
    """fold() with digits read as letters too: "N00β" and "noob" both become "noob"."""
    return fold(text).translate(_DIGITS)


@lru_cache(maxsize=1)
def _nicknames() -> dict[str, list[str]]:
    path = Path(__file__).parent / "data" / "player_nicknames.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {pid: list(v.get("nicknames") or []) for pid, v in raw.items() if not pid.startswith("_")}


def nicknames(player_id: str | None) -> list[str]:
    """Plain-text names a player can also be found by (data/player_nicknames.json)."""
    return _nicknames().get(player_id or "", [])


def rank(players: list[dict[str, Any]], query: str, limit: int = 25) -> list[dict[str, Any]]:
    """Players whose name, or a nickname, contains every word of the query, best match first.

    Names are compared by fold() (and loose(), so digits stand in for letters)."""
    words = [w for w in (loose(x) for x in (query or "").split()) if w]
    if not words:
        return []
    q = "".join(words)
    scored = []
    for p in players:
        names = [p.get("name") or "", *nicknames(p.get("player_id"))]
        best = None
        for n in names:
            f = loose(n)
            if all(w in f for w in words):
                i = f.find(q)
                key = (f != q, i != 0, i < 0, len(f), (p.get("name") or "").casefold())
                best = key if best is None or key < best else best
        if best is not None:
            scored.append((best, p))
    scored.sort(key=lambda x: x[0])
    return [p for _, p in scored[:limit]]
