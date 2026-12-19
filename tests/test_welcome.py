"""The new-member welcome: join detection, the three paths, approvals and Red Star roles."""

from __future__ import annotations

import json
from typing import Any

import pytest

from hshub import welcome
from hshub.handlers import welcome as wh
from hshub.store import MemoryStore

GUILD, CH, APPROVALS = "100000000000000001", "200000000000000002", "300000000000000003"
NEWBIE, OFFICER, STRANGER = "400000000000000004", "500000000000000005", "600000000000000006"
OFFICER_ROLE, MEMBER_ROLE, GUEST, HELPER = "11111", "22222", "33333", "44444"
CFG = {
    "channel": CH,
    "approval_channel": APPROVALS,
    "guest_role": GUEST,
    "member_role": MEMBER_ROLE,
    "helper_role": HELPER,
    "approver_roles": [OFFICER_ROLE, HELPER],
    "drs_roles": {"DRS12": "70012", "DRS11": "70011", "DRS10": "70010"},
    "corps": [
        {"key": "ToT", "name": "Titans o Terror", "role": "80001", "id": "a" * 64},
        {"key": "3K", "name": "Three Kitties", "role": "80002", "id": "b" * 64},
    ],
    "channels": {"rules": "90001", "art_market": "90002", "rs_search": "90003", "drs_roles": "90004"},
}


@pytest.fixture(autouse=True)
def env(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, Any]]:
    monkeypatch.setenv("WELCOME", json.dumps(CFG))
    monkeypatch.setenv("DISCORD_GUILD_ID", GUILD)
    monkeypatch.setenv("WS_ASSET_URL", "https://example.cloudfront.net/assets")
    calls: list[tuple[str, str, Any]] = []

    def quick(method: str, path: str, payload: Any = None) -> tuple[int, Any]:
        calls.append((method, path, payload))
        if method == "GET":
            return 200, {"user": {"username": "newbie"}, "roles": ["70011", "99999"]}
        return 204 if method == "PUT" else 200, {}

    monkeypatch.setattr(wh, "_quick", quick)
    return calls


def press(
    custom_id: str, who: str, roles: list[str] | None = None, values: list[str] | None = None
) -> dict[str, Any]:
    data: dict[str, Any] = {"custom_id": custom_id}
    if values is not None:
        data["values"] = values
    return {
        "type": 3,
        "guild_id": GUILD,
        "data": data,
        "member": {"user": {"id": who, "username": f"u{who[:2]}"}, "roles": roles or []},
    }


def test_config_needs_the_basics(monkeypatch: pytest.MonkeyPatch) -> None:
    assert welcome.config()["channel"] == CH
    monkeypatch.setenv("WELCOME", json.dumps({**CFG, "guest_role": ""}))
    assert welcome.config() == {}
    monkeypatch.setenv("WELCOME", "not json")
    assert welcome.config() == {}


def test_welcome_message_asks_what_brings_them() -> None:
    p = welcome.welcome(CFG, NEWBIE, "777")
    assert p["content"] == f"<@{NEWBIE}>" and p["allowed_mentions"] == {"users": [NEWBIE], "parse": []}
    assert p["message_reference"]["message_id"] == "777"
    ids = [b["custom_id"] for b in p["components"][0]["components"]]
    assert ids == [f"wel:m:{NEWBIE}", f"wel:v:{NEWBIE}", f"wel:o:{NEWBIE}"]
    assert p["embeds"][0]["image"]["url"].endswith("welcome-banner.png?v=1")
    assert "what brings you to our Discord?" in p["embeds"][0]["description"]


def test_parse() -> None:
    assert welcome.parse(f"wel:c:ToT:{NEWBIE}") == ("c", "ToT", NEWBIE)
    assert welcome.parse(f"wel:v:{NEWBIE}") == ("v", "", NEWBIE)
    assert welcome.parse("wel:z:1") is None and welcome.parse("lk:a:1:2") is None


