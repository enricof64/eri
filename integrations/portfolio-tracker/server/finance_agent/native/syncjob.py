# SPDX-License-Identifier: MPL-2.0
"""The scheduled bank sync (G4): `python -m finance_agent.native.syncjob run|health|status`.

One pass = for every person in native mode and every linked, non-pending connection: if it is due, run the SAME incremental
sync as `native.sync` (`sync_all`, under the call guard of SPEC §932, one connection at a time) and record the outcome in a
per-connection status table. Around it:

* a lock: one pass at a time (Postgres advisory lock held for the whole pass; the host cron adds `flock` as well);
* backoff: a failure moves `next_run_at` out (interval x 2^(streak-1), capped); a success moves it one interval ahead; a connection
  that is not due is skipped (`--force` overrides); a pass that crashes half-way leaves the others untouched;
* consent tracking: days left on every connection that has an end date; alarms at 14 / 7 / 3 / 1 days and when it is over, and on a
  failure streak; delivered through brain-assist's internal notify (one person, their own preferences), each alarm once;
* logs and notifications without amounts, descriptions, bank error texts or account numbers: codes, counts and an opaque person ref.

This module does not choose a provider or de-duplicate anything: it calls `sync_all`, which calls the existing connector interface.
"""
from __future__ import annotations

import abc
import asyncio
import contextlib
import hashlib
import logging
import re
import math
import os
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, Sequence, Tuple

from . import enabled
from .model import Connection
from .store import NativeStore, StoreError

log = logging.getLogger("finance-agent.syncjob")

THRESHOLDS = (14, 7, 3, 1)          # days left on a consent: one alarm per threshold crossed
STREAK_ALARM = 3                    # consecutive failed runs before the person is told
LOCK_KEY = 7355120                  # pg_advisory_lock key of the pass
SCHEMA_FILE = Path(__file__).with_name("schema_syncjob.sql")

# result codes of one connection's run (`last_result`); the first group counts as a failure for the streak
FAILURES = ("consent_expired", "rate_limited", "provider_error", "provider_unconfigured", "ledger_unavailable", "raw_ledger", "derive_required", "derive_blocked", "unexpected")
NEUTRAL = ("deferred", "no_accounts")      # the guard or the data left nothing to do: not a failure, not a success


def _utc() -> datetime:
    return datetime.now(timezone.utc)


def _hours(name: str, default: float, env: Optional[Dict[str, str]] = None) -> float:
    env = os.environ if env is None else env
    try:
        v = float((env.get(name) or "").strip() or default)
    except ValueError:
        return default
    return v if v > 0 else default


def interval(env: Optional[Dict[str, str]] = None) -> timedelta:
    return timedelta(hours=_hours("FINANCE_SYNC_INTERVAL_HOURS", 6, env))


def backoff_cap(env: Optional[Dict[str, str]] = None) -> timedelta:
    return timedelta(hours=_hours("FINANCE_SYNC_BACKOFF_CAP_HOURS", 24, env))


def pass_timeout(env: Optional[Dict[str, str]] = None) -> float:
    """Seconds one `run` may take overall (FINANCE_SYNC_PASS_TIMEOUT_MINUTES, default 20): a hung bank call must not hang the cron."""
    return _hours("FINANCE_SYNC_PASS_TIMEOUT_MINUTES", 20, env) * 60


def ref(value: str) -> str:
    """An opaque, stable stand-in for a person or a connection id in a log line."""
    return hashlib.sha256(("finance-sync:" + (value or "")).encode()).hexdigest()[:8]


def next_delay(streak: int, base: timedelta, cap: timedelta) -> timedelta:
    """0 failures = one interval; then interval x 2^(streak-1), never above the cap (and never below the interval)."""
    if streak <= 0:
        return base
    return min(max(cap, base), base * (2 ** min(streak - 1, 16)))


# ── the status store ───────────────────────────────────────────────────────────────────────────────────────────────

