# SPDX-License-Identifier: MPL-2.0
"""Per-person READ audit (G5): every GET the service answers for an identified person leaves one record.

A record says WHO (the verified person), WHAT (the route template and the NAMES of the query parameters the route declares), WHEN, how it
went (HTTP status), how much came back (a row-count BUCKET) and how long it took. It never holds a query value, a search term, a path value,
an amount or any part of the response: the response is only counted. A parameter name the route does not declare is not stored either (it
is just counted), so a caller cannot smuggle text into the audit through a made-up name.

The person is the one the identity check verified: `identity.identify` leaves it in the ASGI scope. A request that never got identified
(401, 503, a public route) has no person and writes nothing. A failing audit store never fails or slows the read beyond a short timeout.

The person reads their OWN records at `GET /app/view/v1/audit/reads` (view/audit_routes.py). Retention: `purge` (cron or the hourly
opportunistic call), `FINANCE_READ_AUDIT_RETENTION_DAYS` days, default 365. Off with `FINANCE_READ_AUDIT=0`.
"""
from __future__ import annotations

import abc
import asyncio
import hashlib
import json
import logging
import os
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import parse_qsl

log = logging.getLogger("finance.audit.read")

SCHEMA_FILE = Path(__file__).with_name("native") / "schema_readaudit.sql"
SCOPE_KEY = "finance.audit_person"
NAME_RX = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,39}$")
MAX_COUNT_BYTES = 1_000_000          # bigger bodies are not parsed: they are in the top bucket
SKIP_PREFIXES = ("/health", "/.well-known")
WRITE_TIMEOUT_S = 2.0


