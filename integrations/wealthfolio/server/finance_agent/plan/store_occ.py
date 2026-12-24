# SPDX-License-Identifier: MPL-2.0
"""The person's decisions about expected occurrences (docs/dev/eri-finance-cashflow.md 8.3, 8.4, slice CF3): memory twin and Postgres over
`finance.expected_occurrence`. The occurrences are DERIVED (8.1); only what the person decided is stored: `skipped`, `manual_paid`, `confirmed`
(a movement the person says is the payment), `rejected` (a suggested movement refused: never proposed again for that occurrence). Every call takes
the PERSON and filters on it. Rows hold ids, a date and cents only."""
from __future__ import annotations

import abc
import hashlib
import json
from dataclasses import dataclass
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from . import registry
from .pg import PgBase, stmt

DECISIONS = ("skipped", "manual_paid", "confirmed", "rejected")
STATE_KINDS = ("skipped", "manual_paid", "confirmed")        # at most one of these per occurrence


@dataclass(frozen=True)
class Decision:
    sid: str
    due: date
    decision: str
    tx_id: str = ""
    amount_cents: Optional[int] = None
    decided_on: Optional[date] = None
    decided_by: str = "person"
    paid_on: Optional[date] = None          # a `manual_paid` decision: the day the person says they paid (`decided_on` stays the day of the action)


def rev_of(rows: List[Decision]) -> str:
    """A short digest of the decisions of ONE occurrence: what `prepare` hands to `execute` to notice a change in between."""
    return hashlib.sha1(json.dumps(sorted((r.decision, r.tx_id, r.amount_cents, str(r.decided_on), str(r.paid_on)) for r in rows), default=str).encode()).hexdigest()[:16]


class OccStore(abc.ABC):
    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...

    @abc.abstractmethod
    async def decisions(self, person: str) -> List[Decision]: ...

    @abc.abstractmethod
    async def put(self, person: str, d: Decision) -> None:
        """A `state` decision replaces the other `state` decision of the same occurrence; a `rejected` one is added; a `confirmed` movement leaves any other
        occurrence it confirmed."""

    @abc.abstractmethod
    async def clear(self, person: str, sid: str, due: date, decision: Optional[str] = None) -> int:
        """Forgets the occurrence's decisions (all, or one kind). Returns how many were removed."""


class MemoryOcc(OccStore):
    def __init__(self) -> None:
        self.d: Dict[str, List[Decision]] = {}

    async def ensure_schema(self) -> None:
        return None

    async def decisions(self, person):
        return sorted(self.d.get(person, []), key=lambda x: (x.sid, x.due, x.decision, x.tx_id))

    async def put(self, person, d):
        mine = self.d.setdefault(person, [])
        if d.decision in STATE_KINDS:
            mine[:] = [x for x in mine if not ((x.sid, x.due) == (d.sid, d.due) and x.decision in STATE_KINDS)]
        if d.decision == "confirmed":
            mine[:] = [x for x in mine if not (x.decision == "confirmed" and x.tx_id == d.tx_id)]
        mine[:] = [x for x in mine if not ((x.sid, x.due, x.decision, x.tx_id) == (d.sid, d.due, d.decision, d.tx_id))]
        mine.append(d)

    async def clear(self, person, sid, due, decision=None):
        mine = self.d.get(person, [])
        keep = [x for x in mine if not ((x.sid, x.due) == (sid, due) and (decision is None or x.decision == decision))]
        n = len(mine) - len(keep)
        self.d[person] = keep
        return n


SQL_LIST = stmt("SELECT item_sid, due_date::text AS due_date, decision, tx_id, amount_cents, decided_on::text AS decided_on, decided_by, paid_on::text AS paid_on "
                "FROM finance.expected_occurrence WHERE person = %(person)s ORDER BY item_sid, due_date, decision, tx_id")
SQL_DROP_STATE = stmt("DELETE FROM finance.expected_occurrence WHERE person = %(person)s AND item_sid = %(sid)s AND due_date = %(due)s::date "
                      "AND decision IN ('skipped', 'manual_paid', 'confirmed')")
SQL_DROP_TX = stmt("DELETE FROM finance.expected_occurrence WHERE person = %(person)s AND decision = 'confirmed' AND tx_id = %(tx)s")
SQL_PUT = stmt("INSERT INTO finance.expected_occurrence (person, item_sid, due_date, decision, tx_id, amount_cents, decided_on, decided_by, paid_on) "
               "VALUES (%(person)s, %(sid)s, %(due)s::date, %(decision)s, %(tx)s, %(amount)s, COALESCE(%(on)s::date, current_date), %(by)s, %(paid)s::date) "
               "ON CONFLICT (person, item_sid, due_date, decision, tx_id) DO UPDATE SET amount_cents = EXCLUDED.amount_cents, "
               "decided_on = EXCLUDED.decided_on, decided_by = EXCLUDED.decided_by, paid_on = EXCLUDED.paid_on")
SQL_CLEAR_ALL = stmt("DELETE FROM finance.expected_occurrence WHERE person = %(person)s AND item_sid = %(sid)s AND due_date = %(due)s::date RETURNING id")
SQL_CLEAR_ONE = stmt("DELETE FROM finance.expected_occurrence WHERE person = %(person)s AND item_sid = %(sid)s AND due_date = %(due)s::date "
                     "AND decision = %(decision)s RETURNING id")


class PgOcc(PgBase, OccStore):
    schema_files = ("schema_plan_cf3.sql",)

    async def decisions(self, person):
        rows = await self._run([(SQL_LIST, {"person": person})], fetch=True)
        return [Decision(r["item_sid"], date.fromisoformat(r["due_date"]), r["decision"], r["tx_id"], r["amount_cents"],
                         date.fromisoformat(r["decided_on"]) if r["decided_on"] else None, r["decided_by"],
                         date.fromisoformat(r["paid_on"]) if r["paid_on"] else None) for r in rows]

    async def put(self, person, d):
        base = {"person": person, "sid": d.sid, "due": d.due.isoformat()}
        steps: List[Tuple[str, Dict[str, Any]]] = []
        if d.decision in STATE_KINDS:
            steps.append((SQL_DROP_STATE, base))
        if d.decision == "confirmed":
            steps.append((SQL_DROP_TX, {"person": person, "tx": d.tx_id}))
        steps.append((SQL_PUT, {**base, "decision": d.decision, "tx": d.tx_id, "amount": d.amount_cents, "on": d.decided_on.isoformat() if d.decided_on else None,
                                "by": d.decided_by,
                                "paid": d.paid_on.isoformat() if d.paid_on else None}))
        await self._run(steps)

    async def clear(self, person, sid, due, decision=None):
        base = {"person": person, "sid": sid, "due": due.isoformat()}
        if decision is None:
            return len(await self._run([(SQL_CLEAR_ALL, base)], fetch=True))
        return len(await self._run([(SQL_CLEAR_ONE, {**base, "decision": decision})], fetch=True))


registry.register_store("occ", PgOcc)
