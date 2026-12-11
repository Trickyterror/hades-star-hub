"""POST /hook/{secret}: receives the in-game corporation webhook.

1. Authenticate with the secret path segment (constant-time compare; 404 on mismatch).
2. Archive the raw event JSON to S3 (replayable source of truth).
3. Parse + store it (idempotent).
4. Forward the original request, byte for byte, to the real Discord webhook so the
   corp channel keeps working exactly as before.

Storage failures never block forwarding, and forwarding failures never lose data.
The secret is part of the URL path, so it must never be logged: API Gateway access
logs use routeKey (the template), and this handler never logs the path.
"""

from __future__ import annotations

import hmac
import json
from datetime import UTC, datetime
from typing import Any

from .. import runtime
from ..models import PayloadError, event_type_of, parse_red_star_event
from ..webhook import extract_event, forward_query, validate_forward_url

MAX_BODY = 8 * 1024 * 1024  # Discord's attachment limit; API Gateway caps at 10 MB anyway


def _archive(event: dict[str, Any], etype: str) -> None:
    import boto3

    now = datetime.now(UTC)
    sid = str(event.get("StarSystemID", "unknown"))[:64]
    key = f"webhook/{now:%Y/%m/%d}/{etype}-{sid}-{now:%H%M%S%f}.json"
    boto3.client("s3").put_object(
        Bucket=runtime.env("RAW_BUCKET"),
        Key=key,
        Body=json.dumps(event, ensure_ascii=False).encode(),
        ContentType="application/json",
    )


def _forward(body: bytes, content_type: str, raw_query: str | None) -> dict[str, Any]:
    url = runtime.secret("FORWARD_WEBHOOK_SECRET_ARN")
    if url is None:
        return runtime.respond(204)
    target = validate_forward_url(url)
    q = forward_query(raw_query)
    status, hdrs, resp_body = runtime.http_request(
        f"{target}?{q}" if q else target,
        method="POST",
        data=body,
        hdrs={"content-type": content_type},
        timeout=8.0,
    )
    extra = {k: v for k, v in hdrs.items() if k in ("retry-after", "x-ratelimit-reset-after")}
    runtime.log_event("forwarded", status=status)
    out = runtime.respond(status, extra=extra)
    out["body"] = resp_body.decode("utf-8", "replace") if status < 300 and resp_body else ""
    return out


def handler(event: dict[str, Any], _ctx: Any) -> dict[str, Any]:
    expected = runtime.secret("INGEST_SECRET_ARN")
    given = (event.get("pathParameters") or {}).get("secret", "")
    if not expected or not hmac.compare_digest(given.encode(), expected.encode()):
        return runtime.respond(404, {"message": "Not Found"})

    try:
        body = runtime.body_bytes(event, MAX_BODY)
    except ValueError:
        return runtime.respond(413, {"message": "Payload Too Large"})
    content_type = runtime.headers(event).get("content-type", "")

    raw = None
    try:
        raw = extract_event(content_type, body)
    except Exception:  # malformed multipart from an untrusted client
        runtime.log.exception("extract failed")
    if raw is not None:
        etype = event_type_of(raw) or "Unknown"
        try:
            _archive(raw, etype)
        except Exception:
            runtime.log.exception("archive failed")  # alarmed on; data still flows to store
        try:
            ev = parse_red_star_event(raw)
            new = runtime.store().record_red_star_event(ev)
            runtime.log_event("stored", event_type=etype, new=new, level=ev.star_level)
        except PayloadError as exc:
            runtime.log_event("unparsed", event_type=etype, reason=str(exc))
        except Exception:
            runtime.log.exception("store failed")  # alarmed on; raw copy is in S3 for replay
    else:
        runtime.log_event("no_event_in_request")

    try:
        return _forward(body, content_type, event.get("rawQueryString"))
    except Exception:
        runtime.log.exception("forward failed")
        return runtime.respond(502, {"message": "Bad Gateway"})
