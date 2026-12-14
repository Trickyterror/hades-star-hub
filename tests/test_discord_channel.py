"""Discord channel reader: pagination, backfill, rate limits, filtering, idempotency."""

from __future__ import annotations

import json
import time
import urllib.parse
from typing import Any

import pytest

from hshub.discord_channel import ChannelApi, ChannelSync, DiscordApiError, events_in

CHANNEL = "1300000000000000001"
TITANS = "61696db57416971a365d3034c85eb5815c9ff04c0fbe5fa4be99689883df54af"


class FakeDiscord:
    """Behaves like GET /channels/{id}/messages: pages of <=100, newest first."""

    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []  # oldest first
        self.files: dict[str, bytes] = {}
        self.next_id = 1_100_000_000_000_000_000
        self.rate_limit_next = 0
        self.calls: list[str] = []
        self.sent_auth_to_cdn = False

    def post(
        self,
        event: dict[str, Any] | None,
        *,
        webhook: bool = True,
        filename: str = "data.json",
        body: bytes | None = None,
    ) -> str:
        self.next_id += 1000
        mid = str(self.next_id)
        msg: dict[str, Any] = {"id": mid, "attachments": []}
        if webhook:
            msg["webhook_id"] = "999"
        if event is not None or body is not None:
            url = f"https://cdn.discordapp.com/attachments/{CHANNEL}/{mid}/{filename}?ex=1&is=2&hm=3"
            data = body if body is not None else json.dumps(event).encode()
            self.files[url] = data
            msg["attachments"].append({"filename": filename, "size": len(data), "url": url})
        self.messages.append(msg)
        return mid

    def __call__(self, url: str, hdrs: dict[str, str]) -> tuple[int, dict[str, str], bytes]:
        self.calls.append(url)
        parts = urllib.parse.urlsplit(url)
        if parts.hostname == "cdn.discordapp.com":
            self.sent_auth_to_cdn |= "authorization" in hdrs
            return (200, {}, self.files[url]) if url in self.files else (404, {}, b"")
        assert hdrs.get("authorization") == "Bot tkn"
        if self.rate_limit_next:
            self.rate_limit_next -= 1
            return 429, {}, json.dumps({"retry_after": 0.25}).encode()
        q = dict(urllib.parse.parse_qsl(parts.query))
        limit = int(q["limit"])
        ids = [int(m["id"]) for m in self.messages]
        if "after" in q:
            sel = [m for m, i in zip(self.messages, ids, strict=True) if i > int(q["after"])][:limit]
        elif "before" in q:
            sel = [m for m, i in zip(self.messages, ids, strict=True) if i < int(q["before"])][-limit:]
        else:
            sel = self.messages[-limit:]
        return 200, {}, json.dumps(list(reversed(sel))).encode()


@pytest.fixture
def discord() -> FakeDiscord:
    return FakeDiscord()


def api_for(d: FakeDiscord) -> ChannelApi:
    return ChannelApi("tkn", d, sleep=lambda _s: None)


def far() -> float:
    return time.monotonic() + 60


