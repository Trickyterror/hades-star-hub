from __future__ import annotations

import base64
import json
import time
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from hshub import runtime
from hshub.handlers import api, ingest, interactions
from hshub.models import parse_red_star_event
from hshub.store import MemoryStore
from hshub.webhook import extract_event, forward_query, validate_forward_url

SECRET = "s3cr3t-path-value-0123456789abcdef"
FORWARD = "https://discord.com/api/webhooks/123/abc"
TITANS = "61696db57416971a365d3034c85eb5815c9ff04c0fbe5fa4be99689883df54af"


def multipart(event: dict[str, Any]) -> tuple[str, bytes]:
    """Build a request shaped like the game's: embed JSON + data.json + image."""
    b = "----hsboundary"
    parts = [
        (
            'name="payload_json"',
            "application/json",
            json.dumps({"embeds": [{"title": "DRS7 Ended"}]}).encode(),
        ),
        ('name="files[0]"; filename="data.json"', "application/json", json.dumps(event).encode()),
        ('name="files[1]"; filename="image.png"', "image/png", b"\x89PNG\r\n\x1a\n" + bytes(range(256))),
    ]
    body = (
        b"".join(
            f"--{b}\r\nContent-Disposition: form-data; {d}\r\nContent-Type: {t}\r\n\r\n".encode()
            + data
            + b"\r\n"
            for d, t, data in parts
        )
        + f"--{b}--\r\n".encode()
    )
    return f"multipart/form-data; boundary={b}", body


# ------------------------------------------------------------------ webhook parsing
def test_extract_from_multipart(redstar_events: list[dict[str, Any]]) -> None:
    ctype, body = multipart(redstar_events[0])
    assert extract_event(ctype, body) == redstar_events[0]


def test_extract_from_plain_json(redstar_events: list[dict[str, Any]]) -> None:
    assert extract_event("application/json", json.dumps(redstar_events[0]).encode()) == redstar_events[0]
    assert extract_event("application/json", b"[1,2]") is None
    assert extract_event("text/plain", b"{}") is None


@pytest.mark.parametrize(
    "url",
    [
        "http://discord.com/api/webhooks/1/x",
        "https://evil.com/api/webhooks/1/x",
        "https://discord.com.evil.com/api/webhooks/1/x",
        "https://discord.com/api/users/@me",
        "https://user@discord.com/api/webhooks/1/x",
        "https://discord.com:8443/api/webhooks/1/x",
    ],
)
def test_forward_url_rejects_non_discord(url: str) -> None:
    with pytest.raises(ValueError, match="forward URL"):
        validate_forward_url(url)


def test_forward_query_allowlist() -> None:
    assert forward_query("wait=true&thread_id=9&evil=1") == "wait=true&thread_id=9"


