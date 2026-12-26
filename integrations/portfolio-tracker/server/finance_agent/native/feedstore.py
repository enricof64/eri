# SPDX-License-Identifier: MPL-2.0
"""Stores of the native -> wrapper feed (SPEC §935): opt-ins, the idempotency ledger, the audit trail, and the alias reader.

`FeedStore` is separate from `NativeStore` on purpose (the store module has one owner): same pattern as the raw ledger,
own vetted statements, own schema file. `AliasSource` answers «which native account stands for this wrapper account»; the
table behind it (`finance.account_alias`) belongs to the history import, so the reader FAILS CLOSED when it does not exist.
"""
from __future__ import annotations

import abc
import time
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .store import CONN_OPTIONS, StoreError, dsn_from_env

SCHEMA_FEED_FILE = Path(__file__).with_name("schema_feed.sql")
OUTCOMES = ("pushed", "tagged", "collision", "duplicate")
ACTIONS = ("push", "skip", "fail", "grant", "revoke")


class FeedStore(abc.ABC):
    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...
    @abc.abstractmethod
    async def has_optin(self, person: str) -> bool: ...
    @abc.abstractmethod
    async def set_optin(self, person: str, on: bool, note: str = "") -> None: ...
    @abc.abstractmethod
    async def pushed(self, wrapper_account_id: str) -> Dict[str, str]:
        """fingerprint -> outcome, for one wrapper account."""
    @abc.abstractmethod
    async def record(self, wrapper_account_id: str, fingerprint: str, activity_id: str, outcome: str, booked_on: date) -> None: ...
    @abc.abstractmethod
    async def audit(self, run_id: str, person: str, action: str, wrapper_account_id: str = "", fingerprint: str = "",
                    activity_id: str = "", detail: str = "") -> None: ...
    @abc.abstractmethod
    async def audit_rows(self, limit: int = 100) -> List[Dict[str, Any]]: ...


class MemoryFeedStore(FeedStore):
    def __init__(self) -> None:
        self.optins: Dict[str, str] = {}
        self.ledger: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self.trail: List[Dict[str, Any]] = []
        self.schema_ensured = 0

    async def ensure_schema(self) -> None:
        self.schema_ensured += 1

    async def has_optin(self, person: str) -> bool:
        return person in self.optins

    async def set_optin(self, person: str, on: bool, note: str = "") -> None:
        if on:
            self.optins[person] = note
        else:
            self.optins.pop(person, None)

    async def pushed(self, wrapper_account_id: str) -> Dict[str, str]:
        return {fp: r["outcome"] for (w, fp), r in self.ledger.items() if w == wrapper_account_id}

    async def record(self, wrapper_account_id: str, fingerprint: str, activity_id: str, outcome: str, booked_on: date) -> None:
        if outcome not in OUTCOMES:
            raise StoreError("unknown outcome")
        self.ledger.setdefault((wrapper_account_id, fingerprint), {"activity_id": activity_id, "outcome": outcome, "booked_on": booked_on})

    async def audit(self, run_id: str, person: str, action: str, wrapper_account_id: str = "", fingerprint: str = "",
                    activity_id: str = "", detail: str = "") -> None:
        if action not in ACTIONS:
            raise StoreError("unknown action")
        self.trail.append({"run_id": run_id, "person": person, "action": action, "wrapper_account_id": wrapper_account_id,
                           "fingerprint": fingerprint, "activity_id": activity_id, "detail": detail})

    async def audit_rows(self, limit: int = 100) -> List[Dict[str, Any]]:
        return list(self.trail[-limit:])


# ── Postgres (vetted statements only; the tests pin them) ─────────────────────────────────────────────────────────

SQL_HAS_OPTIN = "SELECT 1 AS one FROM finance.feed_optin WHERE person = %(person)s"
SQL_SET_OPTIN = ("INSERT INTO finance.feed_optin (person, note) VALUES (%(person)s, %(note)s) "
                 "ON CONFLICT (person) DO UPDATE SET note = EXCLUDED.note")
SQL_DEL_OPTIN = "DELETE FROM finance.feed_optin WHERE person = %(person)s"
SQL_PUSHED = "SELECT fingerprint, outcome FROM finance.feed_push WHERE wrapper_account_id = %(w)s"
SQL_RECORD = ("INSERT INTO finance.feed_push (wrapper_account_id, fingerprint, activity_id, outcome, booked_on) "
              "VALUES (%(w)s, %(fp)s, %(aid)s, %(outcome)s, %(day)s) ON CONFLICT (wrapper_account_id, fingerprint) DO NOTHING")
SQL_AUDIT = ("INSERT INTO finance.feed_audit (run_id, person, action, wrapper_account_id, fingerprint, activity_id, detail) "
             "VALUES (%(run)s, %(person)s, %(action)s, %(w)s, %(fp)s, %(aid)s, %(detail)s)")
SQL_AUDIT_ROWS = ("SELECT at, run_id, person, action, wrapper_account_id, fingerprint, activity_id, detail "
                  "FROM finance.feed_audit ORDER BY id DESC LIMIT %(n)s")
SQL_ALIAS_PRESENT = "SELECT to_regclass('finance.account_alias') IS NOT NULL AS present"
SQL_ALIASES = "SELECT ref, account_id FROM finance.account_alias WHERE system = 'wealthfolio'"
STATEMENTS = (SQL_HAS_OPTIN, SQL_SET_OPTIN, SQL_DEL_OPTIN, SQL_PUSHED, SQL_RECORD, SQL_AUDIT, SQL_AUDIT_ROWS,
              SQL_ALIAS_PRESENT, SQL_ALIASES)


