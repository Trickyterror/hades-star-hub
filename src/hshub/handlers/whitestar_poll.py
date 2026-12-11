"""Scheduled: import new White Star matches from the public Hades' Star bucket."""

from __future__ import annotations

from typing import Any

from .. import runtime
from ..whitestar import poll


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
