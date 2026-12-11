"""Shared runtime plumbing for Lambda handlers: config, secrets, logging, HTTP helpers."""

from __future__ import annotations

import base64
import json
import logging
import os
import time
import urllib.parse
import urllib.request
from functools import cache
from typing import Any

log = logging.getLogger("hshub")
log.setLevel(os.environ.get("LOG_LEVEL", "INFO"))

SECRET_TTL_S = 300
PLACEHOLDER = "REPLACE_ME"
USER_AGENT = "DiscordBot (https://github.com/hades-star-hub, 0.1) hshub"


def env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"missing env var {name}")
    return value


@cache
def store() -> Any:
    from .dynamo import DynamoStore

    return DynamoStore(env("TABLE_NAME"))


_secret_cache: dict[str, tuple[float, str]] = {}


def secret(arn_env: str) -> str | None:
    """Read a Secrets Manager secret (cached). Returns None while it is still a placeholder."""
    arn = env(arn_env)
    hit = _secret_cache.get(arn)
    if hit and time.monotonic() - hit[0] < SECRET_TTL_S:
        value = hit[1]
    else:
        import boto3

        value = boto3.client("secretsmanager").get_secret_value(SecretId=arn)["SecretString"].strip()
        _secret_cache[arn] = (time.monotonic(), value)
    return None if not value or value == PLACEHOLDER else value


def log_event(msg: str, **fields: Any) -> None:
    """Structured, single-line JSON logs. Never pass secrets or raw request bodies here."""
    log.info(json.dumps({"msg": msg, **fields}, default=str))


def body_bytes(event: dict[str, Any], limit: int) -> bytes:
    raw = event.get("body") or ""
    data = base64.b64decode(raw) if event.get("isBase64Encoded") else raw.encode()
    if len(data) > limit:
        raise ValueError("body too large")
    return data


def headers(event: dict[str, Any]) -> dict[str, str]:
    return {k.lower(): v for k, v in (event.get("headers") or {}).items()}


def respond(
    status: int, body: Any = None, *, cache_s: int = 0, extra: dict[str, str] | None = None
) -> dict[str, Any]:
    h = {
        "content-type": "application/json",
        "cache-control": f"public, max-age={cache_s}" if cache_s else "no-store",
        "x-content-type-options": "nosniff",
    }
    h.update(extra or {})
    return {
        "statusCode": status,
        "headers": h,
        "body": "" if body is None else json.dumps(body, ensure_ascii=False, separators=(",", ":")),
    }


def http_request(
    url: str,
    *,
    method: str = "GET",
    data: bytes | None = None,
    hdrs: dict[str, str] | None = None,
    timeout: float = 5.0,
    max_bytes: int = 1_000_000,
) -> tuple[int, dict[str, str], bytes]:
    """Minimal HTTPS-only client (no third-party deps). Returns status, headers, body."""
    if urllib.parse.urlsplit(url).scheme != "https":
        raise ValueError("https only")
    req = urllib.request.Request(  # noqa: S310 - https enforced above
        url,
        data=data,
        method=method,
        headers={"user-agent": USER_AGENT, **(hdrs or {})},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310  # nosec B310
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read(max_bytes)
    except urllib.error.HTTPError as err:
        return err.code, {k.lower(): v for k, v in err.headers.items()}, err.read(max_bytes)
