# SPDX-License-Identifier: MPL-2.0
"""The activity ledger's records (docs/dev/eri-finance-cashflow.md 23, 14.2; CF14): memory twin and Postgres over `finance.side_activity`, `activity_category`, `activity_assign` and
`activity_tax_rule`. Every call takes the PERSON and filters on it, so another person's activity is invisible and a write on it is «unknown». Rows hold ids, keys, basis points
and cents only: no description, merchant text or account number. Nothing here moves money or touches a transaction."""
from __future__ import annotations

import abc
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from . import registry
from .pg import PgBase, stmt

KINDS = ("rental", "self_employed", "other")
CATEGORY_KINDS = ("income", "cost", "tax_reserve", "capital")
TAX_METHODS = ("none", "percent_of_net", "fixed_per_period", "computed")


@dataclass(frozen=True)
class Activity:
    id: int
    label: str
    kind: str = "other"
    state: str = "active"


@dataclass(frozen=True)
class TaxRule:
    method: str = "none"
    rate_bp: int = 0
    amount_cents: int = 0
    note: str = ""


@dataclass(frozen=True)
class Book:
    """Everything the ledger of ONE activity needs, read in one go."""
    activity: Activity
    categories: Dict[str, str] = field(default_factory=dict)        # key -> kind
    assigned: Dict[str, str] = field(default_factory=dict)          # tx_ref -> category key ('' = none: the sign decides)
    tax: TaxRule = field(default_factory=TaxRule)


class ActivityStore(abc.ABC):
    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...

    @abc.abstractmethod
    async def activities(self, person: str) -> List[Activity]: ...

    @abc.abstractmethod
    async def book(self, person: str, activity_id: int) -> Optional[Book]:
        """None when the activity is not the person's."""

    @abc.abstractmethod
    async def create(self, person: str, label: str, kind: str = "other") -> int: ...

    @abc.abstractmethod
    async def set_category(self, person: str, activity_id: int, key: str, kind: str) -> bool: ...

    @abc.abstractmethod
    async def assign(self, person: str, activity_id: int, tx_ref: str, category_key: str = "") -> bool:
        """Moves the transaction to this activity (a transaction belongs to at most one of the person's activities). False when the activity is not the person's."""

    @abc.abstractmethod
    async def set_tax_rule(self, person: str, activity_id: int, rule: TaxRule) -> bool: ...


class MemoryActivity(ActivityStore):
    def __init__(self) -> None:
        self.n = 0
        self.a: Dict[str, Dict[int, Activity]] = {}
        self.c: Dict[Tuple[str, int], Dict[str, str]] = {}
        self.x: Dict[Tuple[str, int], Dict[str, str]] = {}
        self.t: Dict[Tuple[str, int], TaxRule] = {}

    async def ensure_schema(self) -> None:
        return None

    async def activities(self, person):
        return sorted(self.a.get(person, {}).values(), key=lambda a: a.id)

    async def book(self, person, activity_id):
        act = self.a.get(person, {}).get(activity_id)
        if act is None:
            return None
        return Book(act, dict(self.c.get((person, activity_id), {})), dict(self.x.get((person, activity_id), {})), self.t.get((person, activity_id), TaxRule()))

    async def create(self, person, label, kind="other"):
        self.n += 1
        self.a.setdefault(person, {})[self.n] = Activity(self.n, label, kind)
        return self.n

    async def set_category(self, person, activity_id, key, kind):
        if activity_id not in self.a.get(person, {}):
            return False
        self.c.setdefault((person, activity_id), {})[key] = kind
        return True

    async def assign(self, person, activity_id, tx_ref, category_key=""):
        if activity_id not in self.a.get(person, {}):
            return False
        for (p, aid), m in self.x.items():
            if p == person:
                m.pop(tx_ref, None)
        self.x.setdefault((person, activity_id), {})[tx_ref] = category_key
        return True

    async def set_tax_rule(self, person, activity_id, rule):
        if activity_id not in self.a.get(person, {}):
            return False
        self.t[(person, activity_id)] = rule
        return True


SQL_ACTS = stmt("SELECT id, label, kind, state FROM finance.side_activity WHERE person = %(person)s ORDER BY id")
SQL_ACT = stmt("SELECT id, label, kind, state FROM finance.side_activity WHERE person = %(person)s AND id = %(id)s")
SQL_CATS = stmt("SELECT c.key, c.kind FROM finance.side_activity_category c JOIN finance.side_activity a ON a.id = c.activity_id "
                "WHERE a.person = %(person)s AND a.id = %(id)s ORDER BY c.key")
