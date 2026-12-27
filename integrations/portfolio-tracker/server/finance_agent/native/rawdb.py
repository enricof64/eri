# SPDX-License-Identifier: MPL-2.0
"""The `rawdb` connector (SPEC §934, slice C of the native migration): a READ-ONLY view of the host-side workflow's
`raw_transactions` table, used to import history and to check parity.

Read-only by construction, three layers (the same stance as `txsource.PgSource`, which reads the same table):
1. the role: the DSN must belong to a role that cannot write ANY table and is not a superuser (`sql/readonly-role.sql`);
   `PgLegacySource` refuses to run one statement otherwise, and `history.py` refuses a DSN equal to the native store's;
2. the session: `default_transaction_read_only=on`, `SET TRANSACTION READ ONLY` and a statement timeout;
3. the code: the only statements are the constants below (SELECT, bound parameters, no string building), pinned by tests.

It reads only the columns it needs (`REQUIRED_COLUMNS`) and, from `raw_json`, only three scalar fields extracted in SQL;
the JSON document itself never leaves the database. A startup check verifies the columns (and their types) and fails with a
message that names the missing ones. Rows are read in short date windows, so no statement ever scans 50k rows.
"""
from __future__ import annotations

from .. import pgslots

import os
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any, Dict, List, Optional, Sequence

from ..cashflow import OUT_KINDS

TABLE = "raw_transactions"
# column -> accepted information_schema data types (the table is another system's: assumptions are explicit and checked)
_DATE = {"date", "timestamp without time zone", "timestamp with time zone"}
_NUM = {"numeric", "double precision", "real", "integer", "bigint", "smallint"}
_TEXT = {"text", "character varying", "character", "uuid", "integer", "bigint"}      # ids are text-like or numeric
_JSON = {"json", "jsonb"}
REQUIRED_COLUMNS: Dict[str, set] = {
    "provider": _TEXT,
    "enable_banking_acct_id": _TEXT,
    "wealthfolio_account_id": _TEXT,
    "transaction_id": _TEXT,
    "date": _DATE,
    "amount": _NUM,
    "currency": _TEXT,
    "description": _TEXT,
    "raw_json": _JSON,
}
# `raw_json` keys that are extracted IN SQL (documented assumptions; absent keys read as empty)
RAW_JSON_KEYS = ("activity_type|activityType", "entry_reference")

SQL_COLUMNS = (
    "SELECT column_name, data_type FROM information_schema.columns "
    "WHERE table_schema = 'public' AND table_name = 'raw_transactions'"
)
SQL_ROLE_CHECK = (
    "SELECT r.rolsuper, EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE c.relkind IN ('r', 'p') AND n.nspname NOT IN ('pg_catalog', 'information_schema') AND ("
    "has_table_privilege(current_user, c.oid, 'INSERT') OR has_table_privilege(current_user, c.oid, 'UPDATE') OR "
    "has_table_privilege(current_user, c.oid, 'DELETE') OR has_table_privilege(current_user, c.oid, 'TRUNCATE'))"
    ") AS can_write FROM pg_roles r WHERE r.rolname = current_user"
)
SQL_ROWS = (
    "SELECT provider, coalesce(enable_banking_acct_id::text, '') AS src_uid, wealthfolio_account_id::text AS account, "
    "coalesce(transaction_id::text, '') AS transaction_id, date, amount, coalesce(currency::text, '') AS currency, "
    "coalesce(description, '') AS description, "
    "coalesce(raw_json->>'activity_type', raw_json->>'activityType', '') AS kind, "
    "coalesce(raw_json->>'entry_reference', '') AS entry_ref, (raw_json IS NOT NULL) AS has_raw "
    "FROM raw_transactions "
    "WHERE wealthfolio_account_id::text = ANY(%(accounts)s) AND date >= %(dal)s AND date < %(until)s "
    "ORDER BY date, coalesce(transaction_id::text, '')"
)
SQL_ACCOUNTS = (
    "SELECT wealthfolio_account_id::text AS account, provider, count(*) AS n, min(date) AS first, max(date) AS last "
    "FROM raw_transactions GROUP BY 1, 2 ORDER BY 1, 2"
)
STATEMENTS = (SQL_COLUMNS, SQL_ROLE_CHECK, SQL_ROWS, SQL_ACCOUNTS)
CONN_OPTIONS = "-c default_transaction_read_only=on -c statement_timeout=30000"
WINDOW_DAYS = 31


