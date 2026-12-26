# SPDX-License-Identifier: MPL-2.0
"""The person's decision on a large credit (income, loan, sale proceeds, own money): memory twin and Postgres over `finance.credit_mark`. One row per person and movement id;
every call takes the PERSON and filters on it. Rows hold an opaque id and a label only."""
from __future__ import annotations

import abc
from typing import Dict

from . import registry
from .income_review import LABELS
from .pg import PgBase, stmt


class CreditMarkStore(abc.ABC):
    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...

    @abc.abstractmethod
    async def marks(self, person: str) -> Dict[str, str]:
        """`{movement id: label}` of this person."""

    @abc.abstractmethod
    async def set(self, person: str, tx_id: str, label: str) -> None: ...

    @abc.abstractmethod
    async def clear(self, person: str, tx_id: str) -> bool: ...


class MemoryCreditMarks(CreditMarkStore):
    def __init__(self) -> None:
        self.rows: Dict[str, Dict[str, str]] = {}

    async def ensure_schema(self) -> None:
        return None

    async def marks(self, person):
        return dict(self.rows.get(person, {}))

    async def set(self, person, tx_id, label):
        if label not in LABELS:
            raise ValueError("unknown label")
        self.rows.setdefault(person, {})[tx_id] = label

    async def clear(self, person, tx_id):
        return self.rows.get(person, {}).pop(tx_id, None) is not None


SQL_LIST = stmt("SELECT tx_id, label FROM finance.credit_mark WHERE person = %(person)s ORDER BY tx_id")
SQL_SET = stmt("INSERT INTO finance.credit_mark (person, tx_id, label) VALUES (%(person)s, %(tx)s, %(label)s) "
               "ON CONFLICT (person, tx_id) DO UPDATE SET label = EXCLUDED.label, marked_at = now()")
SQL_CLEAR = stmt("DELETE FROM finance.credit_mark WHERE person = %(person)s AND tx_id = %(tx)s RETURNING tx_id")


class PgCreditMarks(PgBase, CreditMarkStore):
    schema_files = ("schema_plan_income_review.sql",)

    async def marks(self, person):
        return {r["tx_id"]: r["label"] for r in await self._run([(SQL_LIST, {"person": person})], fetch=True)}

    async def set(self, person, tx_id, label):
        await self._run([(SQL_SET, {"person": person, "tx": tx_id, "label": label})])

    async def clear(self, person, tx_id):
        return bool(await self._run([(SQL_CLEAR, {"person": person, "tx": tx_id})], fetch=True))


registry.register_store("credit_mark", PgCreditMarks)
