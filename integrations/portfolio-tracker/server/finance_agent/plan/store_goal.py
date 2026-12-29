# SPDX-License-Identifier: MPL-2.0
"""The standing contribution of a goal and the minimum of a debt (docs/dev/eri-finance-cashflow.md 3.2, 14.2, A.1, A.2.1, slice CF5): the two terms `G` and `D` of the
spendable amount. Memory twin and Postgres over `finance.goal` (the new columns) and `finance.debt_terms`, plus a read-only look at `finance.liability_terms` (§922) for
the debts that already have a loan record. Every call takes the PERSON and filters on it; rows hold ids, labels and cents only. ERI moves no money: these numbers are
what the person says they put aside or must pay, never an instruction to a bank."""
from __future__ import annotations

import abc
from dataclasses import dataclass, replace
from datetime import date
from typing import Dict, List, Optional

from ..native.store import StoreError
from . import registry
from .pg import PgBase, stmt

KINDS = ("per_payday", "per_month")


@dataclass(frozen=True)
class GoalTerm:
    goal_id: str
    name: str
    contribution_cents: int = 0
    kind: str = "per_month"              # per_payday | per_month
    recurring_sid: str = ""              # the recurring item that IS the standing order (counted in G, not in R)
    achieved: bool = False
    target_date: Optional[date] = None


@dataclass(frozen=True)
class DebtTerm:
    id: str                              # the row id, or `liability:<account id>`
    label: str
    min_payment_cents: int
    kind: str = "other"
    apr_bp: int = 0
    due_day: Optional[int] = None
    balance_cents: Optional[int] = None
    liability_id: str = ""
    recurring_sid: str = ""              # the recurring item that pays it (counted in D, not in R)
    every: str = "month"                 # month | quarter | year (a liability record)
    next_due: Optional[date] = None      # a liability record's own next instalment date
    source: str = "manual"               # manual | liability
    state: str = "active"
    insurance: tuple = ()                # ((effective_from, cents per month), ...) of a liability record: NOT part of `min_payment_cents` (principal + interest)

    def insurance_cents(self, day: date) -> int:
        cur = 0
        for d, c in sorted(self.insurance):
            if d <= day:
                cur = c
        return cur


@dataclass(frozen=True)
class DebtPlan:
    """The person's saved debt-payoff what-if (A.2.2). Never an input of `D`: the extra is the person's own and is shown, not subtracted."""
    strategy: str = "avalanche"
    extra_cents: int = 0
    roll_freed_minimums: bool = True
    order: tuple = ()                    # ids, for `custom`


class GoalStore(abc.ABC):
    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...

    @abc.abstractmethod
    async def goals(self, person: str) -> List[GoalTerm]:
        """The person's goals that have a standing contribution."""

    @abc.abstractmethod
    async def goal(self, person: str, goal_id: str) -> Optional[GoalTerm]:
        """One of the person's goals (with or without a standing contribution), None when it is not theirs."""

    @abc.abstractmethod
    async def set_contribution(self, person: str, goal_id: str, cents: Optional[int], kind: str, recurring_sid: str) -> bool:
        """Sets (cents > 0) or clears (None or 0) the standing contribution of one of the person's goals; False when the goal is not theirs."""

    @abc.abstractmethod
    async def debts(self, person: str) -> List[DebtTerm]: ...

    @abc.abstractmethod
    async def put_debt(self, person: str, d: DebtTerm) -> str: ...

    @abc.abstractmethod
    async def close_debt(self, person: str, debt_id: str) -> bool: ...

    @abc.abstractmethod
    async def debt_plan(self, person: str) -> Optional[DebtPlan]:
        """The saved debt-payoff plan (CF13, A.2.2), None when there is none."""

    @abc.abstractmethod
    async def put_debt_plan(self, person: str, plan: Optional[DebtPlan]) -> None:
        """Saves the plan, or forgets it (None)."""


