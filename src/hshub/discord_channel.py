"""Read Red Star events out of the Discord channel the game's webhook posts to.

The game posts each event to a Discord webhook as a message with a ``data.json``
attachment (the raw event). A scheduled job reads new messages over Discord's REST
API with the bot token, downloads those attachments and stores the events.
No always-on gateway connection is needed.

Per channel it keeps two cursors (Discord message IDs are time-ordered snowflakes):
* ``after``: newest message processed. Forward sync reads everything after it.
* ``backfill_before``: oldest message processed. Backfill walks back through the
  channel's history until it reaches the beginning, a bounded amount per run.

Cursors only move after a whole page has been processed, and storage is idempotent,
so a crash or timeout just means a page is read again next run.
"""

from __future__ import annotations

import json
import time
import urllib.parse
from collections.abc import Callable
from typing import Any

from .channel_events import process
from .models import event_type_of

API = "https://discord.com/api/v10"
PAGE = 100
MAX_ATTACHMENT_BYTES = 64 * 1024
ATTACHMENT_HOSTS = frozenset({"cdn.discordapp.com", "media.discordapp.net"})
MAX_RATE_LIMIT_WAIT_S = 10.0

# (url, headers) -> (status, headers, body)
Http = Callable[[str, dict[str, str]], tuple[int, dict[str, str], bytes]]
Archive = Callable[[dict[str, Any], str, str], None]  # (event, event_type, archive_key)


class DiscordApiError(RuntimeError):
    def __init__(self, status: int, what: str) -> None:
        super().__init__(f"Discord API {what}: HTTP {status}")
        self.status = status


class ChannelApi:
    """Minimal Discord REST client: list channel messages, download attachments."""

    def __init__(self, token: str, http: Http, sleep: Callable[[float], None] = time.sleep) -> None:
        self._auth = {"authorization": f"Bot {token}"}
        self._http = http
        self._sleep = sleep

    def messages(
        self, channel_id: str, *, after: str | None = None, before: str | None = None
    ) -> list[dict[str, Any]]:
        if not channel_id.isdigit():
            raise ValueError("channel id must be numeric")
        q: dict[str, str] = {"limit": str(PAGE)}
        if after:
            q["after"] = after
        if before:
            q["before"] = before
        url = f"{API}/channels/{channel_id}/messages?{urllib.parse.urlencode(q)}"
        for _attempt in range(4):
            status, headers, body = self._http(url, self._auth)
            if status == 429:  # rate limited: wait as told (bounded), then retry
                try:
                    wait = float(json.loads(body).get("retry_after", 1.0))
                except (ValueError, AttributeError):
                    wait = float(headers.get("retry-after", 1.0))
                self._sleep(min(wait, MAX_RATE_LIMIT_WAIT_S))
                continue
            if status != 200:
                raise DiscordApiError(status, "list messages")
            if headers.get("x-ratelimit-remaining") == "0":  # be polite before the next call
                self._sleep(min(float(headers.get("x-ratelimit-reset-after", 1.0)), MAX_RATE_LIMIT_WAIT_S))
            page = json.loads(body)
            if not isinstance(page, list):
                raise DiscordApiError(status, "list messages (unexpected body)")
            return [m for m in page if isinstance(m, dict) and str(m.get("id", "")).isdigit()]
        raise DiscordApiError(429, "list messages (still rate limited)")

    def download(self, url: str) -> bytes:
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != "https" or parts.hostname not in ATTACHMENT_HOSTS:
            raise ValueError("attachment URL is not a Discord CDN URL")
        status, _h, body = self._http(url, {})  # CDN URLs are pre-signed; never send the token there
        if status != 200:
            raise DiscordApiError(status, "download attachment")
        return body[: MAX_ATTACHMENT_BYTES + 1]


