from __future__ import annotations

import json
import urllib.parse
import uuid
from typing import Any

from hshub.store import MemoryStore
from hshub.whitestar import STATE_KEY, poll

BUCKET = "hades-star-public-test"
C1 = "a" * 64
C2 = "b" * 64


class FakeBucket:
    def __init__(self) -> None:
        self.objects: dict[str, tuple[str, bytes]] = {}
        self.fail: set[str] = set()
        self.fetched: list[str] = []
        self.page_size = 3

    def add(self, updated: str, s1: int = 1, s2: int = 0, body: bytes | None = None) -> str:
        name = str(uuid.uuid4())
        payload = (
            body
            or json.dumps(
                {
                    "Corporation1Name": "One",
                    "Corporation1Id": C1,
                    "Corporation2Name": "Two",
                    "Corporation2Id": C2,
                    "Corporation1Score": s1,
                    "Corporation2Score": s2,
                    "DateEnded": updated.replace("+00:00", "Z"),
                }
            ).encode()
        )
        self.objects[name] = (updated, payload)
        return name

    def __call__(self, url: str) -> tuple[int, bytes]:
        parts = urllib.parse.urlsplit(url)
        if parts.path.startswith("/storage/v1/"):
            q = dict(urllib.parse.parse_qsl(parts.query))
            names = sorted(self.objects)
            start = int(q.get("pageToken", 0))
            page = names[start : start + self.page_size]
            out: dict[str, Any] = {
                "items": [
                    {"name": n, "updated": self.objects[n][0], "size": str(len(self.objects[n][1]))}
                    for n in page
                ]
            }
            if start + self.page_size < len(names):
                out["nextPageToken"] = str(start + self.page_size)
            return 200, json.dumps(out).encode()
        name = urllib.parse.unquote(parts.path.rsplit("/", 1)[1])
        self.fetched.append(name)
        if name in self.fail:
            return 503, b""
        return (200, self.objects[name][1]) if name in self.objects else (404, b"")


def test_imports_all_across_pages_and_sets_watermark() -> None:
    b, st = FakeBucket(), MemoryStore()
    for d in range(1, 8):
        b.add(f"2026-12-0{d}T10:00:00.000+00:00", s1=d)
    stats = poll(st, BUCKET, b)
    assert stats["stored"] == 7 and stats["failed"] == 0
    assert st.get_state(STATE_KEY) == "2026-12-07T10:00:00+00:00"
    assert st.get_corp(C1)["white_star_record"]["win"] == 7


def test_second_run_only_fetches_recent() -> None:
    b, st = FakeBucket(), MemoryStore()
    old = b.add("2026-12-01T10:00:00.000+00:00")
    b.add("2026-12-05T10:00:00.000+00:00")
    poll(st, BUCKET, b)
    b.fetched.clear()
    new = b.add("2026-12-06T10:00:00.000+00:00", s1=0, s2=0)
    stats = poll(st, BUCKET, b)
    assert new in b.fetched and old not in b.fetched
    assert stats["stored"] == 1 and stats["duplicate"] == 1  # overlap window re-checks, no double count
    assert st.get_corp(C1)["white_star_record"] == {"win": 2, "loss": 0, "draw": 1}


def test_failure_stops_in_order_and_resumes() -> None:
    b, st = FakeBucket(), MemoryStore()
    b.add("2026-12-01T10:00:00.000+00:00")
    bad = b.add("2026-12-02T10:00:00.000+00:00")
    b.add("2026-12-03T10:00:00.000+00:00")
    b.fail.add(bad)
    stats = poll(st, BUCKET, b, workers=1)
    assert stats["failed"] == 1 and stats["stored"] == 1
    assert st.get_state(STATE_KEY) == "2026-12-01T10:00:00+00:00"
    b.fail.clear()
    stats = poll(st, BUCKET, b, workers=1)
    assert stats["stored"] == 2 and st.get_corp(C1)["white_star_record"]["win"] == 3


def test_invalid_and_oversized_objects_skipped() -> None:
    b, st = FakeBucket(), MemoryStore()
    b.add("2026-12-01T10:00:00.000+00:00", body=b'{"Corporation1Id": "nope"}')
    b.add("2026-12-02T10:00:00.000+00:00", body=b"x" * 20_000)
    b.objects["not-a-uuid"] = ("2026-12-03T10:00:00.000+00:00", b"{}")
    stats = poll(st, BUCKET, b)
    assert stats == {"listed_new": 1, "stored": 0, "duplicate": 0, "invalid": 1, "failed": 0}


def test_incomplete_listing_raises_and_keeps_watermark(monkeypatch: Any) -> None:
    import pytest

    from hshub import whitestar

    b, st = FakeBucket(), MemoryStore()
    for d in range(1, 8):
        b.add(f"2026-12-0{d}T10:00:00.000+00:00")
    st.set_state(STATE_KEY, "2026-11-30T00:00:00+00:00")
    clock = iter(range(0, 10_000, 100))  # each monotonic() call advances 100s
    monkeypatch.setattr(whitestar.time, "monotonic", lambda: float(next(clock)))
    with pytest.raises(whitestar.ListingIncompleteError):
        poll(st, BUCKET, b, deadline_s=240)
    assert st.get_state(STATE_KEY) == "2026-11-30T00:00:00+00:00"
    assert st.matches == {}


def test_forbidden_object_skipped_not_blocking() -> None:
    b, st = FakeBucket(), MemoryStore()
    b.add("2026-12-01T10:00:00.000+00:00")
    gone = b.add("2026-12-02T10:00:00.000+00:00")
    b.add("2026-12-03T10:00:00.000+00:00")
    original = b.__call__

    def fetch(url: str) -> tuple[int, bytes]:
        return (403, b"") if url.endswith(gone) else original(url)

    stats = poll(st, BUCKET, fetch, workers=1)
    assert stats["stored"] == 2 and stats["invalid"] == 1 and stats["failed"] == 0
    assert st.get_state(STATE_KEY) == "2026-12-03T10:00:00+00:00"
