# SPDX-License-Identifier: MPL-2.0
"""Shared Postgres plumbing of the plan stores (SPEC 943.4): one connection per call through the native store's login role, only
statements registered with `stmt()` ever run (bound parameters, never string building), every failure becomes `StoreError` without
the DSN. Each slice registers its own statements at import and applies its own idempotent schema file."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

from ..native.store import CONN_OPTIONS, StoreError

SQL_DIR = Path(__file__).resolve().parent.parent / "native"
_ALLOWED: set = set()


def stmt(sql: str) -> str:
    """Register a vetted statement; returns it unchanged so it can be a module constant."""
    _ALLOWED.add(sql)
    return sql


def schema_file(name: str) -> Path:
    return SQL_DIR / name


class PgBase:
    schema_files: Tuple[str, ...] = ()

    def __init__(self, dsn: str):
        self.dsn = dsn

    async def _connect(self, rows: bool):
        if not self.dsn:
            raise StoreError("FINANCE_NATIVE_PG_DSN is not set: the native store is not available")
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as e:  # pragma: no cover - in requirements.txt
            raise StoreError("psycopg is missing") from e
        try:
            if rows:
                return await psycopg.AsyncConnection.connect(self.dsn, options=CONN_OPTIONS, connect_timeout=8, row_factory=dict_row)
            return await psycopg.AsyncConnection.connect(self.dsn, options=CONN_OPTIONS, connect_timeout=8)
        except Exception as e:  # noqa: BLE001 - never echo the DSN
            raise StoreError(f"the native store is not reachable ({type(e).__name__})") from None

    async def _run(self, steps: Sequence[Tuple[str, Dict[str, Any]]], fetch: bool = False) -> List[Dict[str, Any]]:
        """Run the steps in ONE transaction; with `fetch` return the rows of the LAST step."""
        for sql, _ in steps:
            if sql not in _ALLOWED:
                raise StoreError("statement not allowed")
        conn = await self._connect(True)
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
            raise StoreError(f"plan store query failed ({type(e).__name__})") from None
        finally:
            await conn.close()

    async def ensure_schema(self) -> None:
        conn = await self._connect(False)
        try:
            async with conn.cursor() as cur:
                for name in (("schema.sql",) + tuple(self.schema_files)):      # the base schema first: it is idempotent and the plan files alter it
                    await cur.execute(schema_file(name).read_text(encoding="utf-8"))
            await conn.commit()
        except Exception as e:  # noqa: BLE001
            await conn.rollback()
            raise StoreError(f"could not create the plan schema ({type(e).__name__})") from None
        finally:
            await conn.close()
