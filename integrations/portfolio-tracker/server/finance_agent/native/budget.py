# SPDX-License-Identifier: MPL-2.0
"""The bank call-budget guard (SPEC §932): infrastructure UNDER every provider call, not a tweak of the sync job.

PSD2 lets a bank refuse unattended («background») fetches after a handful per day (often 4, sometimes 1), counted on the
session that ERI may share with another workflow. This module makes ERI provably stay inside what it is allowed:

* `CallLedger` keeps, in the database, how many requests each connection/account/day has had, a persisted block after a 429,
  the per-connection `ConnectionPolicy` and the runs done. State lives in the DB so `docker exec` cannot bypass it, and a call
  is **reserved before it is made** (atomic), so a crash or a restart never hides one.
* `CallGate` is what an adapter asks before each HTTP request (`BankFeedProvider.gate_call`).
* `BudgetedProvider` wraps a provider: it binds the gate to the connection/account of each call and, for an adapter that does
  not ask per request, books one call per method.
* `assess` (may this account be synced now?) and `plan_calls` (which calls, in which order) are pure functions of the policy and
  the ledger, shared by the sync job, `--dry-run` and the status the agent reads.

The ledger stores counts, days, endpoint names and status codes. Never a payload, URL, token, account number or description.

Public API (stable, used by the agent surface): `ConnectionPolicy`, `CallLedger` (`MemoryLedger`, `PgLedger`), `assess`,
`plan_calls`, `worst_case_calls`, `budget_status`, `BudgetedProvider`, `Verdict`, `BudgetExceeded` (codes below).
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .model import Connection, FeedBalance, FeedTransaction, Institution
from .providers import (BankFeedProvider, BudgetExceeded, ConnectionPolicy, ConsentStart, ProviderError, RateLimited,
                        RawFeedRow, DEFAULT_MAX_CALLS)
from .store import StoreError

SCHEMA_FILE = Path(__file__).with_name("schema_budget.sql")
ACCOUNTLESS = "-"                    # ledger account key of a call that belongs to no account (session adoption)
SESSION_CALLS_PER_DAY = 3            # adoption: `GET /sessions/{id}` per session and day, whatever the policy
ACCOUNT_REVOKE = "-revoke"           # ledger account key of a session revocation: its own bucket, so no data or adoption use can starve it
REVOKE_CALLS_PER_DAY = 3             # revocation: `DELETE /sessions/{id}` per session and day (a retry after a failure still fits)
KIND_TOMBSTONE = "revoked_session"   # a revoked session: `ref` = the day, keyed by a digest of the session id (never the id itself)
KIND_RAW_REF = "raw_ref"             # persisted `account_ref` of the raw ledger
KIND_IDENT = "identification_hash"   # the bank's identification hash of an account, kept at adoption
KIND_CURSOR = "fetch_cursor"         # where a paged first fetch stopped: `{"since", "until", "key"}` as JSON (the bank's continuation key, no row, no number)
PAGE_DAYS = 30                       # a fetch is planned at one page per this many days of window until the bank's real page size is known
MAX_PLANNED_PAGES = 12
CODES = ("daily_budget", "endpoint_not_allowed", "blocked", "min_interval", "external_consumer", "ledger_unavailable",
         "already_synced_today")


def _utc(now: Optional[datetime]) -> datetime:
    n = now or datetime.now(timezone.utc)
    return n if n.tzinfo else n.replace(tzinfo=timezone.utc)


DEFAULT_BUDGET_TZ = "Europe/Paris"


def budget_tz(env: Optional[Dict[str, str]] = None):
    """The time zone whose calendar day the call budget counts on: the bank's own day, not UTC (a run at 00:05 local time and the
    next one at 06:17 are the same bank day, and with a 1-call policy the second must be refused). `FINANCE_BUDGET_TZ`, default
    Europe/Paris; an unknown name falls back to the default rather than to UTC."""
    import os
    from zoneinfo import ZoneInfo
    name = ((os.environ if env is None else env).get("FINANCE_BUDGET_TZ") or DEFAULT_BUDGET_TZ).strip()
    try:
        return ZoneInfo(name)
    except Exception:  # noqa: BLE001 - ZoneInfoNotFoundError, ValueError on a malformed key
        return ZoneInfo(DEFAULT_BUDGET_TZ)


def day_of(now: datetime) -> date:
    return _utc(now).astimezone(budget_tz()).date()


def day_end(now: datetime) -> datetime:
    """The first instant of the next budget day (UTC)."""
    tz = budget_tz()
    nxt = datetime.combine(day_of(now) + timedelta(days=1), datetime.min.time(), tzinfo=tz)
    return nxt.astimezone(timezone.utc)


# ── the ledger ──────────────────────────────────────────────────────────────────────────────────────────────────────────
class CallLedger:
    """Persistence of the guard. Every method is atomic on its own; `reserve` is the only one that must never race."""

    async def ensure_schema(self) -> None: ...
    async def used(self, connection_id: str, account_uid: str, day: date) -> int: ...
    async def reserve(self, connection_id: str, account_uid: str, day: date, endpoint: str, limit: int,
                      now: datetime) -> bool:
        """+1 on (connection, account, day, endpoint) IF the total of that account/day is still below `limit`. Atomic."""
        ...
    async def note_status(self, connection_id: str, account_uid: str, day: date, endpoint: str, status: str) -> None: ...
    async def last_call_at(self, connection_id: str) -> Optional[datetime]: ...
    async def blocked_until(self, connection_id: str, now: datetime) -> Optional[datetime]: ...
    async def block(self, connection_id: str, until: datetime, reason: str) -> None: ...
    async def runs(self, connection_id: str, account_uid: str, day: date) -> int: ...
    async def add_run(self, connection_id: str, account_uid: str, day: date) -> None: ...
    async def policy(self, connection_id: str) -> ConnectionPolicy: ...
    async def save_policy(self, connection_id: str, policy: ConnectionPolicy) -> None: ...
    async def one_session(self, provider: str, institution_id: str) -> bool: ...
    async def set_one_session(self, provider: str, institution_id: str, value: bool) -> None: ...
    async def account_ref(self, connection_id: str, account_uid: str, kind: str) -> str: ...
    async def save_account_ref(self, connection_id: str, account_uid: str, kind: str, ref: str) -> None: ...
    async def audit(self, actor: str, scope: str, action: str) -> None:
        """One `finance.audit` row (who, whose scope, what: ids and numbers, never a secret). A ledger without a trail ignores it."""
        return None


class MemoryLedger(CallLedger):
    """In-process ledger: the tests, and nothing else (a host cron run has no memory between runs)."""

    def __init__(self) -> None:
        self.calls: Dict[Tuple[str, str, date, str], Dict[str, Any]] = {}
        self._runs: Dict[Tuple[str, str, date], int] = {}
        self._blocks: Dict[str, Tuple[datetime, str]] = {}
        self._policies: Dict[str, Dict[str, Any]] = {}
        self._flags: Dict[Tuple[str, str], bool] = {}
        self._refs: Dict[Tuple[str, str, str], str] = {}
        self.audits: List[Tuple[str, str, str]] = []
        self._lock = asyncio.Lock()

    async def ensure_schema(self) -> None:
        return None

    async def used(self, connection_id, account_uid, day):
        return sum(v["n"] for (c, a, d, _), v in self.calls.items() if (c, a, d) == (connection_id, account_uid, day))

    async def reserve(self, connection_id, account_uid, day, endpoint, limit, now):
        async with self._lock:
            if await self.used(connection_id, account_uid, day) >= limit:
                return False
            row = self.calls.setdefault((connection_id, account_uid, day, endpoint), {"n": 0, "status": "", "at": now})
            row["n"] += 1
            row["status"], row["at"] = "reserved", now
            return True

    async def note_status(self, connection_id, account_uid, day, endpoint, status):
        row = self.calls.get((connection_id, account_uid, day, endpoint))
        if row is not None:
            row["status"] = status

    async def last_call_at(self, connection_id):
        return max((v["at"] for (c, *_), v in self.calls.items() if c == connection_id), default=None)

    async def blocked_until(self, connection_id, now):
        b = self._blocks.get(connection_id)
        return b[0] if b and b[0] > now else None

    async def block(self, connection_id, until, reason):
        cur = self._blocks.get(connection_id)
        if cur is None or until > cur[0]:                      # a block is only ever extended
            self._blocks[connection_id] = (until, reason[:80])

    async def runs(self, connection_id, account_uid, day):
        return self._runs.get((connection_id, account_uid, day), 0)

    async def add_run(self, connection_id, account_uid, day):
        self._runs[(connection_id, account_uid, day)] = self._runs.get((connection_id, account_uid, day), 0) + 1

    async def policy(self, connection_id):
        return ConnectionPolicy.from_dict(self._policies.get(connection_id))

    async def save_policy(self, connection_id, policy):
        self._policies[connection_id] = policy.to_dict()

    async def audit(self, actor, scope, action):
        self.audits.append((actor, scope, action))

    async def one_session(self, provider, institution_id):
        return self._flags.get((provider, institution_id), False)

    async def set_one_session(self, provider, institution_id, value):
        self._flags[(provider, institution_id)] = bool(value)

    async def account_ref(self, connection_id, account_uid, kind):
        return self._refs.get((connection_id, account_uid, kind), "")

    async def save_account_ref(self, connection_id, account_uid, kind, ref):
        self._refs[(connection_id, account_uid, kind)] = ref


SQL_RESERVE_LOCK = "SELECT pg_advisory_xact_lock(hashtext(%(c)s || '|' || %(a)s))"
SQL_RESERVE = """
INSERT INTO finance.call_ledger (connection_id, account_uid, day, endpoint, n, last_status, last_call_at)
SELECT %(c)s, %(a)s, %(d)s, %(e)s, 1, 'reserved', %(now)s
WHERE (SELECT coalesce(sum(n), 0) FROM finance.call_ledger WHERE connection_id = %(c)s AND account_uid = %(a)s AND day = %(d)s) < %(limit)s
ON CONFLICT (connection_id, account_uid, day, endpoint)
DO UPDATE SET n = finance.call_ledger.n + 1, last_status = 'reserved', last_call_at = %(now)s
RETURNING n"""
SQL_USED = """SELECT coalesce(sum(n), 0)::int AS n FROM finance.call_ledger
WHERE connection_id = %(c)s AND account_uid = %(a)s AND day = %(d)s"""
SQL_STATUS = """UPDATE finance.call_ledger SET last_status = %(s)s WHERE connection_id = %(c)s AND account_uid = %(a)s
AND day = %(d)s AND endpoint = %(e)s"""
SQL_LAST = "SELECT max(last_call_at) AS at FROM finance.call_ledger WHERE connection_id = %(c)s"
SQL_BLOCKED = "SELECT blocked_until AS until FROM finance.call_block WHERE connection_id = %(c)s AND blocked_until > %(now)s"
SQL_BLOCK = """INSERT INTO finance.call_block (connection_id, blocked_until, reason) VALUES (%(c)s, %(u)s, %(r)s)
ON CONFLICT (connection_id) DO UPDATE SET blocked_until = greatest(finance.call_block.blocked_until, excluded.blocked_until),
reason = excluded.reason"""
SQL_RUNS = "SELECT n FROM finance.call_run WHERE connection_id = %(c)s AND account_uid = %(a)s AND day = %(d)s"
SQL_ADD_RUN = """INSERT INTO finance.call_run (connection_id, account_uid, day, n) VALUES (%(c)s, %(a)s, %(d)s, 1)
ON CONFLICT (connection_id, account_uid, day) DO UPDATE SET n = finance.call_run.n + 1"""
SQL_POLICY = "SELECT policy FROM finance.connection_policy WHERE connection_id = %(c)s"
SQL_SAVE_POLICY = """INSERT INTO finance.connection_policy (connection_id, policy) VALUES (%(c)s, %(p)s::jsonb)
ON CONFLICT (connection_id) DO UPDATE SET policy = excluded.policy, updated_at = now()"""
SQL_FLAG = "SELECT one_session FROM finance.bank_flag WHERE provider = %(p)s AND institution_id = %(i)s"
SQL_SET_FLAG = """INSERT INTO finance.bank_flag (provider, institution_id, one_session) VALUES (%(p)s, %(i)s, %(v)s)
ON CONFLICT (provider, institution_id) DO UPDATE SET one_session = excluded.one_session"""
SQL_REF = "SELECT ref FROM finance.account_ref WHERE connection_id = %(c)s AND account_uid = %(a)s AND kind = %(k)s"
SQL_SAVE_REF = """INSERT INTO finance.account_ref (connection_id, account_uid, kind, ref) VALUES (%(c)s, %(a)s, %(k)s, %(r)s)
ON CONFLICT (connection_id, account_uid, kind) DO UPDATE SET ref = excluded.ref"""
SQL_AUDIT = "INSERT INTO finance.audit (actor, scope, action) VALUES (%(actor)s, %(scope)s, %(action)s)"
LEDGER_STATEMENTS = (SQL_AUDIT, SQL_RESERVE_LOCK, SQL_RESERVE, SQL_USED, SQL_STATUS, SQL_LAST, SQL_BLOCKED, SQL_BLOCK, SQL_RUNS, SQL_ADD_RUN,
                     SQL_POLICY, SQL_SAVE_POLICY, SQL_FLAG, SQL_SET_FLAG, SQL_REF, SQL_SAVE_REF)


class PgLedger(CallLedger):
    """Postgres, through the same lazily imported psycopg connection as `PgStore`. Only the vetted statements above run, always
    with bound parameters. Verified only against a fake driver in the tests (see SPEC §932: not run against a real PostgreSQL)."""

    def __init__(self, dsn: str):
        from .store import PgStore
        self._pg = PgStore(dsn)

    async def _run(self, steps: Sequence[Tuple[str, Dict[str, Any]]], fetch: bool = False) -> List[Dict[str, Any]]:
        for sql, _ in steps:
            if sql not in LEDGER_STATEMENTS:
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
            raise StoreError(f"call ledger query failed ({type(e).__name__})") from None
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
            raise StoreError(f"could not create the call ledger ({type(e).__name__})") from None
        finally:
            await conn.close()

    async def used(self, connection_id, account_uid, day):
        rows = await self._run([(SQL_USED, {"c": connection_id, "a": account_uid, "d": day})], fetch=True)
        return int(rows[0]["n"]) if rows else 0

    async def reserve(self, connection_id, account_uid, day, endpoint, limit, now):
        p = {"c": connection_id, "a": account_uid, "d": day, "e": endpoint, "limit": limit, "now": now}
        rows = await self._run([(SQL_RESERVE_LOCK, p), (SQL_RESERVE, p)], fetch=True)      # one transaction: lock, then insert
        return bool(rows)

    async def note_status(self, connection_id, account_uid, day, endpoint, status):
        await self._run([(SQL_STATUS, {"c": connection_id, "a": account_uid, "d": day, "e": endpoint, "s": status[:20]})])

    async def last_call_at(self, connection_id):
        rows = await self._run([(SQL_LAST, {"c": connection_id})], fetch=True)
        return rows[0]["at"] if rows else None

    async def blocked_until(self, connection_id, now):
        rows = await self._run([(SQL_BLOCKED, {"c": connection_id, "now": now})], fetch=True)
        return rows[0]["until"] if rows else None

    async def block(self, connection_id, until, reason):
        await self._run([(SQL_BLOCK, {"c": connection_id, "u": until, "r": reason[:80]})])

    async def runs(self, connection_id, account_uid, day):
        rows = await self._run([(SQL_RUNS, {"c": connection_id, "a": account_uid, "d": day})], fetch=True)
        return int(rows[0]["n"]) if rows else 0

    async def add_run(self, connection_id, account_uid, day):
        await self._run([(SQL_ADD_RUN, {"c": connection_id, "a": account_uid, "d": day})])

    async def policy(self, connection_id):
        rows = await self._run([(SQL_POLICY, {"c": connection_id})], fetch=True)
        return ConnectionPolicy.from_dict(rows[0]["policy"] if rows else None)

    async def save_policy(self, connection_id, policy):
        import json
        await self._run([(SQL_SAVE_POLICY, {"c": connection_id, "p": json.dumps(policy.to_dict())})])

    async def audit(self, actor, scope, action):
        await self._run([(SQL_AUDIT, {"actor": actor[:80], "scope": scope[:80], "action": action[:300]})])

    async def one_session(self, provider, institution_id):
        rows = await self._run([(SQL_FLAG, {"p": provider, "i": institution_id})], fetch=True)
        return bool(rows and rows[0]["one_session"])

    async def set_one_session(self, provider, institution_id, value):
        await self._run([(SQL_SET_FLAG, {"p": provider, "i": institution_id, "v": bool(value)})])

    async def account_ref(self, connection_id, account_uid, kind):
        rows = await self._run([(SQL_REF, {"c": connection_id, "a": account_uid, "k": kind})], fetch=True)
        return str(rows[0]["ref"]) if rows else ""

    async def save_account_ref(self, connection_id, account_uid, kind, ref):
        await self._run([(SQL_SAVE_REF, {"c": connection_id, "a": account_uid, "k": kind, "r": ref})])


# ── pure decisions: may this account be synced, and with which calls ────────────────────────────────────────────────────
@dataclass
class Verdict:
    code: str = ""                       # "" = go; else one of CODES
    detail: str = ""
    blocked_until: Optional[datetime] = None
    used: int = 0
    allowed: int = 0

    @property
    def ok(self) -> bool:
        return not self.code


async def assess(ledger: CallLedger, policy: ConnectionPolicy, connection_id: str, account_uid: str, now: datetime) -> Verdict:
    """Everything that can stop a run BEFORE it starts, in the order that is most useful to say. No side effect."""
    now = _utc(now)
    day = day_of(now)
    used, allowed = await ledger.used(connection_id, account_uid, day), policy.allowance()
    v = Verdict(used=used, allowed=allowed)
    until = await ledger.blocked_until(connection_id, now)
    if until is not None:
        return Verdict("blocked", "the bank refused with a rate limit: no calls until the block ends", until, used, allowed)
    if policy.one_fetch_per_day and policy.external_consumer:
        return Verdict("external_consumer", "an external consumer fetches this session: ERI makes no bank calls", None, used, allowed)
    if allowed <= 0 or used >= allowed:
        return Verdict("daily_budget", f"{used} of {allowed} calls used today", None, used, allowed)
    if await ledger.runs(connection_id, account_uid, day) >= policy.runs_per_day:
        return Verdict("already_synced_today", "this account was already synced today", None, used, allowed)
    if policy.min_interval_minutes > 0:
        last = await ledger.last_call_at(connection_id)
        if last is not None and _utc(last) + timedelta(minutes=policy.min_interval_minutes) > now:
            return Verdict("min_interval", "the last call to this bank was too recent", _utc(last) + timedelta(minutes=policy.min_interval_minutes),
                           used, allowed)
    return v


def estimate_pages(since: date, until: date, page_days: int = PAGE_DAYS) -> int:
    """How many `transactions` pages a window of this size is planned at (at least 1). An estimate only: the fetch itself follows the bank's continuation
    keys, and a stop before the end is kept (`BudgetedProvider`) and resumed, so a wrong guess costs a day, never the calls twice."""
    days = max(1, (until - since).days)
    return max(1, min(MAX_PLANNED_PAGES, -(-days // max(1, page_days))))


def plan_calls(policy: ConnectionPolicy, raw: bool, have_ref: bool = False, remaining: Optional[int] = None,
               pages: int = 1) -> Tuple[List[str], bool]:
    """(endpoints in the order they are asked, raw ledger used). `raw` = the raw ledger wants this account.

    Fixed priority when the budget is short: transactions are never dropped; then pending goes, then the balance, then the
    account details (and without details the raw ledger cannot name the account, so it is off too unless its ref is persisted)."""
    left = policy.allowance() if remaining is None else remaining
    if left <= 0 or not policy.allows("transactions"):
        return [], False
    raw_on = bool(raw) and (have_ref or policy.allows("details"))
    pend, bal = policy.allows("pending"), policy.allows("balances")

    def build() -> List[str]:
        seq = ["details"] if (raw_on and not have_ref) else []
        seq += ["transactions"] * max(1, pages)
        if raw_on and pend:
            seq.append("pending")
        if bal:
            seq.append("balances")
        return seq

    seq = build()
    if len(seq) > left and pend:
        pend = False
        seq = build()
    if len(seq) > left and bal:
        bal = False
        seq = build()
    if len(seq) > left and raw_on and not have_ref:
        raw_on = False
        seq = build()
    if len(seq) > left and pages > 1:                                  # pages are the data itself: they are cut to what is left, never below one
        fixed = len(seq) - pages
        pages = max(1, left - fixed)
        seq = build()
    return seq, raw_on


def worst_case_calls(policy: ConnectionPolicy, raw: bool, have_ref: bool = False, pages: int = 1) -> int:
    """Static proof helper: the most calls one run of one account makes under this policy (pages counted)."""
    seq, _ = plan_calls(policy, raw, have_ref, pages=pages)
    return len(seq)


# ── where a paged fetch stopped ──────────────────────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class FetchCursor:
    since: date
    until: date
    key: str                       # the bank's continuation key: the position, not a credential, and no row or number


async def load_cursor(ledger: CallLedger, connection_id: str, account_uid: str) -> Optional[FetchCursor]:
    import json
    raw = await ledger.account_ref(connection_id, account_uid, KIND_CURSOR)
    if not raw:
        return None
    try:
        d = json.loads(raw)
        return FetchCursor(date.fromisoformat(d["since"]), date.fromisoformat(d["until"]), str(d["key"]))
    except (ValueError, KeyError, TypeError):
        return None                                        # an unreadable cursor is a fresh start: rows are deduplicated, nothing is lost


async def save_cursor(ledger: CallLedger, connection_id: str, account_uid: str, cur: FetchCursor) -> None:
    import json
    await ledger.save_account_ref(connection_id, account_uid, KIND_CURSOR,
                                  json.dumps({"since": cur.since.isoformat(), "until": cur.until.isoformat(), "key": cur.key}))


async def clear_cursor(ledger: CallLedger, connection_id: str, account_uid: str) -> None:
    await ledger.save_account_ref(connection_id, account_uid, KIND_CURSOR, "")


# ── the gate an adapter asks, and the wrapper that binds it ─────────────────────────────────────────────────────────────
class CallGate:
    """Bound to ONE connection and account for the duration of one provider method."""

    def __init__(self, ledger: CallLedger, policy: ConnectionPolicy, connection_id: str, account_uid: str,
                 clock: Callable[[], datetime]):
        self.ledger, self.policy, self.connection_id, self.account_uid, self.clock = ledger, policy, connection_id, account_uid, clock
        self.made: List[str] = []

    async def before(self, endpoint: str) -> None:
        """Reserve one call or raise `BudgetExceeded` (nothing is sent in that case)."""
        now = _utc(self.clock())
        try:
            until = None if endpoint == "revoke" else await self.ledger.blocked_until(self.connection_id, now)
            if until is not None:
                raise BudgetExceeded("blocked", "no calls until the rate-limit block ends", until)
            if endpoint == "revoke":                       # the owner's act: counted, capped on its own, never starved by the data allowance, a 429 block or the policy
                account, limit = ACCOUNT_REVOKE, REVOKE_CALLS_PER_DAY
            elif endpoint == "session":                      # adoption: its own tiny allowance, whatever the policy
                account, limit = ACCOUNTLESS, SESSION_CALLS_PER_DAY
            else:
                if not self.policy.allows(endpoint):
                    raise BudgetExceeded("endpoint_not_allowed", f"the policy of this connection does not allow {endpoint} calls")
                account, limit = self.account_uid, self.policy.allowance()
                if self.policy.one_fetch_per_day and self.policy.external_consumer:
                    raise BudgetExceeded("external_consumer", "an external consumer fetches this session: ERI makes no bank calls")
            if not await self.ledger.reserve(self.connection_id, account, day_of(now), endpoint, limit, now):
                raise BudgetExceeded("daily_budget", "the daily call budget of this account is used up")
        except StoreError as e:                            # fail closed: no ledger, no call
            raise BudgetExceeded("ledger_unavailable", "the call ledger is not available: no bank call was made") from e
        self.made.append(endpoint)

    async def after(self, endpoint: str, status: int, retry_after: Optional[int] = None) -> None:
        """Record the answer's status; a 429 persists the block of the whole connection (at least `block_hours`)."""
        now = _utc(self.clock())
        account = ACCOUNTLESS if endpoint == "session" else ACCOUNT_REVOKE if endpoint == "revoke" else self.account_uid
        try:
            await self.ledger.note_status(self.connection_id, account, day_of(now), endpoint, str(status))
            if status == 429 and endpoint != "revoke":
                secs = max(int(retry_after or 0), self.policy.block_hours * 3600)
                await self.ledger.block(self.connection_id, now + timedelta(seconds=secs), "http_429")
        except StoreError:
            pass                       # the next `before` fails closed anyway