class SyncStatusStore(abc.ABC):
    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...

    @abc.abstractmethod
    def lock(self) -> "contextlib.AbstractAsyncContextManager[bool]":
        """Yields True when this process holds the single-pass lock, False when another pass is running."""

    @abc.abstractmethod
    async def get(self, connection_id: str) -> Optional[Dict[str, Any]]: ...

    @abc.abstractmethod
    async def rows(self, person: Optional[str] = None) -> List[Dict[str, Any]]: ...

    @abc.abstractmethod
    async def put(self, row: Dict[str, Any]) -> None: ...

    @abc.abstractmethod
    async def alarm_sent(self, connection_id: str, kind: str, token: str) -> bool: ...

    @abc.abstractmethod
    async def alarm_mark(self, connection_id: str, kind: str, token: str, now: datetime) -> None: ...

    @abc.abstractmethod
    async def pass_start(self, now: datetime) -> None: ...

    @abc.abstractmethod
    async def pass_end(self, now: datetime, persons: int, connections: int, failed: int) -> None: ...

    @abc.abstractmethod
    async def last_pass(self) -> Optional[Dict[str, Any]]: ...


class MemorySyncStatus(SyncStatusStore):
    """In-process: the tests, and nothing else."""

    def __init__(self) -> None:
        self._rows: Dict[str, Dict[str, Any]] = {}
        self._alarms: Dict[Tuple[str, str, str], datetime] = {}
        self._pass: Optional[Dict[str, Any]] = None
        self._held = False

    async def ensure_schema(self) -> None:
        return None

    @contextlib.asynccontextmanager
    async def lock(self) -> AsyncIterator[bool]:
        if self._held:
            yield False
            return
        self._held = True
        try:
            yield True
        finally:
            self._held = False

    async def get(self, connection_id):
        r = self._rows.get(connection_id)
        return dict(r) if r else None

    async def rows(self, person=None):
        return [dict(r) for r in self._rows.values() if person is None or r["person"] == person]

    async def put(self, row):
        self._rows[row["connection_id"]] = dict(row)

    async def alarm_sent(self, connection_id, kind, token):
        return (connection_id, kind, token) in self._alarms

    async def alarm_mark(self, connection_id, kind, token, now):
        self._alarms[(connection_id, kind, token)] = now

    async def pass_start(self, now):
        self._pass = {**(self._pass or {}), "started_at": now}

    async def pass_end(self, now, persons, connections, failed):
        self._pass = {"started_at": (self._pass or {}).get("started_at"), "finished_at": now, "persons": persons,
                      "connections": connections, "failed": failed}

    async def last_pass(self):
        return dict(self._pass) if self._pass else None


SQL_GET = "SELECT * FROM finance.sync_status WHERE connection_id = %(c)s"
SQL_ROWS = "SELECT * FROM finance.sync_status WHERE (%(p)s::text IS NULL OR person = %(p)s) ORDER BY connection_id"
SQL_PUT = ("INSERT INTO finance.sync_status (connection_id, person, provider, last_run_at, last_success_at, last_result, last_error_class, "
           "failure_streak, next_run_at, updated_at) VALUES (%(connection_id)s, %(person)s, %(provider)s, %(last_run_at)s, "
           "%(last_success_at)s, %(last_result)s, %(last_error_class)s, %(failure_streak)s, %(next_run_at)s, now()) "
           "ON CONFLICT (connection_id) DO UPDATE SET person = EXCLUDED.person, provider = EXCLUDED.provider, "
           "last_run_at = EXCLUDED.last_run_at, last_success_at = EXCLUDED.last_success_at, last_result = EXCLUDED.last_result, "
           "last_error_class = EXCLUDED.last_error_class, failure_streak = EXCLUDED.failure_streak, "
           "next_run_at = EXCLUDED.next_run_at, updated_at = now()")