# ------------------------------------------------------------------ ingest handler
@pytest.fixture
def wired(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    st = MemoryStore()
    calls: dict[str, Any] = {"forwarded": [], "archived": [], "store": st}
    secrets = {"INGEST_SECRET_ARN": SECRET, "FORWARD_WEBHOOK_SECRET_ARN": FORWARD}
    monkeypatch.setattr(runtime, "secret", lambda k: secrets.get(k))
    monkeypatch.setattr(runtime, "store", lambda: st)
    monkeypatch.setattr(ingest, "_archive", lambda ev, et: calls["archived"].append(et))

    def fake_http(url: str, **kw: Any) -> tuple[int, dict[str, str], bytes]:
        calls["forwarded"].append((url, kw.get("data")))
        return 204, {}, b""

    monkeypatch.setattr(runtime, "http_request", fake_http)
    return calls


def hook_event(secret: str, ctype: str, body: bytes) -> dict[str, Any]:
    return {
        "pathParameters": {"secret": secret},
        "headers": {"Content-Type": ctype},
        "body": base64.b64encode(body).decode(),
        "isBase64Encoded": True,
        "rawQueryString": "wait=true",
    }


def test_ingest_stores_and_forwards_unchanged(
    wired: dict[str, Any], redstar_events: list[dict[str, Any]]
) -> None:
    ctype, body = multipart(redstar_events[0])
    resp = ingest.handler(hook_event(SECRET, ctype, body), None)
    assert resp["statusCode"] == 204
    assert wired["forwarded"] == [(FORWARD + "?wait=true", body)]  # byte-for-byte
    assert wired["archived"] == ["RedStarEnded"]
    assert wired["store"].list_corps()[0]["corporation_id"] == TITANS


def test_ingest_wrong_secret_is_404_and_does_nothing(
    wired: dict[str, Any], redstar_events: list[dict[str, Any]]
) -> None:
    ctype, body = multipart(redstar_events[0])
    resp = ingest.handler(hook_event("wrong", ctype, body), None)
    assert resp["statusCode"] == 404
    assert wired["forwarded"] == [] and wired["archived"] == []


def test_ingest_garbage_still_forwards(wired: dict[str, Any]) -> None:
    resp = ingest.handler(hook_event(SECRET, "multipart/form-data; boundary=x", b"not multipart"), None)
    assert resp["statusCode"] == 204
    assert len(wired["forwarded"]) == 1
    assert wired["store"].list_corps() == []


def test_ingest_store_failure_still_forwards(
    wired: dict[str, Any], monkeypatch: pytest.MonkeyPatch, redstar_events: list[dict[str, Any]]
) -> None:
    def boom(_ev: Any) -> bool:
        raise RuntimeError("db down")

    monkeypatch.setattr(wired["store"], "record_red_star_event", boom)
    ctype, body = multipart(redstar_events[0])
    assert ingest.handler(hook_event(SECRET, ctype, body), None)["statusCode"] == 204
    assert wired["archived"] == ["RedStarEnded"]  # replayable from S3


# ------------------------------------------------------------- discord interactions
@pytest.fixture
def signer(monkeypatch: pytest.MonkeyPatch, redstar_events: list[dict[str, Any]]) -> Any:
    key = Ed25519PrivateKey.generate()
    pub = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
    monkeypatch.setenv("DISCORD_PUBLIC_KEY", pub)
    monkeypatch.setenv("SITE_URL", "https://example.cloudfront.net")
    st = MemoryStore()
    for e in redstar_events:
        st.record_red_star_event(parse_red_star_event(e))
    monkeypatch.setattr(runtime, "store", lambda: st)

    def call(payload: dict[str, Any], ts: int | None = None, tamper: bool = False) -> dict[str, Any]:
        body = json.dumps(payload).encode()
        stamp = str(ts if ts is not None else int(time.time()))
        sig = key.sign(stamp.encode() + body).hex()
        if tamper:
            body = body.replace(b"}", b" }", 1)
        ev = {"headers": {"X-Signature-Ed25519": sig, "X-Signature-Timestamp": stamp}, "body": body.decode()}
        out: dict[str, Any] = interactions.handler(ev, None)
        return out

    return call


def test_ping_pong(signer: Any) -> None:
    resp = signer({"type": 1})
    assert resp["statusCode"] == 200 and json.loads(resp["body"]) == {"type": 1}


@pytest.mark.parametrize("kw", [{"tamper": True}, {"ts": int(time.time()) - 3600}])
def test_bad_or_stale_signature_rejected(signer: Any, kw: dict[str, Any]) -> None:
    assert signer({"type": 1}, **kw)["statusCode"] == 401


@pytest.fixture
def handed_off(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    from hshub.handlers import interactions

    sent: list[dict[str, Any]] = []
    monkeypatch.setenv("COMMANDS_WORKER", "worker-fn")
    monkeypatch.setattr(interactions, "invoke_worker", lambda _f, req: sent.append(req) or True)
    return sent


def test_player_command_is_answered_by_the_worker(signer: Any, handed_off: list[dict[str, Any]]) -> None:
    resp = signer({"type": 2, "token": "tok", "application_id": "1", "data": {
        "name": "player", "options": [{"name": "name", "value": "menemyr"}]}})  # fmt: skip
    assert json.loads(resp["body"]) == {"type": 5, "data": {"flags": 64}}  # "thinking…", just for you
    assert handed_off[0]["opts"] == {"name": "menemyr"} and handed_off[0]["token"] == "tok"


def test_shared_answers_go_to_the_channel(signer: Any, handed_off: list[dict[str, Any]]) -> None:
    resp = signer({"type": 2, "data": {"name": "corp", "options": [
        {"name": "name", "value": "three kitties"}, {"name": "share", "value": True}]}})  # fmt: skip
    assert json.loads(resp["body"]) == {"type": 5, "data": {}}
    assert handed_off[0]["opts"] == {"name": "three kitties"}


# ------------------------------------------------------------------------- read API
def test_api_routes(redstar_events: list[dict[str, Any]]) -> None:
    st = MemoryStore()
    for e in redstar_events:
        st.record_red_star_event(parse_red_star_event(e))
    assert len(api.route("/api/corps", {}, st)[1]["corporations"]) == 3
    status, body = api.route(f"/api/corps/{TITANS}", {"limit": "5"}, st)
    assert status == 200 and len(body["runs"]) == 5 and body["members"]
    assert api.route("/api/corps/" + "0" * 64, {}, st)[0] == 404
    assert api.route("/api/corps/../../etc", {}, st)[0] == 404
    assert api.route("/api/players", {"name": "Menemyr"}, st)[1]["players"][0]["name"] == "Menemyr"
    assert api.route("/api/players", {}, st)[0] == 400
    assert api.route("/api/corps/" + TITANS, {"limit": "abc"}, st)[0] == 200


def test_api_rejects_non_get() -> None:
    ev = {"requestContext": {"http": {"method": "POST"}}, "rawPath": "/api/corps"}
    assert api.handler(ev, None)["statusCode"] == 405


# ------------------------------------------------------------------- channel poller
def test_channel_poll_skips_until_token_set(monkeypatch: pytest.MonkeyPatch) -> None:
    from hshub.handlers import channel_poll

    monkeypatch.setattr(runtime, "secret", lambda _k: None)
    assert channel_poll.handler({}, None) == {"skipped": True}


def test_channel_poll_runs_each_channel(monkeypatch: pytest.MonkeyPatch) -> None:
    from hshub.handlers import channel_poll

    seen: list[str] = []

    class FakeSync:
        def __init__(self, *_a: Any) -> None: ...

        def run(self, cid: str, _deadline: float) -> dict[str, int]:
            seen.append(cid)
            return {"new": 0}

    monkeypatch.setattr(runtime, "secret", lambda _k: "tkn")
    monkeypatch.setattr(runtime, "store", lambda: MemoryStore())
    monkeypatch.setenv("RED_STAR_CHANNEL_IDS", "111, 222,")
    monkeypatch.setattr(channel_poll, "ChannelSync", FakeSync)
    assert channel_poll.handler({}, None) == {"111": {"new": 0}, "222": {"new": 0}}
    assert seen == ["111", "222"]


def test_channel_poll_skips_channel_while_another_run_holds_it(monkeypatch: pytest.MonkeyPatch) -> None:
    from hshub.handlers import channel_poll

    st = MemoryStore()
    assert st.acquire_lease("channel_poll#111", "other-run", ttl_s=120)

    class NeverRun:
        def __init__(self, *_a: Any) -> None: ...

        def run(self, cid: str, _deadline: float) -> dict[str, int]:
            raise AssertionError(f"{cid} should have been skipped")

    monkeypatch.setattr(runtime, "secret", lambda _k: "tkn")
    monkeypatch.setattr(runtime, "store", lambda: st)
    monkeypatch.setenv("RED_STAR_CHANNEL_IDS", "111")
    monkeypatch.setattr(channel_poll, "ChannelSync", NeverRun)
    assert channel_poll.handler({}, None) == {"111": {"skipped_busy": 1}}


def test_discord_diagnose_returns_no_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    from hshub.handlers import register_commands

    replies = {
        "/applications/@me": {
            "id": "1",
            "name": "ToTxBoT",
            "flags": 1 << 19,
            "interactions_endpoint_url": "u",
        },
        "/applications/1/commands": [{"name": "player", "integration_types": [0], "contexts": [0]}],
        "/users/@me/guilds": [{"id": "9", "name": "Corp"}],
    }
    seen_auth: list[str] = []

    def fake_http(url: str, **kw: Any) -> tuple[int, dict[str, str], bytes]:
        seen_auth.append(kw["hdrs"]["authorization"])
        return 200, {}, json.dumps(replies[url.removeprefix(register_commands.API)]).encode()

    monkeypatch.setattr(runtime, "secret", lambda _k: "tkn-secret")
    monkeypatch.setattr(runtime, "http_request", fake_http)
    monkeypatch.setenv("DISCORD_APP_ID", "1")
    out = register_commands.handler({"diagnose": True}, None)
    assert out["message_content_intent"] is True
    assert out["commands"][0]["name"] == "player" and out["guilds"] == [{"id": "9", "name": "Corp"}]
    assert "tkn-secret" not in json.dumps(out) and seen_auth == ["Bot tkn-secret"] * 3


def test_featured_corps_in_config_order(
    monkeypatch: pytest.MonkeyPatch, redstar_events: list[dict[str, Any]]
) -> None:
    st = MemoryStore()
    for e in redstar_events:
        st.record_red_star_event(parse_red_star_event(e))
    kitties = "04ae72b5736fbdc80a2fe9e4c2baaad3258a1e0ef0acc8122295fb64d6b3d292"
    monkeypatch.setenv("FEATURED_CORP_IDS", f"{kitties},{'0' * 64},not-hex,{TITANS}")
    status, body = api.route("/api/featured", {}, st)
    assert status == 200
    assert [f["corporation"]["corporation_id"] for f in body["featured"]] == [
        kitties,
        TITANS,
    ]  # unknown skipped
    assert body["featured"][0]["active"] == [] and body["featured"][0]["recent"] == []