def enabled(env: Optional[Dict[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return (env.get("FINANCE_READ_AUDIT") or "1").strip().lower() not in ("0", "false", "no", "off")


def retention_days(env: Optional[Dict[str, str]] = None) -> int:
    env = os.environ if env is None else env
    try:
        n = int((env.get("FINANCE_READ_AUDIT_RETENTION_DAYS") or "").strip() or 365)
    except ValueError:
        return 365
    return n if n >= 1 else 365


def bucket(n: int) -> str:
    if n <= 0:
        return "0"
    if n < 10:
        return "1-9"
    if n < 100:
        return "10-99"
    if n < 1000:
        return "100-999"
    return "1000+"


def count_rows(body: bytes, content_type: str) -> str:
    """A bucket for how many rows/lines came back. Looks at the shape only; nothing of the body is kept."""
    if not body:
        return "0"
    if "json" in content_type:
        try:
            d = json.loads(body)
        except ValueError:
            return bucket(body.count(b"\n") + 1)
        if isinstance(d, list):
            return bucket(len(d))
        if isinstance(d, dict):
            lists = [len(v) for v in d.values() if isinstance(v, list)]
            return bucket(sum(lists)) if lists else bucket(1)
        return bucket(1)
    return bucket(body.count(b"\n") + 1)


def declared_params(route: Any) -> set:
    """Query parameter names the route declares (name or alias), from FastAPI's own dependency tree."""
    out: set = set()
    dep = getattr(route, "dependant", None)

    def walk(d: Any) -> None:
        for p in getattr(d, "query_params", []) or []:
            out.add(getattr(p, "alias", None) or p.name)
        for sub in getattr(d, "dependencies", []) or []:
            walk(sub)
    if dep is not None:
        walk(dep)
    return out


@dataclass
class ReadRecord:
    person: str
    route: str
    method: str = "GET"
    params: List[str] = field(default_factory=list)
    unknown: int = 0
    status: int = 0
    rows_bucket: str = "0"
    duration_ms: int = 0
    at: Optional[datetime] = None


def ref(person: str) -> str:
    return hashlib.sha256(("finance-audit:" + person).encode()).hexdigest()[:8]


class ReadAuditStore(abc.ABC):
    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...

    @abc.abstractmethod
    async def add(self, rec: ReadRecord) -> None: ...

    @abc.abstractmethod
    async def list(self, person: str, limit: int, before: Optional[int]) -> List[Dict[str, Any]]:
        """The person's OWN records, newest first."""

    @abc.abstractmethod
    async def purge(self, older_than: datetime) -> int: ...


class MemoryReadAudit(ReadAuditStore):
    def __init__(self) -> None:
        self.rows: List[Dict[str, Any]] = []

    async def ensure_schema(self) -> None:
        return None

    async def add(self, rec: ReadRecord) -> None:
        self.rows.append({**asdict(rec), "id": len(self.rows) + 1, "at": rec.at or datetime.now(timezone.utc)})

    async def list(self, person, limit, before):
        rows = [r for r in self.rows if r["person"] == person and (before is None or r["id"] < before)]
        return [dict(r) for r in sorted(rows, key=lambda r: -r["id"])[:limit]]

    async def purge(self, older_than):
        keep = [r for r in self.rows if r["at"] >= older_than]
        n = len(self.rows) - len(keep)
        self.rows = keep
        return n


SQL_ADD = ("INSERT INTO finance.read_audit (person, at, method, route, params, unknown, status, rows_bucket, duration_ms) "
           "VALUES (%(person)s, %(at)s, %(method)s, %(route)s, %(params)s, %(unknown)s, %(status)s, %(rows_bucket)s, %(duration_ms)s)")
SQL_LIST = ("SELECT id, at, method, route, params, unknown, status, rows_bucket, duration_ms FROM finance.read_audit "
            "WHERE person = %(person)s AND (%(before)s::bigint IS NULL OR id < %(before)s) ORDER BY id DESC LIMIT %(limit)s")
SQL_PURGE = "DELETE FROM finance.read_audit WHERE at < %(t)s"
STATEMENTS = (SQL_ADD, SQL_LIST, SQL_PURGE)


class PgReadAudit(ReadAuditStore):
    def __init__(self, dsn: str):
        from .native.store import PgStore
        self._pg = PgStore(dsn)
        self._ready = False

    async def _run(self, sql: str, params: Dict[str, Any], fetch: bool = False) -> Tuple[List[Dict[str, Any]], int]:
        from .native.store import StoreError
        if sql not in STATEMENTS:
            raise StoreError("statement not allowed")
        conn = await self._pg._connect()
        try:
            async with conn.cursor() as cur:
                await cur.execute(sql, params)
                rows = list(await cur.fetchall()) if fetch else []
                n = cur.rowcount
            await conn.commit()
            return rows, n
        except Exception as e:  # noqa: BLE001 - never echo a value
            await conn.rollback()
            raise StoreError(f"read audit query failed ({type(e).__name__})") from None
        finally:
            await conn.close()

    async def ensure_schema(self) -> None:
        from .native.store import StoreError
        conn = await self._pg._connect()
        try:
            async with conn.cursor() as cur:
                await cur.execute(SCHEMA_FILE.read_text(encoding="utf-8"))
            await conn.commit()
            self._ready = True
        except Exception as e:  # noqa: BLE001
            await conn.rollback()
            raise StoreError(f"could not create the read audit table ({type(e).__name__})") from None
        finally:
            await conn.close()

    async def add(self, rec: ReadRecord) -> None:
        if not self._ready:
            await self.ensure_schema()
        await self._run(SQL_ADD, {**asdict(rec), "at": rec.at or datetime.now(timezone.utc)})

    async def list(self, person, limit, before):
        rows, _ = await self._run(SQL_LIST, {"person": person, "limit": limit, "before": before}, fetch=True)
        return [dict(r) for r in rows]

    async def purge(self, older_than):
        _, n = await self._run(SQL_PURGE, {"t": older_than})
        return max(n, 0)


_LAST_PURGE = {"at": 0.0}


def store_for(app: Any) -> Optional[ReadAuditStore]:
    """A test's (`app.state.read_audit`) or the Postgres one (created once) when a native store DSN exists; None = log only."""
    st = getattr(app.state, "read_audit", None)
    if st is not None:
        return st
    from .native.store import dsn_from_env
    dsn = dsn_from_env()
    if not dsn:
        return None
    st = PgReadAudit(dsn)
    app.state.read_audit = st
    return st


async def maybe_purge(store: ReadAuditStore, now: Optional[float] = None) -> None:
    """At most once an hour per process: old records go without a dedicated cron line (the CLI does it on demand too)."""
    t = time.monotonic() if now is None else now
    if t - _LAST_PURGE["at"] < 3600 and _LAST_PURGE["at"]:
        return
    _LAST_PURGE["at"] = t
    await store.purge(datetime.now(timezone.utc) - timedelta(days=retention_days()))


class ReadAuditMiddleware:
    """Pure ASGI (no body buffering beyond a bounded copy used for the count; the response is passed through untouched)."""

    def __init__(self, app: Any):
        self.app = app

    async def __call__(self, scope: Dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope.get("method") != "GET" or not enabled() or scope["path"].startswith(SKIP_PREFIXES):
            await self.app(scope, receive, send)
            return
        t0 = time.perf_counter()
        st = {"status": 0, "ctype": "", "body": bytearray(), "big": False}

        async def spy(msg: Dict[str, Any]) -> None:
            if msg["type"] == "http.response.start":
                st["status"] = int(msg["status"])
                for k, v in msg.get("headers") or []:
                    if k.lower() == b"content-type":
                        st["ctype"] = v.decode("latin-1").lower()
            elif msg["type"] == "http.response.body" and not st["big"]:
                st["body"] += msg.get("body") or b""
                if len(st["body"]) > MAX_COUNT_BYTES:
                    st["big"] = True
                    st["body"] = bytearray()
            await send(msg)

        try:
            await self.app(scope, receive, spy)
        finally:
            await self._record(scope, st, t0)

    async def _record(self, scope: Dict[str, Any], st: Dict[str, Any], t0: float) -> None:
        person = scope.get(SCOPE_KEY)
        if not person or not st["status"]:
            return
        try:
            route = scope.get("route")
            template = getattr(route, "path", None) or "unmatched"
            declared = declared_params(route) if route is not None else set()
            names = {k for k, _ in parse_qsl((scope.get("query_string") or b"").decode("latin-1"), keep_blank_values=True)}
            known = sorted(n for n in names if n in declared and NAME_RX.match(n))
            rec = ReadRecord(person=person, route=template, params=known, unknown=len(names) - len(known), status=st["status"],
                             rows_bucket="1000+" if st["big"] else count_rows(bytes(st["body"]), st["ctype"]),
                             duration_ms=int((time.perf_counter() - t0) * 1000), at=datetime.now(timezone.utc))
            log.info("read person=%s route=%s params=%s status=%s rows=%s ms=%s", ref(person), template, ",".join(known) or "-",
                     rec.status, rec.rows_bucket, rec.duration_ms)
            store = store_for(scope["app"])
            if store is None:
                return
            await asyncio.wait_for(store.add(rec), WRITE_TIMEOUT_S)
            await asyncio.wait_for(maybe_purge(store), WRITE_TIMEOUT_S)
        except Exception as e:  # noqa: BLE001 - the audit never fails a read; the type only, never the message
            log.warning("read audit not written (%s)", type(e).__name__)


def install(app: Any) -> None:
    app.add_middleware(ReadAuditMiddleware)


def note_person(request: Any, person: str) -> None:
    """Called by `identity.identify` once the caller is verified: the middleware reads it after the response."""
    try:
        request.scope[SCOPE_KEY] = person
    except Exception:  # noqa: BLE001
        pass


async def _main(argv: Optional[Sequence[str]] = None) -> int:  # pragma: no cover
    import argparse
    from .native.store import dsn_from_env
    ap = argparse.ArgumentParser(prog="python -m finance_agent.readaudit")
    ap.add_argument("cmd", choices=["purge"])
    ap.add_argument("--days", type=int, default=0, help="keep this many days (default: FINANCE_READ_AUDIT_RETENTION_DAYS or 365)")
    a = ap.parse_args(argv)
    st = PgReadAudit(dsn_from_env())
    await st.ensure_schema()
    n = await st.purge(datetime.now(timezone.utc) - timedelta(days=a.days or retention_days()))
    print(f"purged={n}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    import sys
    sys.exit(asyncio.run(_main()))
