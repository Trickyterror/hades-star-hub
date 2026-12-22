"""The weekly digest: when it posts, and what it says."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from hshub import digest

CID = "c" * 64
A, B = "a" * 64, "b" * 64


class Store:
    def quantum_star_states(self) -> list[dict[str, Any]]:
        return []

    def quantum_star_events(self, _n: int) -> list[dict[str, Any]]:
        return []

    def corp_runs(self, _cid: str, _n: int) -> list[dict[str, Any]]:
        run = {"ended_at": "2026-12-20T10:00:00Z", "players": [{"player_id": A, "name": "Aurora"}]}
        old = {"ended_at": "2026-12-01T10:00:00Z", "players": [{"player_id": B, "name": "Cygnus"}]}
        return [run, dict(run), old]

    def corp_members(self, _cid: str) -> list[dict[str, Any]]:
        return [
            {"player_id": A, "name": "Aurora", "total_runs": 2},
            {"player_id": B, "name": "Cygnus", "total_runs": 90},
        ]

    def corp_white_stars(self, _cid: str, _n: int) -> list[dict[str, Any]]:
        return [{"result": "win", "score": 18, "opponent_score": 6, "opponent_name": "Sample Corp B",
                 "ended_at": "2026-12-19T13:00:00Z"}]  # fmt: skip


def test_due_once_a_week_on_monday_from_the_hour() -> None:
    cfg = {"channel": "1", "weekday": 0, "hour": 16}
    monday = datetime(2026, 12, 21, 16, 5, tzinfo=UTC)
    assert digest.due(cfg, {}, monday)
    assert not digest.due(cfg, {}, monday.replace(hour=15))
    assert not digest.due(cfg, {"week": digest.week_id(monday)}, monday)
    assert not digest.due(cfg, {}, datetime(2026, 12, 22, 17, tzinfo=UTC))  # Tuesday


def test_build_sums_up_the_week() -> None:
    e = digest.build(Store(), [(CID, "Sample Corp A")], datetime(2026, 12, 21, 16, tzinfo=UTC))
    corp = e["fields"][0]["value"]
    assert "**2** Red Stars run by **1** members" in corp
    assert "White Star win **18–6** vs Sample Corp B" in corp
    top = next(f for f in e["fields"] if f["name"] == "🔴 Top Red Star runners")["value"]
    assert top == "🥇 Aurora · **2**"
    new = next(f for f in e["fields"] if f["name"].startswith("🛸"))
    assert new["value"] == "Aurora"


def test_no_ice_planet_booster_ranking() -> None:
    e = digest.build(Store(), [(CID, "Sample Corp A")], datetime(2026, 12, 21, 16, tzinfo=UTC))
    assert not any("booster" in f["name"].lower() for f in e["fields"])


def test_monthly_digest_on_the_first_covers_last_month() -> None:
    cfg = {"channel": "1", "day": 1, "hour": 16}
    first = datetime(2027, 1, 1, 16, 5, tzinfo=UTC)
    assert digest.month_due(cfg, {}, first)
    assert not digest.month_due(cfg, {"month": "2027-01"}, first)
    assert not digest.month_due(cfg, {}, first.replace(day=2))
    since, until = digest.last_month(first)
    assert (since, until) == (datetime(2026, 12, 1, tzinfo=UTC), datetime(2027, 1, 1, tzinfo=UTC))
    top3 = [{"name": "Aurora", "points": 1009792, "corporation_name": "Sample Corp A"}]
    corps = [{"corporation_id": CID, "points": 7323330, "place": 13}]
    rse = [{"event": "2026-12-05", "season": 58, "corps": corps, "top_players": top3}]
    e = digest.build(Store(), [(CID, "Sample Corp A")], until, "", since, rse)
    assert e["title"] == "🗓️ Titans monthly digest · December 2026"
    corp = e["fields"][0]["value"]
    assert "White Stars: **1** won · **0** lost" in corp
    assert "Red Star Event season 58: **7.3M** points · **#13** on the leaderboard" in corp
    top = next(f for f in e["fields"] if f["name"] == "🏅 Season 58 top point getters")["value"]
    assert top == "🥇 Aurora · **1,009,792** · Sample Corp A"
