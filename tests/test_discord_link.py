"""/link, /unlink, /me, /stats and the officers' Approve/Reject buttons."""

from __future__ import annotations

from typing import Any

import pytest

from hshub import discord
from hshub.handlers import interactions
from hshub.handlers.api import route
from hshub.handlers.interactions import dispatch, press_link_button, suggest_players
from test_store_contract import AFBOMBERS, KITTIES, MENEMYR, TITANS, ingest

GUILD, OFFICER_ROLE, OTHER_ROLE = "1215955043170258954", "111111111111111111", "222222222222222222"
ALICE, BOB, OFFICER = "300000000000000001", "300000000000000002", "300000000000000009"


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    monkeypatch.setenv("DISCORD_GUILD_ID", GUILD)
    monkeypatch.setenv("OFFICER_ROLE_IDS", f"{OFFICER_ROLE},333333333333333333")
    monkeypatch.setenv("FEATURED_CORP_IDS", f"{TITANS},{KITTIES}")
    monkeypatch.setattr(interactions, "_members", (0.0, []))
    posted: list[dict[str, Any]] = []
    monkeypatch.setattr(interactions, "post_approval_request", lambda p: posted.append(p) or True)
    return posted


def who(uid: str, *roles: str, guild: str = GUILD, name: str = "Al") -> dict[str, Any]:
    return {"guild_id": guild, "member": {"user": {"id": uid, "username": name}, "roles": list(roles)}}


def run(store: Any, name: str, opts: dict[str, Any], uid: str, *roles: str, **kw: Any) -> dict[str, Any]:
    return dispatch(name, opts, store, "https://site", {**who(uid, *roles, **kw), "data": {"resolved": {}}})


def press(store: Any, custom_id: str, uid: str, *roles: str) -> dict[str, Any]:
    return press_link_button(store, {**who(uid, *roles), "data": {"custom_id": custom_id}})


def text(reply: dict[str, Any]) -> str:
    return str(reply["data"]["content"])


def test_request_approve_and_use(store: Any, redstar_events: list[dict[str, Any]], _env: list[Any]) -> None:
    ingest(store, redstar_events)
    reply = run(store, "link", {"player": MENEMYR}, ALICE)
    assert "waiting for an officer" in text(reply) and reply["data"]["flags"] == discord.EPHEMERAL
    [msg] = _env
    assert f"<@{ALICE}>" in msg["content"] and "Menemyr" in msg["content"]
    assert msg["allowed_mentions"] == {"parse": []}  # nobody gets pinged
    approve = msg["components"][0]["components"][0]["custom_id"]
    assert approve == f"lk:a:{ALICE}:{MENEMYR}"

    assert "haven't linked" in text(run(store, "me", {}, ALICE))  # still pending
    assert "Only officers" in text(press(store, approve, BOB, OTHER_ROLE))
    done = press(store, approve, OFFICER, OFFICER_ROLE)
    assert done["type"] == discord.UPDATE_MESSAGE and done["data"]["components"] == []
    assert "Approved by" in text(done)
    assert "Menemyr" in text(run(store, "me", {}, ALICE))
    assert "Menemyr" in text(run(store, "stats", {"member": ALICE}, BOB))
    assert "already handled" in text(press(store, approve, OFFICER, OFFICER_ROLE))  # a second press


def test_reject(store: Any, redstar_events: list[dict[str, Any]], _env: list[Any]) -> None:
    ingest(store, redstar_events)
    run(store, "link", {"player": MENEMYR}, ALICE)
    reject = _env[0]["components"][0]["components"][1]["custom_id"]
    assert "rejected" in text(press(store, reject, OFFICER, OFFICER_ROLE))
    assert store.player_links(ALICE) == []


def test_one_member_per_player(store: Any, redstar_events: list[dict[str, Any]], _env: list[Any]) -> None:
    ingest(store, redstar_events)
    run(store, "link", {"player": MENEMYR}, ALICE)
    run(store, "link", {"player": MENEMYR}, BOB)
    assert "Approved" in text(press(store, f"lk:a:{ALICE}:{MENEMYR}", OFFICER, OFFICER_ROLE))
    assert "already linked" in text(press(store, f"lk:a:{BOB}:{MENEMYR}", OFFICER, OFFICER_ROLE))
    assert "already linked to another member" in text(run(store, "link", {"player": MENEMYR}, BOB))


def test_alts(store: Any, redstar_events: list[dict[str, Any]], _env: list[Any]) -> None:
    ingest(store, redstar_events)
    run(store, "link", {"player": MENEMYR}, ALICE)
    assert "Approved" in text(press(store, f"lk:a:{ALICE}:{MENEMYR}", OFFICER, OFFICER_ROLE))
    run(store, "link", {"player": AFBOMBERS}, ALICE)  # a second account
    assert "Already linked: **Menemyr** (this would be an alt)" in _env[-1]["content"]
    assert "Approved" in text(press(store, f"lk:a:{ALICE}:{AFBOMBERS}", OFFICER, OFFICER_ROLE))
    links = store.player_links(ALICE)
    assert [(v["player_id"], v["primary"]) for v in links] == [(MENEMYR, True), (AFBOMBERS, False)]
    me = text(run(store, "me", {}, ALICE))
    assert me.startswith("**Menemyr**") and "Alts: **Afbombers**" in me  # primary first
    # an officer makes the alt the primary
    run(store, "link", {"player": AFBOMBERS, "member": ALICE}, OFFICER, OFFICER_ROLE)
    store.set_link(ALICE, "Al", AFBOMBERS, "Afbombers", OFFICER, "2026-12-13T00:00:00Z", primary=True)
    assert [v["player_id"] for v in store.player_links(ALICE) if v["primary"]] == [AFBOMBERS]
    assert "link was removed" in text(run(store, "unlink", {"player": MENEMYR}, ALICE))
    assert [v["player_id"] for v in store.player_links(ALICE)] == [AFBOMBERS]
    assert store.player_link_holder(MENEMYR) is None