def test_poll_welcomes_new_joins_only() -> None:
    store = MemoryStore()

    class Rest:
        def __init__(self, msgs: list[dict[str, Any]]) -> None:
            self.msgs, self.posts = msgs, []  # type: ignore[var-annotated]

        def call(self, method: str, path: str, payload: Any = None, files: Any = None) -> tuple[int, Any]:
            if method == "GET":
                return 200, self.msgs
            self.posts.append(payload)
            return 200, {"id": "1"}

    old = [{"id": "10", "type": 7, "author": {"id": NEWBIE}}]
    first = Rest(old)
    assert wh.poll(store, first, CFG) == 0 and not first.posts  # first look: start from now
    new = [
        {"id": "12", "type": 0, "author": {"id": STRANGER}},
        {"id": "11", "type": 7, "author": {"id": NEWBIE}},
        {"id": "13", "type": 7, "author": {"id": "700000000000000007", "bot": True}},
    ]
    rest = Rest(new)
    assert wh.poll(store, rest, CFG) == 1
    assert rest.posts[0]["message_reference"]["message_id"] == "11"
    assert store.ws_boards(wh.STATE) == {"after": "13"}


def test_member_path_asks_corp_then_welcomes_and_asks_officers(env: list[Any]) -> None:
    store = MemoryStore()
    r = wh.handle(store, press(f"wel:m:{NEWBIE}", NEWBIE))
    assert r["type"] == 7
    assert [b["label"] for b in r["data"]["components"][0]["components"]] == ["ToT", "3K"]
    r = wh.handle(store, press(f"wel:c:ToT:{NEWBIE}", NEWBIE), "https://site")
    text = json.dumps(r["data"])
    assert "Welcome to Titans o Terror" in text and "tech.tsl.rocks" in text and "/link" in text
    assert "https://site/#/corp/" + "a" * 64 in text and "<#90002>" in text
    assert r["data"]["components"][0]["components"][0]["custom_id"] == f"wel:d:{NEWBIE}"
    (post,) = [c for c in env if c[0] == "POST"]
    assert post[1] == f"/channels/{APPROVALS}/messages"
    assert [b["custom_id"] for b in post[2]["components"][0]["components"]] == [
        f"wel:a:ToT:{NEWBIE}",
        f"wel:x:ToT:{NEWBIE}",
    ]


def test_only_approvers_approve_and_approval_gives_roles(env: list[Any]) -> None:
    store = MemoryStore()
    r = wh.handle(store, press(f"wel:a:ToT:{NEWBIE}", NEWBIE))
    assert r["data"]["flags"] == 64 and not env
    r = wh.handle(store, press(f"wel:a:ToT:{NEWBIE}", OFFICER, [OFFICER_ROLE]))
    assert r["type"] == 7 and "Titans Member" in r["data"]["content"]
    puts = [c[1] for c in env if c[0] == "PUT"]
    assert puts == [
        f"/guilds/{GUILD}/members/{NEWBIE}/roles/{MEMBER_ROLE}",
        f"/guilds/{GUILD}/members/{NEWBIE}/roles/80001",
    ]
    assert any(c[0] == "POST" and c[1] == f"/channels/{CH}/messages" for c in env)
    env.clear()
    r = wh.handle(store, press(f"wel:x:3K:{NEWBIE}", OFFICER, [HELPER]))
    assert "declined" in r["data"]["content"] and not env


def visit(who: str, corp: str, nick: str = "") -> dict[str, Any]:
    i = press(f"wel:g:{NEWBIE}", who)
    i["type"] = 5
    i["data"]["components"] = [{"type": 1, "components": [{"type": 4, "custom_id": "corp", "value": corp}]}]
    if nick:
        i["member"]["nick"] = nick
    return i


def test_visitor_names_their_corp_then_gets_guest_role_tag_and_4h_ping(env: list[Any]) -> None:
    r = wh.handle(MemoryStore(), press(f"wel:v:{NEWBIE}", NEWBIE))
    assert r["type"] == 9 and r["data"]["custom_id"] == f"wel:g:{NEWBIE}" and not env
    r = wh.handle(MemoryStore(), visit(NEWBIE, "  Titans ", nick="Tricky"))
    assert ("PUT", f"/guilds/{GUILD}/members/{NEWBIE}/roles/{GUEST}", None) in env
    assert ("PATCH", f"/guilds/{GUILD}/members/{NEWBIE}", {"nick": "Tricky [Titans]"}) in env
    (ping,) = [c[2] for c in env if c[0] == "POST"]
    assert ping["content"].startswith(f"<@&{HELPER}>") and ping["allowed_mentions"]["roles"] == [HELPER]
    assert "visiting from **Titans**" in ping["content"]
    text = json.dumps(r["data"])
    assert r["type"] == 7 and "**Tricky [Titans]**" in text
    assert "Guest" in text and "<#90002>" in text and "<#90003>" in text and "<#90004>" in text
    env.clear()
    assert wh.handle(MemoryStore(), visit(NEWBIE, "[]@#"))["data"]["flags"] == 64 and not env


