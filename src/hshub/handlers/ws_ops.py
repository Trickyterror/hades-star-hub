"""Sends the White Star match threads' queued work every minute (see hshub/ws_ops.py):
opening the thread with its role and key modules, following the match, the nova highlights,
and taking the role back a day later. Each op is retried if Discord refuses it.
"""

from __future__ import annotations

import json
import os
import time
import urllib.parse
from datetime import UTC, datetime, timedelta
from typing import Any

from .. import (
    control,
    corp_names,
    digest,
    iceboost,
    lore,
    qs_alerts,
    quantum,
    runtime,
    scoreboard,
    welcome,
    ws_match,
    ws_ops,
)
from ..whitestar import SHIPS_PREFIX, TRANSPORTS_KEY
from . import welcome as welcome_handler
from .api import featured_ids
from .ws_signups import Rest

TSL_TECH_URL = "https://api.tsl.rocks/tech"
MAX_ATTEMPTS = 10
NO_MENTIONS: dict[str, Any] = {"parse": []}


def fetch_tech() -> list[dict[str, Any]]:
    """Members' module levels from tsl.rocks (token in Secrets Manager); [] if unavailable."""
    token = runtime.secret("TSL_TOKEN_SECRET_ARN")
    if token is None:
        return []
    status, _h, body = runtime.http_request(
        f"{TSL_TECH_URL}?token={urllib.parse.quote(token)}", timeout=15.0, max_bytes=5_000_000
    )
    if status != 200:
        runtime.log_event("tsl_tech_failed", status=status)
        return []
    data = json.loads(body)
    return [t for t in data if isinstance(t, dict)] if isinstance(data, list) else []