SQL_ALARM_GET = "SELECT 1 AS x FROM finance.sync_alarm WHERE connection_id = %(c)s AND kind = %(k)s AND token = %(t)s"
SQL_ALARM_PUT = ("INSERT INTO finance.sync_alarm (connection_id, kind, token, sent_at) VALUES (%(c)s, %(k)s, %(t)s, %(now)s) "
                 "ON CONFLICT DO NOTHING")
SQL_PASS_START = ("INSERT INTO finance.sync_pass (id, started_at) VALUES (1, %(now)s) "
                  "ON CONFLICT (id) DO UPDATE SET started_at = EXCLUDED.started_at")
SQL_PASS_END = ("INSERT INTO finance.sync_pass (id, started_at, finished_at, persons, connections, failed) "
                "VALUES (1, %(now)s, %(now)s, %(p)s, %(c)s, %(f)s) "
                "ON CONFLICT (id) DO UPDATE SET finished_at = EXCLUDED.finished_at, persons = EXCLUDED.persons, "
                "connections = EXCLUDED.connections, failed = EXCLUDED.failed")
SQL_PASS_GET = "SELECT * FROM finance.sync_pass WHERE id = 1"
SQL_LOCK = "SELECT pg_try_advisory_lock(%(k)s) AS got"
SQL_UNLOCK = "SELECT pg_advisory_unlock(%(k)s)"
SYNC_STATEMENTS = (SQL_GET, SQL_ROWS, SQL_PUT, SQL_ALARM_GET, SQL_ALARM_PUT, SQL_PASS_START, SQL_PASS_END, SQL_PASS_GET, SQL_LOCK, SQL_UNLOCK)
_COLS = ("connection_id", "person", "provider", "last_run_at", "last_success_at", "last_result", "last_error_class", "failure_streak",
         "next_run_at")


class PgSyncStatus(SyncStatusStore):
    """Postgres through the lazily imported psycopg connection of `PgStore`. Only the vetted statements above run, always bound."""

    def __init__(self, dsn: str):
        self._pg = _pg_store(dsn)

    async def _run(self, steps: Sequence[Tuple[str, Dict[str, Any]]], fetch: bool = False) -> List[Dict[str, Any]]:
        for sql, _ in steps:
            if sql not in SYNC_STATEMENTS:
                raise StoreError("statement not allowed")
        conn = await self._pg._connect()
        try:
            rows: List[Dict[str, Any]] = []
            async with conn.cursor() as cur:
                for sql, params in steps:
                    await cur.execute(sql, params)
                    if fetch:
                        rows = list(await cur.fetchall())
            await conn.commit()
            return rows
        except Exception as e:  # noqa: BLE001 - never echo the DSN or a row
            await conn.rollback()
            raise StoreError(f"sync status query failed ({type(e).__name__})") from None
        finally:
            await conn.close()

    async def ensure_schema(self) -> None:
        conn = await self._pg._connect()
        try:
            async with conn.cursor() as cur:
                await cur.execute(SCHEMA_FILE.read_text(encoding="utf-8"))
            await conn.commit()
        except Exception as e:  # noqa: BLE001
            await conn.rollback()
            raise StoreError(f"could not create the sync status tables ({type(e).__name__})") from None
        finally:
            await conn.close()

    @contextlib.asynccontextmanager
    async def lock(self) -> AsyncIterator[bool]:
        conn = await self._pg._connect()
        got = False
        try:
            await conn.set_autocommit(True)         # a session lock must outlive any transaction (and the idle-in-transaction timeout)
            async with conn.cursor() as cur:
                await cur.execute(SQL_LOCK, {"k": LOCK_KEY})
                got = bool((await cur.fetchone() or {}).get("got"))
            yield got
        except StoreError:
            raise
        except Exception as e:  # noqa: BLE001
            raise StoreError(f"sync lock failed ({type(e).__name__})") from None
        finally:
            try:
                if got:
                    async with conn.cursor() as cur:
                        await cur.execute(SQL_UNLOCK, {"k": LOCK_KEY})
            finally:
                await conn.close()                  # closing the session releases the lock anyway

    async def get(self, connection_id):
        rows = await self._run([(SQL_GET, {"c": connection_id})], fetch=True)
        return _row(rows[0]) if rows else None

    async def rows(self, person=None):
        return [_row(r) for r in await self._run([(SQL_ROWS, {"p": person})], fetch=True)]

    async def put(self, row):
        await self._run([(SQL_PUT, {k: row.get(k) for k in _COLS})])

    async def alarm_sent(self, connection_id, kind, token):
        return bool(await self._run([(SQL_ALARM_GET, {"c": connection_id, "k": kind, "t": token})], fetch=True))

    async def alarm_mark(self, connection_id, kind, token, now):
        await self._run([(SQL_ALARM_PUT, {"c": connection_id, "k": kind, "t": token, "now": now})])

    async def pass_start(self, now):
        await self._run([(SQL_PASS_START, {"now": now})])

    async def pass_end(self, now, persons, connections, failed):
        await self._run([(SQL_PASS_END, {"now": now, "p": persons, "c": connections, "f": failed})])

    async def last_pass(self):
        rows = await self._run([(SQL_PASS_GET, {})], fetch=True)
        return dict(rows[0]) if rows else None


