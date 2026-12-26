"""DynamoDB single-table implementation of :class:`hshub.store.Store`.

Key design (PK / SK, plus two overloaded GSIs)::

  EVT#<type>#<starSystemId> / EVT                  webhook replay guard
  RUN#<starSystemId>        / RUN                  one Red Star run
        GSI1: CORP#<corpId> / RS#<startOrEndTs>#<starSystemId>
  CORP#<corpId>             / PROFILE              name + emblem
        GSI1: CORPS / <corpId>   (only corps seen on the webhook = "tracked")
        GSI2: CNAME#<nameKey> / CORP#<corpId>
  CORP#<corpId>             / WSSTATS              White Star win/loss/draw counters
  CORP#<corpId>             / WS#<endedTs>#<key>   per-corp White Star history
  PLAYER#<playerId>         / PROFILE
        GSI1: CORP#<corpId> / PLAYER#<playerId>
        GSI2: PNAME#<nameKey> / PLAYER#<playerId>
  PLAYER#<playerId>         / STATS#<label|ALL>    running sums for averages (ALL also keeps
                                                   last_run_at, when their latest Red Star ended)
  WS#<objectKey>            / WS                   one White Star match
        GSI1: WSALL / <endedTs>#<objectKey>
  WSW#<whiteStarId>#<corpId> / WSW                 one corp's side of a channel White Star
                                                   (two tracked corps can fight each other)
        GSI1: CORPWSW#<corpId> / <startOrEndTs>#<whiteStarId>
  CORP#<corpId>             / WSWSTATS             channel White Star win/loss/draw/xp counters
  WSW#sheet-…#<corpId>      / WSW                  a White Star imported from a tracking sheet
  DLINK#<discordUserId>     / LINK#<playerId>      a member's link to one game account (private)
        GSI1: DLINKS / <discordUserId>#<playerId> (approved links only)
        GSI2: DLINKP#<playerId> / <discordUserId> (approved links only)
  WSSLOT#<corpId>#<1|2>     / STATE                a White Star slot: next/running cycle, hidden
  WSSU#<corpId>#<slot>#<cycle> / U#<discordUserId>  one member's signup for one cycle (private)
  WSBOARD#<channelId>       / STATE                our messages in the signup channel
  PLAYER#<playerId>         / WSREC                the player's White Star win/loss/draw counters
  PLAYER#<playerId>         / WSP#<sortKey>        one White Star the player played in
  CORP#<corpId>             / RSSTATS              Red Star counters: runs, dark, n_<label>,
                                                   event points, best run
  CORP#<corpId>             / RSEVENT#<saturday>   one corp's score in one Red Star Event
        GSI1: RSEVENTS / <saturday>#<corpId>
  RSEVENT#<saturday>        / PLAYER#<playerId>    one player's share of points in one Red Star Event
        GSI2: RSEP#<playerId> / <saturday>       (PLAYER#name:<nameKey> for name-only imports)
  RSERANK#<saturday>        / CORP#<corpId|name:…> imported leaderboard place + official score
        GSI1: RSERANKS / <saturday>#<corpKey>
  STATE#<name>              / STATE                poller watermarks

Every multi-item write that must be all-or-nothing uses TransactWriteItems with
condition expressions, so retries and replays never double count.
"""

from __future__ import annotations

import json
import random
import re
import time
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import boto3
from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.exceptions import ClientError

from .models import (
    SLOT_TEAMS,
    Corporation,
    LiveWhiteStar,
    RedStarEvent,
    WebhookWhiteStar,
    WhiteStarMatch,
    iso,
    snapshot_as_of,
    star_label,
)
from .store import (
    badge_dict,
    channel_active_view,
    channel_ws_view,
    duration_s,
    is_channel_active,
    live_view,
    month_counter,
    name_key,
    player_event_view,
    player_share,
    player_ws_item,
    player_ws_view,
    rank_key,
    rank_view,
    red_star_event_id,
    result_for,
    rs_event_view,
    rs_stats_view,
    run_view,
    sort_links,
    started_by,
    stats_view,
    ws_sort_key,
)

if TYPE_CHECKING:
    from collections.abc import Iterable

_ser = TypeSerializer()
_de = TypeDeserializer()
MAX_TX_ITEMS = 100
TX_RETRIES = 3


def _av(v: Any) -> dict[str, Any]:
    if isinstance(v, float):
        v = Decimal(str(v))
    out: dict[str, Any] = _ser.serialize(v)
    return out


def _vals(**kw: Any) -> dict[str, Any]:
    return {f":{k}": _av(v) for k, v in kw.items()}


def _key(pk: str, sk: str) -> dict[str, Any]:
    return {"PK": {"S": pk}, "SK": {"S": sk}}