SQL_ASSIGNED = stmt("SELECT tx_ref, category_key FROM finance.side_activity_assign WHERE person = %(person)s AND activity_id = %(id)s")
SQL_TAX = stmt("SELECT t.method, t.rate_bp, t.amount_cents, t.note FROM finance.side_activity_tax_rule t JOIN finance.side_activity a ON a.id = t.activity_id "
               "WHERE a.person = %(person)s AND a.id = %(id)s")
SQL_NEW = stmt("INSERT INTO finance.side_activity (person, label, kind) VALUES (%(person)s, %(label)s, %(kind)s) RETURNING id")
SQL_CAT_PUT = stmt("INSERT INTO finance.side_activity_category (activity_id, key, kind) SELECT a.id, %(key)s, %(kind)s FROM finance.side_activity a "
                   "WHERE a.person = %(person)s AND a.id = %(id)s ON CONFLICT (activity_id, key) DO UPDATE SET kind = EXCLUDED.kind RETURNING activity_id")
SQL_ASSIGN_PUT = stmt("INSERT INTO finance.side_activity_assign (person, activity_id, tx_ref, category_key) SELECT a.person, a.id, %(ref)s, %(key)s FROM finance.side_activity a "
                      "WHERE a.person = %(person)s AND a.id = %(id)s ON CONFLICT (person, tx_ref) DO UPDATE SET activity_id = EXCLUDED.activity_id, "
                      "category_key = EXCLUDED.category_key RETURNING activity_id")
SQL_TAX_PUT = stmt("INSERT INTO finance.side_activity_tax_rule (activity_id, method, rate_bp, amount_cents, note) SELECT a.id, %(method)s, %(rate)s, %(amount)s, %(note)s "
                   "FROM finance.side_activity a WHERE a.person = %(person)s AND a.id = %(id)s ON CONFLICT (activity_id) DO UPDATE SET method = EXCLUDED.method, "
                   "rate_bp = EXCLUDED.rate_bp, amount_cents = EXCLUDED.amount_cents, note = EXCLUDED.note RETURNING activity_id")


class PgActivity(PgBase, ActivityStore):
    schema_files = ("schema_plan_cf14.sql",)

    async def activities(self, person):
        return [Activity(int(r["id"]), r["label"], r["kind"], r["state"]) for r in await self._run([(SQL_ACTS, {"person": person})], fetch=True)]

    async def book(self, person, activity_id):
        q = {"person": person, "id": activity_id}
        rows = await self._run([(SQL_ACT, q)], fetch=True)
        if not rows:
            return None
        r = rows[0]
        cats = {c["key"]: c["kind"] for c in await self._run([(SQL_CATS, q)], fetch=True)}
        asg = {x["tx_ref"]: x["category_key"] for x in await self._run([(SQL_ASSIGNED, q)], fetch=True)}
        t = await self._run([(SQL_TAX, q)], fetch=True)
        tax = TaxRule(t[0]["method"], int(t[0]["rate_bp"]), int(t[0]["amount_cents"]), t[0]["note"]) if t else TaxRule()
        return Book(Activity(int(r["id"]), r["label"], r["kind"], r["state"]), cats, asg, tax)

    async def create(self, person, label, kind="other"):
        return int((await self._run([(SQL_NEW, {"person": person, "label": label, "kind": kind})], fetch=True))[0]["id"])

    async def set_category(self, person, activity_id, key, kind):
        return bool(await self._run([(SQL_CAT_PUT, {"person": person, "id": activity_id, "key": key, "kind": kind})], fetch=True))

    async def assign(self, person, activity_id, tx_ref, category_key=""):
        return bool(await self._run([(SQL_ASSIGN_PUT, {"person": person, "id": activity_id, "ref": tx_ref, "key": category_key})], fetch=True))

    async def set_tax_rule(self, person, activity_id, rule):
        return bool(await self._run([(SQL_TAX_PUT, {"person": person, "id": activity_id, "method": rule.method, "rate": rule.rate_bp, "amount": rule.amount_cents, "note": rule.note})], fetch=True))


registry.register_store("activity", PgActivity)
