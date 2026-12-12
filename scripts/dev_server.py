"""Local preview: serves web/ and the real API router over an in-memory store seeded
with the test fixtures. No AWS needed.  Run:  python scripts/dev_server.py  (port 8000)
"""

from __future__ import annotations

import json
import sys
import urllib.parse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from hshub.handlers.api import route  # noqa: E402
from hshub.models import iso, parse_live_feed, parse_red_star_event, parse_white_star_match  # noqa: E402
from hshub.store import MemoryStore  # noqa: E402

STORE = MemoryStore()
for raw in json.loads((ROOT / "tests/fixtures/redstar_events.json").read_text("utf-8")):
    STORE.record_red_star_event(parse_red_star_event(raw))
TITANS = "61696db57416971a365d3034c85eb5815c9ff04c0fbe5fa4be99689883df54af"
for i, (opp, s1, s2) in enumerate([("Eretria", 31, 12), ("Red Star", 8, 8), ("Nova Fleet", 5, 40)]):
    STORE.record_white_star_match(
        parse_white_star_match(
            f"0000000{i}-0000-4000-8000-000000000000",
            {
                "Corporation1Name": "Ƭιтαηѕ Ф тєʀʀσƦ",
                "Corporation1Id": TITANS,
                "Corporation2Name": opp,
                "Corporation2Id": f"{i + 1}" * 64,
                "Corporation1Score": s1,
                "Corporation2Score": s2,
                "DateEnded": f"2026-12-0{i + 1}T10:00:00Z",
            },
        )
    )


_feed, _ = parse_live_feed(json.loads((ROOT / "tests/fixtures/whitestar_live.json").read_text("utf-8")))
for _m in _feed.matches:
    STORE.record_live_white_star(_m, iso(_feed.updated))


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a: object, **kw: object) -> None:
        super().__init__(*a, directory=str(ROOT / "web"), **kw)  # type: ignore[arg-type]

    def do_GET(self) -> None:
        parts = urllib.parse.urlsplit(self.path)
        if not parts.path.startswith("/api/"):
            return super().do_GET()
        status, body = route(parts.path, dict(urllib.parse.parse_qsl(parts.query)), STORE)
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
        return None


import os  # noqa: E402

from hshub.models import parse_webhook_white_star  # noqa: E402

for _k in ("ws_started", "ws_ended"):
    STORE.record_webhook_white_star(
        parse_webhook_white_star(
            json.loads((ROOT / "tests/fixtures/channel_events.json").read_text("utf-8"))[_k]
        )
    )

os.environ.setdefault(
    "FEATURED_CORP_IDS",
    ",".join(
        [
            "61696db57416971a365d3034c85eb5815c9ff04c0fbe5fa4be99689883df54af",
            "04ae72b5736fbdc80a2fe9e4c2baaad3258a1e0ef0acc8122295fb64d6b3d292",
            "bf2f9c50afbe2077dd734f484504f5167ee53a4c7f5315b9ab1cb0ee5620a39f",
            "aaacc8b26e6209bf7a83cf7f4c3e88b0b942eb94b54ed741a0a52820e01ff121",
        ]
    ),
)

if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    print(f"http://localhost:{port}")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
