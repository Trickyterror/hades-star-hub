from __future__ import annotations

import copy
from typing import Any

import pytest

from hshub.models import PayloadError, iso, parse_red_star_event, parse_ts, parse_white_star_match

WS = {
    "Corporation1Name": "Eretria ",
    "Corporation1Id": "bdadb3cf8eff262b48dd6a7b5945b8192fbc67117ddb3eecf7912e402e975725",
    "Corporation2Name": "Red Star",
    "Corporation2Id": "779114322d677f05c7451cf2323327bd6ff62ec9513ba922e38578b0813f3bad",
    "Corporation1Score": 0,
    "Corporation2Score": 13,
    "DateEnded": "2026-11-20T10:01:39.9562624Z",
}
WS_KEY = "0123b128-bd00-4da2-84ba-19373002d8eb"


def test_all_fixture_events_parse(redstar_events: list[dict[str, Any]]) -> None:
    parsed = [parse_red_star_event(e) for e in redstar_events]
    assert {p.event_type for p in parsed} == {"RedStarStarted", "RedStarEnded"}
    assert {p.corporation.name for p in parsed} == {"Ƭιтαηѕ Ф тєʀʀσƦ", "Nebulae Traders", "three kitties"}
    ended = [p for p in parsed if not p.started]
    assert all(p.rs_event_points is not None for p in ended)


def test_seven_digit_fraction_timestamp() -> None:
    assert iso(parse_ts("2026-12-06T22:45:17.0365006Z")) == "2026-12-06T22:45:17.036500Z"
    assert iso(parse_ts("2026-12-06T22:45:17Z")) == "2026-12-06T22:45:17.000000Z"


@pytest.mark.parametrize("ts", ["2026-12-06 22:45:17Z", "2026-13-06T22:45:17Z", 123, "x" * 50, None])
def test_bad_timestamps_rejected(ts: Any) -> None:
    with pytest.raises(PayloadError):
        parse_ts(ts)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("StarSystemID",), "../etc"),
        (("StarLevel",), 99),
        (("StarLevel",), True),
        (("DarkRedStar",), "yes"),
        (("Corporation", "CorporationID"), "ABC"),
        (("Corporation", "CorporationName"), "x" * 65),
        (("Corporation", "CorporationName"), "\x00\x01"),
        (("EventType",), "WhiteStarEnded"),
    ],
)
def test_bad_red_star_fields_rejected(
    redstar_events: list[dict[str, Any]], path: tuple[str, ...], value: Any
) -> None:
    ev = copy.deepcopy(redstar_events[0])
    target = ev
    for k in path[:-1]:
        target = target[k]
    target[path[-1]] = value
    with pytest.raises(PayloadError):
        parse_red_star_event(ev)


def test_names_strip_control_chars(redstar_events: list[dict[str, Any]]) -> None:
    ev = copy.deepcopy(redstar_events[0])
    ev["PlayersWhoContributed"][0]["PlayerName"] = "Zawa\u0000jiri\n"
    assert parse_red_star_event(ev).players[0].name == "Zawajiri"


def test_white_star_match_parses() -> None:
    m = parse_white_star_match(WS_KEY, WS)
    assert m.corp1.name == "Eretria"
    assert (m.score1, m.score2) == (0, 13)


def test_white_star_bad_key_rejected() -> None:
    with pytest.raises(PayloadError):
        parse_white_star_match("../../secret", WS)