class MemoryGoals(GoalStore):
    def __init__(self) -> None:
        self.g: Dict[str, Dict[str, GoalTerm]] = {}
        self.known: Dict[str, Dict[str, GoalTerm]] = {}      # goals that exist (the native store owns them); tests seed this
        self.d: Dict[str, Dict[str, DebtTerm]] = {}
        self.liabilities: Dict[str, List[DebtTerm]] = {}
        self._n = 0
        self.plans: Dict[str, DebtPlan] = {}

    async def ensure_schema(self) -> None:
        return None

    async def debt_plan(self, person):
        return self.plans.get(person)

    async def put_debt_plan(self, person, plan):
        if plan is None:
            self.plans.pop(person, None)
        else:
            self.plans[person] = plan

    async def goals(self, person):
        return sorted((g for g in self.known.get(person, {}).values() if g.contribution_cents > 0), key=lambda g: g.goal_id)

    async def goal(self, person, goal_id):
        return self.known.get(person, {}).get(goal_id)

    async def set_contribution(self, person, goal_id, cents, kind, recurring_sid):
        cur = self.known.get(person, {}).get(goal_id)
        if cur is None:
            return False
        self.known[person][goal_id] = replace(cur, contribution_cents=cents or 0, kind=kind, recurring_sid=recurring_sid if cents else "")
        return True

    async def debts(self, person):
        mine = [d for d in self.d.get(person, {}).values() if d.state == "active"]
        have = {d.liability_id for d in mine if d.liability_id}
        return sorted(mine + [x for x in self.liabilities.get(person, []) if x.liability_id not in have], key=lambda d: d.id)

    async def put_debt(self, person, d):
        mine = self.d.setdefault(person, {})
        if not d.id or d.id not in mine:
            self._n += 1
            d = replace(d, id=str(self._n))
        mine[d.id] = d
        return d.id

    async def close_debt(self, person, debt_id):
        cur = self.d.get(person, {}).get(debt_id)
        if cur is None:
            return False
        self.d[person][debt_id] = replace(cur, state="closed")
        return True


SQL_GOALS = stmt("SELECT id, name, contribution_cents, contribution_kind, recurring_sid, achieved, target_date FROM finance.goal "
                 "WHERE person = %(person)s AND contribution_cents > 0 ORDER BY id")
SQL_GOAL = stmt("SELECT id, name, coalesce(contribution_cents, 0) AS contribution_cents, contribution_kind, recurring_sid, achieved, target_date FROM finance.goal "
                "WHERE person = %(person)s AND id = %(id)s")
SQL_SET_CONTRIB = stmt("UPDATE finance.goal SET contribution_cents = %(cents)s, contribution_kind = %(kind)s, recurring_sid = %(sid)s "
                       "WHERE id = %(id)s AND person = %(person)s RETURNING id")
SQL_DEBTS = stmt("SELECT id, label, kind, apr_bp, min_payment_cents, due_day, balance_cents, liability_id, recurring_sid, state FROM finance.debt_terms "
                 "WHERE person = %(person)s AND state = 'active' ORDER BY id")
SQL_LIABILITIES = stmt("SELECT account_id, instalment, instalment_every, next_due, principal_residual, rate_annual FROM finance.liability_terms "
                       "WHERE person = %(person)s AND instalment IS NOT NULL AND instalment > 0 ORDER BY account_id")
SQL_INSURANCE = stmt("SELECT account_id, effective_from, monthly FROM finance.liability_insurance WHERE person = %(person)s ORDER BY account_id, effective_from")
SQL_PUT_DEBT = stmt("INSERT INTO finance.debt_terms (person, label, kind, apr_bp, min_payment_cents, due_day, balance_cents, liability_id, recurring_sid) "
                    "VALUES (%(person)s, %(label)s, %(kind)s, %(apr)s, %(min)s, %(due_day)s, %(balance)s, %(liability)s, %(sid)s) RETURNING id")
SQL_UPD_DEBT = stmt("UPDATE finance.debt_terms SET label = %(label)s, kind = %(kind)s, apr_bp = %(apr)s, min_payment_cents = %(min)s, due_day = %(due_day)s, "
                    "balance_cents = %(balance)s, liability_id = %(liability)s, recurring_sid = %(sid)s, state = 'active', updated_at = now() "
                    "WHERE id = %(id)s AND person = %(person)s RETURNING id")
SQL_PLAN = stmt("SELECT strategy, extra_cents, roll_freed_minimums, custom_order FROM finance.debt_plan WHERE person = %(person)s")
SQL_PLAN_PUT = stmt("INSERT INTO finance.debt_plan (person, strategy, extra_cents, roll_freed_minimums, custom_order) VALUES (%(person)s, %(strategy)s, %(extra)s, %(roll)s, %(order)s) "
                    "ON CONFLICT (person) DO UPDATE SET strategy = EXCLUDED.strategy, extra_cents = EXCLUDED.extra_cents, roll_freed_minimums = EXCLUDED.roll_freed_minimums, "
                    "custom_order = EXCLUDED.custom_order, updated_at = now()")