class BudgetedProvider(BankFeedProvider):
    """A provider whose every data call goes through the guard. Same interface; `inner` is never used directly by the sync."""

    def __init__(self, inner: BankFeedProvider, ledger: CallLedger, policy: ConnectionPolicy, connection_id: str,
                 clock: Optional[Callable[[], datetime]] = None):
        self.inner, self.ledger, self.policy, self.connection_id = inner, ledger, policy, connection_id
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.id, self.id_stability, self.raw_version, self.caps = inner.id, inner.id_stability, inner.raw_version, inner.caps
        self.paged_gate = inner.paged_gate
        self.made_total = 0              # requests this wrapper booked (the sync report's `calls`)
        self.supports_resume = inner.supports_resume
        self.partial_code = ""           # why it stopped: a budget code, or `rate_limited`
        self.partial = False             # the LAST fetch stopped before the end (calls ran out): what arrived is returned, the rest resumes next run

    # not data calls of the connection: unguarded pass-through (an authorisation is the owner's act, see adopt.py)
    async def institutions(self, country: str) -> List[Institution]:
        return await self.inner.institutions(country)

    async def start_consent(self, institution_id, country, redirect_url, state, valid_days) -> ConsentStart:
        return await self.inner.start_consent(institution_id, country, redirect_url, state, valid_days)

    async def complete_consent(self, code: str, person: str):
        return await self.inner.complete_consent(code, person)

    async def aclose(self) -> None:
        await self.inner.aclose()

    async def _guarded(self, account_uid: str, endpoints: Sequence[str], fn: Callable[[], Any]) -> Any:
        gate = CallGate(self.ledger, self.policy, self.connection_id, account_uid, self.clock)
        try:
            if self.inner.paged_gate:
                self.inner.gate = gate                         # the adapter reserves before each request
            else:
                for e in endpoints:                            # one call booked per method, before it is made
                    await gate.before(e)
            try:
                return await fn()
            except RateLimited as e:                           # an adapter that does not ask per request
                if not self.inner.paged_gate:
                    await gate.after(endpoints[0] if endpoints else "", 429, e.retry_after)
                raise
        finally:
            self.made_total += len(gate.made)
            self.inner.gate = None

    async def balances(self, connection: Connection, account_uid: str) -> List[FeedBalance]:
        return await self._guarded(account_uid, ("balances",), lambda: self.inner.balances(connection, account_uid))

    async def _resumable(self, account_uid: str, ends: Sequence[str], since: date, until: date, fetch: Callable[..., Any]) -> Any:
        """A paged fetch that survives running out of calls. An adapter with `supports_resume` reports its continuation key after every page; when the guard
        (or a 429) stops the fetch after at least one page, the key is kept and what arrived is RETURNED with `self.partial` set, so the sync stores it and
        the next run resumes from the key, over the same window, instead of paying for the first pages again. A fetch that fails for any other reason
        forgets an old key (it may have expired at the bank): the next run starts again and the rows are deduplicated."""
        self.partial, self.partial_code = False, ""
        if not getattr(self.inner, "supports_resume", False):
            return await self._guarded(account_uid, ends, lambda: fetch(since, until))
        cur = await load_cursor(self.ledger, self.connection_id, account_uid)
        if cur is not None:
            since, until = cur.since, cur.until
        progress: Dict[str, Any] = {"key": cur.key if cur else "", "rows": []}
        start_key = progress["key"]
        try:
            out = await self._guarded(account_uid, ends, lambda: fetch(since, until, progress))
        except (BudgetExceeded, RateLimited) as e:
            if progress["rows"] or progress["key"] != start_key:
                self.partial_code = e.code if isinstance(e, BudgetExceeded) else "rate_limited"
                await save_cursor(self.ledger, self.connection_id, account_uid, FetchCursor(since, until, progress["key"]))
                self.partial = True
                return progress["rows"]
            raise                                           # nothing new arrived: an old cursor stays as it is
        except ProviderError:
            if cur is not None:
                await clear_cursor(self.ledger, self.connection_id, account_uid)
            raise
        if cur is not None:
            await clear_cursor(self.ledger, self.connection_id, account_uid)
        return out

    async def transactions(self, connection, account_uid, since: date, until: date) -> List[FeedTransaction]:
        return await self._resumable(account_uid, ("transactions",), since, until,
                                     lambda s, u, p=None: self.inner.transactions(connection, account_uid, s, u, **({"progress": p} if p is not None else {})))

    async def raw_transactions(self, connection, account_uid, since: date, until: date) -> Optional[List[RawFeedRow]]:
        ends = ("transactions", "pending") if self.policy.allows("pending") else ("transactions",)
        return await self._resumable(account_uid, ends, since, until,
                                     lambda s, u, p=None: self.inner.raw_transactions(connection, account_uid, s, u, **({"progress": p} if p is not None else {})))

    async def account_number(self, connection: Connection, account_uid: str) -> str:
        return await self._guarded(account_uid, ("details",), lambda: self.inner.account_number(connection, account_uid))

    async def revoke_session(self, session_id: str) -> bool:
        """One counted request in its own ledger bucket (`ACCOUNT_REVOKE`): obeys the cap of `REVOKE_CALLS_PER_DAY`, never the data allowance."""
        return await self._guarded(ACCOUNT_REVOKE, ("revoke",), lambda: self.inner.revoke_session(session_id))