class _Pg:
    def __init__(self, dsn: str):
        self.dsn = dsn

    async def _run(self, steps: Sequence[Tuple[str, Dict[str, Any]]], fetch: bool = False) -> List[Dict[str, Any]]:
        for sql, _ in steps:
            if sql not in STATEMENTS:
                raise StoreError("statement not allowed")
        if not self.dsn:
            raise StoreError("FINANCE_NATIVE_PG_DSN is not set: the native store is not available")
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as e:  # pragma: no cover - in requirements.txt
            raise StoreError("psycopg is missing") from e
        try:
            conn = await psycopg.AsyncConnection.connect(self.dsn, options=CONN_OPTIONS, connect_timeout=8, row_factory=dict_row)
        except Exception as e:  # noqa: BLE001 - never echo the DSN
            raise StoreError(f"the native store is not reachable ({type(e).__name__})") from None
        try:
            rows: List[Dict[str, Any]] = []
            async with conn.cursor() as cur:
                for sql, params in steps:
                    await cur.execute(sql, params)
                    if fetch:
                        rows = list(await cur.fetchall())
            await conn.commit()
            return rows
        except Exception as e:  # noqa: BLE001
            await conn.rollback()
            raise StoreError(f"feed store query failed ({type(e).__name__})") from None
        finally:
            await conn.close()


class PgFeedStore(_Pg, FeedStore):
    async def ensure_schema(self) -> None:
        if not self.dsn:
            raise StoreError("FINANCE_NATIVE_PG_DSN is not set: the native store is not available")
        import psycopg
        try:
            conn = await psycopg.AsyncConnection.connect(self.dsn, options=CONN_OPTIONS, connect_timeout=8)
        except Exception as e:  # noqa: BLE001
            raise StoreError(f"the native store is not reachable ({type(e).__name__})") from None
        try:
            async with conn.cursor() as cur:
                await cur.execute(SCHEMA_FEED_FILE.read_text(encoding="utf-8"))
            await conn.commit()
        except Exception as e:  # noqa: BLE001
            await conn.rollback()
            raise StoreError(f"could not create the feed schema ({type(e).__name__})") from None
        finally:
            await conn.close()

    async def has_optin(self, person: str) -> bool:
        return bool(await self._run([(SQL_HAS_OPTIN, {"person": person})], fetch=True))

    async def set_optin(self, person: str, on: bool, note: str = "") -> None:
        await self._run([(SQL_SET_OPTIN, {"person": person, "note": note[:200]})] if on else [(SQL_DEL_OPTIN, {"person": person})])

    async def pushed(self, wrapper_account_id: str) -> Dict[str, str]:
        return {r["fingerprint"]: r["outcome"] for r in await self._run([(SQL_PUSHED, {"w": wrapper_account_id})], fetch=True)}

    async def record(self, wrapper_account_id: str, fingerprint: str, activity_id: str, outcome: str, booked_on: date) -> None:
        if outcome not in OUTCOMES:
            raise StoreError("unknown outcome")
        await self._run([(SQL_RECORD, {"w": wrapper_account_id, "fp": fingerprint, "aid": activity_id, "outcome": outcome, "day": booked_on})])

    async def audit(self, run_id: str, person: str, action: str, wrapper_account_id: str = "", fingerprint: str = "",
                    activity_id: str = "", detail: str = "") -> None:
        if action not in ACTIONS:
            raise StoreError("unknown action")
        await self._run([(SQL_AUDIT, {"run": run_id, "person": person, "action": action, "w": wrapper_account_id,
                                      "fp": fingerprint, "aid": activity_id, "detail": detail[:200]})])

    async def audit_rows(self, limit: int = 100) -> List[Dict[str, Any]]:
        return await self._run([(SQL_AUDIT_ROWS, {"n": max(1, min(limit, 1000))})], fetch=True)


# ── aliases: wrapper account id -> native account id ──────────────────────────────────────────────────────────────

class AliasSource(abc.ABC):
    @abc.abstractmethod
    async def aliases(self) -> Dict[str, str]:
        """{wrapper account id: native account id}. Empty (never an error) when there is nothing to alias."""


class MemoryAliases(AliasSource):
    def __init__(self, mapping: Dict[str, str]):
        self.mapping = dict(mapping)

    async def aliases(self) -> Dict[str, str]:
        return dict(self.mapping)


_CACHE: Dict[str, Tuple[float, Dict[str, str]]] = {}
ALIAS_TTL = 30.0


class PgAliases(_Pg, AliasSource):
    """Reads `finance.account_alias` (system = 'wealthfolio', ref = wrapper account id, account_id = native id). Fails closed:
    a missing table, an unreachable store or an unexpected shape all mean «no aliases», never an exception, so the wrapper's
    own feed is never disturbed. Cached for ALIAS_TTL seconds per process (the source is rebuilt on every request)."""

    async def aliases(self) -> Dict[str, str]:
        hit = _CACHE.get(self.dsn)
        if hit and hit[0] > time.monotonic():
            return dict(hit[1])
        try:
            present = await self._run([(SQL_ALIAS_PRESENT, {})], fetch=True)
            if not present or not present[0].get("present"):
                out: Dict[str, str] = {}
            else:
                out = {str(r["ref"]): str(r["account_id"]) for r in await self._run([(SQL_ALIASES, {})], fetch=True)}
        except StoreError:
            return {}
        _CACHE[self.dsn] = (time.monotonic() + ALIAS_TTL, out)
        return dict(out)


def feed_store_from_env(env: Optional[Dict[str, str]] = None) -> PgFeedStore:
    return PgFeedStore(dsn_from_env(env))


def alias_source_from_env(env: Optional[Dict[str, str]] = None) -> PgAliases:
    return PgAliases(dsn_from_env(env))