SQL_PLAN_DEL = stmt("DELETE FROM finance.debt_plan WHERE person = %(person)s")
SQL_CLOSE_DEBT = stmt("UPDATE finance.debt_terms SET state = 'closed', updated_at = now() WHERE id = %(id)s AND person = %(person)s RETURNING id")


def _cents(v) -> int:
    return int(round(float(v) * 100))


class PgGoals(PgBase, GoalStore):
    schema_files = ("schema_plan_cf5.sql", "schema_plan_cf13.sql", "schema_liability_insurance.sql")

    async def goals(self, person):
        return [GoalTerm(r["id"], r["name"], int(r["contribution_cents"]), r["contribution_kind"] or "per_month", r["recurring_sid"] or "", bool(r["achieved"]), r["target_date"])
                for r in await self._run([(SQL_GOALS, {"person": person})], fetch=True)]

    async def goal(self, person, goal_id):
        rows = await self._run([(SQL_GOAL, {"person": person, "id": goal_id})], fetch=True)
        r = rows[0] if rows else None
        return None if r is None else GoalTerm(r["id"], r["name"], int(r["contribution_cents"]), r["contribution_kind"] or "per_month", r["recurring_sid"] or "", bool(r["achieved"]), r["target_date"])

    async def set_contribution(self, person, goal_id, cents, kind, recurring_sid):
        rows = await self._run([(SQL_SET_CONTRIB, {"person": person, "id": goal_id, "cents": cents or None, "kind": kind if cents else None, "sid": (recurring_sid or None) if cents else None})], fetch=True)
        return bool(rows)

    async def debts(self, person):
        out = [DebtTerm(str(r["id"]), r["label"], int(r["min_payment_cents"]), r["kind"], int(r["apr_bp"]), r["due_day"], r["balance_cents"], r["liability_id"] or "", r["recurring_sid"] or "")
               for r in await self._run([(SQL_DEBTS, {"person": person})], fetch=True)]
        have = {d.liability_id for d in out if d.liability_id}
        try:                                          # §922 may not be installed on this server: then there is simply no loan record
            loans = await self._run([(SQL_LIABILITIES, {"person": person})], fetch=True)
        except StoreError:
            loans = []
        ins: dict = {}
        try:                                          # a server without the insurance table has no insurance: the instalment alone is the outflow
            for r in await self._run([(SQL_INSURANCE, {"person": person})], fetch=True) if loans else []:
                ins.setdefault(r["account_id"], []).append((r["effective_from"], _cents(r["monthly"])))
        except StoreError:
            ins = {}
        for r in loans:
            if r["account_id"] in have:
                continue
            out.append(DebtTerm(f"liability:{r['account_id']}", "", _cents(r["instalment"]), "loan", int(round(float(r["rate_annual"] or 0) * 100)), None,
                                None if r["principal_residual"] is None else _cents(r["principal_residual"]), r["account_id"], "", r["instalment_every"] or "month",
                                r["next_due"], "liability", "active", tuple(ins.get(r["account_id"], ()))))
        return out

    async def put_debt(self, person, d):
        base = {"person": person, "label": d.label, "kind": d.kind, "apr": d.apr_bp, "min": d.min_payment_cents, "due_day": d.due_day, "balance": d.balance_cents,
                "liability": d.liability_id or None, "sid": d.recurring_sid or None}
        if d.id.isdigit():
            rows = await self._run([(SQL_UPD_DEBT, {**base, "id": int(d.id)})], fetch=True)
            if rows:
                return d.id
        rows = await self._run([(SQL_PUT_DEBT, base)], fetch=True)
        return str(rows[0]["id"])

    async def close_debt(self, person, debt_id):
        if not debt_id.isdigit():
            return False
        return bool(await self._run([(SQL_CLOSE_DEBT, {"person": person, "id": int(debt_id)})], fetch=True))


    async def debt_plan(self, person):
        rows = await self._run([(SQL_PLAN, {"person": person})], fetch=True)
        if not rows:
            return None
        r = rows[0]
        return DebtPlan(r["strategy"], int(r["extra_cents"]), bool(r["roll_freed_minimums"]), tuple(x for x in (r["custom_order"] or "").split(",") if x))

    async def put_debt_plan(self, person, plan):
        if plan is None:
            await self._run([(SQL_PLAN_DEL, {"person": person})])
        else:
            await self._run([(SQL_PLAN_PUT, {"person": person, "strategy": plan.strategy, "extra": plan.extra_cents, "roll": plan.roll_freed_minimums, "order": ",".join(plan.order)})])


registry.register_store("goalsrc", PgGoals)