def _pg_store(dsn: str):
    from .store import PgStore
    return PgStore(dsn)


def _row(r: Dict[str, Any]) -> Dict[str, Any]:
    return {k: r.get(k) for k in _COLS}


# ── notification ───────────────────────────────────────────────────────────────────────────────────────────────────

Notifier = Callable[[str, str, str], "asyncio.Future[bool]"]       # (person, title, body) -> delivered?


class AssistNotifier:
    """brain-assist's scoped notify route (`POST /v1/internal/finance-notify`): ONE person, whose own notification preferences decide the channel.
    `FINANCE_NOTIFY_URL` (brain-assist's base URL) and `FINANCE_NOTIFY_TOKEN_FILE` (a file outside the repo, 0600, holding the secret of
    THAT route only: never brain-assist's internal token, which also opens erase and export).
    Unconfigured or unreachable: returns False (the alarm is NOT marked as sent, the next pass tries again) and logs a code."""

    def __init__(self, base_url: str, token_file: str):
        self.base_url, self.token_file = base_url.rstrip("/"), token_file

    @classmethod
    def from_env(cls, env: Optional[Dict[str, str]] = None) -> "AssistNotifier":
        env = os.environ if env is None else env
        return cls((env.get("FINANCE_NOTIFY_URL") or "").strip(), (env.get("FINANCE_NOTIFY_TOKEN_FILE") or "").strip())

    async def __call__(self, person: str, title: str, body: str) -> bool:
        if not self.base_url or not self.token_file:
            log.warning("notify: not configured (FINANCE_NOTIFY_URL, FINANCE_NOTIFY_TOKEN_FILE)")
            return False
        try:
            token = Path(self.token_file).read_text(encoding="utf-8").strip()
        except OSError:
            log.warning("notify: token file unreadable")
            return False
        if not token:
            return False
        try:
            import httpx
            async with httpx.AsyncClient(timeout=10) as cl:
                r = await cl.post(f"{self.base_url}/v1/internal/finance-notify",
                                  headers={"Authorization": f"Bearer {token}"},
                                  json={"user_id": person, "title": title, "body": body, "severity": "warning"})
        except Exception as e:  # noqa: BLE001 - never log the URL or the token
            log.warning("notify: delivery failed (%s)", type(e).__name__)
            return False
        if r.status_code >= 300:
            log.warning("notify: delivery refused (HTTP %s)", r.status_code)
            return False
        return True


# ── the pass ───────────────────────────────────────────────────────────────────────────────────────────────────────