class SourceError(Exception):
    """The legacy table cannot be read (not configured, unreachable, unsafe role, unexpected shape)."""


def dsn_from_env(env: Optional[Dict[str, str]] = None) -> str:
    """The same read-only DSN the wrapper's bank views use (`FINANCE_PG_DSN_FILE`, else `FINANCE_PG_DSN`)."""
    from ..txsource import dsn_from_env as _dsn
    return _dsn(env)


@dataclass(frozen=True)
class LegacyRow:
    provider: str
    src_uid: str
    account: str                # the workflow's account id (`wealthfolio_account_id`)
    transaction_id: str
    day: date
    cents: int                  # as stored (some providers store a positive amount plus the activity type)
    currency: str
    description: str
    kind: str                   # activity type from raw_json, when there is one
    entry_ref: str              # bank's own reference from raw_json, when there is one
    has_raw: bool

    @property
    def signed_cents(self) -> Optional[int]:
        """The sign convention of the wrapper's views (`cashflow._signed`): outflow kinds are negative; zero-amount rows
        (securities trades) are not cash flow (None)."""
        if self.cents == 0:
            return None
        return -self.cents if self.kind.upper() in OUT_KINDS and self.cents > 0 else self.cents


def to_cents(amount: Any) -> int:
    return int((Decimal(str(amount)) * 100).quantize(Decimal(1), rounding=ROUND_HALF_EVEN))


def _day(v: Any) -> date:
    return v.date() if isinstance(v, datetime) else v


def row_from_dict(d: Dict[str, Any]) -> LegacyRow:
    return LegacyRow(provider=str(d.get("provider") or ""), src_uid=str(d.get("src_uid") or ""),
                     account=str(d.get("account") or ""), transaction_id=str(d.get("transaction_id") or ""),
                     day=_day(d["date"]), cents=to_cents(d.get("amount") or 0), currency=str(d.get("currency") or "").strip(),
                     description=str(d.get("description") or ""), kind=str(d.get("kind") or ""),
                     entry_ref=str(d.get("entry_ref") or ""), has_raw=bool(d.get("has_raw")))


def check_columns(rows: Sequence[Dict[str, Any]]) -> None:
    """Startup check on `information_schema.columns`: every required column present with an accepted type. The message
    names the columns, never values. (`information_schema` only lists columns the role may read, so a column-level GRANT
    that forgot one shows up here too.)"""
    have = {str(r.get("column_name")): str(r.get("data_type")) for r in rows}
    if not have:
        raise SourceError(f"table `{TABLE}` not found in schema public, or this role may not read any of its columns")
    missing = [c for c in REQUIRED_COLUMNS if c not in have]
    if missing:
        raise SourceError(f"table `{TABLE}` lacks the column(s) {', '.join(missing)} (or the role cannot read them); "
                          f"required: {', '.join(REQUIRED_COLUMNS)}")
    bad = [f"{c} is {have[c]}" for c, ok in REQUIRED_COLUMNS.items() if have[c] not in ok]
    if bad:
        raise SourceError(f"table `{TABLE}` has unexpected column type(s): {'; '.join(bad)}")


def check_role(row: Dict[str, Any]) -> None:
    if row.get("rolsuper") or row.get("can_write"):
        raise SourceError("the configured Postgres role can write (superuser or INSERT/UPDATE/DELETE/TRUNCATE on a table): "
                          "refused, a read-only role is required (sql/readonly-role.sql)")


def windows(dal: date, until: date, days: int = WINDOW_DAYS):
    """Half-open [from, to) date windows covering [dal, until)."""
    cur = dal
    while cur < until:
        nxt = min(cur + timedelta(days=days), until)
        yield cur, nxt
        cur = nxt


