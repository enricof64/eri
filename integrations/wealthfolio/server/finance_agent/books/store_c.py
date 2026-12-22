# SPDX-License-Identifier: MPL-2.0
"""Slice C store: the person's attribution parameters with history. Memory and Postgres twins; EVERY method takes the person and filters on it,
so the other holder of a joint account is never read."""
from __future__ import annotations

import abc
import hashlib
import json
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from fractions import Fraction
from typing import Any, Dict, List, Optional, Tuple

from ..native.store import StoreError
from ..plan.pg import PgBase, stmt
from . import registry


@dataclass(frozen=True)
class Param:
    id: int
    account_id: str
    category: str                     # '' = every category
    percent: Fraction                 # exact (four decimals in the column)
    valid_from: date
    valid_to: Optional[date] = None   # exclusive end; None = open
    superseded_by: Optional[int] = None

    def covers(self, day: date) -> bool:
        return self.valid_from <= day and (self.valid_to is None or day < self.valid_to)


def frac(v: Any) -> Fraction:
    return Fraction(str(v))


def _dec(f: Fraction) -> str:
    """The exact four-decimal text of a percentage (validated to have at most four decimals): no float ever decides it."""
    return str((Decimal(f.numerator) / Decimal(f.denominator)).quantize(Decimal("0.0001")))


class AttributionStore(abc.ABC):
    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...

    @abc.abstractmethod
    async def rows(self, person: str, account_id: Optional[str] = None) -> List[Param]:
        """The person's rows, history included, oldest first."""

    @abc.abstractmethod
    async def set(self, person: str, account_id: str, category: str, percent: Fraction, valid_from: date) -> Param:
        """Close the open row of that key at `valid_from` and open a new one. A row that starts on `valid_from` itself is replaced in place."""

    @abc.abstractmethod
    async def reset(self, person: str, account_id: str, category: str, valid_from: date) -> bool:
        """Close the open row of that key at `valid_from` (back to the default from that day). False when nothing was open."""

    async def rev(self, person: str, account_id: str) -> str:
        rows = [[r.id, r.category, str(r.percent), r.valid_from.isoformat(), r.valid_to.isoformat() if r.valid_to else None] for r in await self.rows(person, account_id)]
        return hashlib.sha256(json.dumps([account_id, rows]).encode()).hexdigest()[:16]


class MemoryAttribution(AttributionStore):
    def __init__(self) -> None:
        self._rows: Dict[str, List[Param]] = {}
        self._n = 0

    async def ensure_schema(self) -> None:
        return None

    async def rows(self, person: str, account_id: Optional[str] = None) -> List[Param]:
        return sorted((r for r in self._rows.get(person, []) if account_id is None or r.account_id == account_id), key=lambda r: (r.valid_from, r.id))

    def _open(self, person, account_id, category) -> Optional[Param]:
        return next((r for r in self._rows.get(person, []) if r.account_id == account_id and r.category == category and r.valid_to is None), None)

    async def set(self, person, account_id, category, percent, valid_from) -> Param:
        rows = self._rows.setdefault(person, [])
        cur = self._open(person, account_id, category)
        if cur is not None and cur.valid_from == valid_from:                      # the same day: replaced in place (no zero-length history)
            new = replace(cur, percent=percent)
            rows[rows.index(cur)] = new
            return new
        if cur is not None and cur.valid_from > valid_from:
            raise StoreError("a change cannot start before the one it follows")
        self._n += 1
        new = Param(self._n, account_id, category, percent, valid_from)
        if cur is not None:
            rows[rows.index(cur)] = replace(cur, valid_to=valid_from, superseded_by=new.id)
        rows.append(new)
        return new

    async def reset(self, person, account_id, category, valid_from) -> bool:
        cur = self._open(person, account_id, category)
        if cur is None:
            return False
        rows = self._rows[person]
        if cur.valid_from >= valid_from:
            rows.remove(cur)                                                     # it never took effect before that day: nothing to keep
        else:
            rows[rows.index(cur)] = replace(cur, valid_to=valid_from)
        return True