class Sender:
    def __init__(self, store: Any, rest: Rest, guild: str, tech: Any = fetch_tech) -> None:
        self.store, self.rest, self.guild, self.tech = store, rest, guild, tech

    def state(self, wid: str) -> dict[str, Any] | None:
        state: dict[str, Any] | None = self.store.ws_boards(ws_ops.STATE_PREFIX + wid)
        return state

    def save(self, state: dict[str, Any]) -> None:
        self.store.ws_save_boards(ws_ops.STATE_PREFIX + state["white_star_id"], state)

    def post(
        self, channel: str, content: str = "", mentions: dict[str, Any] | None = None, **extra: Any
    ) -> bool:
        payload = {"content": content, "allowed_mentions": mentions or NO_MENTIONS, **extra}
        status, body = self.rest.call("POST", f"/channels/{channel}/messages", payload)
        if status >= 300:
            runtime.log_event("ws_ops_post_failed", status=status, error=json.dumps(body)[:500])
        return status < 300

    def start(self, state: dict[str, Any]) -> bool:
        """Thread, then roles, then the welcome: each step once, so a retry picks up where it stopped."""
        if not state.get("thread"):
            number = self.store.count_white_stars_started(state["corporation_id"], state["started_at"])
            status, body = self.rest.call(
                "POST",
                f"/channels/{state['channel']}/threads",
                {"name": ws_ops.thread_name(number, state), "type": 11, "auto_archive_duration": 10080},
            )
            if status >= 300 or "id" not in body:
                runtime.log_event("ws_ops_thread_failed", status=status, error=json.dumps(body)[:500])
                return False
            state["thread"], state["number"] = str(body["id"]), number
            self.save(state)
        links = {p["player_id"]: self.store.player_link_holder(p["player_id"]) for p in state["players"]}
        if not state.get("roles_done"):
            given = []
            for uid in dict.fromkeys(u for u in links.values() if u):
                status, body = self.rest.call(
                    "PUT", f"/guilds/{self.guild}/members/{uid}/roles/{state['role']}"
                )
                if status < 300:
                    given.append(uid)
                else:
                    runtime.log_event("ws_ops_role_failed", status=status, error=json.dumps(body)[:300])
            state["role_members"], state["roles_done"] = given, True
            self.save(state)
        if not state.get("welcomed"):
            thread = state["thread"]
            ours = self.store.corp_white_stars(state["corporation_id"], 300)
            oid = state.get("opponent_id") or ""
            theirs = self.store.corp_white_stars(oid, 300) if oid else []
            text = "\n".join([ws_ops.welcome(state), "", *ws_ops.opponent_lines(state, theirs, ours)])
            if not self.post(thread, text, {"parse": [], "roles": [state["role"]]}):
                return False
            _text, missing = self.modules_text(state, links)  # who hasn't entered their tech
            status, body = self.rest.call(
                "POST",
                f"/channels/{thread}/messages",
                {"embeds": [self.roster_embed(state)], "allowed_mentions": NO_MENTIONS},
            )
            if status < 300 and "id" in body:
                state["modules_msg"] = str(body["id"])  # kept, so the post can be updated
            if missing:
                self.post(
                    thread,
                    " ".join(f"<@{u}>" for u in missing)
                    + " please enter your tech with the tsl bot so we can plan around your ships. Thanks!",
                    {"parse": [], "users": missing[:100]},
                )
            unlinked = [p["name"] for p in state["players"] if not links.get(p["player_id"])]
            if unlinked:
                self.post(
                    thread,
                    f"Not linked to Discord yet: {', '.join(unlinked)}. "
                    "Use `/link` to get the role and pings.",
                )
            state["welcomed"] = True
            self.save(state)
        return True

    def modules_text(self, state: dict[str, Any], links: dict[str, str | None]) -> tuple[str, list[str]]:
        transports = {
            **ws_ops.transport_levels(self.store.white_star_activity(5000)),
            **(self.store.ws_boards(TRANSPORTS_KEY) or {}),  # from the live file: fullest
        }
        return ws_ops.tech_lines(state, links, self.tech(), transports, self.icons())

    def icons(self) -> dict[str, str]:
        """The server's module emoji (fetched once per run)."""
        if not hasattr(self, "_icons"):
            status, body = self.rest.call("GET", f"/guilds/{self.guild}/emojis")
            self._icons = ws_ops.emoji_icons(body if status < 300 and isinstance(body, list) else [])
        return self._icons

    @staticmethod
    def roster_embed(state: dict[str, Any]) -> dict[str, Any]:
        """The team's roster: names only."""
        names = "\n".join(f"• **{p['name']}**" for p in state["players"])
        return {"title": f"Roster ({len(state['players'])})", "description": names[:4000], "color": 0xD62830}

    def modules_embed(self, text: str) -> dict[str, Any]:
        return {"title": "Key modules", "description": text[:4000],
                "footer": {"text": ws_ops.module_key(self.icons())}, "color": 0xD62830}  # fmt: skip

    def check_ships(self, state: dict[str, Any]) -> bool:
        """When the prep ends: if anyone is missing a battleship or support ship, say so and
        ping them. Silent when everyone has both, or the live feed hasn't shown the match."""
        if state["status"] != "running":
            return True
        if not state.get("thread"):
            return False  # the thread isn't open yet
        board = self.store.ws_boards(SHIPS_PREFIX + state["corporation_id"]) or {}
        found = ws_ops.missing_ships(state, board.get("matches") or [])
        if found is None:
            runtime.log_event("ws_ships_unknown", wid=state["white_star_id"][:8])
            return True
        rows, bs, sup = found
        if not rows:
            return True
        links = {p["player_id"]: self.store.player_link_holder(p["player_id"]) for p in state["players"]}
        users = [u for r in rows if (u := links.get(r["player"]["player_id"]))]
        text = ws_ops.ships_text(rows, bs, sup, len(state["players"]), links)
        return self.post(state["thread"], text, {"parse": [], "users": users[:100]})

    def refresh_modules(self, state: dict[str, Any]) -> bool:
        """Turn the thread's old key modules post into the roster."""
        msg = state.get("modules_msg")
        if not msg or not state.get("thread"):
            return True
        status, _body = self.rest.call(
            "PATCH", f"/channels/{state['thread']}/messages/{msg}", {"embeds": [self.roster_embed(state)]}
        )
        return status < 300 or status == 404

    def run(self, op: dict[str, Any]) -> bool:
        """Do one op. True when done (or nothing to do); False to try again later."""
        state = self.state(op["data"]["wid"])
        if state is None:
            return True
        kind = op["kind"]
        if kind == "start":
            return self.start(state)
        if kind == "modules":
            return self.refresh_modules(state)
        if kind == "unrole":
            for uid in state.get("role_members", []):
                self.rest.call("DELETE", f"/guilds/{self.guild}/members/{uid}/roles/{state['role']}")
            state["role_members"] = []
            self.save(state)
            return True
        if not state.get("thread"):
            return False  # the thread isn't open yet
        if kind == "ships":
            return self.check_ships(state)
        if kind == "say":
            if op["data"].get("only_running") and state["status"] != "running":
                return True
            if op["data"].get("ping"):  # the team's role
                text = f"<@&{state['role']}> {op['data']['text']}"
                return self.post(state["thread"], text, {"parse": [], "roles": [state["role"]]})
            text = op["data"]["text"]
            if op["data"].get("credit"):  # name the transport that delivered, when there is one
                try:
                    wid, cid = state["white_star_id"], state["corporation_id"]
                    posts = [
                        e
                        for e in self.store.white_star_activity(3000)
                        if e.get("white_star_id") == wid and e["corporation_id"] == cid
                    ]
                    text = ws_ops.credit_text(op["data"]["credit"], ws_match.relic_credits(posts)) or text
                except Exception:
                    runtime.log.exception("relic credit lookup failed")
            return self.post(state["thread"], text)
        if kind == "nova":
            return self.nova(state)
        return True

    def nova(self, state: dict[str, Any]) -> bool:
        """The closing post (result, record against them, the team's run, top courier, the
        match page), then archive the thread. Read-only parts failing never block the post."""
        wid, cid = state["white_star_id"], state["corporation_id"]
        head, courier, url = None, None, None
        try:
            match = self.store.channel_white_star(wid, cid)
            history = self.store.corp_white_stars(cid, 1000)
            head = ws_ops.result_lines(state, match, history)
            posts = [
                e
                for e in self.store.white_star_activity(5000)
                if e.get("white_star_id") == wid and e["corporation_id"] == cid
            ]
            totals: dict[str, dict[str, Any]] = {}
            for c in ws_match.relic_credits(posts):
                if c["player"]:
                    t = totals.setdefault(
                        c["player"]["player_id"], {"name": c["player"]["name"], "relics": 0, "points": 0}
                    )
                    t["relics"] += c["relics"]
                    t["points"] += c["points"]
            if totals:
                courier = max(totals.values(), key=lambda t: (t["points"], t["relics"]))
            site = os.environ.get("SITE_URL", "").rstrip("/")
            url = f"{site}/#/whitestar/{wid}/{cid}" if site.startswith("https://") else None
        except Exception:
            runtime.log.exception("closing post details unavailable")
        if not state.get("closed"):
            if not self.post(state["thread"], ws_ops.highlights(state, head, courier, url)):
                return False
            state["closed"] = True
            self.save(state)
        status, body = self.rest.call("PATCH", f"/channels/{state['thread']}", {"archived": True})
        if status >= 300:
            runtime.log_event("ws_ops_archive_failed", status=status, error=json.dumps(body)[:300])
        return True