class PgLegacySource:
    """Postgres through psycopg 3 (imported lazily: the tests never need it)."""

    def __init__(self, dsn: str):
        self.dsn = dsn
        self._checked = False

    allowed = STATEMENTS                                # a subclass adds ITS vetted statements here, nothing else

    async def _run(self, sql: str, params: Dict[str, Any], check: bool = True) -> List[Dict[str, Any]]:
        if sql not in self.allowed:                     # nothing but the vetted statements
            raise SourceError("statement not allowed")
        if not self.dsn:
            raise SourceError("FINANCE_PG_DSN_FILE is not set: the legacy table is not available")
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as e:  # pragma: no cover - in requirements.txt
            raise SourceError("psycopg is missing") from e
        try:
            conn = await pgslots.connect(self.dsn, options=CONN_OPTIONS, connect_timeout=8,
                                                         row_factory=dict_row)
        except Exception as e:  # noqa: BLE001 - never echo the DSN
            raise SourceError(f"the legacy database is not reachable ({type(e).__name__})") from None
        try:
            await conn.set_read_only(True)
            async with conn.cursor() as cur:
                if check and not self._checked:
                    await cur.execute(SQL_ROLE_CHECK)
                    check_role(await cur.fetchone() or {})
                    await cur.execute(SQL_COLUMNS)
                    check_columns(list(await cur.fetchall()))
                    self._checked = True
                await cur.execute(sql, params)
                return list(await cur.fetchall())
        except SourceError:
            raise
        except Exception as e:  # noqa: BLE001
            raise SourceError(f"reading the legacy table failed ({type(e).__name__})") from None
        finally:
            await conn.close()

    async def check(self) -> None:
        """Role and column check only (the `history check` command and the start of every run)."""
        await self._run(SQL_ACCOUNTS, {})

    async def accounts(self) -> List[Dict[str, Any]]:
        return await self._run(SQL_ACCOUNTS, {})

    async def rows(self, accounts: Sequence[str], dal: date, until: date) -> List[LegacyRow]:
        """Rows of the given legacy accounts with `dal <= date < until`, read in short windows."""
        if not accounts:
            return []
        out: List[LegacyRow] = []
        for a, b in windows(dal, until):
            for d in await self._run(SQL_ROWS, {"accounts": [str(x) for x in accounts], "dal": a, "until": b}):
                out.append(row_from_dict(d))
        return out


class MemoryLegacySource:
    """Same interface over a list of `LegacyRow` (tests, offline demos); applies the filters the SQL applies."""

    def __init__(self, rows: Sequence[LegacyRow]):
        self._rows = list(rows)
        self.asked: List[tuple] = []

    async def check(self) -> None:
        return None

    async def accounts(self) -> List[Dict[str, Any]]:
        g: Dict[tuple, Dict[str, Any]] = {}
        for r in self._rows:
            e = g.setdefault((r.account, r.provider), {"account": r.account, "provider": r.provider, "n": 0,
                                                        "first": r.day, "last": r.day})
            e["n"] += 1
            e["first"], e["last"] = min(e["first"], r.day), max(e["last"], r.day)
        return sorted(g.values(), key=lambda e: (e["account"], e["provider"]))

    async def rows(self, accounts: Sequence[str], dal: date, until: date) -> List[LegacyRow]:
        self.asked.append(("rows", tuple(accounts), dal, until))
        acc = set(accounts)
        return sorted((r for r in self._rows if r.account in acc and dal <= r.day < until),
                      key=lambda r: (r.day, r.transaction_id))


def same_database(a: str, b: str) -> bool:
    """True when two DSNs point at the same server, database and role (used to refuse the native store's own DSN)."""
    from urllib.parse import urlsplit

    def key(dsn: str):
        u = urlsplit(dsn)
        return (u.hostname or "", u.port or 5432, (u.path or "").lstrip("/"), u.username or "")
    return bool(a) and bool(b) and (a.strip() == b.strip() or key(a) == key(b))
