# SPDX-License-Identifier: AGPL-3.0-only
"""The server copy of the SMS an ERI Messaggi app reads from its own phone (SPEC §360.7).

Per person, always: every route resolves the person through `norm_user` / `require_writable_user`
(the actor behind the request, never the bearer alone), so one person can neither write nor read
another's messages, and the shared scopes (family, agents) are refused. The copy is idempotent: the
id of a message is a hash of (conversation key, direction, normalised body, second of the provider
timestamp), so the app can re-send a batch after any interruption and nothing is stored twice. The
server never writes back to a phone, so there is no loop.

Message text is the stored data and never leaves the database: it is not logged, not echoed in an
error, not put in a URL. Deleting a conversation or everything is immediate; an optional retention
(`PHONE_SMS_RETENTION_DAYS`, 0 = keep) trims a person's old rows on each batch.
"""
from __future__ import annotations

import hashlib
import os
import re
import time
import unicodedata
from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .identity import norm_user, require_writable_user
from .store import get_pg_conn

router = APIRouter(prefix="/v1/phone-sms")

MAX_BATCH = 200
MAX_BODY = 20_000
MAX_KEY = 200
SHARED_SCOPES = {"family"}


def normalize_body(body: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", body)).strip()


def message_id(conv_key: str, direction: str, body: str, ts_ms: int) -> str:
    raw = "\x00".join((conv_key, direction, normalize_body(body), str(int(ts_ms) // 1000)))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:40]


def _like(q: str) -> str:
    return "%" + q.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


class PhoneSmsStore:
    """SQL over a DB-API connection factory (psycopg2 in production, a SQLite adapter in tests)."""

    def __init__(self, connect: Callable[[], Any]):
        self._connect = connect

    def _run(self, fn):
        conn = self._connect()
        try:
            cur = conn.cursor()
            out = fn(cur)
            conn.commit()
            cur.close()
            return out
        finally:
            conn.close()

    def upsert(self, user: str, rows: List[Dict[str, Any]], now_ms: int) -> int:
        def go(cur):
            inserted = 0
            for r in rows:
                cur.execute(
                    "INSERT INTO brain_phone_sms (user_id, msg_id, conv_key, address, direction, body, ts_ms, is_mms, received_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (user_id, msg_id) DO NOTHING",
                    (user, r["msg_id"], r["conv_key"], r["address"], r["direction"], r["body"], r["ts_ms"], bool(r["is_mms"]), now_ms))
                inserted += max(cur.rowcount, 0)
            return inserted
        return self._run(go)

    def conversations(self, user: str, limit: int) -> List[Dict[str, Any]]:
        def go(cur):
            cur.execute(
                "SELECT m.conv_key, m.address, m.direction, m.body, m.ts_ms, c.n FROM brain_phone_sms m "
                "JOIN (SELECT conv_key, MAX(ts_ms) AS mx, COUNT(*) AS n FROM brain_phone_sms WHERE user_id = %s GROUP BY conv_key) c "
                "ON c.conv_key = m.conv_key AND c.mx = m.ts_ms WHERE m.user_id = %s ORDER BY m.ts_ms DESC",
                (user, user))
            seen, out = set(), []
            for key, addr, direction, body, ts, n in cur.fetchall():
                if key in seen:
                    continue
                seen.add(key)
                out.append({"key": key, "address": addr, "last_direction": direction, "last_body": body[:200], "last_ts_ms": ts, "count": n})
            return out[:limit]
        return self._run(go)

    def messages(self, user: str, key: str, limit: int, before_ms: Optional[int]) -> List[Dict[str, Any]]:
        def go(cur):
            sql = "SELECT msg_id, address, direction, body, ts_ms, is_mms FROM brain_phone_sms WHERE user_id = %s AND conv_key = %s"
            args: list = [user, key]
            if before_ms is not None:
                sql += " AND ts_ms < %s"
                args.append(before_ms)
            cur.execute(sql + " ORDER BY ts_ms DESC LIMIT %s", args + [limit])
            rows = [{"id": a, "address": b, "direction": c, "body": d, "ts_ms": e, "is_mms": bool(f)} for a, b, c, d, e, f in cur.fetchall()]
            return list(reversed(rows))
        return self._run(go)

    def search(self, user: str, q: str, limit: int) -> List[Dict[str, Any]]:
        def go(cur):
            cur.execute(
                "SELECT conv_key, address, direction, body, ts_ms FROM brain_phone_sms WHERE user_id = %s "
                "AND lower(body) LIKE %s ESCAPE '\\' ORDER BY ts_ms DESC LIMIT %s", (user, _like(q), limit))
            return [{"key": a, "address": b, "direction": c, "body": d, "ts_ms": e} for a, b, c, d, e in cur.fetchall()]
        return self._run(go)

    def delete_conversation(self, user: str, key: str) -> int:
        return self._run(lambda cur: (cur.execute("DELETE FROM brain_phone_sms WHERE user_id = %s AND conv_key = %s", (user, key)), cur.rowcount)[1])

    def delete_all(self, user: str) -> int:
        return self._run(lambda cur: (cur.execute("DELETE FROM brain_phone_sms WHERE user_id = %s", (user,)), cur.rowcount)[1])

    def purge_older_than(self, user: str, cutoff_ms: int) -> int:
        return self._run(lambda cur: (cur.execute("DELETE FROM brain_phone_sms WHERE user_id = %s AND ts_ms < %s", (user, cutoff_ms)), cur.rowcount)[1])

    def status(self, user: str) -> Dict[str, Any]:
        def go(cur):
            cur.execute("SELECT COUNT(*), COALESCE(MAX(ts_ms), 0), COALESCE(MAX(received_at), 0) FROM brain_phone_sms WHERE user_id = %s", (user,))
            n, last_ts, last_recv = cur.fetchone()
            return {"count": int(n), "last_message_ms": int(last_ts), "last_sync_ms": int(last_recv)}
        return self._run(go)


def get_store() -> PhoneSmsStore:
    return PhoneSmsStore(get_pg_conn)


def _person(user_id: str, write: bool) -> str:
    u = require_writable_user(user_id) if write else norm_user(user_id)
    if u in SHARED_SCOPES:
        raise HTTPException(400, "phone SMS belong to one person", headers={"X-Error-Code": "phone_sms.personal_only"})
    return u


def _guard(fn):
    """DB failures become a calm generic error: never the SQL, never a row."""
    try:
        return fn()
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        if getattr(e, "pgcode", "") == "42P01":
            raise HTTPException(503, "phone SMS storage is not migrated yet", headers={"X-Error-Code": "phone_sms.not_migrated"})
        raise HTTPException(500, "internal server error")


class PhoneSmsIn(BaseModel):
    key: str = Field(min_length=1, max_length=MAX_KEY)
    address: str = Field(default="", max_length=MAX_KEY)
    direction: str
    body: str = Field(default="", max_length=MAX_BODY)
    ts_ms: int = Field(gt=0)
    is_mms: bool = False


class PhoneSmsBatch(BaseModel):
    user_id: str = ""
    messages: List[PhoneSmsIn] = Field(max_length=MAX_BATCH)


def _now_ms() -> int:
    return int(time.time() * 1000)


@router.post("/batch")
def post_batch(req: PhoneSmsBatch):
    user = _person(req.user_id, write=True)
    rows = []
    for m in req.messages:
        if m.direction not in ("in", "out"):
            raise HTTPException(422, "direction must be in or out")
        if not normalize_body(m.body):
            continue  # nothing to keep (an MMS with no text)
        rows.append({"msg_id": message_id(m.key, m.direction, m.body, m.ts_ms), "conv_key": m.key, "address": m.address,
                     "direction": m.direction, "body": m.body, "ts_ms": m.ts_ms, "is_mms": m.is_mms})
    now = _now_ms()

    def go():
        store = get_store()
        inserted = store.upsert(user, rows, now) if rows else 0
        days = int(os.getenv("PHONE_SMS_RETENTION_DAYS", "0") or 0)
        if days > 0:
            store.purge_older_than(user, now - days * 86_400_000)
        return {"received": len(req.messages), "stored": len(rows), "inserted": inserted}
    return _guard(go)


@router.get("/status")
def get_status(user_id: str = ""):
    user = _person(user_id, write=False)
    return _guard(lambda: get_store().status(user))


@router.get("/conversations")
def get_conversations(user_id: str = "", limit: int = 200):
    user = _person(user_id, write=False)
    return {"conversations": _guard(lambda: get_store().conversations(user, max(1, min(limit, 500))))}


@router.get("/conversations/{key:path}/messages")
def get_messages(key: str, user_id: str = "", limit: int = 200, before_ms: Optional[int] = None):
    user = _person(user_id, write=False)
    return {"messages": _guard(lambda: get_store().messages(user, key, max(1, min(limit, 500)), before_ms))}


@router.get("/search")
def get_search(q: str, user_id: str = "", limit: int = 50):
    user = _person(user_id, write=False)
    if len(q.strip()) < 2:
        raise HTTPException(422, "query too short")
    return {"results": _guard(lambda: get_store().search(user, q.strip(), max(1, min(limit, 200))))}


@router.delete("/conversations/{key:path}")
def delete_conversation(key: str, user_id: str = ""):
    user = _person(user_id, write=True)
    return {"deleted": _guard(lambda: get_store().delete_conversation(user, key))}


@router.delete("")
def delete_all(user_id: str = ""):
    """Right to erasure: everything the server holds of this person's phone SMS."""
    user = _person(user_id, write=True)
    return {"deleted": _guard(lambda: get_store().delete_all(user))}
