# SPDX-License-Identifier: MPL-2.0
"""The approved writes of the spendable amount (docs/dev/eri-finance-cashflow.md 3.2, A.1, A.2.1, slice CF5): `goal_contribution_set` (the standing amount a person puts
toward a goal, the term `G`) and `debt_terms_set` (a debt's minimum payment, the term `D`; or close it). Each is an `opsbase.Op`: `validate` (safe sentences), `prepare` (the
current revision and a preview that says nothing is moved), `execute` (idempotent; a moved revision is `StaleRequest`). They write the person's own numbers and never a
transaction, an account or a goal's target; ERI moves no money and a standing order is the person's to set up at the bank."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict

from . import registry, store_goal
from .opsbase import Ctx, Op, OpError, Prepared, StaleRequest
from .store_goal import DebtPlan, DebtTerm, KINDS

_ID = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")
_SID = re.compile(r"^[0-9a-f]{12}$")
_NUM = re.compile(r"^[0-9]{1,9}$")
MAX_CENTS = 100_000_000
DEBT_KINDS = ("loan", "mortgage", "card", "consumer", "other")


def _rev(*parts: Any) -> str:
    return hashlib.sha1(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _base(a: Dict[str, Any], allowed: tuple) -> Dict[str, Any]:
    extra = set(a) - set(allowed) - {"rev"}
    if extra:
        raise OpError("unknown fields: " + ", ".join(sorted(extra))[:100])
    return a


def _cents(v: Any, what: str, lo: int = 0) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= MAX_CENTS:
        raise OpError(f"{what} is a whole number of cents from {lo} to {MAX_CENTS}")
    return v


def _sid(v: Any) -> str:
    if v in (None, ""):
        return ""
    if not isinstance(v, str) or not _SID.match(v):
        raise OpError("the recurring item is its 12-character id")
    return v


def _money(c: int) -> str:
    return f"{c / 100:.2f}"


async def _audit(ctx: Ctx, person: str, action: str) -> None:
    await (await ctx.get("settings")).audit(ctx.actor, person, action)


# ── goal_contribution_set ──────────────────────────────────────────────────────────────────────────────────

def v_goal_contribution_set(a):
    a = _base(dict(a), ("goal", "amount_cents", "kind", "recurring_sid"))
    g = a.get("goal")
    if not isinstance(g, str) or not _ID.match(g):
        raise OpError("give the goal")
    kind = a.get("kind", "per_month")
    if kind not in KINDS:
        raise OpError("kind is per_payday or per_month")
    return {"goal": g, "amount_cents": _cents(a.get("amount_cents"), "amount_cents"), "kind": kind, "recurring_sid": _sid(a.get("recurring_sid"))}


async def _goal(ctx: Ctx, person: str, goal_id: str):
    g = await (await ctx.get("goalsrc")).goal(person, goal_id)
    if g is None:
        raise OpError("that goal is not one of yours")
    return g


async def p_goal_contribution_set(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    g = await _goal(ctx, person, a["goal"])
    rev = _rev(g.goal_id, g.contribution_cents, g.kind, g.recurring_sid)
    if a["amount_cents"] == 0:
        return Prepared(rev, f"Remove the standing contribution of «{g.name}»: it no longer reduces what is available until payday. Nothing is moved and the goal itself is untouched.")
    when = "each payday" if a["kind"] == "per_payday" else "each month"
    link = " It is the same payment as the recurring item you named, so it counts once, as a goal contribution." if a["recurring_sid"] else ""
    return Prepared(rev, f"Put {_money(a['amount_cents'])} toward «{g.name}» {when}: that amount is held back from what is available until payday and from the month.{link} "
                    "ERI moves no money: a standing order is yours to set up at the bank.")


async def e_goal_contribution_set(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    st = await ctx.get("goalsrc")
    g = await _goal(ctx, person, a["goal"])
    if a.get("rev") and a["rev"] != _rev(g.goal_id, g.contribution_cents, g.kind, g.recurring_sid):
        raise StaleRequest("the goal's contribution changed")
    same = g.contribution_cents == 0 if a["amount_cents"] == 0 else (g.contribution_cents, g.kind, g.recurring_sid) == (a["amount_cents"], a["kind"], a["recurring_sid"])
    if same:
        return "It was already like that."
    await st.set_contribution(person, a["goal"], a["amount_cents"], a["kind"], a["recurring_sid"])
    await _audit(ctx, person, "goal_contribution_set" if a["amount_cents"] else "goal_contribution_clear")
    return "Done: the contribution is set." if a["amount_cents"] else "Done: the contribution is removed."


# ── debt_terms_set ───────────────────────────────────────────────────────────────────────────────────────────

def _label(v: Any) -> str:
    if not isinstance(v, str):
        raise OpError("give the debt a short name")
    t = " ".join("".join(c for c in v if c.isprintable()).split())
    if not 1 <= len(t) <= 60:
        raise OpError("the name is 1 to 60 characters")
    return t


def v_debt_terms_set(a):
    a = _base(dict(a), ("action", "id", "label", "kind", "apr_bp", "min_payment_cents", "due_day", "balance_cents", "recurring_sid"))
    action = a.get("action", "set")
    if action not in ("set", "close"):
        raise OpError("action is set or close")
    did = a.get("id")
    if did is not None and (not isinstance(did, str) or not _NUM.match(did)):
        raise OpError("id is the number of a debt you entered")
    if action == "close":
        if not did:
            raise OpError("say which debt to close")
        return {"action": "close", "id": did}
    kind = a.get("kind", "other")
    if kind not in DEBT_KINDS:
        raise OpError("kind is one of " + ", ".join(DEBT_KINDS))
    apr = a.get("apr_bp", 0)
    if isinstance(apr, bool) or not isinstance(apr, int) or not 0 <= apr <= 100_000:
        raise OpError("apr_bp is a whole number of basis points from 0 to 100000")
    due = a.get("due_day")
    if due is not None and (isinstance(due, bool) or not isinstance(due, int) or not 1 <= due <= 31):
        raise OpError("due_day is 1 to 31")
    bal = a.get("balance_cents")
    return {"action": "set", "id": did or "", "label": _label(a.get("label")), "kind": kind, "apr_bp": apr, "min_payment_cents": _cents(a.get("min_payment_cents"), "min_payment_cents"),
            "due_day": due, "balance_cents": None if bal is None else _cents(bal, "balance_cents"), "recurring_sid": _sid(a.get("recurring_sid"))}


async def _debt(ctx: Ctx, person: str, did: str) -> DebtTerm:
    d = next((x for x in await (await ctx.get("goalsrc")).debts(person) if x.id == did and x.source == "manual"), None)
    if d is None:
        raise OpError("that is not a debt you entered")
    return d


async def p_debt_terms_set(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    cur = await _debt(ctx, person, a["id"]) if a["id"] else None
    rev = _rev(a["id"], None if cur is None else (cur.label, cur.min_payment_cents, cur.due_day, cur.recurring_sid))
    if a["action"] == "close":
        return Prepared(rev, f"Close «{cur.label}»: its minimum payment no longer reduces what is available until payday. Nothing is moved.")
    link = " It is the same payment as the recurring item you named, so it counts once, as a debt minimum." if a["recurring_sid"] else ""
    return Prepared(rev, f"{'Change' if cur else 'Add'} «{a['label']}»: a minimum of {_money(a['min_payment_cents'])} a month"
                    f"{'' if a['due_day'] is None else ' on day ' + str(a['due_day'])} is held back from what is available until payday and from the month.{link} ERI pays nothing.")


async def e_debt_terms_set(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    st = await ctx.get("goalsrc")
    cur = await _debt(ctx, person, a["id"]) if a["id"] else None
    if a.get("rev") and a["rev"] != _rev(a["id"], None if cur is None else (cur.label, cur.min_payment_cents, cur.due_day, cur.recurring_sid)):
        raise StaleRequest("the debt changed")
    if a["action"] == "close":
        await st.close_debt(person, a["id"])
        await _audit(ctx, person, "debt_terms_close")
        return "Done: the debt is closed."
    new = DebtTerm(a["id"], a["label"], a["min_payment_cents"], a["kind"], a["apr_bp"], a["due_day"], a["balance_cents"], "", a["recurring_sid"])
    if cur is not None and (cur.label, cur.kind, cur.apr_bp, cur.min_payment_cents, cur.due_day, cur.balance_cents, cur.recurring_sid) == \
            (new.label, new.kind, new.apr_bp, new.min_payment_cents, new.due_day, new.balance_cents, new.recurring_sid):
        return "It was already like that."
    await st.put_debt(person, new)
    await _audit(ctx, person, "debt_terms_set")
    return "Done: the debt is saved."


# ── debt_plan_set (CF13, A.2.2) ────────────────────────────────────────────────────────────────────────────

STRATEGIES = ("snowball", "avalanche", "custom")


def v_debt_plan_set(a):
    a = _base(dict(a), ("action", "strategy", "extra_cents", "roll_freed_minimums", "order"))
    action = a.get("action", "set")
    if action not in ("set", "clear"):
        raise OpError("action is set or clear")
    if action == "clear":
        return {"action": "clear"}
    strategy = a.get("strategy", "avalanche")
    if strategy not in STRATEGIES:
        raise OpError("strategy is snowball, avalanche or custom")
    roll = a.get("roll_freed_minimums", True)
    if not isinstance(roll, bool):
        raise OpError("roll_freed_minimums is true or false")
    order = a.get("order", [])
    if strategy == "custom":
        if not isinstance(order, list) or len(order) > 50 or len(set(order)) != len(order) or any(not isinstance(o, str) or not _ID.match(o) for o in order):
            raise OpError("order is a list of distinct debt ids")
    elif order not in ([], None):
        raise OpError("order is only for the custom strategy")
    return {"action": "set", "strategy": strategy, "extra_cents": _cents(a.get("extra_cents", 0), "extra_cents"), "roll_freed_minimums": roll, "order": list(order or [])}


def _plan_rev(cur: Any) -> str:
    return _rev(None if cur is None else (cur.strategy, cur.extra_cents, cur.roll_freed_minimums, list(cur.order)))


async def p_debt_plan_set(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    cur = await (await ctx.get("goalsrc")).debt_plan(person)
    if a["action"] == "clear":
        return Prepared(_plan_rev(cur), "Forget the saved debt payoff plan. Your debts and their minimums are untouched. Nothing is moved.")
    extra = f"an extra {_money(a['extra_cents'])} a month" if a["extra_cents"] else "no extra payment"
    return Prepared(_plan_rev(cur), f"Save the debt payoff plan: {a['strategy']}, {extra}"
                    f"{'' if a['roll_freed_minimums'] else ', freed minimums not rolled'}. It changes no number of the spendable amount: only the minimums are held back there. "
                    "ERI pays nothing: to pay more, set a standing payment at your bank and enter it as a goal contribution.")


async def e_debt_plan_set(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    st = await ctx.get("goalsrc")
    cur = await st.debt_plan(person)
    if a.get("rev") and a["rev"] != _plan_rev(cur):
        raise StaleRequest("the saved plan changed")
    if a["action"] == "clear":
        if cur is None:
            return "It was already like that."
        await st.put_debt_plan(person, None)
        await _audit(ctx, person, "debt_plan_clear")
        return "Done: the plan is forgotten."
    new = DebtPlan(a["strategy"], a["extra_cents"], a["roll_freed_minimums"], tuple(a["order"]))
    if cur == new:
        return "It was already like that."
    await st.put_debt_plan(person, new)
    await _audit(ctx, person, "debt_plan_set")
    return "Done: the plan is saved."


for _op in (Op("goal_contribution_set", v_goal_contribution_set, p_goal_contribution_set, e_goal_contribution_set),
            Op("debt_terms_set", v_debt_terms_set, p_debt_terms_set, e_debt_terms_set),
            Op("debt_plan_set", v_debt_plan_set, p_debt_plan_set, e_debt_plan_set)):
    registry.register_op(_op)