@dataclass
class PassReport:
    locked: bool = True
    persons: int = 0
    connections: int = 0
    synced: int = 0
    skipped_not_due: int = 0
    failed: int = 0
    alarms_sent: int = 0
    alarms_pending: int = 0         # due but not delivered (notifier down): tried again next pass
    needs_review: int = 0           # accounts whose bank rows wait for a person (derive refused / ledger unsure): not a bank failure
    planned: List[str] = field(default_factory=list)       # --dry-run: one line per connection that would run
    error_classes: List[str] = field(default_factory=list)  # the stored class of every failed connection, for the summary line


def days_left(end: Optional[datetime], now: datetime) -> Optional[int]:
    """Whole days left on a consent (rounded up); None without an end date; 0 or less once it is over."""
    if end is None:
        return None
    return math.ceil((end - now).total_seconds() / 86400)


_PROVIDER_CODE = re.compile(r"\bprovider_error(?::[0-9A-Za-z_]+)*")


def _error_detail(errors) -> str:
    """The stored class of a provider failure: `provider_error` plus the HTTP status, the call and the provider's enum code when the
    report carries them (`provider_error:400:transactions`). Never a message. Several failures: the first one."""
    m = _PROVIDER_CODE.search(" ".join(errors))
    return m.group(0) if m else "provider_error"


def classify(rep, conn_after: Optional[Connection], blocked: bool = False) -> Tuple[str, str]:
    """(result code, error class). The class never carries the bank's own text."""
    if rep.expired or (conn_after is not None and conn_after.state == "expired"):
        return "consent_expired", "consent_expired"
    if rep.errors and all("needs_review" in e for e in rep.errors):
        return "needs_review", "needs_review"          # the bank answered; rows wait for a person: NOT a connection problem
    if rep.errors:
        text = " ".join(rep.errors).lower()
        for needle, code in (("call ledger unavailable", "ledger_unavailable"), ("not configured", "provider_unconfigured"),
                             ("provider_unconfigured", "provider_unconfigured"),
                             ("derive_required", "derive_required"), ("derive: ambiguous", "derive_blocked"), ("raw ledger", "raw_ledger")):
            if needle in text:
                return code, code
        return "provider_error", _error_detail(rep.errors)
    if rep.accounts:
        return "ok", ""
    if blocked or any(d.rpartition(": ")[2] in ("blocked", "rate_limited") for d in rep.deferred):
        return "rate_limited", "rate_limited"
    if rep.deferred:
        return "deferred", ""
    return "no_accounts", ""


async def _alarm(status: SyncStatusStore, notifier: Notifier, conn: Connection, kind: str, token: str, title: str, body: str,
                 now: datetime, rep: PassReport) -> None:
    if await status.alarm_sent(conn.id, kind, token):
        return
    try:
        ok = await notifier(conn.person, title, body)
    except Exception as e:  # noqa: BLE001 - an alarm must never stop the pass
        log.warning("alarm: notifier failed (%s)", type(e).__name__)
        ok = False
    if ok:
        await status.alarm_mark(conn.id, kind, token, now)
        rep.alarms_sent += 1
        log.info("alarm sent kind=%s person=%s conn=%s", kind, ref(conn.person), ref(conn.id))
    else:
        rep.alarms_pending += 1


async def consent_alarms(status: SyncStatusStore, notifier: Notifier, conn: Connection, now: datetime, rep: PassReport) -> None:
    """One alarm per threshold crossed (the smallest, when several are crossed at once), once per consent end; one when it is over."""
    d = days_left(conn.consent_expires_at, now)
    if d is None:
        return
    label = conn.institution_name or "a bank"
    end = conn.consent_expires_at.date().isoformat()
    if d <= 0:
        await _alarm(status, notifier, conn, "expired", end, "Bank consent over",
                     f"The consent for {label} is over and its movements are no longer updated. Link the bank again in ERI Finance.",
                     now, rep)
        return
    crossed = [t for t in THRESHOLDS if d <= t]
    if crossed:
        t = min(crossed)
        unit = "day" if d == 1 else "days"
        await _alarm(status, notifier, conn, "consent", f"{t}:{end}", "Bank consent ending",
                     f"The consent for {label} ends in {d} {unit} ({end}). Renew it in ERI Finance to keep the movements updating.",
                     now, rep)


