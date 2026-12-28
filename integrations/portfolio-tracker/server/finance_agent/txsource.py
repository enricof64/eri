# SPDX-License-Identifier: MPL-2.0
"""READ-ONLY access to the bank feed (Postgres `raw_transactions`).

Defence in depth, because the database also belongs to n8n:
1. the role: a dedicated login role with SELECT on `raw_transactions` only
   (sql/readonly-role.sql). `PgSource` refuses to run a single query if the
   role it is connected as is a superuser or may INSERT/UPDATE/DELETE/TRUNCATE
   that table, i.e. if the operator pointed it at the n8n owner by mistake;
2. the session: `default_transaction_read_only=on` and a statement timeout in
   the connection options, plus `read_only` on the connection itself;
3. the code: the only statements are the constants below (SELECT, bound
   parameters only — no string building), checked by the tests.

Rows are filtered by `wealthfolio_account_id = ANY(<the caller's accounts>)`
in SQL: the accounts of other people never leave the database.
"""
from __future__ import annotations

from . import pgslots

import os
from datetime import date
from typing import Any, Dict, List, Optional, Sequence

SQL_TRANSACTIONS = (
    "SELECT provider, coalesce(enable_banking_acct_id, '') AS src_uid, wealthfolio_account_id, "
    "transaction_id, date, amount, currency, coalesce(description, '') AS description, "
    "coalesce(raw_json->>'activity_type', raw_json->>'activityType', '') AS kind "
    "FROM raw_transactions "
    "WHERE wealthfolio_account_id = ANY(%(accounts)s) AND date >= %(dal)s AND date <= %(al)s "
    "ORDER BY date, transaction_id"
)
SQL_FRESHNESS = (
    "SELECT wealthfolio_account_id, provider, coalesce(enable_banking_acct_id, '') AS src_uid, "
    "count(*) AS n, min(date) AS first, max(date) AS last, max(imported_at) AS imported "
    "FROM raw_transactions WHERE wealthfolio_account_id = ANY(%(accounts)s) "
    "GROUP BY 1, 2, 3 ORDER BY 1, 5"
)
SQL_ROLE_CHECK = (
    "SELECT r.rolsuper, "
    "has_table_privilege(current_user, 'raw_transactions', 'INSERT') OR "
    "has_table_privilege(current_user, 'raw_transactions', 'UPDATE') OR "
    "has_table_privilege(current_user, 'raw_transactions', 'DELETE') OR "
    "has_table_privilege(current_user, 'raw_transactions', 'TRUNCATE') AS can_write "
    "FROM pg_roles r WHERE r.rolname = current_user"
)
STATEMENTS = (SQL_TRANSACTIONS, SQL_FRESHNESS, SQL_ROLE_CHECK)
CONN_OPTIONS = "-c default_transaction_read_only=on -c statement_timeout=15000"


class SourceError(Exception):
    """The feed cannot be read (not configured, unreachable, unsafe role)."""


def dsn_from_env(env: Optional[Dict[str, str]] = None) -> str:
    env = os.environ if env is None else env
    path = (env.get("FINANCE_PG_DSN_FILE") or "").strip()
    if path:
        try:
            with open(path, encoding="utf-8") as fh:
                return fh.read().strip()
        except OSError:
            return ""
    return (env.get("FINANCE_PG_DSN") or "").strip()


class PgSource:
    """Postgres via psycopg 3 (imported lazily: the tests never need it)."""

    def __init__(self, dsn: str):
        self.dsn = dsn
        self._checked = False

    async def _rows(self, sql: str, params: Dict[str, Any]) -> List[Dict[str, Any]]:
        if sql not in STATEMENTS:                       # nothing but the vetted statements
            raise SourceError("statement not allowed")
        if not self.dsn:
            raise SourceError("FINANCE_PG_DSN non configurato: i movimenti bancari non sono disponibili")
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as e:  # pragma: no cover - in requirements.txt
            raise SourceError("psycopg mancante") from e
        try:
            conn = await pgslots.connect(self.dsn, options=CONN_OPTIONS, connect_timeout=8,
                                                         row_factory=dict_row)
        except Exception as e:  # noqa: BLE001 - never echo the DSN
            raise SourceError(f"database dei movimenti non raggiungibile ({type(e).__name__})") from None
        try:
            await conn.set_read_only(True)
            async with conn.cursor() as cur:
                if not self._checked:
                    await cur.execute(SQL_ROLE_CHECK)
                    row = await cur.fetchone() or {}
                    if row.get("rolsuper") or row.get("can_write"):
                        raise SourceError("il ruolo Postgres configurato può scrivere su raw_transactions: "
                                          "uso rifiutato (serve il ruolo di sola lettura, sql/readonly-role.sql)")
                    self._checked = True
                await cur.execute(sql, params)
                return list(await cur.fetchall())
        except SourceError:
            raise
        except Exception as e:  # noqa: BLE001
            raise SourceError(f"lettura dei movimenti fallita ({type(e).__name__})") from None
        finally:
            await conn.close()

    async def transactions(self, accounts: Sequence[str], dal: date, al: date) -> List[Dict[str, Any]]:
        if not accounts:
            return []
        return await self._rows(SQL_TRANSACTIONS, {"accounts": list(accounts), "dal": dal, "al": al})

    async def freshness(self, accounts: Sequence[str]) -> List[Dict[str, Any]]:
        if not accounts:
            return []
        return await self._rows(SQL_FRESHNESS, {"accounts": list(accounts)})


class MemorySource:
    """Same interface over a list of rows (tests, offline demos). It applies
    exactly the filters the SQL applies, and records what was asked."""

    def __init__(self, rows: List[Dict[str, Any]]):
        self.rows = rows
        self.asked: List[tuple] = []

    async def transactions(self, accounts: Sequence[str], dal: date, al: date) -> List[Dict[str, Any]]:
        self.asked.append(("transactions", tuple(accounts), dal, al))
        acc = set(accounts)
        out = [dict(r) for r in self.rows if r["wealthfolio_account_id"] in acc and dal <= r["date"] <= al]
        return sorted(out, key=lambda r: (r["date"], r["transaction_id"]))

    async def freshness(self, accounts: Sequence[str]) -> List[Dict[str, Any]]:
        self.asked.append(("freshness", tuple(accounts)))
        groups: Dict[tuple, Dict[str, Any]] = {}
        for r in self.rows:
            if r["wealthfolio_account_id"] not in set(accounts):
                continue
            k = (r["wealthfolio_account_id"], r["provider"], r.get("src_uid") or "")
            g = groups.setdefault(k, {"wealthfolio_account_id": k[0], "provider": k[1], "src_uid": k[2],
                                      "n": 0, "first": r["date"], "last": r["date"], "imported": None})
            g["n"] += 1
            g["first"] = min(g["first"], r["date"])
            g["last"] = max(g["last"], r["date"])
        return list(groups.values())