def run_digest(store: Any, rest: Rest, cfg: dict[str, Any], now: datetime) -> int:
    """Post the weekly digest once, when it's due."""
    last = store.ws_boards(digest.KEY) or {}
    if not digest.due(cfg, last, now):
        return 0
    store.ws_save_boards(
        digest.KEY, {"week": digest.week_id(now), "at": now.isoformat()}
    )  # once, even on error
    shown = corp_names.display_names()
    corps = [(cid, shown.get(cid) or cid[:8]) for cid in featured_ids()]
    e = digest.build(store, corps, now, os.environ.get("SITE_URL", "").rstrip("/"))
    status, body = rest.call(
        "POST", f"/channels/{cfg['channel']}/messages", {"embeds": [e], "allowed_mentions": {"parse": []}}
    )
    if status >= 300:
        runtime.log_event("digest_failed", status=status, error=json.dumps(body)[:300])
        return 0
    runtime.log_event("digest_posted", week=digest.week_id(now))
    return 1


def keep_post(store: Any, rest: Rest, key: str, channel: str, body: dict[str, Any]) -> int:
    """One post that stays up: post it once, then edit it whenever what it shows changes (and
    post it again if it was deleted). store.ws_boards(key) keeps its id and what it shows."""
    data = store.ws_boards(key) or {}
    shown = iceboost.shown_hash(body)
    if data.get("msg") and shown == data.get("shown"):
        return 0
    if data.get("msg"):
        status, _b = rest.call("PATCH", f"/channels/{channel}/messages/{data['msg']}", body)
        if status < 300:
            store.ws_save_boards(key, {**data, "shown": shown})
            return 1
        if status != 404:
            return 0
    status, b = rest.call(
        "POST", f"/channels/{channel}/messages", {**body, "allowed_mentions": {"parse": []}}
    )
    if status < 300 and "id" in b:
        store.ws_save_boards(key, {"msg": str(b["id"]), "shown": shown})
        return 1
    runtime.log_event("keep_post_failed", key=key, status=status, error=json.dumps(b)[:200])
    return 0


