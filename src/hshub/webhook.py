"""Extract the game's ``data.json`` from a Discord-style webhook request.

The game posts ``multipart/form-data`` to what it believes is a Discord webhook:
a ``payload_json`` part (the embed), a ``data.json`` file (the raw event) and an
image. We only need ``data.json``; the whole request is forwarded to Discord as-is.
"""

from __future__ import annotations

import json
import urllib.parse
from email.parser import BytesParser
from email.policy import HTTP
from typing import Any

MAX_JSON_PART = 64 * 1024
ALLOWED_FORWARD_HOSTS = frozenset({"discord.com", "discordapp.com", "ptb.discord.com", "canary.discord.com"})
FORWARD_QUERY_PARAMS = frozenset({"wait", "thread_id"})


def extract_event(content_type: str, body: bytes) -> dict[str, Any] | None:
    """Return the game event dict, or None if the request carries none."""
    ctype = content_type.lower()
    if ctype.startswith("application/json"):
        return _event_from_json(body)
    if not ctype.startswith("multipart/form-data"):
        return None
    msg = BytesParser(policy=HTTP).parsebytes(
        b"Content-Type: " + content_type.encode("latin-1") + b"\r\n\r\n" + body
    )
    if not msg.is_multipart():
        return None
    for part in msg.iter_parts():
        filename = (part.get_filename() or "").lower()
        if filename.endswith(".json") or part.get_content_type() == "application/json":
            payload = part.get_payload(decode=True)
            if isinstance(payload, bytes) and len(payload) <= MAX_JSON_PART:
                ev = _event_from_json(payload)
                if ev is not None:
                    return ev
    return None


def _event_from_json(data: bytes) -> dict[str, Any] | None:
    if len(data) > MAX_JSON_PART:
        return None
    try:
        obj = json.loads(data)
    except (ValueError, UnicodeDecodeError):
        return None
    return obj if isinstance(obj, dict) and "EventType" in obj else None


def validate_forward_url(url: str) -> str:
    """Only ever forward to a real Discord webhook (guards against SSRF via config)."""
    parts = urllib.parse.urlsplit(url)
    if (
        parts.scheme != "https"
        or parts.hostname not in ALLOWED_FORWARD_HOSTS
        or not parts.path.startswith("/api/webhooks/")
        or parts.username
        or parts.port
    ):
        raise ValueError("forward URL must be a https://discord.com/api/webhooks/... URL")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def forward_query(raw_query: str | None) -> str:
    q = urllib.parse.parse_qsl(raw_query or "", keep_blank_values=False)
    kept = [(k, v[:32]) for k, v in q if k in FORWARD_QUERY_PARAMS]
    return urllib.parse.urlencode(kept)