_COLS = "id, account_id, category, percent, valid_from, valid_to, superseded_by"
SQL_ROWS = stmt(f"SELECT {_COLS} FROM finance.attribution_param WHERE person = %(person)s ORDER BY valid_from, id")
SQL_ROWS_ACC = stmt(f"SELECT {_COLS} FROM finance.attribution_param WHERE person = %(person)s AND account_id = %(account)s ORDER BY valid_from, id")
SQL_LOCK = stmt("SELECT pg_advisory_xact_lock(hashtextextended(%(key)s, 0))")
SQL_OPEN = stmt(f"SELECT {_COLS} FROM finance.attribution_param WHERE person = %(person)s AND account_id = %(account)s AND category = %(category)s "
                "AND valid_to IS NULL FOR UPDATE")
SQL_CLOSE = stmt("UPDATE finance.attribution_param SET valid_to = %(day)s, superseded_by = %(by)s WHERE id = %(id)s AND person = %(person)s")
SQL_INSERT = stmt("INSERT INTO finance.attribution_param (person, account_id, category, percent, valid_from) VALUES (%(person)s, %(account)s, "
                  "%(category)s, %(percent)s, %(day)s) RETURNING " + _COLS)
SQL_DELETE = stmt("DELETE FROM finance.attribution_param WHERE id = %(id)s AND person = %(person)s")
SQL_REPLACE = stmt("UPDATE finance.attribution_param SET percent = %(percent)s, set_at = now() WHERE id = %(id)s AND person = %(person)s")


def _p(r: Dict[str, Any]) -> Param:
    return Param(int(r["id"]), r["account_id"], r["category"], frac(r["percent"]), r["valid_from"], r["valid_to"], r["superseded_by"])


class PgAttribution(PgBase, AttributionStore):
    schema_files = ("schema_books_c.sql",)

    async def rows(self, person: str, account_id: Optional[str] = None) -> List[Param]:
        if account_id is None:
            return [_p(r) for r in await self._run([(SQL_ROWS, {"person": person})], fetch=True)]
        return [_p(r) for r in await self._run([(SQL_ROWS_ACC, {"person": person, "account": account_id})], fetch=True)]

    async def _in_tx(self, person: str, account_id: str, category: str, fn):
        """Serialise the changes of one key with an advisory lock, then read the open row and write in the SAME transaction: two concurrent
        changes cannot both stay open (a row lock alone is not enough, the waiting reader no longer sees the closed row and would insert)."""
        conn = await self._connect(True)
        try:
            async with conn.cursor() as cur:
                await cur.execute(SQL_LOCK, {"key": f"attribution|{person}|{account_id}|{category.lower()}"})
                await cur.execute(SQL_OPEN, {"person": person, "account": account_id, "category": category})
                rows = list(await cur.fetchall())
                out = await fn(cur, _p(rows[0]) if rows else None)
            await conn.commit()
            return out
        except StoreError:
            await conn.rollback()
            raise
        except Exception as e:  # noqa: BLE001
            await conn.rollback()
            raise StoreError(f"attribution store query failed ({type(e).__name__})") from None
        finally:
            await conn.close()

    async def set(self, person, account_id, category, percent, valid_from) -> Param:
        d = {"person": person, "account": account_id, "category": category, "percent": _dec(percent), "day": valid_from}

        async def fn(cur, open_row):
            if open_row is not None and open_row.valid_from == valid_from:
                await cur.execute(SQL_REPLACE, {"percent": d["percent"], "id": open_row.id, "person": person})
                return replace(open_row, percent=frac(d["percent"]))
            if open_row is not None and open_row.valid_from > valid_from:
                raise StoreError("a change cannot start before the one it follows")
            if open_row is not None:                                          # close first: the partial unique index allows one open row
                await cur.execute(SQL_CLOSE, {"day": valid_from, "by": None, "id": open_row.id, "person": person})
            await cur.execute(SQL_INSERT, d)
            new = _p(await cur.fetchone())
            if open_row is not None:
                await cur.execute(SQL_CLOSE, {"day": valid_from, "by": new.id, "id": open_row.id, "person": person})
            return new
        return await self._in_tx(person, account_id, category, fn)

    async def reset(self, person, account_id, category, valid_from) -> bool:
        async def fn(cur, open_row):
            if open_row is None:
                return False
            if open_row.valid_from >= valid_from:
                await cur.execute(SQL_DELETE, {"id": open_row.id, "person": person})
            else:
                await cur.execute(SQL_CLOSE, {"day": valid_from, "by": None, "id": open_row.id, "person": person})
            return True
        return await self._in_tx(person, account_id, category, fn)


registry.register_store("attribution", PgAttribution)