async def streak_alarm(status: SyncStatusStore, notifier: Notifier, conn: Connection, row: Dict[str, Any], now: datetime,
                       rep: PassReport) -> None:
    if row["failure_streak"] < STREAK_ALARM or row["last_error_class"] in ("", "consent_expired"):
        return                                      # an expired consent has its own alarm
    since = row["last_success_at"].isoformat() if row.get("last_success_at") else "never"
    await _alarm(status, notifier, conn, "streak", since, "Bank sync failing",
                 f"The sync of {conn.institution_name or 'a bank'} has failed {row['failure_streak']} times in a row "
                 f"({row['last_error_class']}). Open ERI Finance and check the connection.", now, rep)


def person_is_native(person: str) -> bool:
    """Native mode for a person who has native connections: the stored choice wins; `wrapper` means the external workflow feeds them."""
    from . import wiring
    return wiring.mode_for(person, wealthfolio_linked=False) == "native"


async def run_pass(store: NativeStore, status: SyncStatusStore, provider_for: Callable[[str], Any], today: date, *, ledger=None,
                   notifier: Optional[Notifier] = None, now: Optional[datetime] = None, person: Optional[str] = None,
                   connection_id: Optional[str] = None, dry_run: bool = False, force: bool = False, raw=None, raw_planned: bool = False, deriver=None,
                   is_native: Callable[[str], bool] = person_is_native, env: Optional[Dict[str, str]] = None) -> PassReport:
    """One pass. The caller holds the lock (`status.lock()`); this function never raises for one bad connection."""
    from .sync import sync_all
    now = now or _utc()
    base, cap = interval(env), backoff_cap(env)
    rep = PassReport()
    notifier = notifier or AssistNotifier.from_env(env)
    if not dry_run:
        await status.pass_start(now)
    conns = [c for c in await store.connections(person) if c.state != "pending" and (not connection_id or c.id == connection_id)]
    people = sorted({c.person for c in conns if is_native(c.person)})
    rep.persons = len(people)
    for c in sorted(conns, key=lambda x: (x.person, x.id)):
        if c.person not in people:
            continue
        rep.connections += 1
        row = await status.get(c.id) or {"connection_id": c.id, "person": c.person, "provider": c.provider, "last_run_at": None,
                                         "last_success_at": None, "last_result": "", "last_error_class": "", "failure_streak": 0,
                                         "next_run_at": None}
        due = force or row["next_run_at"] is None or row["next_run_at"] <= now
        if dry_run:
            rep.planned.append(f"conn={ref(c.id)} person={ref(c.person)} {'due' if due else 'not_due'}")
            continue
        await consent_alarms(status, notifier, c, now, rep)
        if not due:
            rep.skipped_not_due += 1
            continue
        try:
            res = await sync_all(store, provider_for, today, person=c.person, now=now, raw=raw, ledger=ledger, connection_id=c.id,
                                 raw_planned=raw_planned, deriver=deriver)
            after = next((x for x in await store.connections(c.person) if x.id == c.id), None)
            blocked_until = None
            code, cls = classify(res, after)
            rep.needs_review += getattr(res, "needs_review", 0)
            if code == "rate_limited" and ledger is not None:
                try:
                    blocked_until = await ledger.blocked_until(c.id, now)
                except StoreError:
                    blocked_until = None
        except Exception as e:  # noqa: BLE001 - one connection never stops the others; the type only, never the message
            code, cls, blocked_until, after = "unexpected", "unexpected", None, c
            log.warning("sync crashed conn=%s (%s)", ref(c.id), type(e).__name__)
        row.update(person=c.person, provider=c.provider, last_run_at=now, last_result=code)
        if code in FAILURES or code == "needs_review":
            row["last_error_class"] = cls
        elif code == "ok":
            row["last_error_class"] = ""
        # a neutral result (deferred, not due) says nothing about the failure before it: its class stays until a success or a new failure
        if code in FAILURES:
            row["failure_streak"] = int(row["failure_streak"]) + 1
            row["next_run_at"] = max(now + next_delay(row["failure_streak"], base, cap), blocked_until or now)
            rep.failed += 1
            rep.error_classes.append(cls)
        elif code == "ok":
            row["failure_streak"], row["last_success_at"] = 0, now
            row["next_run_at"] = now + base
            rep.synced += 1
        else:                                       # neutral: the guard or the data left nothing to do; ask again after one interval
            row["next_run_at"] = now + base
        await status.put(row)
        log.info("synced person=%s conn=%s result=%s streak=%s", ref(c.person), ref(c.id), code, row["failure_streak"])
        await streak_alarm(status, notifier, after or c, row, now, rep)
        if code == "needs_review":
            await _alarm(status, notifier, after or c, "review", now.date().isoformat(), "Bank movements need review",
                         f"Some movements of {c.institution_name or 'a bank'} are waiting for your review and are not in your accounts yet. "
                         f"The connection itself works. Open ERI Finance to look at them.", now, rep)
    if not dry_run:
        await status.pass_end(now, rep.persons, rep.connections, rep.failed)
    return rep