def test_nicknames() -> None:
    assert welcome.clean_corp("<@&1> [Space]  `Pirates`") == "&1 Space Pirates"
    assert welcome.guest_nick("Tricky [Old]", "Titans") == "Tricky [Titans]"
    long = welcome.guest_nick("A" * 40, "Nebulae Traders")
    assert long == "A" * 14 + " [Nebulae Traders]" and len(long) == 32
    assert welcome.untagged("Tricky [Titans]") == "Tricky" and welcome.untagged("Tricky") == "Tricky"


def test_going_back_removes_the_tag(env: list[Any]) -> None:
    i = press(f"wel:b:{NEWBIE}", NEWBIE, [GUEST])
    i["member"]["nick"] = "Tricky [Titans]"
    wh.handle(MemoryStore(), i)
    assert ("PATCH", f"/guilds/{GUILD}/members/{NEWBIE}", {"nick": "Tricky"}) in env


def test_something_else_pings_4h(env: list[Any]) -> None:
    r = wh.handle(MemoryStore(), press(f"wel:o:{NEWBIE}", NEWBIE))
    assert "How can we help" in json.dumps(r["data"])
    assert [c[2]["allowed_mentions"]["roles"] for c in env if c[0] == "POST"] == [[HELPER]]


def test_others_cant_press_the_newcomers_buttons(env: list[Any]) -> None:
    r = wh.handle(MemoryStore(), press(f"wel:v:{NEWBIE}", STRANGER))
    assert r["data"]["flags"] == 64 and not env


def test_red_star_roles_set_exactly_what_was_picked(env: list[Any]) -> None:
    assert welcome.drs_roles_after(CFG, ["70011", "99999"], ["DRS12", "DRS10"]) == ["99999", "70012", "70010"]
    r = wh.handle(MemoryStore(), press(f"wel:d:{NEWBIE}", NEWBIE, ["70011", "99999"], ["DRS12"]))
    assert "DRS12" in r["data"]["content"]
    assert env == [("PATCH", f"/guilds/{GUILD}/members/{NEWBIE}", {"roles": ["99999", "70012"]})]
    env.clear()
    wh.handle(MemoryStore(), press(f"wel:d:{NEWBIE}", OFFICER, [OFFICER_ROLE], []))  # officer clears them
    assert env[0][0] == "GET" and env[1][2] == {"roles": ["99999"]}


def test_every_answer_can_be_changed_and_going_back_drops_guest(env: list[Any]) -> None:
    for r in (
        wh.handle(MemoryStore(), visit(NEWBIE, "Titans")),
        wh.handle(MemoryStore(), press(f"wel:o:{NEWBIE}", NEWBIE)),
    ):
        assert r["data"]["components"][-1]["components"][0]["custom_id"] == f"wel:b:{NEWBIE}"
    member = welcome.member_welcome(CFG, NEWBIE, "ToT")
    assert member["components"][-1]["components"][0]["label"] == "Change my answer"
    env.clear()
    r = wh.handle(MemoryStore(), press(f"wel:b:{NEWBIE}", NEWBIE, [GUEST]))
    assert env == [("DELETE", f"/guilds/{GUILD}/members/{NEWBIE}/roles/{GUEST}", None)]
    assert r["data"]["components"][0]["components"][0]["custom_id"] == f"wel:m:{NEWBIE}"
    env.clear()
    wh.handle(MemoryStore(), press(f"wel:b:{NEWBIE}", NEWBIE, []))  # never a guest: nothing to remove
    assert env == []


def test_no_red_star_roles_choice_clears_them(env: list[Any]) -> None:
    (menu,) = welcome.drs_menu(CFG, NEWBIE)[0]["components"]
    assert menu["options"][0]["value"] == welcome.NONE and menu["min_values"] == 1
    assert len(menu["options"]) == 1 + len(CFG["drs_roles"]) == menu["max_values"] + 1
    r = wh.handle(MemoryStore(), press(f"wel:d:{NEWBIE}", NEWBIE, ["70011", "99999"], ["none", "DRS12"]))
    assert env == [("PATCH", f"/guilds/{GUILD}/members/{NEWBIE}", {"roles": ["99999"]})]
    assert "none" in r["data"]["content"]
