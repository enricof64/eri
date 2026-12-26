# SPDX-License-Identifier: MPL-2.0
"""Slice C store: the person's attribution parameters with history. Memory and Postgres twins; EVERY method takes the person and filters on it,
so the other holder of a joint account is never read."""
from __future__ import annotations

import abc
import hashlib
import json
from dataclasses import dataclass, replace
from datetime import date, timedelta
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


@dataclass(frozen=True)
class Agreement:
    """A BILATERAL split: `parts` is {person: basis points}; every party sees it, nobody else does."""
    id: int
    account_id: str
    category: str
    parts: Dict[str, int]
    proposed_by: str
    state: str                        # proposed | accepted | declined | revoked | superseded
    accepted_by: Tuple[str, ...]
    valid_from: date
    valid_to: Optional[date] = None   # exclusive end; None = open
    supersedes: Optional[int] = None

    def covers(self, day: date) -> bool:
        return self.state in ("accepted", "revoked") and self.valid_from <= day and (self.valid_to is None or day < self.valid_to)

    @property
    def waiting_for(self) -> Tuple[str, ...]:
        return tuple(sorted(set(self.parts) - set(self.accepted_by))) if self.state == "proposed" else ()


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

    @abc.abstractmethod
    async def agreements(self, person: str, account_id: Optional[str] = None) -> List["Agreement"]:
        """The agreements the PERSON IS A PARTY TO (their name is in `parts`), history included. Nobody else's."""

    @abc.abstractmethod
    async def propose(self, person: str, account_id: str, category: str, parts: Dict[str, int], valid_from: date) -> "Agreement":
        """A new proposal by `person` (who accepts it by proposing). A pending proposal of the same key is superseded; the accepted one keeps
        holding until the new one is accepted by every other party."""

    @abc.abstractmethod
    async def respond(self, person: str, agreement_id: int, accept: bool, today: date) -> Optional["Agreement"]:
        """Accept or decline as a party who has not answered. When the last party accepts, the agreement becomes `accepted`, closes the previous
        accepted one at its start and takes effect from its `valid_from` (moved forward when it would start before the one it follows)."""

    @abc.abstractmethod
    async def revoke(self, person: str, agreement_id: int, day: date) -> Optional["Agreement"]:
        """Any party ends an ACCEPTED agreement from `day` (back to the default); history stays."""

    async def rev(self, person: str, account_id: str) -> str:
        rows = [[r.id, r.category, str(r.percent), r.valid_from.isoformat(), r.valid_to.isoformat() if r.valid_to else None] for r in await self.rows(person, account_id)]
        ag = [[a.id, a.state, sorted(a.accepted_by), a.valid_from.isoformat(), a.valid_to.isoformat() if a.valid_to else None] for a in await self.agreements(person, account_id)]
        return hashlib.sha256(json.dumps([account_id, rows, ag]).encode()).hexdigest()[:16]