def _num(v: Any) -> Any:
    """Recursively turn DynamoDB Decimals back into int/float."""
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, dict):
        return {k: _num(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_num(x) for x in v]
    return v


def _plain(item: dict[str, Any]) -> dict[str, Any]:
    return {k: _num(_de.deserialize(v)) for k, v in item.items()}


def _strip(item: dict[str, Any]) -> dict[str, Any]:
    return {
        k: v
        for k, v in item.items()
        if k not in ("PK", "SK", "GSI1PK", "GSI1SK", "GSI2PK", "GSI2SK") and not k.startswith("_")
    }


WRITE_RETRIES = 5


class _ConflictRetrying:
    """Client wrapper: retry single-item writes that hit an in-flight transaction.

    DynamoDB rejects a plain write to an item that another request's transaction is
    touching (TransactionConflictException) and botocore doesn't retry it. Our writes
    are idempotent or condition-guarded, so retrying with jitter is safe.
    """

    _WRITES = frozenset({"put_item", "update_item", "delete_item"})

    def __init__(self, client: Any) -> None:
        self._client = client

    def __getattr__(self, name: str) -> Any:
        fn = getattr(self._client, name)
        if name not in self._WRITES:
            return fn

        def call(**kw: Any) -> Any:
            for attempt in range(WRITE_RETRIES + 1):
                try:
                    return fn(**kw)
                except ClientError as exc:
                    code = exc.response["Error"]["Code"]
                    if code != "TransactionConflictException" or attempt == WRITE_RETRIES:
                        raise
                    time.sleep(random.uniform(0.05, 0.2) * (attempt + 1))  # noqa: S311  # nosec B311 - jitter
            raise AssertionError("unreachable")

        return call


class DynamoStore:
    def __init__(self, table_name: str, client: Any | None = None) -> None:
        self.table = table_name
        self.db = _ConflictRetrying(client or boto3.client("dynamodb"))

    # ---------------------------------------------------------------- helpers
    def _tx(self, items: list[dict[str, Any]]) -> bool:
        """Run one atomic transaction. Returns False if a condition check failed."""
        if len(items) > MAX_TX_ITEMS:  # never split: splitting would break atomicity
            raise ValueError("transaction too large")
        for attempt in range(TX_RETRIES + 1):
            try:
                self.db.transact_write_items(TransactItems=items)
                return True
            except ClientError as exc:
                if exc.response["Error"]["Code"] != "TransactionCanceledException":
                    raise
                codes = {r.get("Code") for r in exc.response.get("CancellationReasons", [])} - {None, "None"}
                if "ConditionalCheckFailed" in codes:
                    return False
                if codes == {"TransactionConflict"} and attempt < TX_RETRIES:
                    time.sleep(random.uniform(0.05, 0.2) * (attempt + 1))  # noqa: S311  # nosec B311 - retry jitter, not security
                    continue
                raise
        return True

    def _update(
        self,
        key: dict[str, Any],
        expr: str,
        values: dict[str, Any],
        cond: str | None = None,
        names: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        op: dict[str, Any] = {
            "TableName": self.table,
            "Key": key,
            "UpdateExpression": expr,
            "ExpressionAttributeValues": values,
        }
        if cond:
            op["ConditionExpression"] = cond
        if names:
            op["ExpressionAttributeNames"] = names
        return op

    def _upsert_corp(self, c: Corporation, ts: str, tracked: bool) -> None:
        sets = ["#n = :n", "#ts = :ts", "GSI2PK = :g2pk", "GSI2SK = :g2sk"]
        vals = _vals(
            n=c.name,
            ts=ts,
            g2pk=f"CNAME#{name_key(c.name)}",
            g2sk=f"CORP#{c.corporation_id}",
            cid=c.corporation_id,
        )
        sets.append("corporation_id = :cid")
        if c.symbol_idx is not None:
            sets += ["symbol_idx = :si", "border_idx = :bi", "color1_idx = :c1", "color2_idx = :c2"]
            vals.update(_vals(si=c.symbol_idx, bi=c.border_idx, c1=c.color1_idx, c2=c.color2_idx))
        if tracked:
            sets += ["GSI1PK = :g1pk", "GSI1SK = :cid"]
            vals.update(_vals(g1pk="CORPS"))
        try:
            self.db.update_item(
                **self._update(
                    _key(f"CORP#{c.corporation_id}", "PROFILE"),
                    "SET " + ", ".join(sets),
                    vals,
                    cond="attribute_not_exists(#ts) OR #ts <= :ts",
                    names={"#n": "name", "#ts": "_ts"},
                )
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            if tracked:  # older event, but it still proves we track this corp
                self.db.update_item(
                    **self._update(
                        _key(f"CORP#{c.corporation_id}", "PROFILE"),
                        "SET GSI1PK = :g1pk, GSI1SK = :cid",
                        _vals(g1pk="CORPS", cid=c.corporation_id),
                    )
                )

    def _upsert_player(self, pid: str, name: str, cid: str, ts: str) -> None:
        try:
            self.db.update_item(
                **self._update(
                    _key(f"PLAYER#{pid}", "PROFILE"),
                    "SET #n = :n, corporation_id = :cid, player_id = :pid, #ts = :ts, "
                    "GSI1PK = :g1pk, GSI1SK = :g1sk, GSI2PK = :g2pk, GSI2SK = :g1sk",
                    _vals(
                        n=name,
                        cid=cid,
                        pid=pid,
                        ts=ts,
                        g1pk=f"CORP#{cid}",
                        g1sk=f"PLAYER#{pid}",
                        g2pk=f"PNAME#{name_key(name)}",
                    ),
                    cond="attribute_not_exists(#ts) OR #ts <= :ts",
                    names={"#n": "name", "#ts": "_ts"},
                )
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise

    # ----------------------------------------------------------------- writes
    def record_red_star_event(self, ev: RedStarEvent) -> bool:
        ts = iso(ev.timestamp)
        sid, cid = ev.star_system_id, ev.corporation.corporation_id
        players = [{"player_id": p.player_id, "name": p.name} for p in ev.players]
        common = (
            "corporation_id = if_not_exists(corporation_id, :cid), "
            "star_level = if_not_exists(star_level, :lvl), dark = if_not_exists(dark, :dark), "
            "GSI1PK = if_not_exists(GSI1PK, :g1pk)"
        )
        vals = _vals(
            cid=cid,
            lvl=ev.star_level,
            dark=ev.dark,
            g1pk=f"CORP#{cid}",
            ts=ts,
            p=players,
            g1sk=f"RS#{ts}#{sid}",
        )
        if ev.started:
            expr = f"SET {common}, started_at = :ts, joined = :p, GSI1SK = :g1sk"
        else:
            expr = (
                f"SET {common}, ended_at = :ts, contributors = :p, points = :pts, "
                "GSI1SK = if_not_exists(GSI1SK, :g1sk)"
            )
            vals.update(_vals(pts=ev.rs_event_points))
        new = self._tx(
            [
                {
                    "Put": {
                        "TableName": self.table,
                        "Item": {**_key(f"EVT#{ev.dedupe_key}", "EVT"), "received_ts": _av(ts)},
                        "ConditionExpression": "attribute_not_exists(PK)",
                    }
                },
                {"Update": self._update(_key(f"RUN#{sid}", "RUN"), expr, vals)},
            ]
        )
        self._upsert_corp(ev.corporation, ts, tracked=True)
        for p in ev.players:
            self._upsert_player(p.player_id, p.name, cid, ts)
        # Always attempt aggregation: it is guarded by flags, and running it on a
        # replay repairs a previous attempt that crashed between the two steps.
        self._aggregate(sid)
        return new

    def _aggregate(self, sid: str) -> None:
        res = self.db.get_item(TableName=self.table, Key=_key(f"RUN#{sid}", "RUN"), ConsistentRead=True)
        if "Item" not in res:
            return
        run = _plain(res["Item"])
        label = star_label(int(run["star_level"]), bool(run["dark"]))
        contributors: list[dict[str, str]] = run.get("contributors") or []
        run_key = _key(f"RUN#{sid}", "RUN")
        if run.get("ended_at") and not run.get("counted"):
            pts = run.get("points")
            if pts is not None:
                # Raising a maximum is idempotent, so it is safe to do before (and
                # outside) the counting transaction and to repeat on retries.
                for p in contributors:
                    self._raise_max(p["player_id"], label, pts)
            items: list[dict[str, Any]] = [
                {
                    "Update": self._update(
                        run_key, "SET counted = :t", _vals(t=True), cond="attribute_not_exists(counted)"
                    )
                }
            ]
            crew = "solo_runs" if len(contributors) == 1 else "shared_runs"  # alone or with others
            for p in contributors:
                items.append(self._stats_op(p["player_id"], "ALL", runs=1, **{crew: 1}))
                if pts is not None:
                    items.append(
                        self._stats_op(p["player_id"], label, runs=1, pts_sum=pts, pts_n=1, **{crew: 1})
                    )
                else:
                    items.append(self._stats_op(p["player_id"], label, runs=1, **{crew: 1}))
            if not self._tx(items):
                return
            run["counted"] = True
        d = duration_s(run.get("started_at"), run.get("ended_at"))
        if d is not None and run.get("counted") and not run.get("timed"):
            items = [
                {
                    "Update": self._update(
                        run_key, "SET timed = :t", _vals(t=True), cond="attribute_not_exists(timed)"
                    )
                }
            ]
            for p in contributors:
                items.append(self._stats_op(p["player_id"], label, dur_sum=d, dur_n=1))
            self._tx(items)
        if run.get("ended_at") and not run.get("corp_counted"):
            self._count_corp_run(sid, run, label)
        if run.get("ended_at"):
            for p in contributors:  # idempotent: only ever moves the date forward
                self.raise_last_run(p["player_id"], run["ended_at"])

    def raise_last_run(self, player_id: str, ended_at: str) -> None:
        """Record when the player last finished a Red Star (on their all-time totals)."""
        try:
            self.db.update_item(
                **self._update(
                    _key(f"PLAYER#{player_id}", "STATS#ALL"),
                    "SET last_run_at = :t",
                    _vals(t=ended_at),
                    cond="attribute_not_exists(last_run_at) OR last_run_at < :t",
                )
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise

    def _count_corp_run(self, sid: str, run: dict[str, Any], label: str) -> None:
        """Add a finished run to its corp's Red Star totals and, if it earned event points, to
        that Red Star Event's corp and player scores. Exactly once (guarded by corp_counted),
        separately from player stats so runs counted before this existed can be backfilled."""
        cid, ended, pts = run["corporation_id"], run["ended_at"], run.get("points")
        contributors: list[dict[str, str]] = run.get("contributors") or []
        stats_key = _key(f"CORP#{cid}", "RSSTATS")
        adds = {"runs": 1, f"n_{label}": 1, "dark": 1 if run["dark"] else 0, month_counter(ended): 1}
        items: list[dict[str, Any]] = [
            {
                "Update": self._update(
                    _key(f"RUN#{sid}", "RUN"),
                    "SET corp_counted = :t, month_counted = :t",
                    _vals(t=True),
                    cond="attribute_not_exists(corp_counted)",
                )
            }
        ]
        if pts:
            ev = red_star_event_id(ended)
            adds.update(event_points=pts, event_runs=1)
            # Maxima are idempotent, so they go first and may repeat on a retry.
            self._raise_best(stats_key, pts, {"best_label": label, "best_at": ended})
            ev_key = _key(f"CORP#{cid}", f"RSEVENT#{ev}")
            self._raise_best(ev_key, pts, {})
            items.append(
                {
                    "Update": self._update(
                        ev_key,
                        "SET #ev = :ev, corporation_id = :cid, GSI1PK = :g1pk, GSI1SK = :g1sk "
                        "ADD #r :one, #p :pts",
                        _vals(ev=ev, cid=cid, g1pk="RSEVENTS", g1sk=f"{ev}#{cid}", one=1, pts=pts),
                        names={"#ev": "event", "#r": "runs", "#p": "points"},
                    )
                }
            )
            share = player_share(pts, len(contributors))
            for p in contributors:
                items.append(
                    {
                        "Update": self._update(
                            _key(f"RSEVENT#{ev}", f"PLAYER#{p['player_id']}"),
                            "SET #n = :n, player_id = :pid, corporation_id = :cid, #ev = :ev, "
                            "GSI2PK = :g2pk, GSI2SK = :ev ADD #r :one, #p :pts, #rc :one, #rl :one",
                            _vals(
                                n=p["name"],
                                pid=p["player_id"],
                                cid=cid,
                                ev=ev,
                                g2pk=f"RSEP#{p['player_id']}",
                                one=1,
                                pts=share,
                            ),
                            names={
                                "#n": "name",
                                "#r": "runs",
                                "#p": "points",
                                "#ev": "event",
                                "#rc": f"rc_{cid}",
                                "#rl": f"rl_{label}",
                            },
                        )
                    }
                )
        names = {f"#a{i}": k for i, k in enumerate(adds)}
        items.append(
            {
                "Update": self._update(
                    stats_key,
                    "ADD " + ", ".join(f"#a{i} :a{i}" for i in range(len(adds))),
                    _vals(**{f"a{i}": v for i, v in enumerate(adds.values())}),
                    names=names,
                )
            }
        )
        self._tx(items)

    def _raise_best(self, key: dict[str, Any], value: int, extra: dict[str, Any]) -> None:
        sets = ", ".join(["best_points = :v", *(f"{k} = :{k}" for k in extra)])
        try:
            self.db.update_item(
                **self._update(
                    key,
                    f"SET {sets}",
                    _vals(v=value, **extra),
                    cond="attribute_not_exists(best_points) OR best_points < :v",
                )
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise

    def _stats_op(self, pid: str, sk: str, **adds: float) -> dict[str, Any]:
        expr = "ADD " + ", ".join(f"{k} :{k}" for k in adds)
        return {"Update": self._update(_key(f"PLAYER#{pid}", f"STATS#{sk}"), expr, _vals(**adds))}

    def _raise_max(self, pid: str, sk: str, value: float) -> None:
        try:
            self.db.update_item(
                **self._update(
                    _key(f"PLAYER#{pid}", f"STATS#{sk}"),
                    "SET pts_max = :v",
                    _vals(v=value),
                    cond="attribute_not_exists(pts_max) OR pts_max < :v",
                )
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise

    def record_white_star_match(self, m: WhiteStarMatch) -> bool:
        ts = iso(m.ended_at)
        k = m.object_key
        match_item = {
            **_key(f"WS#{k}", "WS"),
            "GSI1PK": _av("WSALL"),
            "GSI1SK": _av(f"{ts}#{k}"),
            "match_id": _av(k),
            "ended_at": _av(ts),
            "corp1_id": _av(m.corp1.corporation_id),
            "corp1_name": _av(m.corp1.name),
            "corp2_id": _av(m.corp2.corporation_id),
            "corp2_name": _av(m.corp2.name),
            "score1": _av(m.score1),
            "score2": _av(m.score2),
        }
        items: list[dict[str, Any]] = [
            {
                "Put": {
                    "TableName": self.table,
                    "Item": match_item,
                    "ConditionExpression": "attribute_not_exists(PK)",
                }
            }
        ]
        sides = ((m.corp1, m.corp2, m.score1, m.score2), (m.corp2, m.corp1, m.score2, m.score1))
        same_corp = m.corp1.corporation_id == m.corp2.corporation_id
        for i, (me, them, s_me, s_them) in enumerate(sides):
            if same_corp and i == 1:
                break
            res = result_for(s_me, s_them)
            items.append(
                {
                    "Put": {
                        "TableName": self.table,
                        "Item": {
                            **_key(f"CORP#{me.corporation_id}", f"WS#{ts}#{k}"),
                            "match_id": _av(k),
                            "ended_at": _av(ts),
                            "corporation_id": _av(me.corporation_id),
                            "corporation_name": _av(me.name),
                            "score": _av(s_me),
                            "opponent_id": _av(them.corporation_id),
                            "opponent_name": _av(them.name),
                            "opponent_score": _av(s_them),
                            "result": _av(res),
                        },
                    }
                }
            )
            items.append(
                {
                    "Update": self._update(
                        _key(f"CORP#{me.corporation_id}", "WSSTATS"),
                        "ADD #r :one",
                        _vals(one=1),
                        names={"#r": res},
                    )
                }
            )
        if not self._tx(items):
            return False
        for c in (m.corp1, m.corp2):
            self._upsert_corp(c, ts, tracked=False)
        return True

    def record_live_white_star(self, m: LiveWhiteStar, feed_updated: str) -> bool:
        start, sid = iso(m.start_time), m.solar_system_id
        newer = "attribute_not_exists(PK) OR feed_updated < :u"
        u = _vals(u=feed_updated)
        base = live_view(m, None, feed_updated)
        items: list[dict[str, Any]] = [
            {
                "Put": {
                    "TableName": self.table,
                    "ConditionExpression": newer,
                    "ExpressionAttributeValues": u,
                    "Item": {
                        **_key(f"WSLIVE#{sid}", "WSLIVE"),
                        "GSI1PK": _av("WSLIVEALL"),
                        "GSI1SK": _av(f"{start}#{sid}"),
                        **{k: _av(v) for k, v in base.items()},
                    },
                }
            }
        ]
        cids = [m.side1.corporation.corporation_id, m.side2.corporation.corporation_id]
        for cid in dict.fromkeys(cids):  # same corp on both sides: one view item
            view = live_view(m, cid, feed_updated)
            items.append(
                {
                    "Put": {
                        "TableName": self.table,
                        "ConditionExpression": newer,
                        "ExpressionAttributeValues": u,
                        "Item": {
                            **_key(f"CORP#{cid}", f"WSLIVE#{start}#{sid}"),
                            **{k: _av(v) for k, v in view.items()},
                        },
                    }
                }
            )
        changed = self._tx(items)
        # Corp snapshots are idempotent and condition-guarded, so they run even when the
        # match itself was unchanged: that repairs a previous attempt that died midway.
        as_of = snapshot_as_of(m, feed_updated)
        for s in (m.side1, m.side2):
            cid = s.corporation.corporation_id
            self._upsert_corp(s.corporation, as_of, tracked=False)
            try:
                self.db.update_item(
                    **self._update(
                        _key(f"CORP#{cid}", "PROFILE"),
                        "SET #lv = :lv, #xp = :xp, #bd = :bd, #asof = :s",
                        _vals(lv=s.level, xp=s.xp, bd=badge_dict(s.badge), s=as_of),
                        cond="attribute_not_exists(#asof) OR #asof <= :s",
                        names={"#lv": "level", "#xp": "xp", "#bd": "badge", "#asof": "level_as_of"},
                    )
                )
            except ClientError as exc:
                if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                    raise
            if m.ended and s.level is not None:  # one history point per finished match
                self.db.put_item(
                    TableName=self.table,
                    Item={
                        **_key(f"CORP#{cid}", f"LEVEL#{as_of}"),
                        "as_of": _av(as_of),
                        "level": _av(s.level),
                        "xp": _av(s.xp),
                    },
                )
        return changed

    def record_webhook_white_star(self, ev: WebhookWhiteStar) -> bool:
        ts, wid, cid, mk = iso(ev.timestamp), ev.white_star_id, ev.corporation.corporation_id, ev.match_key
        common = (
            "corporation_id = if_not_exists(corporation_id, :cid), corporation_name = :cn, "
            "opponent_id = :oid, opponent_name = :on, white_star_id = :wid, "
            "GSI1PK = if_not_exists(GSI1PK, :g1pk)"
        )
        vals = _vals(
            cid=cid,
            cn=ev.corporation.name,
            oid=ev.opponent.corporation_id,
            on=ev.opponent.name,
            wid=wid,
            g1pk=f"CORPWSW#{cid}",
            ts=ts,
            g1sk=f"{ts}#{wid}",
        )
        if ev.started:
            expr = (
                f"SET {common}, started_at = :st, our_participants = :op, "
                "opponent_participants = :opc, GSI1SK = :g1sk"
            )
            vals.update(
                _vals(
                    # the game's StartTime when the post has it (since Dec 2026), else the post's time
                    st=iso(ev.start_time) if ev.start_time else ts,
                    op=[{"player_id": p.player_id, "name": p.name} for p in ev.our_participants],
                    opc=len(ev.opponent_participants),
                )
            )
        else:
            expr = (
                f"SET {common}, ended_at = :ts, our_score = :os, opponent_score = :ps, xp_gained = :xp, "
                "GSI1SK = if_not_exists(GSI1SK, :g1sk)"
            )
            vals.update(_vals(os=ev.our_score, ps=ev.opponent_score, xp=ev.xp_gained or 0))
            if ev.start_time:  # end posts now say when the White Star started
                expr += ", started_at = if_not_exists(started_at, :st)"
                vals.update(_vals(st=iso(ev.start_time)))
        if ev.solar_system_id:
            expr += ", solar_system_id = :ssid"
            vals.update(_vals(ssid=ev.solar_system_id))
        if ev.slot is not None:  # the game's own Kronos/Gaia (WS1/WS2)
            expr += ", team = :team, slot = :slot"
            vals.update(_vals(team=SLOT_TEAMS[ev.slot], slot=ev.slot))
        if ev.is_underdog is not None:
            expr += ", is_underdog = :und"
            vals.update(_vals(und=ev.is_underdog))
        # DynamoDB rejects values the expression doesn't use (a start post with the game's
        # StartTime doesn't use the post's own time, :ts)
        vals = {k: v for k, v in vals.items() if re.search(re.escape(k) + r"\b", expr)}
        new = self._tx(
            [
                {
                    "Put": {
                        "TableName": self.table,
                        "Item": {**_key(f"EVT#{ev.dedupe_key}", "EVT"), "received_ts": _av(ts)},
                        "ConditionExpression": "attribute_not_exists(PK)",
                    }
                },
                {"Update": self._update(_key(f"WSW#{mk}", "WSW"), expr, vals)},
            ]
        )
        self._upsert_corp(ev.corporation, ts, tracked=True)
        self._upsert_corp(ev.opponent, ts, tracked=False)
        for p in ev.our_participants:
            self._upsert_player(p.player_id, p.name, cid, ts)
        # Always attempt: flag-guarded, so a replay repairs an attempt that died midway.
        self._count_channel_ws(mk)
        self._count_ws_players(mk)
        return new

    def _count_channel_ws(self, mk: str) -> None:
        res = self.db.get_item(TableName=self.table, Key=_key(f"WSW#{mk}", "WSW"), ConsistentRead=True)
        m = _plain(res["Item"]) if "Item" in res else {}
        if not m.get("ended_at") or m.get("counted"):
            return
        result = result_for(int(m["our_score"]), int(m["opponent_score"]))
        self._tx(
            [
                {
                    "Update": self._update(
                        _key(f"WSW#{mk}", "WSW"),
                        "SET counted = :t",
                        _vals(t=True),
                        cond="attribute_not_exists(counted)",
                    )
                },
                {
                    "Update": self._update(
                        _key(f"CORP#{m['corporation_id']}", "WSWSTATS"),
                        "ADD #r :one, xp :xp",
                        _vals(one=1, xp=int(m.get("xp_gained") or 0)),
                        names={"#r": result},
                    )
                },
            ]
        )

    def _ws_player_ops(self, m: dict[str, Any], player_ids: list[str]) -> list[dict[str, Any]]:
        result = result_for(int(m["our_score"]), int(m["opponent_score"]))
        hist = {k: v for k, v in player_ws_item(m).items() if v is not None}
        ops: list[dict[str, Any]] = []
        for pid in player_ids:
            ops.append(
                {
                    "Update": self._update(
                        _key(f"PLAYER#{pid}", "WSREC"), "ADD #r :one", _vals(one=1), names={"#r": result}
                    )
                }
            )
            ops.append(
                {
                    "Put": {
                        "TableName": self.table,
                        "Item": {
                            **_key(f"PLAYER#{pid}", f"WSP#{ws_sort_key(m)}"),
                            **{k: _av(v) for k, v in hist.items()},
                        },
                    }
                }
            )
        return ops

    def _count_ws_players(self, mk: str) -> None:
        """Add a finished channel White Star to each participant's record, exactly once."""
        res = self.db.get_item(TableName=self.table, Key=_key(f"WSW#{mk}", "WSW"), ConsistentRead=True)
        m = _plain(res["Item"]) if "Item" in res else {}
        players = m.get("our_participants") or []
        if not m.get("ended_at") or not players or m.get("players_counted"):
            return
        self._tx(
            [
                {
                    "Update": self._update(
                        _key(f"WSW#{mk}", "WSW"),
                        "SET players_counted = :t",
                        _vals(t=True),
                        cond="attribute_not_exists(players_counted)",
                    )
                },
                *self._ws_player_ops(m, [p["player_id"] for p in players]),
            ]
        )

    def record_imported_white_star(self, m: dict[str, Any]) -> bool:
        cid, wid = m["corporation_id"], m["white_star_id"]
        fields = {k: v for k, v in m.items() if k != "players" and v is not None}
        item = {
            **_key(f"WSW#{wid}#{cid}", "WSW"),
            **{k: _av(v) for k, v in fields.items()},
            "our_participants": _av(
                [{"player_id": p["player_id"], "name": p["name"]} for p in m["players"] if p.get("player_id")]
            ),
            "imported_players": _av([p["name"] for p in m["players"]]),
            "source": _av("import"),
            "counted": _av(True),
            "players_counted": _av(True),
            "GSI1PK": _av(f"CORPWSW#{cid}"),
            "GSI1SK": _av(f"{ws_sort_key(m)}"),
        }
        result = result_for(int(m["our_score"]), int(m["opponent_score"]))
        known = [p["player_id"] for p in m["players"] if p.get("player_id")]
        return self._tx(
            [
                {
                    "Put": {
                        "TableName": self.table,
                        "Item": item,
                        "ConditionExpression": "attribute_not_exists(PK)",
                    }
                },
                {
                    "Update": self._update(
                        _key(f"CORP#{cid}", "WSWSTATS"), "ADD #r :one", _vals(one=1), names={"#r": result}
                    )
                },
                *self._ws_player_ops({**m, "source": "import"}, known),
            ]
        )

    def ws_slot(self, corp_id: str, slot: int) -> dict[str, Any] | None:
        res = self.db.get_item(
            TableName=self.table, Key=_key(f"WSSLOT#{corp_id}#{slot}", "STATE"), ConsistentRead=True
        )
        if "Item" not in res:
            return None
        st = _strip(_plain(res["Item"]))
        return {
            **st,
            "slot": int(st["slot"]),
            "cycle": int(st["cycle"]),
            "version": int(st.get("version", 0)),
            "running_cycle": int(st["running_cycle"]) if st.get("running_cycle") is not None else None,
        }

    def ws_save_slot(self, state: dict[str, Any]) -> bool:
        item = {k: v for k, v in state.items() if v is not None} | {"version": state["version"] + 1}
        try:
            self.db.put_item(
                TableName=self.table,
                Item={
                    **_key(f"WSSLOT#{state['corp_id']}#{state['slot']}", "STATE"),
                    **{k: _av(v) for k, v in item.items()},
                },
                ConditionExpression="attribute_not_exists(PK) OR version = :v",
                ExpressionAttributeValues=_vals(v=state["version"]),
            )
            return True
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    def ws_signups(self, corp_id: str, slot: int, cycle: int) -> list[dict[str, Any]]:
        rows = self._query(
            KeyConditionExpression="PK = :pk",
            ExpressionAttributeValues=_vals(pk=f"WSSU#{corp_id}#{slot}#{cycle}"),
            ConsistentRead=True,
        )
        out = []
        for r in rows:
            r = _strip(r)
            r["availability"] = int(r["availability"]) if r.get("availability") is not None else None
            r["lead"] = bool(r.get("lead"))
            out.append(r)
        return out

    def ws_put_signup(self, corp_id: str, slot: int, cycle: int, row: dict[str, Any]) -> None:
        self.db.put_item(
            TableName=self.table,
            Item={
                **_key(f"WSSU#{corp_id}#{slot}#{cycle}", f"U#{row['discord_id']}"),
                **{k: _av(v) for k, v in row.items() if v is not None},
            },
        )

    def ws_delete_signup(self, corp_id: str, slot: int, cycle: int, discord_id: str) -> bool:
        res = self.db.delete_item(
            TableName=self.table,
            Key=_key(f"WSSU#{corp_id}#{slot}#{cycle}", f"U#{discord_id}"),
            ReturnValues="ALL_OLD",
        )
        return "Attributes" in res

    def record_quantum_star_event(self, ev: Any, part: int = 0) -> bool:
        from .quantum import qs_people

        e = ev.entry()
        cid, at = e["corporation_id"], e["at"]
        tail = f"#{part}" if part else ""
        try:
            self.db.put_item(
                TableName=self.table,
                Item={
                    # the first post of a message keeps the original key; later ones add their place
                    **_key(f"QSEV#{cid}", f"EV#{at}#{e['event_type']}{tail}"),
                    "GSI1PK": _av("QSEVENTS"),
                    "GSI1SK": _av(f"{at}#{cid}#{e['event_type']}{tail}"),
                    "data": _av(json.dumps(e, ensure_ascii=False, separators=(",", ":"))),
                },
                ConditionExpression="attribute_not_exists(PK)",
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            return False
        self.update_quantum_state(ev)
        for pid, name in qs_people(ev):  # new members often show up here first
            self._upsert_player(pid, name, cid, at)
        return True

    def update_quantum_state(self, ev: Any) -> None:
        """Replace the corp's Quantum Star status with a newer post's: a schedule post's full
        status, or a flare-up-ended post's next start (keeping the gate members)."""
        from .quantum import after_end, updates_state

        cid, at = ev.corporation.corporation_id, ev.entry()["at"]
        if updates_state(ev):
            new: dict[str, Any] | None = ev.state()
        else:
            row = self.db.get_item(
                TableName=self.table, Key=_key(f"QSSTATE#{cid}", "STATE"), ConsistentRead=True
            )
            cur = json.loads(row["Item"]["data"]["S"]) if "Item" in row else None
            new = after_end(cur, ev)
        if new is None:
            return
        try:  # only a newer post replaces the status
            self.db.put_item(
                TableName=self.table,
                Item={
                    **_key(f"QSSTATE#{cid}", "STATE"),
                    "GSI1PK": _av("QSSTATES"),
                    "GSI1SK": _av(cid),
                    "updated": _av(at),
                    "data": _av(json.dumps(new, ensure_ascii=False, separators=(",", ":"))),
                },
                ConditionExpression="attribute_not_exists(PK) OR updated < :at",
                ExpressionAttributeValues={":at": _av(at)},
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise

    def record_white_star_activity(self, ev: Any) -> bool:
        cid, sk = ev.corporation.corporation_id, ev.sort_key
        e = ev.entry()
        data = _av(json.dumps(e, ensure_ascii=False, separators=(",", ":")))
        try:
            self.db.put_item(
                TableName=self.table,
                Item={
                    **_key(f"WSACT#{cid}", f"EV#{sk}"),
                    "GSI1PK": _av("WSACT"),
                    "GSI1SK": _av(f"{sk}#{cid}"),
                    "data": data,
                },
                ConditionExpression="attribute_not_exists(PK)",
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            return False
        for n, p in enumerate(ev.players):  # per-player index, for member stats
            self.db.put_item(
                TableName=self.table,
                Item={
                    **_key(f"WSACTP#{p['player_id']}", f"EV#{sk}#{cid}#{n}"),
                    "GSI2PK": _av("WSACTP"),
                    "GSI2SK": _av(f"{p['player_id']}#{sk}"),
                    "role": _av(p["role"]),
                    "event_type": _av(ev.event_type),
                    "corporation_id": _av(cid),
                    "white_star_id": _av(ev.white_star_id or ""),
                    "at": _av(e["at"]),
                },
            )
        return True

    def channel_white_star(self, white_star_id: str, corp_id: str) -> dict[str, Any] | None:
        res = self.db.get_item(TableName=self.table, Key=_key(f"WSW#{white_star_id}#{corp_id}", "WSW"))
        return _plain(res["Item"]) if "Item" in res else None

    def white_star_activity(self, limit: int) -> list[dict[str, Any]]:
        return [json.loads(r["data"]) for r in self._gsi("GSI1", "WSACT", limit=limit, newest_first=True)]

    def quantum_star_states(self) -> list[dict[str, Any]]:
        return [json.loads(r["data"]) for r in self._gsi("GSI1", "QSSTATES")]

    def quantum_star_events(self, limit: int) -> list[dict[str, Any]]:
        return [json.loads(r["data"]) for r in self._gsi("GSI1", "QSEVENTS", limit=limit, newest_first=True)]

    def ops_enqueue(self, due: str, kind: str, data: dict[str, Any]) -> None:
        self.db.put_item(
            TableName=self.table,
            Item={
                **_key("WSOPS", f"{due}#{uuid.uuid4().hex}"),
                "kind": _av(kind),
                "data": _av(json.dumps(data, ensure_ascii=False)),
                "attempts": _av(0),
            },
        )

    def ops_due(self, now: str, limit: int) -> list[dict[str, Any]]:
        rows = self._query(
            limit=limit,
            KeyConditionExpression="PK = :pk AND SK <= :now",
            ExpressionAttributeValues=_vals(pk="WSOPS", now=f"{now}#~"),
            ConsistentRead=True,
        )
        return [
            {
                "key": r["SK"],
                "kind": r["kind"],
                "data": json.loads(r["data"]),
                "attempts": int(r.get("attempts", 0)),
            }
            for r in rows
        ]

    def ops_done(self, key: str) -> None:
        self.db.delete_item(TableName=self.table, Key=_key("WSOPS", key))

    def ops_retry(self, key: str, due: str, attempts: int) -> None:
        res = self.db.get_item(TableName=self.table, Key=_key("WSOPS", key), ConsistentRead=True)
        if "Item" not in res:
            return
        item = {**res["Item"], **_key("WSOPS", f"{due}#{key.split('#', 1)[1]}"), "attempts": _av(attempts)}
        self.db.put_item(TableName=self.table, Item=item)
        self.ops_done(key)

    def count_white_stars_started(self, corp_id: str, until: str) -> int:
        return sum(1 for m in self._channel_ws(corp_id, 5000) if started_by(m, until))

    def ws_boards(self, channel_id: str) -> dict[str, Any] | None:
        res = self.db.get_item(
            TableName=self.table, Key=_key(f"WSBOARD#{channel_id}", "STATE"), ConsistentRead=True
        )
        return json.loads(_plain(res["Item"])["state"]) if "Item" in res else None

    def ws_save_boards(self, channel_id: str, state: dict[str, Any]) -> None:
        self.db.put_item(
            TableName=self.table,
            Item={**_key(f"WSBOARD#{channel_id}", "STATE"), "state": _av(json.dumps(state))},
        )

    def _link_key(self, discord_id: str, player_id: str) -> dict[str, Any]:
        return _key(f"DLINK#{discord_id}", f"LINK#{player_id}")

    def player_links(self, discord_id: str) -> list[dict[str, Any]]:
        rows = self._query(
            KeyConditionExpression="PK = :pk AND begins_with(SK, :pre)",
            ExpressionAttributeValues=_vals(pk=f"DLINK#{discord_id}", pre="LINK#"),
            ConsistentRead=True,
        )
        return sort_links([{"status": "pending", "primary": False, **_strip(r)} for r in rows])

    def request_link(
        self, discord_id: str, discord_name: str, player_id: str, player_name: str, now: str
    ) -> None:
        item = {
            "discord_id": discord_id,
            "discord_name": discord_name,
            "player_id": player_id,
            "player_name": player_name,
            "status": "pending",
            "primary": False,
            "requested_at": now,
        }
        try:  # never turn an approved link back into a request
            self.db.put_item(
                TableName=self.table,
                Item={**self._link_key(discord_id, player_id), **{k: _av(v) for k, v in item.items()}},
                ConditionExpression="attribute_not_exists(PK) OR #s <> :ok",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues=_vals(ok="approved"),
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise

    def _approve(
        self,
        discord_id: str,
        player_id: str,
        officer_id: str,
        now: str,
        primary: bool | None,
        cond: str | None,
    ) -> bool:
        """Approve in one transaction; making it primary also clears the member's old primary."""
        others = [
            v
            for v in self.player_links(discord_id)
            if v["player_id"] != player_id and v["status"] == "approved"
        ]
        if primary is None:
            primary = not any(v.get("primary") for v in others)
        ops: list[dict[str, Any]] = [
            {
                "Update": self._update(
                    self._link_key(discord_id, player_id),
                    "SET #s = :ok, #p = :primary, decided_by = :o, decided_at = :now, "
                    "GSI1PK = :g1, GSI1SK = :g1sk, GSI2PK = :g2, GSI2SK = :d",
                    _vals(
                        ok="approved",
                        primary=primary,
                        o=officer_id,
                        now=now,
                        g1="DLINKS",
                        g1sk=f"{discord_id}#{player_id}",
                        g2=f"DLINKP#{player_id}",
                        d=discord_id,
                        **({"pending": "pending"} if cond else {}),
                    ),
                    cond=cond,
                    names={"#s": "status", "#p": "primary"},
                )
            }
        ]
        if primary:
            ops += [
                {
                    "Update": self._update(
                        self._link_key(discord_id, v["player_id"]),
                        "SET #p = :f",
                        _vals(f=False),
                        names={"#p": "primary"},
                    )
                }
                for v in others
                if v.get("primary")
            ]
        return self._tx(ops)

    def decide_link(self, discord_id: str, player_id: str, approve: bool, officer_id: str, now: str) -> str:
        key = self._link_key(discord_id, player_id)
        if not approve:
            try:
                self.db.delete_item(
                    TableName=self.table,
                    Key=key,
                    ConditionExpression="#s = :pending",
                    ExpressionAttributeNames={"#s": "status"},
                    ExpressionAttributeValues=_vals(pending="pending"),
                )
                return "rejected"
            except ClientError as exc:
                if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                    return "stale"
                raise
        holder = self.player_link_holder(player_id)
        if holder and holder != discord_id:
            return "taken"
        ok = self._approve(discord_id, player_id, officer_id, now, None, cond="#s = :pending")
        return "approved" if ok else "stale"

    def set_link(
        self,
        discord_id: str,
        discord_name: str,
        player_id: str,
        player_name: str,
        officer_id: str,
        now: str,
        primary: bool | None = None,
    ) -> str:
        holder = self.player_link_holder(player_id)
        if holder and holder != discord_id:
            return "taken"
        self.db.update_item(
            **self._update(
                self._link_key(discord_id, player_id),
                "SET discord_id = :d, discord_name = :dn, player_id = :pid, player_name = :pn, "
                "requested_at = if_not_exists(requested_at, :now), #s = if_not_exists(#s, :pending)",
                _vals(
                    d=discord_id, dn=discord_name, pid=player_id, pn=player_name, now=now, pending="pending"
                ),
                names={"#s": "status"},
            )
        )
        self._approve(discord_id, player_id, officer_id, now, primary, cond=None)
        return "approved"

    def unlink(self, discord_id: str, player_id: str | None = None) -> int:
        links = self.player_links(discord_id)
        gone = [v for v in links if player_id is None or v["player_id"] == player_id]
        for v in gone:
            self.db.delete_item(TableName=self.table, Key=self._link_key(discord_id, v["player_id"]))
        return len(gone)

    def player_link_holder(self, player_id: str) -> str | None:
        rows = self._gsi("GSI2", f"DLINKP#{player_id}")
        return rows[0]["discord_id"] if rows else None

    def linked_player_ids(self) -> set[str]:
        return {r["player_id"] for r in self._gsi("GSI1", "DLINKS")}

    def white_star_sides(self, white_star_id: str) -> list[str]:
        cids = [c["corporation_id"] for c in self.list_corps()]  # tracked corps only: a handful
        rows = self._batch_get([_key(f"WSW#{white_star_id}#{cid}", "WSW") for cid in cids])
        return sorted(r["corporation_id"] for r in rows)

    def player_white_stars(self, player_id: str) -> dict[str, Any]:
        rows = self._query(
            KeyConditionExpression="PK = :pk AND begins_with(SK, :pre)",
            ExpressionAttributeValues=_vals(pk=f"PLAYER#{player_id}", pre="WS"),
            ScanIndexForward=False,
        )
        rec = next((r for r in rows if r["SK"] == "WSREC"), {})
        return {
            "record": {k: int(rec.get(k, 0)) for k in ("win", "loss", "draw")},
            "matches": [player_ws_view(r) for r in rows if r["SK"].startswith("WSP#")],
        }

    def players_white_star_records(self, player_ids: list[str]) -> dict[str, dict[str, int]]:
        rows = self._batch_get([_key(f"PLAYER#{pid}", "WSREC") for pid in player_ids])
        return {r["PK"][7:]: {k: int(r.get(k, 0)) for k in ("win", "loss", "draw")} for r in rows}

    def acquire_lease(self, name: str, owner: str, ttl_s: int, now: float | None = None) -> bool:
        """Take a named lock until now+ttl_s. Succeeds if free, expired, or already ours."""
        t = int(now if now is not None else time.time())
        try:
            self.db.put_item(
                TableName=self.table,
                Item={**_key(f"LEASE#{name}", "LEASE"), "owner": _av(owner), "expires": _av(t + ttl_s)},
                ConditionExpression="attribute_not_exists(PK) OR expires < :now OR #o = :me",
                ExpressionAttributeValues=_vals(now=t, me=owner),
                ExpressionAttributeNames={"#o": "owner"},
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise
        return True

    def release_lease(self, name: str, owner: str) -> None:
        try:
            self.db.delete_item(
                TableName=self.table,
                Key=_key(f"LEASE#{name}", "LEASE"),
                ConditionExpression="#o = :me",
                ExpressionAttributeValues=_vals(me=owner),
                ExpressionAttributeNames={"#o": "owner"},
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise

    def get_state(self, key: str) -> str | None:
        res = self.db.get_item(TableName=self.table, Key=_key(f"STATE#{key}", "STATE"), ConsistentRead=True)
        return _plain(res["Item"]).get("value") if "Item" in res else None

    def set_state(self, key: str, value: str) -> None:
        self.db.put_item(TableName=self.table, Item={**_key(f"STATE#{key}", "STATE"), "value": _av(value)})

    # ------------------------------------------------------------------ reads
    def _query(self, limit: int | None = None, **kw: Any) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        args: dict[str, Any] = {"TableName": self.table, **kw}
        while True:
            if limit is not None:
                args["Limit"] = limit - len(out)
            res = self.db.query(**args)
            out += [_plain(i) for i in res.get("Items", [])]
            if "LastEvaluatedKey" not in res or (limit is not None and len(out) >= limit):
                return out
            args["ExclusiveStartKey"] = res["LastEvaluatedKey"]

    def _gsi(
        self,
        index: str,
        pk: str,
        prefix: str | None = None,
        limit: int | None = None,
        newest_first: bool = False,
    ) -> list[dict[str, Any]]:
        n = "1" if index == "GSI1" else "2"
        cond = f"GSI{n}PK = :pk" + (f" AND begins_with(GSI{n}SK, :pre)" if prefix else "")
        vals = _vals(pk=pk, **({"pre": prefix} if prefix else {}))
        return self._query(
            limit=limit,
            IndexName=index,
            KeyConditionExpression=cond,
            ExpressionAttributeValues=vals,
            ScanIndexForward=not newest_first,
        )

    def list_corps(self) -> list[dict[str, Any]]:
        corps = [_strip(c) for c in self._gsi("GSI1", "CORPS")]
        return sorted(corps, key=lambda c: name_key(c["name"]))

    def get_corp(self, corp_id: str) -> dict[str, Any] | None:
        res = self.db.batch_get_item(
            RequestItems={
                self.table: {
                    "Keys": [
                        _key(f"CORP#{corp_id}", "PROFILE"),
                        _key(f"CORP#{corp_id}", "WSSTATS"),
                        _key(f"CORP#{corp_id}", "WSWSTATS"),
                    ]
                }
            }
        )
        items = {i["SK"]: i for i in (_plain(x) for x in res["Responses"].get(self.table, []))}
        prof = items.get("PROFILE")
        if prof is None:
            return None
        ws = items.get("WSSTATS", {})
        ch = items.get("WSWSTATS")
        return {
            **_strip(prof),
            **{k: prof.get(k) for k in ("level", "xp", "badge", "level_as_of")},
            "tracked": prof.get("GSI1PK") == "CORPS",
            # The corp's own channel is complete and exact; the public feed keeps ~a month.
            "white_star_record": {r: int((ch or ws).get(r, 0)) for r in ("win", "loss", "draw")},
            "white_star_xp": int(ch.get("xp", 0)) if ch else None,
            "white_star_source": "channel" if ch else "public",
        }

    def corp_runs(self, corp_id: str, limit: int) -> list[dict[str, Any]]:
        rows = self._gsi("GSI1", f"CORP#{corp_id}", "RS#", limit=limit, newest_first=True)
        return [
            run_view(
                r["PK"][4:],
                r["corporation_id"],
                int(r["star_level"]),
                bool(r["dark"]),
                r.get("started_at"),
                r.get("ended_at"),
                r.get("points"),
                r.get("joined") or [],
                r.get("contributors") or [],
            )
            for r in rows
        ]

    def corp_members(self, corp_id: str) -> list[dict[str, Any]]:
        members = [_strip(p) for p in self._gsi("GSI1", f"CORP#{corp_id}", "PLAYER#")]
        totals = self._batch_get([_key(f"PLAYER#{p['player_id']}", "STATS#ALL") for p in members])
        by_pid = {t["PK"][7:]: t for t in totals}
        for p in members:
            t = by_pid.get(p["player_id"], {})
            p["total_runs"] = int(t.get("runs", 0))
            p["last_run_at"] = t.get("last_run_at")
            p["solo_runs"], p["shared_runs"] = int(t.get("solo_runs", 0)), int(t.get("shared_runs", 0))
        return sorted(members, key=lambda p: (-p["total_runs"], name_key(p["name"])))

    def _batch_get(self, keys: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
        keys = list(keys)
        out: list[dict[str, Any]] = []
        for i in range(0, len(keys), 100):
            req: dict[str, Any] = {self.table: {"Keys": keys[i : i + 100]}}
            while req:
                res = self.db.batch_get_item(RequestItems=req)
                out += [_plain(x) for x in res["Responses"].get(self.table, [])]
                req = res.get("UnprocessedKeys") or {}
        return out

    def _channel_ws(self, corp_id: str, limit: int) -> list[dict[str, Any]]:
        return self._gsi("GSI1", f"CORPWSW#{corp_id}", limit=limit, newest_first=True)

    def corp_channel_active_white_stars(
        self, corp_id: str, now: datetime | None = None
    ) -> list[dict[str, Any]]:
        t = now or datetime.now(UTC)
        return [channel_active_view(m) for m in self._channel_ws(corp_id, 5) if is_channel_active(m, t)]

    def corp_white_stars(self, corp_id: str, limit: int) -> list[dict[str, Any]]:
        ended = [m for m in self._channel_ws(corp_id, limit + 5) if m.get("ended_at")]
        if ended:
            ended.sort(key=lambda m: (m["ended_at"], m["white_star_id"]), reverse=True)
            return [channel_ws_view(m) for m in ended[:limit]]
        rows = self._query(
            limit=limit,
            KeyConditionExpression="PK = :pk AND begins_with(SK, :pre)",
            ExpressionAttributeValues=_vals(pk=f"CORP#{corp_id}", pre="WS#"),
            ScanIndexForward=False,
        )
        return [_strip(r) for r in rows]

    def recent_white_stars(self, limit: int) -> list[dict[str, Any]]:
        rows = self._gsi("GSI1", "WSALL", limit=limit, newest_first=True)
        return [
            {
                "match_id": r["match_id"],
                "ended_at": r["ended_at"],
                "corporation_id": r["corp1_id"],
                "corporation_name": r["corp1_name"],
                "score": r["score1"],
                "opponent_id": r["corp2_id"],
                "opponent_name": r["corp2_name"],
                "opponent_score": r["score2"],
                "result": result_for(int(r["score1"]), int(r["score2"])),
            }
            for r in rows
        ]

    _LIVE_FIELDS = (
        "solar_system_id",
        "start_time",
        "scheduled_end",
        "ended",
        "corporation",
        "opponent",
        "feed_updated",
    )

    def corp_live_white_stars(self, corp_id: str, limit: int) -> list[dict[str, Any]]:
        rows = self._query(
            limit=limit,
            KeyConditionExpression="PK = :pk AND begins_with(SK, :pre)",
            ExpressionAttributeValues=_vals(pk=f"CORP#{corp_id}", pre="WSLIVE#"),
            ScanIndexForward=False,
        )
        return [{k: r.get(k) for k in self._LIVE_FIELDS} for r in rows]

    def active_white_stars(self, limit: int) -> list[dict[str, Any]]:
        # Newest starts first; active matches are at most a few days old, so a bounded
        # read of recent matches is enough to find them all.
        rows = self._gsi("GSI1", "WSLIVEALL", limit=min(1000, limit * 5), newest_first=True)
        return [{k: r.get(k) for k in self._LIVE_FIELDS} for r in rows if not r.get("ended")][:limit]

    def corp_red_star_stats(self, corp_id: str) -> dict[str, Any] | None:
        res = self.db.get_item(TableName=self.table, Key=_key(f"CORP#{corp_id}", "RSSTATS"))
        return rs_stats_view(_plain(res["Item"])) if "Item" in res else None

    def red_star_events(self, limit: int) -> list[dict[str, Any]]:
        return [rs_event_view(r) for r in self._gsi("GSI1", "RSEVENTS", limit=limit, newest_first=True)]

    def red_star_event_players(self, event: str, limit: int) -> list[dict[str, Any]]:
        rows = self._query(
            KeyConditionExpression="PK = :pk AND begins_with(SK, :pre)",
            ExpressionAttributeValues=_vals(pk=f"RSEVENT#{event}", pre="PLAYER#"),
        )
        out = [player_event_view({"event": event, **r}) for r in rows]
        return sorted(out, key=lambda r: (-r["points"], r["name"] or ""))[:limit]

    def player_red_star_events(self, player_id: str) -> list[dict[str, Any]]:
        return [player_event_view(r) for r in self._gsi("GSI2", f"RSEP#{player_id}", newest_first=True)]

    def red_star_ranks(self, limit: int) -> list[dict[str, Any]]:
        return [rank_view(r) for r in self._gsi("GSI1", "RSERANKS", limit=limit, newest_first=True)]

    def record_red_star_rank(self, rank: dict[str, Any]) -> None:
        key = rank_key(rank)
        item = {
            **_key(f"RSERANK#{rank['event']}", f"CORP#{key}"),
            "GSI1PK": _av("RSERANKS"),
            "GSI1SK": _av(f"{rank['event']}#{key}"),
            **{
                k: _av(rank[k])
                for k in ("event", "name", "corporation_id", "place", "score")
                if rank.get(k) is not None
            },
        }
        self.db.put_item(TableName=self.table, Item=item)

    def record_imported_player_event(self, row: dict[str, Any]) -> None:
        pid = row.get("player_id")
        who = pid or f"name:{name_key(row['name'])}"
        item = {
            **_key(f"RSEVENT#{row['event']}", f"PLAYER#{who}"),
            "source": _av("import"),
            "points": _av(Decimal(str(row["points"]))),
            **{
                k: _av(row[k])
                for k in ("event", "name", "corporation_id", "runs", "covers_from")
                if row.get(k) is not None
            },
        }
        if pid:
            item |= {"player_id": _av(pid), "GSI2PK": _av(f"RSEP#{pid}"), "GSI2SK": _av(row["event"])}
        self.db.put_item(TableName=self.table, Item=item)

    def corp_progression(self, corp_id: str, limit: int) -> list[dict[str, Any]]:
        rows = self._query(
            limit=limit,
            KeyConditionExpression="PK = :pk AND begins_with(SK, :pre)",
            ExpressionAttributeValues=_vals(pk=f"CORP#{corp_id}", pre="LEVEL#"),
            ScanIndexForward=False,
        )
        return [{"as_of": r["as_of"], "level": r.get("level"), "xp": r.get("xp")} for r in rows]

    def get_player(self, player_id: str) -> dict[str, Any] | None:
        rows = self._query(
            KeyConditionExpression="PK = :pk", ExpressionAttributeValues=_vals(pk=f"PLAYER#{player_id}")
        )
        prof = next((r for r in rows if r["SK"] == "PROFILE"), None)
        if prof is None:
            return None
        stats = {r["SK"][6:]: stats_view(r) for r in rows if r["SK"].startswith("STATS#")}
        total = stats.pop("ALL", {"runs": 0})
        return {
            **_strip(prof),
            "total_runs": total["runs"],
            "solo_runs": total.get("solo_runs", 0),
            "shared_runs": total.get("shared_runs", 0),
            "stats": dict(sorted(stats.items())),
        }

    def find_player(self, name: str) -> list[dict[str, Any]]:
        return [_strip(p) for p in self._gsi("GSI2", f"PNAME#{name_key(name)}", limit=10)]

    def find_corp(self, name: str) -> list[dict[str, Any]]:
        return [_strip(c) for c in self._gsi("GSI2", f"CNAME#{name_key(name)}", limit=10)]
