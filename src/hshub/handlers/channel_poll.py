"""Scheduled (every minute): import Red Star events from the configured Discord channels."""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

from .. import runtime
from ..discord_channel import ChannelApi, ChannelSync

LEASE_S = 120  # longer than the function timeout, so a crashed run's lock expires on its own


def _http(url: str, hdrs: dict[str, str]) -> tuple[int, dict[str, str], bytes]:
    return runtime.http_request(url, hdrs=hdrs, timeout=8.0, max_bytes=2_000_000)


def _archive(event: dict[str, Any], _etype: str, key: str) -> None:
    import boto3

    boto3.client("s3").put_object(
        Bucket=runtime.env("RAW_BUCKET"),
        Key=key,
        Body=json.dumps(event, ensure_ascii=False).encode(),
        ContentType="application/json",
    )


def handler(_event: dict[str, Any], ctx: Any) -> dict[str, Any]:
    token = runtime.secret("BOT_TOKEN_SECRET_ARN")
    if token is None:
        runtime.log_event("channel_poll_skipped", reason="bot token not set yet")
        return {"skipped": True}
    channels = [c.strip() for c in runtime.env("RED_STAR_CHANNEL_IDS").split(",") if c.strip()]
    remaining = ctx.get_remaining_time_in_millis() / 1000 if ctx else 50.0
    deadline = time.monotonic() + max(5.0, remaining - 15.0)
    api, store = ChannelApi(token, _http), runtime.store()
    results: dict[str, Any] = {}
    owner = getattr(ctx, "aws_request_id", None) or uuid.uuid4().hex
    for cid in channels:
        # One reader per channel at a time: runs overlap while a backfill is going,
        # and two readers on one channel only waste work and contend on writes.
        lease = f"channel_poll#{cid}"
        if not store.acquire_lease(lease, owner, ttl_s=LEASE_S):
            results[cid] = {"skipped_busy": 1}
            runtime.log_event("channel_poll_busy", channel=cid)
            continue
        try:
            results[cid] = ChannelSync(store, api, _archive).run(cid, deadline)
        finally:
            store.release_lease(lease, owner)
        runtime.log_event("channel_poll", channel=cid, **results[cid])
    return results