def run_lore(store: Any, rest: Rest, now: datetime) -> int:
    """Read the History and Charter channels every few hours and save their posts for the site."""
    done = 0
    for page, channel in lore.config().items():
        key = lore.KEY + page
        if not lore.due(store.ws_boards(key), now):
            continue
        messages: list[dict[str, Any]] = []
        before, status = "", 0
        while len(messages) < lore.MAX_POSTS:
            status, batch = rest.call("GET", f"/channels/{channel}/messages?limit=100{before}", None)
            if status >= 300 or not isinstance(batch, list):
                runtime.log_event("lore_read_failed", page=page, status=status)
                break
            messages += batch
            if len(batch) < 100:
                break
            before = f"&before={batch[-1]['id']}"
        if status < 300:
            store.ws_save_boards(key, {"at": now.isoformat(), "posts": lore.posts_of(page, messages[::-1])})
            done += 1
    return done


def run_scoreboard(store: Any, rest: Rest, cfg: dict[str, Any], now: datetime) -> int:
    """Keep the live White Star scoreboard post current."""
    body = scoreboard.build(store, cfg, now)
    return keep_post(store, rest, f"{scoreboard.KEY}{cfg['corp']}:{cfg['team']}", cfg["channel"], body)


def run_iceboost(store: Any, rest: Rest, cfg: dict[str, Any], now: datetime) -> int:
    """Keep the ice planet boost post current: post it once, then edit it when what it shows
    changes. Returns 1 when the post was posted or edited."""
    data, _v, body = iceboost.build(store, cfg, now)
    shown = iceboost.shown_hash(body)
    posted = 0
    msg = data.get("msg")
    if msg and shown != data.get("shown"):
        status, _b = rest.call("PATCH", f"/channels/{cfg['channel']}/messages/{msg}", body)
        if status == 404:  # deleted: post it again
            msg = None
        elif status < 300:
            data["shown"], posted = shown, 1
    if not msg:
        status, b = rest.call(
            "POST", f"/channels/{cfg['channel']}/messages", {**body, "allowed_mentions": {"parse": []}}
        )
        if status < 300 and "id" in b:
            data.update(msg=str(b["id"]), shown=shown)
            posted = 1
        else:
            runtime.log_event("ice_boost_post_failed", status=status, error=json.dumps(b)[:200])
    store.ws_save_boards(iceboost.KEY + cfg["corp"], data)
    return posted


MONTH_KEY = "digest_month"


def run_monthly_digest(store: Any, rest: Rest, cfg: dict[str, Any], now: datetime) -> int:
    """Post last month's highlights once, on the configured day."""
    from .api import red_stars

    last = store.ws_boards(MONTH_KEY) or {}
    if not digest.month_due(cfg, last, now):
        return 0
    store.ws_save_boards(MONTH_KEY, {"month": digest.month_id(now), "at": now.isoformat()})  # once
    since, until = digest.last_month(now)
    shown = corp_names.display_names()
    corps = [(cid, shown.get(cid) or cid[:8]) for cid in featured_ids()]
    e = digest.build(
        store, corps, until, os.environ.get("SITE_URL", "").rstrip("/"), since, red_stars(store)["events"]
    )
    status, body = rest.call(
        "POST", f"/channels/{cfg['channel']}/messages", {"embeds": [e], "allowed_mentions": {"parse": []}}
    )
    if status >= 300:
        runtime.log_event("monthly_digest_failed", status=status, error=json.dumps(body)[:300])
        return 0
    runtime.log_event("monthly_digest_posted", month=f"{since:%Y-%m}")
    return 1


def _gate_pings(store: Any, rest: Any, cfg: dict[str, str], mine: list[dict[str, Any]], now: datetime) -> int:
    """Ping a member whose jump gate holds 8 quantum boosted artifacts to swap them out."""
    gates = qs_alerts.full_gates(mine, now)
    key = qs_alerts.GATES_PREFIX + cfg["corp"]
    pinged = list((store.ws_boards(key) or {}).get("pinged") or [])
    links = {g[0]: store.player_link_holder(g[0]) for g in gates or []}
    due, keep = qs_alerts.gate_pings(pinged, gates, links)
    done = [p for p in keep if p not in {m["key"] for m in due}]
    posted = 0
    for m in due:
        status, body = rest.call(
            "POST",
            f"/channels/{cfg['channel']}/messages",
            {"content": m["content"][:2000], "allowed_mentions": {"parse": [], "users": m["users"]}},
        )
        if status >= 300:
            runtime.log_event("qs_gate_ping_failed", status=status, error=json.dumps(body)[:300])
            continue
        done.append(m["key"])
        posted += 1
    if sorted(done) != sorted(pinged):
        store.ws_save_boards(key, {"pinged": sorted(done)})
    return posted


