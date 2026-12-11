"""Scheduled: import new White Star matches from the public Hades' Star bucket."""

from __future__ import annotations

from typing import Any

from .. import runtime
from ..whitestar import poll, poll_live


def _fetch(url: str) -> tuple[int, bytes]:
    status, _h, body = runtime.http_request(url, timeout=10.0, max_bytes=5_000_000)
    return status, body


def _archive(name: str, body: bytes) -> None:
    import boto3

    boto3.client("s3").put_object(
        Bucket=runtime.env("RAW_BUCKET"),
        Key=f"whitestar/{name}.json",
        Body=body,
        ContentType="application/json",
    )


def handler(_event: dict[str, Any], ctx: Any) -> dict[str, int]:
    remaining_s = ctx.get_remaining_time_in_millis() / 1000 if ctx else 280
    stats = poll(
        runtime.store(),
        runtime.env("WHITESTAR_BUCKET"),
        _fetch,
        _archive,
        deadline_s=max(10.0, remaining_s - 30),
    )
    runtime.log_event("whitestar_poll", **stats)
    if stats["failed"]:
        raise RuntimeError(f"{stats['failed']} object fetches failed")  # surfaces in error alarm
    return stats


def _archive_live(updated: str, body: bytes) -> None:
    import boto3

    boto3.client("s3").put_object(
        Bucket=runtime.env("RAW_BUCKET"),
        Key=f"whitestar-live/{updated}.json",
        Body=body,
        ContentType="application/json",
    )


def live_handler(_event: dict[str, Any], _ctx: Any) -> dict[str, int]:
    """Scheduled: import the live White Star feed (if a URL is configured)."""
    url = runtime.env("LIVE_FEED_URL")
    stats = poll_live(runtime.store(), url, _fetch, _archive_live)
    runtime.log_event("whitestar_live_poll", **stats)
    return stats