def events_in(message: dict[str, Any], api: ChannelApi) -> list[dict[str, Any]]:
    """Raw game events attached to a message. Only webhook messages count, so a
    member uploading a JSON file can't inject data."""
    if not message.get("webhook_id"):
        return []
    found: list[dict[str, Any]] = []
    for att in message.get("attachments") or []:
        if not isinstance(att, dict):
            continue
        name = str(att.get("filename", "")).lower()
        size = att.get("size")
        if not name.endswith(".json") or not isinstance(size, int) or size > MAX_ATTACHMENT_BYTES:
            continue
        data = api.download(str(att.get("url", "")))
        if len(data) > MAX_ATTACHMENT_BYTES:
            continue
        try:
            obj = json.loads(data)
        except (ValueError, UnicodeDecodeError):
            continue
        if isinstance(obj, dict) and "EventType" in obj:
            found.append(obj)
    return found


def repeat_in_message(seen: dict[tuple[str, str], int], raw: dict[str, Any], etype: str) -> int:
    """How many earlier posts in the same Discord message had this post's type and time: 0 for
    the first, 1 for the next... (each artifact boosted on one ice planet visit shares a time)."""
    key = (etype, str(raw.get("Timestamp") or ""))
    n = seen.get(key, 0)
    seen[key] = n + 1
    return n


def _sid(m: dict[str, Any]) -> int:
    return int(m["id"])


class ChannelSync:
    def __init__(self, store: Any, api: ChannelApi, archive: Archive | None = None) -> None:
        self.store, self.api, self.archive = store, api, archive
        self.stats = {
            "pages": 0,
            "messages": 0,
            "new": 0,
            "duplicate": 0,
            "unsupported": 0,
            "unattributed": 0,
        }

    def _process_message(self, channel_id: str, msg: dict[str, Any]) -> None:
        self.stats["messages"] += 1
        same: dict[tuple[str, str], int] = {}
        for n, raw in enumerate(events_in(msg, self.api)):
            etype = event_type_of(raw) or "Unknown"
            suffix = f"-{n}" if n else ""  # a message can carry several posts (relic deliveries)
            if self.archive:
                self.archive(raw, etype, f"discord/{channel_id}/{msg['id']}-{etype}{suffix}.json")
            # unsupported / unattributed events stay in the archive, replayable later.
            outcome = process(self.store, raw, repeat_in_message(same, raw, etype))
            self.stats[outcome] = self.stats.get(outcome, 0) + 1

    def run(self, channel_id: str, deadline: float, backfill: bool = True) -> dict[str, int]:
        """Process new messages, then backfill history, until done or out of time.

        Progress is saved after every message and time is checked before each one,
        so a run always stops cleanly within its budget and the next run resumes
        exactly where this one stopped.
        """
        k_after, k_before, k_done = (
            f"discord_after#{channel_id}",
            f"discord_backfill_before#{channel_id}",
            f"discord_backfill_done#{channel_id}",
        )
        after = self.store.get_state(k_after)
        if after is None:
            # First run: future messages are read forward from the newest one, and
            # everything up to and including it is left to the backfill.
            page = self.api.messages(channel_id)
            if not page:
                return self.stats
            newest = max(map(_sid, page))
            self.store.set_state(k_before, str(newest + 1))
            self.store.set_state(k_after, str(newest))
            after = str(newest)

        def out_of_time() -> bool:
            return time.monotonic() >= deadline

        # Forward: everything newer than the cursor, oldest first.
        while not out_of_time():
            page = self.api.messages(channel_id, after=after)
            self.stats["pages"] += 1
            for msg in sorted(page, key=_sid):
                if out_of_time():
                    return self.stats
                self._process_message(channel_id, msg)
                after = str(msg["id"])
                self.store.set_state(k_after, after)
            if len(page) < PAGE:
                break

        # Backfill: walk back through history, newest first, with the time left.
        while backfill and not out_of_time() and self.store.get_state(k_done) is None:
            before = self.store.get_state(k_before)
            page = self.api.messages(channel_id, before=before)
            self.stats["pages"] += 1
            for msg in sorted(page, key=_sid, reverse=True):
                if out_of_time():
                    return self.stats
                self._process_message(channel_id, msg)
                self.store.set_state(k_before, str(msg["id"]))
            if len(page) < PAGE:
                self.store.set_state(k_done, "1")
        return self.stats