class _AgreementMemory:
    """The agreement half of the memory twin (shared by every person of one server, like the table)."""

    def __init__(self) -> None:
        self._ag: List[Agreement] = []
        self._an = 0

    def _key(self, a: Agreement, account_id: str, category: str) -> bool:
        return a.account_id == account_id and a.category == category

    async def agreements(self, person, account_id=None) -> List[Agreement]:
        return sorted((a for a in self._ag if person in a.parts and (account_id is None or a.account_id == account_id)), key=lambda a: (a.valid_from, a.id))

    async def propose(self, person, account_id, category, parts, valid_from) -> Agreement:
        if person not in parts:
            raise StoreError("a proposer is one of the parties")
        for i, a in enumerate(self._ag):
            if self._key(a, account_id, category) and a.state == "proposed":
                self._ag[i] = replace(a, state="superseded")
        cur = next((a for a in self._ag if self._key(a, account_id, category) and a.state == "accepted" and a.valid_to is None), None)
        self._an += 1
        new = Agreement(self._an, account_id, category, dict(parts), person, "proposed", (person,), valid_from, None, cur.id if cur else None)
        self._ag.append(new)
        return new

    async def respond(self, person, agreement_id, accept, today) -> Optional[Agreement]:
        i = next((k for k, a in enumerate(self._ag) if a.id == agreement_id and person in a.parts), None)
        if i is None:
            return None
        a = self._ag[i]
        if a.state != "proposed" or person in a.accepted_by:
            return a
        if not accept:
            self._ag[i] = replace(a, state="declined")
            return self._ag[i]
        acc = tuple(sorted(set(a.accepted_by) | {person}))
        if set(acc) < set(a.parts):
            self._ag[i] = replace(a, accepted_by=acc)
            return self._ag[i]
        vf = a.valid_from
        for k, o in enumerate(self._ag):
            if self._key(o, a.account_id, a.category) and o.state == "accepted" and o.valid_to is None:
                vf = max(vf, o.valid_from + timedelta(days=1))
                self._ag[k] = replace(o, valid_to=vf)
        self._ag[i] = replace(a, state="accepted", accepted_by=acc, valid_from=vf)
        return self._ag[i]

    async def revoke(self, person, agreement_id, day) -> Optional[Agreement]:
        i = next((k for k, a in enumerate(self._ag) if a.id == agreement_id and person in a.parts), None)
        if i is None:
            return None
        a = self._ag[i]
        if a.state == "accepted" and a.valid_to is None:
            self._ag[i] = replace(a, state="revoked", valid_to=max(day, a.valid_from))
        return self._ag[i]


class MemoryAttribution(_AgreementMemory, AttributionStore):
    def __init__(self) -> None:
        _AgreementMemory.__init__(self)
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


_ACOLS = "id, account_id, category, parts, proposed_by, state, accepted_by, valid_from, valid_to, supersedes"
SQL_AG = stmt(f"SELECT {_ACOLS} FROM finance.attribution_agreement WHERE parts ? %(person)s ORDER BY valid_from, id")
SQL_AG_ACC = stmt(f"SELECT {_ACOLS} FROM finance.attribution_agreement WHERE parts ? %(person)s AND account_id = %(account)s ORDER BY valid_from, id")
SQL_AG_ONE = stmt(f"SELECT {_ACOLS} FROM finance.attribution_agreement WHERE id = %(id)s AND parts ? %(person)s FOR UPDATE")
SQL_AG_PENDING = stmt("UPDATE finance.attribution_agreement SET state = 'superseded', decided_at = now() WHERE account_id = %(account)s AND category = %(category)s AND state = 'proposed'")
SQL_AG_OPEN = stmt(f"SELECT {_ACOLS} FROM finance.attribution_agreement WHERE account_id = %(account)s AND category = %(category)s AND state = 'accepted' AND valid_to IS NULL FOR UPDATE")
SQL_AG_INSERT = stmt("INSERT INTO finance.attribution_agreement (account_id, category, parts, proposed_by, state, accepted_by, valid_from, supersedes) VALUES "
                     f"(%(account)s, %(category)s, %(parts)s::jsonb, %(by)s, 'proposed', %(accepted)s, %(day)s, %(supersedes)s) RETURNING {_ACOLS}")
SQL_AG_SET = stmt("UPDATE finance.attribution_agreement SET state = %(state)s, accepted_by = %(accepted)s, valid_from = %(day)s, valid_to = %(to)s, decided_at = now() "
                  f"WHERE id = %(id)s RETURNING {_ACOLS}")
SQL_AG_CLOSE = stmt("UPDATE finance.attribution_agreement SET valid_to = %(to)s, decided_at = now() WHERE id = %(id)s")


def _ag(r: Dict[str, Any]) -> Agreement:
    parts = r["parts"] if isinstance(r["parts"], dict) else json.loads(r["parts"])
    return Agreement(int(r["id"]), r["account_id"], r["category"], {k: int(v) for k, v in parts.items()}, r["proposed_by"], r["state"],
                     tuple(r["accepted_by"] or ()), r["valid_from"], r["valid_to"], r["supersedes"])