def test_requesting_an_approved_link_again_changes_nothing(
    store: Any, redstar_events: list[dict[str, Any]]
) -> None:
    ingest(store, redstar_events)
    store.set_link(ALICE, "Al", MENEMYR, "Menemyr", OFFICER, "2026-12-13T00:00:00Z")
    store.request_link(ALICE, "Al", MENEMYR, "Menemyr", "2026-12-13T01:00:00Z")
    [link] = store.player_links(ALICE)
    assert (link["status"], link["primary"]) == ("approved", True)


def test_officers_link_and_unlink_others(
    store: Any, redstar_events: list[dict[str, Any]], _env: list[Any]
) -> None:
    ingest(store, redstar_events)
    assert "Only officers" in text(run(store, "link", {"player": MENEMYR, "member": BOB}, ALICE, OTHER_ROLE))
    assert "Linked" in text(run(store, "link", {"player": MENEMYR, "member": BOB}, OFFICER, OFFICER_ROLE))
    assert _env == []  # no approval needed
    assert [v["status"] for v in store.player_links(BOB)] == ["approved"]
    assert "Only officers" in text(run(store, "unlink", {"member": BOB}, ALICE))
    assert "removed" in text(run(store, "unlink", {"member": BOB}, OFFICER, OFFICER_ROLE))
    assert "no link" in text(run(store, "unlink", {}, BOB))


def test_only_in_our_server(store: Any, redstar_events: list[dict[str, Any]], _env: list[Any]) -> None:
    ingest(store, redstar_events)
    assert "corp's Discord server" in text(run(store, "link", {"player": MENEMYR}, ALICE, guild="999"))
    assert "isn't recognised" in text(
        press_link_button(
            store,
            {**who(OFFICER, OFFICER_ROLE, guild="999"), "data": {"custom_id": f"lk:a:{ALICE}:{MENEMYR}"}},
        )
    )
    assert "isn't recognised" in text(press(store, "lk:a:not-a-user:xyz", OFFICER, OFFICER_ROLE))


def test_unknown_player_and_typed_name(
    store: Any, redstar_events: list[dict[str, Any]], _env: list[Any]
) -> None:
    ingest(store, redstar_events)
    assert "couldn't find" in text(run(store, "link", {"player": "nobody at all"}, ALICE))
    assert "waiting" in text(run(store, "link", {"player": "menemyr"}, ALICE))  # an exact name works too


def test_suggestions_are_our_members(store: Any, redstar_events: list[dict[str, Any]]) -> None:
    ingest(store, redstar_events)
    res = suggest_players(store, {"data": {"options": [{"name": "player", "value": "afb", "focused": True}]}})
    assert res["type"] == discord.AUTOCOMPLETE_RESULT
    assert res["data"]["choices"][0] == {"name": "Afbombers · three kitties", "value": AFBOMBERS}
    every = suggest_players(store, {"data": {"options": [{"name": "player", "value": "", "focused": True}]}})
    assert 0 < len(every["data"]["choices"]) <= 25


def test_members_tab_shows_only_whether_linked(
    store: Any, redstar_events: list[dict[str, Any]], _env: list[Any]
) -> None:
    ingest(store, redstar_events)
    run(store, "link", {"player": MENEMYR, "member": BOB}, OFFICER, OFFICER_ROLE)
    _, body = route("/api/members", {}, store)
    by_id = {p["player_id"]: p for p in body["players"]}
    assert by_id[MENEMYR]["discord_linked"] is True and by_id[AFBOMBERS]["discord_linked"] is False
    assert BOB not in str(body)  # Discord ids never reach the website


def test_same_name_accounts_are_told_apart() -> None:
    from hshub.handlers.interactions import player_label
    from hshub.store import MemoryStore

    store = MemoryStore()
    main = {"player_id": "a" * 64, "name": "Ironhead", "corporation_name": "Sample Corp A", "total_runs": 96}
    alt = {"player_id": "b" * 64, "name": "Ironhead", "corporation_name": "Sample Corp A", "total_runs": 58}
    other = {"player_id": "c" * 64, "name": "Grey", "corporation_name": "Sample Corp A", "total_runs": 3}
    store.set_link("1" * 18, "someone", main["player_id"], "Ironhead", "2" * 18, "2026-12-22T01:00:00Z")
    everyone = [main, alt, other]
    assert player_label(store, main, everyone) == "Ironhead · Sample Corp A · 96 Red Stars · linked"
    assert player_label(store, alt, everyone) == "Ironhead · Sample Corp A · 58 Red Stars"
    assert player_label(store, other, everyone) == "Grey · Sample Corp A"
