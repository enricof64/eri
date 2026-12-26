# SPDX-License-Identifier: MPL-2.0
"""The earmarks of the reserves (docs/dev/eri-finance-cashflow.md 6.4, slice CF4): memory twin and Postgres over `finance.reserve_earmark`. An earmark says that
this much of one of the person's reserve-role (savings) accounts is for one reserve; ERI never moves the money. Virtual funding (the default) stores nothing.
Every call takes the PERSON and filters on it; rows hold ids and cents only."""
from __future__ import annotations

import abc
from dataclasses import dataclass
from typing import Dict, List, Tuple

from . import registry
from .pg import PgBase, stmt


@dataclass(frozen=True)
class Earmark:
    sid: str
    account_id: str
    amount_cents: int


class ReserveStore(abc.ABC):
    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...

    @abc.abstractmethod
    async def earmarks(self, person: str) -> List[Earmark]: ...

    @abc.abstractmethod
    async def set_earmark(self, person: str, e: Earmark) -> None:
        """An amount above zero adds or updates the earmark of this account for this reserve; zero removes it."""


class MemoryReserve(ReserveStore):
    def __init__(self) -> None:
        self.e: Dict[str, Dict[Tuple[str, str], Earmark]] = {}

    async def ensure_schema(self) -> None:
        return None

    async def earmarks(self, person):
        return sorted(self.e.get(person, {}).values(), key=lambda x: (x.sid, x.account_id))

    async def set_earmark(self, person, e):
        mine = self.e.setdefault(person, {})
        if e.amount_cents > 0:
            mine[(e.sid, e.account_id)] = e
        else:
            mine.pop((e.sid, e.account_id), None)


SQL_LIST = stmt("SELECT item_sid, account_id, amount_cents FROM finance.reserve_earmark WHERE person = %(person)s ORDER BY item_sid, account_id")
SQL_PUT = stmt("INSERT INTO finance.reserve_earmark (person, item_sid, account_id, amount_cents) VALUES (%(person)s, %(sid)s, %(account)s, %(amount)s) "
               "ON CONFLICT (person, item_sid, account_id) DO UPDATE SET amount_cents = EXCLUDED.amount_cents, updated_at = now()")
SQL_DEL = stmt("DELETE FROM finance.reserve_earmark WHERE person = %(person)s AND item_sid = %(sid)s AND account_id = %(account)s")


class PgReserve(PgBase, ReserveStore):
    schema_files = ("schema_plan_cf4.sql",)

    async def earmarks(self, person):
        return [Earmark(r["item_sid"], r["account_id"], int(r["amount_cents"])) for r in await self._run([(SQL_LIST, {"person": person})], fetch=True)]

    async def set_earmark(self, person, e):
        base = {"person": person, "sid": e.sid, "account": e.account_id}
        if e.amount_cents > 0:
            await self._run([(SQL_PUT, {**base, "amount": e.amount_cents})])
        else:
            await self._run([(SQL_DEL, base)])


registry.register_store("reserve", PgReserve)