class _PgAgreements:
    async def agreements(self, person: str, account_id: Optional[str] = None) -> List[Agreement]:
        if account_id is None:
            return [_ag(r) for r in await self._run([(SQL_AG, {"person": person})], fetch=True)]
        return [_ag(r) for r in await self._run([(SQL_AG_ACC, {"person": person, "account": account_id})], fetch=True)]

    async def _locked(self, key: str, fn):
        """One transaction under an advisory lock on the (account, category) key: agreements of one key are changed one at a time."""
        conn = await self._connect(True)
        try:
            async with conn.cursor() as cur:
                await cur.execute(SQL_LOCK, {"key": "agreement|" + key})
                out = await fn(cur)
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

    async def propose(self, person, account_id, category, parts, valid_from) -> Agreement:
        if person not in parts:
            raise StoreError("a proposer is one of the parties")

        async def fn(cur):
            await cur.execute(SQL_AG_PENDING, {"account": account_id, "category": category})
            await cur.execute(SQL_AG_OPEN, {"account": account_id, "category": category})
            op = await cur.fetchone()
            await cur.execute(SQL_AG_INSERT, {"account": account_id, "category": category, "parts": json.dumps(parts), "by": person,
                                              "accepted": [person], "day": valid_from, "supersedes": op["id"] if op else None})
            return _ag(await cur.fetchone())
        return await self._locked(f"{account_id}|{category}", fn)

    async def _key_of(self, person: str, agreement_id: int):
        rows = await self._run([(SQL_AG_ONE, {"id": agreement_id, "person": person})], fetch=True)
        return _ag(rows[0]) if rows else None

    async def respond(self, person, agreement_id, accept, today) -> Optional[Agreement]:
        a0 = await self._key_of(person, agreement_id)
        if a0 is None:
            return None

        async def fn(cur):
            await cur.execute(SQL_AG_ONE, {"id": agreement_id, "person": person})
            r = await cur.fetchone()
            a = _ag(r)
            if a.state != "proposed" or person in a.accepted_by:
                return a
            if not accept:
                await cur.execute(SQL_AG_SET, {"state": "declined", "accepted": list(a.accepted_by), "day": a.valid_from, "to": None, "id": a.id})
                return _ag(await cur.fetchone())
            acc = sorted(set(a.accepted_by) | {person})
            if set(acc) < set(a.parts):
                await cur.execute(SQL_AG_SET, {"state": "proposed", "accepted": acc, "day": a.valid_from, "to": None, "id": a.id})
                return _ag(await cur.fetchone())
            vf = a.valid_from
            await cur.execute(SQL_AG_OPEN, {"account": a.account_id, "category": a.category})
            old = await cur.fetchone()
            if old:
                o = _ag(old)
                vf = max(vf, o.valid_from + timedelta(days=1))
                await cur.execute(SQL_AG_CLOSE, {"to": vf, "id": o.id})
            await cur.execute(SQL_AG_SET, {"state": "accepted", "accepted": acc, "day": vf, "to": None, "id": a.id})
            return _ag(await cur.fetchone())
        return await self._locked(f"{a0.account_id}|{a0.category}", fn)

    async def revoke(self, person, agreement_id, day) -> Optional[Agreement]:
        a0 = await self._key_of(person, agreement_id)
        if a0 is None:
            return None

        async def fn(cur):
            await cur.execute(SQL_AG_ONE, {"id": agreement_id, "person": person})
            a = _ag(await cur.fetchone())
            if a.state == "accepted" and a.valid_to is None:
                await cur.execute(SQL_AG_SET, {"state": "revoked", "accepted": list(a.accepted_by), "day": a.valid_from, "to": max(day, a.valid_from), "id": a.id})
                return _ag(await cur.fetchone())
            return a
        return await self._locked(f"{a0.account_id}|{a0.category}", fn)


class PgAttribution(PgBase, _PgAgreements, AttributionStore):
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