async def _link_transfers() -> None:
    """After a pass that synced something: link the movements between the person's own accounts (`plan.sync_link`). The bank sync is already done and
    recorded: a failure here is one printed line, never a failed pass."""
    try:
        from ..plan import run as plan_run
        await asyncio.wait_for(plan_run.link_all(), timeout=300)
    except Exception as e:  # noqa: BLE001 - never fails the sync; the type only
        print(f"transfer links: error_{type(e).__name__}")


async def health(store: NativeStore, status: SyncStatusStore, now: Optional[datetime] = None, person: Optional[str] = None,
                 env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """{ok, reason, last_pass_at, connections, overdue, failing}: ok when the last pass ended within two intervals and nothing is overdue.
    Counts only; with `person` it covers that person's connections (the pass heartbeat is global)."""
    now = now or _utc()
    base = interval(env)
    conns = [c for c in await store.connections(person) if c.state != "pending"]
    last = await status.last_pass()
    rows = {r["connection_id"]: r for r in await status.rows(person)}
    overdue = sum(1 for c in conns if (rows.get(c.id) or {}).get("next_run_at") is not None and rows[c.id]["next_run_at"] < now - 2 * base)
    failing = sum(1 for c in conns if int((rows.get(c.id) or {}).get("failure_streak") or 0) >= STREAK_ALARM)
    finished = last.get("finished_at") if last else None
    if not conns:
        ok, reason = True, "no_connections"
    elif finished is None:
        ok, reason = False, "never_ran"
    elif now - finished > 2 * base + timedelta(hours=1):
        ok, reason = False, "pass_stale"
    elif overdue:
        ok, reason = False, "connections_overdue"
    else:
        ok, reason = True, "ok"
    return {"ok": ok, "reason": reason, "last_pass_at": finished.isoformat() if finished else None, "connections": len(conns),
            "overdue": overdue, "failing": failing}


def status_from_env(env: Optional[Dict[str, str]] = None) -> PgSyncStatus:
    from .store import dsn_from_env
    return PgSyncStatus(dsn_from_env(env))


async def _main(argv: Optional[List[str]] = None) -> int:  # thin wrapper over run_pass
    import argparse
    from . import budget, providers, rawcrypto
    from .store import PgStore, dsn_from_env
    ap = argparse.ArgumentParser(prog="python -m finance_agent.native.syncjob")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="one pass over every due connection")
    r.add_argument("--dry-run", action="store_true", help="say which connections are due and call nothing")
    r.add_argument("--person", default="")
    r.add_argument("--connection", default="")
    r.add_argument("--force", action="store_true", help="ignore next_run_at (the call guard still applies)")
    sub.add_parser("health", help="exit 0 when the scheduler is healthy, 1 otherwise (counts only)")
    sub.add_parser("status", help="print the per-connection status (opaque refs, codes and dates)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    if not enabled():
        print("FINANCE_NATIVE_ENABLED is off: nothing to do")
        return 0
    store = PgStore(dsn_from_env())
    status = status_from_env()
    try:
        await store.ensure_schema()
        await status.ensure_schema()
    except StoreError as e:
        print(f"error: {e}")
        return 1
    if args.cmd == "health":
        h = await health(store, status)
        print(" ".join(f"{k}={v}" for k, v in h.items()))
        return 0 if h["ok"] else 1
    if args.cmd == "status":
        for row in await status.rows():
            print(f"person={ref(row['person'])} conn={ref(row['connection_id'])} result={row['last_result']} "
                  f"streak={row['failure_streak']} last_ok={row['last_success_at']} next={row['next_run_at']}")
        return 0
    ledger = budget.PgLedger(dsn_from_env())
    try:
        await ledger.ensure_schema()
    except StoreError as e:
        print(f"error: call ledger: {e}: no bank call was made")
        return 1
    from . import person_setting
    await person_setting.warm(person_setting.setting_store_from_env(), force=True)
    raw = None
    if rawcrypto.raw_enabled() and not args.dry_run:
        from .rawledger import PgRawStore, RawSink
        from .rawsync import RawFeed
        try:
            rs = PgRawStore(dsn_from_env())
            await rs.ensure_schema()
            raw = RawFeed(RawSink(rs))
        except StoreError as e:
            # the ledger is on but cannot start: a pass now would leave a gap in it. No bank call; a failed pass the cron alerts on.
            print(f"error: raw ledger: {e}: no bank call was made")
            print("persons=0 connections=0 synced=0 not_due=0 failed=1 alarms_sent=0 alarms_pending=0 needs_review=0")
            return 1
    from . import derive
    deriver = None
    try:
        deriver = await derive.deriver_for(store, raw, dsn_from_env())      # same construction as the CLI: derive mode copies from the ledger
    except StoreError as e:
        print(f"error: derive: {e}: no bank row is written this run")
    async with status.lock() as got:
        if not got:
            print("another pass is running: nothing done")
            return 0
        try:
            rep = await asyncio.wait_for(
                run_pass(store, status, providers.build, date.today(), ledger=ledger, dry_run=args.dry_run, force=args.force,
                         person=args.person or None, connection_id=args.connection or None, raw=raw,
                         raw_planned=rawcrypto.raw_enabled(), deriver=deriver), timeout=pass_timeout())
        except asyncio.TimeoutError:
            print(f"error: the pass did not finish within {pass_timeout() / 60:g} minutes (FINANCE_SYNC_PASS_TIMEOUT_MINUTES): stopped")
            print("persons=0 connections=0 synced=0 not_due=0 failed=1 alarms_sent=0 alarms_pending=0 needs_review=0")
            return 1
    if args.dry_run:
        for line in rep.planned:
            print("plan:", line)
    print(f"persons={rep.persons} connections={rep.connections} synced={rep.synced} not_due={rep.skipped_not_due} failed={rep.failed} "
          f"alarms_sent={rep.alarms_sent} alarms_pending={rep.alarms_pending} needs_review={rep.needs_review}"
          + (f" errors={','.join(sorted(set(rep.error_classes)))}" if rep.error_classes else ""))
    if not args.dry_run and rep.synced:
        await _link_transfers()
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(asyncio.run(_main()))