def test_first_run_imports_all_and_backfills(
    store: Any, discord: FakeDiscord, redstar_events: list[dict[str, Any]]
) -> None:
    for i in range(250):  # history longer than two pages: 24 events among chatter
        discord.post(redstar_events[i // 10] if i % 10 == 0 and i // 10 < 24 else None, webhook=i % 10 == 0)
    archived: list[str] = []
    stats = ChannelSync(store, api_for(discord), lambda e, t, k: archived.append(k)).run(CHANNEL, far())
    assert stats["messages"] == 250 and stats["new"] == 24 and stats["duplicate"] == 0
    assert store.get_state(f"discord_backfill_done#{CHANNEL}") == "1"
    assert store.get_state(f"discord_after#{CHANNEL}") == discord.messages[-1]["id"]
    assert all(k.startswith(f"discord/{CHANNEL}/") and k.endswith(".json") for k in archived)
    assert not discord.sent_auth_to_cdn  # bot token never sent to the CDN


def test_forward_sync_only_reads_new_messages(
    store: Any, discord: FakeDiscord, redstar_events: list[dict[str, Any]]
) -> None:
    discord.post(redstar_events[0])
    sync = ChannelSync(store, api_for(discord))
    sync.run(CHANNEL, far())
    discord.calls.clear()
    discord.post(redstar_events[1])
    discord.post(redstar_events[2])
    stats = ChannelSync(store, api_for(discord)).run(CHANNEL, far())
    assert stats["new"] == 2 and stats["messages"] == 2
    api_calls = [c for c in discord.calls if "discord.com/api" in c]
    assert len(api_calls) == 1 and "after=" in api_calls[0]


def test_rereading_a_page_is_harmless(
    store: Any, discord: FakeDiscord, redstar_events: list[dict[str, Any]]
) -> None:
    for e in redstar_events[:5]:
        discord.post(e)
    ChannelSync(store, api_for(discord)).run(CHANNEL, far())
    store.set_state(f"discord_after#{CHANNEL}", "1")  # simulate a crash before the cursor moved
    stats = ChannelSync(store, api_for(discord)).run(CHANNEL, far())
    assert stats["new"] == 0 and stats["duplicate"] == 5


def test_only_webhook_json_attachments_count(
    store: Any, discord: FakeDiscord, redstar_events: list[dict[str, Any]]
) -> None:
    discord.post(redstar_events[0], webhook=False)  # a member uploading a JSON file
    discord.post(redstar_events[1], filename="data.txt")
    discord.post(None, body=b"not json")
    discord.post(None, body=json.dumps({"hello": 1}).encode())
    discord.post(None, body=json.dumps({"EventType": "FleetBattleEnded"}).encode())  # a future type
    discord.post(None, body=json.dumps({"EventType": "WhiteStarStarted"}).encode())  # no corp, no players
    stats = ChannelSync(store, api_for(discord)).run(CHANNEL, far())
    assert stats["new"] == 0 and stats["unsupported"] == 1 and stats["unattributed"] == 1
    assert store.list_corps() == []


def test_rate_limit_is_waited_out(
    store: Any, discord: FakeDiscord, redstar_events: list[dict[str, Any]]
) -> None:
    discord.post(redstar_events[0])
    discord.rate_limit_next = 2
    waits: list[float] = []
    api = ChannelApi("tkn", discord, sleep=waits.append)
    assert ChannelSync(store, api).run(CHANNEL, far())["new"] == 1
    assert waits == [0.25, 0.25]


def test_persistent_rate_limit_raises(discord: FakeDiscord) -> None:
    discord.rate_limit_next = 10
    with pytest.raises(DiscordApiError):
        api_for(discord).messages(CHANNEL)


def test_api_errors_do_not_move_cursor(
    store: Any, discord: FakeDiscord, redstar_events: list[dict[str, Any]]
) -> None:
    mid = discord.post(redstar_events[0])
    discord.files.clear()  # attachment download will 404
    with pytest.raises(DiscordApiError):
        ChannelSync(store, api_for(discord)).run(CHANNEL, far())
    # The failed message is not marked done: the backfill cursor still points past it.
    assert store.get_state(f"discord_backfill_before#{CHANNEL}") == str(int(mid) + 1)
    assert store.get_state(f"discord_backfill_done#{CHANNEL}") is None


def test_attachment_host_allowlist(discord: FakeDiscord) -> None:
    msg = {
        "id": "5",
        "webhook_id": "1",
        "attachments": [{"filename": "data.json", "size": 10, "url": "https://evil.example/data.json"}],
    }
    with pytest.raises(ValueError, match="CDN"):
        events_in(msg, api_for(discord))


def test_oversized_attachment_skipped(discord: FakeDiscord) -> None:
    msg = {
        "id": "5",
        "webhook_id": "1",
        "attachments": [{"filename": "data.json", "size": 10_000_000, "url": "https://cdn.discordapp.com/x"}],
    }
    assert events_in(msg, api_for(discord)) == []
    assert discord.calls == []


def test_bad_channel_id_rejected(discord: FakeDiscord) -> None:
    with pytest.raises(ValueError):
        api_for(discord).messages("../users/@me")


def test_deadline_stops_backfill_and_resumes(
    store: Any, discord: FakeDiscord, redstar_events: list[dict[str, Any]]
) -> None:
    for i in range(350):
        discord.post(redstar_events[i % 24] if i % 15 == 0 else None, webhook=True)
    ChannelSync(store, api_for(discord)).run(CHANNEL, time.monotonic() - 1)  # out of time after first page
    assert store.get_state(f"discord_backfill_done#{CHANNEL}") is None
    ChannelSync(store, api_for(discord)).run(CHANNEL, far())
    assert store.get_state(f"discord_backfill_done#{CHANNEL}") == "1"
    assert len(store.corp_runs(TITANS, 200)) > 0


def test_stops_mid_page_and_resumes_exactly(
    store: Any, discord: FakeDiscord, redstar_events: list[dict[str, Any]], monkeypatch: Any
) -> None:
    for e in redstar_events:
        discord.post(e)
    # A clock that advances one second per check: the run gets 10 checks, then stops mid-page.
    ticks = iter(range(10_000))
    monkeypatch.setattr("hshub.discord_channel.time.monotonic", lambda: float(next(ticks)))
    first = ChannelSync(store, api_for(discord)).run(CHANNEL, deadline=10)
    assert 0 < first["messages"] < len(redstar_events)
    monkeypatch.setattr("hshub.discord_channel.time.monotonic", lambda: 0.0)
    second = ChannelSync(store, api_for(discord)).run(CHANNEL, deadline=1)
    assert first["messages"] + second["messages"] == len(redstar_events)  # nothing re-read, nothing skipped
    assert second["duplicate"] == 0
    assert store.get_state(f"discord_backfill_done#{CHANNEL}") == "1"


def test_a_message_with_several_posts_archives_each(store: Any, discord: FakeDiscord) -> None:
    corp = {"CorporationID": "c" * 64, "CorporationName": "Corp"}
    mid = discord.post(None, body=b"{}")
    msg = discord.messages[-1]
    msg["attachments"] = []
    for n in range(3):  # relics delivered close together: one message, three data.json files
        data = json.dumps(
            {
                "EventType": "WhiteStarRelicsDelivered",
                "Timestamp": "2026-12-14T18:00:00Z",
                "Corporation": corp,
                "WhiteStarID": "a" * 64,
                "Player": {"PlayerID": f"{n + 1:064x}", "PlayerName": f"Pilot {n}"},
                "OurScore": 10 + n,
                "OpponentScore": 4,
            }
        ).encode()
        url = f"https://cdn.discordapp.com/attachments/{CHANNEL}/{mid}/data{n}.json?ex=1"
        discord.files[url] = data
        msg["attachments"].append({"filename": "data.json", "size": len(data), "url": url})
    archived: list[str] = []
    stats = ChannelSync(store, api_for(discord), lambda e, t, k: archived.append(k)).run(CHANNEL, far())
    assert stats["new"] == 3
    assert len(set(archived)) == 3  # none overwrites another
    assert archived[0].endswith(f"{mid}-WhiteStarRelicsDelivered.json")