async def budget_status(ledger: CallLedger, policy: ConnectionPolicy, connection_id: str, account_uid: str,
                        now: Optional[datetime] = None) -> Dict[str, Any]:
    """What the agent and `--dry-run` say: numbers and a code, never an identifier of the bank or a payload."""
    now = _utc(now)
    v = await assess(ledger, policy, connection_id, account_uid, now)
    return {"used_today": v.used, "allowed_today": v.allowed, "state": v.code or "ok", "blocked_until":
            v.blocked_until.isoformat() if v.blocked_until else None, "runs_per_day": policy.runs_per_day,
            "external_consumer": policy.external_consumer, "one_fetch_per_day": policy.one_fetch_per_day,
            "endpoints": list(policy.endpoints)}


__all__ = ["ConnectionPolicy", "CallLedger", "MemoryLedger", "PgLedger", "Verdict", "assess", "plan_calls", "worst_case_calls",
           "CallGate", "BudgetedProvider", "budget_status", "BudgetExceeded", "DEFAULT_MAX_CALLS", "ACCOUNTLESS", "KIND_RAW_REF",
           "KIND_IDENT", "SESSION_CALLS_PER_DAY", "ACCOUNT_REVOKE", "REVOKE_CALLS_PER_DAY", "KIND_TOMBSTONE"]