def _wrapup(
    store: Any,
    rest: Rest,
    cfg: dict[str, Any],
    state: dict[str, Any],
    mine: list[dict[str, Any]],
    now: datetime,
) -> int:
    """The corp's totals once a flare-up ends, posted once per channel."""
    key = f"{qs_alerts.WRAP_PREFIX}{cfg['corp']}:{cfg['channel']}"
    last = store.ws_boards(key) or {}
    flare = next(iter(quantum.flareups(mine, cfg["corp"], now, state)), None)
    if flare is None or not qs_alerts.wrapup_due(flare, last, now):
        return 0
    site = os.environ.get("SITE_URL", "").rstrip("/")
    url = f"{site}/#/flareup/{cfg['corp']}/{flare['id']}" if site else None
    name = corp_names.display_names().get(cfg["corp"]) or state.get("corporation_name") or "Our corp"
    status, body = rest.call(
        "POST",
        f"/channels/{cfg['channel']}/messages",
        {"content": qs_alerts.wrapup(flare, name, url)[:2000], "allowed_mentions": {"parse": []}},
    )
    if status >= 300:
        runtime.log_event("qs_wrapup_failed", status=status, error=json.dumps(body)[:300])
        return 0
    store.ws_save_boards(key, {"end": flare["end"], "id": flare["id"]})
    runtime.log_event("qs_wrapup", corp=cfg["corp"][:8], flareup=flare["id"])
    return 1


def run_qs_alerts(store: Any, rest: Rest, now: datetime, schedule: dict[str, Any] | None = None) -> int:
    """Post the flare-up alerts that are due for each configured corp. Returns how many."""
    posted = 0
    states = {s["corporation_id"]: s for s in store.quantum_star_states()}
    events: list[dict[str, Any]] | None = None
    for cfg in qs_alerts.configs():
        qs = states.get(cfg["corp"])
        if not qs:
            continue
        if events is None:
            events = store.quantum_star_events(1000)
        mine = [e for e in events if e["corporation_id"] == cfg["corp"]]
        # One record of what was sent per channel. The corp's first channel keeps the original
        # key; another channel added later starts from it, so it doesn't repeat what's past.
        first = next(c for c in qs_alerts.configs() if c["corp"] == cfg["corp"])
        main_key = qs_alerts.STATE_PREFIX + cfg["corp"]
        key = main_key if cfg["channel"] == first["channel"] else f"{main_key}:{cfg['channel']}"
        alert = store.ws_boards(key)
        if alert is None:
            alert = dict(store.ws_boards(main_key) or {}) if key != main_key else {}
            if key != main_key:
                store.ws_save_boards(key, alert)  # from now on it keeps its own record
        if qs.get("gate_members"):  # who to ping for bases still standing
            qs = {
                **qs,
                "gate_members": [
                    {**m, "discord_id": store.player_link_holder(m["player_id"])}
                    for m in qs.get("gate_members") or []
                ],
            }
        due, new = qs_alerts.plan(alert, qs, mine, now, cfg["role"], schedule)
        sent = set(new["sent"]) - {m["key"] for m in due}
        for m in due:
            status, body = rest.call(
                "POST",
                f"/channels/{cfg['channel']}/messages",
                {
                    "content": m["content"][:2000],
                    "allowed_mentions": {"parse": [], "users": m["users"][:100], "roles": m["roles"]},
                },
            )
            if status >= 300:
                runtime.log_event(
                    "qs_alert_failed", key=m["key"], status=status, error=json.dumps(body)[:300]
                )
                continue
            sent.add(m["key"])
            posted += 1
        if sorted(sent) != sorted(alert.get("sent") or []) or new.get("end") != alert.get("end"):
            store.ws_save_boards(key, {"end": new.get("end"), "sent": sorted(sent)})
        posted += _wrapup(store, rest, cfg, states.get(cfg["corp"]) or {}, mine, now)
        if cfg["channel"] == first["channel"]:  # one ping per member, in the corp's first channel
            posted += _gate_pings(store, rest, cfg, mine, now)
    for e in events or []:  # the game's base posts are new: log their shape as they arrive
        if (
            e["event_type"] == qs_alerts.BASE_DESTROYED
            and e["at"] >= (now - timedelta(minutes=2)).isoformat()
        ):
            runtime.log_event("qs_base_destroyed_seen", players=json.dumps(e.get("players"))[:300])
    return posted


