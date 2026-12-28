# SPDX-License-Identifier: MPL-2.0
"""The stored per-person data source of ERI Finance, wrapper or native (SPEC §937, building on §924.1).

`wiring.mode_for` stays the BOOTSTRAP rule (the flag, `FINANCE_NATIVE_USERS`, no wrapper connector). Once a person has a row here it
wins, as §924.1 says; the variable only seeds people without a stored choice. The routes are synchronous in `mode_for`, so the rows
are loaded ONCE per request by `warm()` (an app-level dependency) into a process cache with a 10 second TTL, and `peek()` reads the
cache without I/O. A store that is down keeps the last cached rows, else the bootstrap: a wrapper person is never disturbed.

Switching is a flip of one row: nothing is copied, deleted or moved, the source left is not touched, `previous_source` keeps the way
back, and the same write switches back (reversible). The flip is only ever run after the person approved a card (brain-assist,
SPEC §937): there is no route here an agent can call, and the identity is the signed one, never a parameter.
"""
from __future__ import annotations

import abc
import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .store import CONN_OPTIONS, StoreError, dsn_from_env

SCHEMA_FILE = Path(__file__).with_name("schema_setting.sql")
SOURCES = ("wrapper", "native")
STATES = ("active", "preparing", "failed")
TTL_S = 10.0
log = logging.getLogger("finance-agent.person_setting")


class SettingStore(abc.ABC):
    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...
    @abc.abstractmethod
    async def all(self) -> Dict[str, Dict[str, Any]]:
        """{person: {source, previous_source, state, note}}: one row per person who ever chose, so a handful."""
    @abc.abstractmethod
    async def put(self, person: str, source: str, previous: Optional[str], state: str, note: str) -> None: ...


class MemorySettingStore(SettingStore):
    def __init__(self) -> None:
        self.rows: Dict[str, Dict[str, Any]] = {}
        self.down = False

    async def ensure_schema(self) -> None:
        return None

    async def all(self) -> Dict[str, Dict[str, Any]]:
        if self.down:
            raise StoreError("the native store is not reachable (test)")
        return {k: dict(v) for k, v in self.rows.items()}

    async def put(self, person: str, source: str, previous: Optional[str], state: str, note: str) -> None:
        if self.down:
            raise StoreError("the native store is not reachable (test)")
        self.rows[person] = {"source": source, "previous_source": previous, "state": state, "note": note}


SQL_ALL = "SELECT person, source, previous_source, state, note FROM finance.person_setting"
SQL_PUT = ("INSERT INTO finance.person_setting (person, source, previous_source, state, note, chosen_at) "
           "VALUES (%(person)s, %(source)s, %(previous)s, %(state)s, %(note)s, now()) "
           "ON CONFLICT (person) DO UPDATE SET source = EXCLUDED.source, previous_source = EXCLUDED.previous_source, "
           "state = EXCLUDED.state, note = EXCLUDED.note, chosen_at = now()")
STATEMENTS = (SQL_ALL, SQL_PUT)


class MissingRelation(StoreError):
    """The setting table is not there (and could not be created by this role)."""


class PgSettingStore(SettingStore):
    def __init__(self, dsn: str):
        self.dsn = dsn
        self._ensured = False          # the schema is tried ONCE per process before the first read
        self._missing_logged = False

    async def _run(self, sql: str, params: Dict[str, Any], fetch: bool) -> List[Dict[str, Any]]:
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
            async with conn.cursor() as cur:
                await cur.execute(sql, params)
                rows = list(await cur.fetchall()) if fetch else []
            await conn.commit()
            return rows
        except Exception as e:  # noqa: BLE001
            await conn.rollback()
            if type(e).__name__ == "UndefinedTable":
                raise MissingRelation("the setting table does not exist") from None
            raise StoreError(f"setting store query failed ({type(e).__name__})") from None
        finally:
            await conn.close()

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
                await cur.execute(SCHEMA_FILE.read_text(encoding="utf-8"))
            await conn.commit()
        except Exception as e:  # noqa: BLE001
            await conn.rollback()
            raise StoreError(f"could not create the setting schema ({type(e).__name__})") from None
        finally:
            await conn.close()

    async def all(self) -> Dict[str, Dict[str, Any]]:
        if not self._ensured:
            self._ensured = True
            try:
                await self.ensure_schema()          # idempotent CREATE ... IF NOT EXISTS; a role that may not create is handled below
            except StoreError:
                pass
        try:
            rows = await self._run(SQL_ALL, {}, True)
        except MissingRelation:
            if not self._missing_logged:
                self._missing_logged = True
                log.warning("person_setting: table missing and not creatable by this role: every person uses the default source")
            return {}                               # no row = the bootstrap source
        return {str(r["person"]): {"source": r["source"], "previous_source": r["previous_source"], "state": r["state"],
                                   "note": r["note"]} for r in rows}

    async def put(self, person: str, source: str, previous: Optional[str], state: str, note: str) -> None:
        await self._run(SQL_PUT, {"person": person, "source": source, "previous": previous, "state": state, "note": note[:200]}, False)


def setting_store_from_env(env: Optional[Dict[str, str]] = None) -> PgSettingStore:
    return PgSettingStore(dsn_from_env(env))


# ── the process cache ───────────────────────────────────────────────────────────────────────────────────────────────

_CACHE: Dict[str, Any] = {"at": 0.0, "rows": {}, "key": None}


def reset_cache() -> None:
    _CACHE.update(at=0.0, rows={}, key=None)


def _clock() -> float:
    return time.monotonic()


async def warm(store: SettingStore, force: bool = False) -> None:
    """Reload the rows when the cache is older than TTL_S (or `force`). A store that is down keeps the last rows, never raises."""
    key = id(store)
    if not force and _CACHE["key"] == key and _clock() - _CACHE["at"] < TTL_S:
        return
    try:
        rows = await store.all()
    except StoreError:
        _CACHE["at"] = _clock()                    # do not hammer a store that is down: try again after the TTL
        _CACHE["key"] = key
        return
    _CACHE.update(rows=rows, at=_clock(), key=key)


def peek(person: str) -> Optional[str]:
    """The stored source of `person` from the cache (no I/O), or None: no row, or a failed switch keeps whatever was before."""
    row = _CACHE["rows"].get((person or "").strip().lower())
    if row and row.get("state") == "active" and row.get("source") in SOURCES:
        return str(row["source"])
    return None


def stored(person: str) -> Optional[Dict[str, Any]]:
    row = _CACHE["rows"].get((person or "").strip().lower())
    return dict(row) if row else None


class SwitchRefused(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


async def switch(store: SettingStore, person: str, target: str, current: str, *, ready: Tuple[bool, str], note: str = "") -> Dict[str, Any]:
    """Flip `person` to `target` (idempotent). `current` is what answered them a moment ago (stored or bootstrap), `ready` is
    (ok, reason) from the caller's preflight for THAT target. A refusal changes nothing; a failed write leaves the old source."""
    person = (person or "").strip().lower()
    if target not in SOURCES:
        raise SwitchRefused("invalid", "the source is wrapper or native")
    if target == current:
        return {"source": current, "changed": False}
    if not ready[0]:
        raise SwitchRefused("not_ready", ready[1] or "the target source is not ready")
    try:
        await store.put(person, target, current, "active", note)
    except StoreError:
        raise SwitchRefused("failed", "the choice could not be saved: the old source is still active") from None
    await warm(store, force=True)
    return {"source": target, "previous_source": current, "changed": True}
