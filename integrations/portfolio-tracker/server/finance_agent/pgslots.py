# SPDX-License-Identifier: MPL-2.0
"""A per-process cap on concurrent Postgres connections to one DSN.

The finance stores open ONE connection per query (no pool), and the login roles are created with `CONNECTION LIMIT 5`
(sql/finance-native-role.sql, sql/readonly-role.sql). A screen that fires a dozen reads at once (the Android and web Finance
home does) therefore asks for more than five connections: Postgres answers `too many connections for role`, the store raises
`StoreError`, and the routes answer 503/404 (empty sections) although nothing is wrong with the data.

`connect()` makes callers queue for a slot instead (default 3 per DSN, leaving room for background jobs and the other direct
connections of the service) and retries a refused connection a few times. The slot is released when the connection is closed,
which every call site already does in a `finally`. Set `FINANCE_PG_MAX_CONNS` to change the cap (1..20)."""
from __future__ import annotations

import asyncio
import os
from typing import Any, Dict, Tuple

DEFAULT_SLOTS = 3
RETRIES = 3
RETRY_PAUSE_S = 0.25

_gates: Dict[Tuple[int, str], asyncio.Semaphore] = {}


def slots() -> int:
    try:
        n = int((os.environ.get("FINANCE_PG_MAX_CONNS") or "").strip() or DEFAULT_SLOTS)
    except ValueError:
        return DEFAULT_SLOTS
    return min(20, max(1, n))


def _gate(dsn: str) -> asyncio.Semaphore:
    key = (id(asyncio.get_running_loop()), dsn)
    g = _gates.get(key)
    if g is None:
        g = _gates[key] = asyncio.Semaphore(slots())
    return g


def _too_many(e: BaseException) -> bool:
    return getattr(e, "sqlstate", None) == "53300" or "too many connections" in str(e).lower()


async def connect(dsn: str, **kw: Any):
    """`psycopg.AsyncConnection.connect(dsn, **kw)` behind the slot gate. The caller still closes the connection."""
    import psycopg

    gate = _gate(dsn)
    await gate.acquire()
    conn = None
    try:
        for attempt in range(RETRIES + 1):
            try:
                conn = await psycopg.AsyncConnection.connect(dsn, **kw)
                break
            except Exception as e:  # noqa: BLE001 - only a refusal for the role's limit is worth another try
                if attempt == RETRIES or not _too_many(e):
                    raise
                await asyncio.sleep(RETRY_PAUSE_S * (attempt + 1))
    except BaseException:
        gate.release()
        raise
    inner_close = conn.close
    done = False

    async def close() -> None:
        nonlocal done
        try:
            await inner_close()
        finally:
            if not done:
                done = True
                gate.release()

    conn.close = close  # type: ignore[method-assign]
    return conn