def run_due(store: Any, sender: Sender, now: datetime) -> dict[str, int]:
    stats = {"done": 0, "retry": 0, "dropped": 0}
    # Opening threads first: messages due at the same time need the thread.
    for op in sorted(store.ops_due(now.isoformat(), 25), key=lambda o: o["kind"] != "start"):
        try:
            ok = sender.run(op)
        except Exception:  # one bad op must not hold up the rest
            runtime.log.exception("ws_ops %s failed", op["kind"])
            ok = False
        if ok:
            store.ops_done(op["key"])
            stats["done"] += 1
        elif op["attempts"] + 1 >= MAX_ATTEMPTS:
            runtime.log_event("ws_ops_dropped", kind=op["kind"])
            store.ops_done(op["key"])
            stats["dropped"] += 1
        else:
            store.ops_retry(
                op["key"], (now + timedelta(minutes=2 ** op["attempts"])).isoformat(), op["attempts"] + 1
            )
            stats["retry"] += 1
    return stats


def tick(event: dict[str, Any], _ctx: Any) -> dict[str, Any]:
    token = runtime.secret("BOT_TOKEN_SECRET_ARN")
    guild = os.environ.get("DISCORD_GUILD_ID", "")
    if token is None or not guild.isdigit():
        return {"skipped": "not configured"}
    store = runtime.store()
    owner = f"ws-ops-{time.time_ns()}"
    if not store.acquire_lease("ws-ops", owner, 110):
        return {"skipped": "busy"}
    try:
        stats: dict[str, int] = {}
        settings = control.load(store)  # the 4H control panel's switches
        cfg = welcome.config() if control.enabled(store, "welcome", settings) else {}
        if cfg:  # new members in the recruitment channel
            try:
                stats["welcomed"] = welcome_handler.poll(store, Rest(token), cfg)
            except Exception:
                runtime.log.exception("welcome poll failed")
        if ws_ops.configs() and control.enabled(store, "ws_threads", settings):
            stats.update(run_due(store, Sender(store, Rest(token), guild), datetime.now(UTC)))
        scfg = scoreboard.config()
        if scfg and control.enabled(store, "scoreboard", settings):  # the live White Star scoreboard
            try:
                stats["scoreboard"] = run_scoreboard(store, Rest(token), scfg, datetime.now(UTC))
            except Exception as exc:  # never let it stop the other jobs
                runtime.log_event("scoreboard_error", error=str(exc)[:300])
        icfg = iceboost.config()
        if icfg and control.enabled(store, "ice_boost", settings):  # the ice planet boost post
            try:
                stats["ice_boost"] = run_iceboost(store, Rest(token), icfg, datetime.now(UTC))
            except Exception as exc:  # never let it stop the other jobs
                runtime.log_event("ice_boost_error", error=str(exc)[:300])
        mcfg = digest.monthly_config()
        if mcfg and control.enabled(store, "monthly_digest", settings):  # the 1st: last month's highlights
            try:
                stats["monthly_digest"] = run_monthly_digest(store, Rest(token), mcfg, datetime.now(UTC))
            except Exception as exc:  # never let the digest stop the other jobs
                runtime.log_event("monthly_digest_error", error=str(exc)[:300])
        dcfg = digest.config()
        if dcfg and control.enabled(store, "weekly_digest", settings):  # Monday's weekly digest
            try:
                stats["digest"] = run_digest(store, Rest(token), dcfg, datetime.now(UTC))
            except Exception as exc:  # never let the digest stop the other jobs
                runtime.log_event("digest_error", error=str(exc)[:300])
        if lore.config():  # the site's History and Charter pages, from their channels
            try:
                stats["lore"] = run_lore(store, Rest(token), datetime.now(UTC))
            except Exception as exc:  # never let it stop the other jobs
                runtime.log_event("lore_error", error=str(exc)[:300])
        if qs_alerts.configs() and control.enabled(store, "qs_alerts", settings):  # flare-up alerts
            try:
                stats["qs_alerts"] = run_qs_alerts(
                    store, Rest(token), datetime.now(UTC), control.qs_plan(settings)
                )
            except Exception:
                runtime.log.exception("qs alerts failed")
        if any(stats.values()):
            runtime.log_event("ws_ops", **stats)
        return stats
    finally:
        store.release_lease("ws-ops", owner)
