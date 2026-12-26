# SPDX-License-Identifier: MPL-2.0
"""The approved writes of the activity ledger (docs/dev/eri-finance-cashflow.md 23, CF14b): `activity_create`, `activity_category_set`, `activity_assign`, `activity_unassign`,
`activity_rule_set`, `activity_rule_clear`, `activity_tax_set`. Each is an `opsbase.Op` (validate / prepare with the current revision and a safe preview / idempotent execute; a moved
revision is `StaleRequest`) and goes through the same card flow as every plan write. They write the activity's own overlay tables and never a transaction, an account or a number of
the personal spendable amount. An assignment rule is the condition tree of the rule engine (`plan/rules.py`), validated by it. Previews name things and carry no id."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, Optional

from . import registry, rules as RULES, store_activity  # noqa: F401  (registers the `activity` store)
from .opsbase import Ctx, Op, OpError, Prepared, StaleRequest
from .store_activity import ActRule, CATEGORY_KINDS, KINDS, TAX_METHODS, TaxRule
from .types import to_plan_txs

_KEY = re.compile(r"^[A-Za-z0-9_.\-]{1,40}$")
_TX = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")
HISTORY_DAYS = 400
MAX_ACTIVITIES = 20
MAX_CATEGORIES = 40
MAX_RULES = 30
LABEL_WORDS = {"rental": "a let property", "self_employed": "a freelance activity", "other": "an activity"}
KIND_WORDS = {"income": "income", "cost": "a cost", "tax_reserve": "money set aside for tax", "capital": "a capital outlay (not a cost of the month)"}


def _rev(*parts: Any) -> str:
    return hashlib.sha1(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _base(a: Dict[str, Any], allowed: tuple) -> Dict[str, Any]:
    extra = set(a) - set(allowed) - {"rev"}
    if extra:
        raise OpError("unknown fields: " + ", ".join(sorted(extra))[:100])
    return a


def _int(a: Dict[str, Any], key: str, lo: int, hi: int, what: str) -> int:
    v = a.get(key)
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise OpError(f"{what} is a whole number from {lo} to {hi}")
    return v


def _activity(a: Dict[str, Any]) -> int:
    return _int(a, "activity", 1, 2**62, "activity")


def _key(a: Dict[str, Any], name: str = "key", empty: bool = False) -> str:
    v = a.get(name, "" if empty else None)
    if v == "" and empty:
        return ""
    if not isinstance(v, str) or not _KEY.match(v):
        raise OpError(f"{name} is a short name: letters, digits, dash, underscore, dot")
    return v


async def _audit(ctx: Ctx, person: str, action: str) -> None:
    await (await ctx.get("settings")).audit(ctx.actor, person, action)


async def _book(ctx: Ctx, person: str, activity: int):
    store = await ctx.get("activity")
    book = await store.book(person, activity)
    if book is None:
        raise OpError("that activity is not one of yours")
    return store, book


def _name(book) -> str:
    return book.activity.label or "this activity"


# ── create ──────────────────────────────────────────────────────────────────

def v_create(a):
    a = _base(dict(a), ("label", "kind"))
    label = a.get("label")
    if not isinstance(label, str) or not 1 <= len(label.strip()) <= 80:
        raise OpError("label is 1 to 80 characters")
    kind = a.get("kind", "other")
    if kind not in KINDS:
        raise OpError("kind is one of " + ", ".join(KINDS))
    return {"label": label.strip(), "kind": kind}


async def _same(ctx: Ctx, person: str, label: str) -> list:
    return [x for x in await (await ctx.get("activity")).activities(person) if x.state == "active" and x.label.casefold() == label.casefold()]


async def p_create(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    have = await (await ctx.get("activity")).activities(person)
    if len(have) >= MAX_ACTIVITIES:
        raise OpError(f"at most {MAX_ACTIVITIES} activities")
    rev = _rev([x.id for x in have])
    return Prepared(rev, f"Start the books of {LABEL_WORDS[a['kind']]} called {a['label']}: its own income, costs and tax reserve, kept apart from your spendable cash. "
                         "Nothing is moved and no number you see changes until you give it an account or assign movements.")


async def e_create(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    store = await ctx.get("activity")
    if await _same(ctx, person, a["label"]):
        return "It was already like that."
    have = await store.activities(person)
    if a.get("rev") and a["rev"] != _rev([x.id for x in have]):
        raise StaleRequest("your activities changed")
    if len(have) >= MAX_ACTIVITIES:
        raise OpError(f"at most {MAX_ACTIVITIES} activities")
    await store.create(person, a["label"], a["kind"])
    await _audit(ctx, person, "activity_create")
    return "Done: the activity is created."


# ── categories ──────────────────────────────────────────────────────────────

def v_category(a):
    a = _base(dict(a), ("activity", "key", "kind"))
    kind = a.get("kind")
    if kind not in CATEGORY_KINDS:
        raise OpError("kind is one of " + ", ".join(CATEGORY_KINDS))
    return {"activity": _activity(a), "key": _key(a), "kind": kind}


async def p_category(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    _, book = await _book(ctx, person, a["activity"])
    if a["key"] not in book.categories and len(book.categories) >= MAX_CATEGORIES:
        raise OpError(f"at most {MAX_CATEGORIES} categories per activity")
    cur = book.categories.get(a["key"])
    rev = _rev(a["activity"], a["key"], cur)
    was = f" (it was {KIND_WORDS[cur]})" if cur and cur != a["kind"] else ""
    return Prepared(rev, f"In {_name(book)}, the category {a['key']} counts as {KIND_WORDS[a['kind']]}{was}. Only this activity's own books change; your spendable cash does not.")


async def e_category(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    store, book = await _book(ctx, person, a["activity"])
    cur = book.categories.get(a["key"])
    if a.get("rev") and a["rev"] != _rev(a["activity"], a["key"], cur):
        raise StaleRequest("the category changed")
    if cur == a["kind"]:
        return "It was already like that."
    if cur is None and len(book.categories) >= MAX_CATEGORIES:
        raise OpError(f"at most {MAX_CATEGORIES} categories per activity")
    await store.set_category(person, a["activity"], a["key"], a["kind"])
    await _audit(ctx, person, "activity_category_set")
    return "Done: the category is set."


# ── assign by hand, and undo ────────────────────────────────────────────────

def v_assign(a):
    a = _base(dict(a), ("activity", "tx", "category_key"))
    tx = a.get("tx")
    if not isinstance(tx, str) or not _TX.match(tx):
        raise OpError("give the movement")
    return {"activity": _activity(a), "tx": tx, "category_key": _key(a, "category_key", empty=True)}


async def _movement(ctx: Ctx, person: str, ref: str):
    rows = to_plan_txs(await ctx.txs(person, HISTORY_DAYS))
    t = next((x for x in rows if x.id == ref), None)
    if t is None:
        raise OpError("that movement is not one of yours (the last 400 days)")
    return t


async def _from(ctx: Ctx, person: str, ref: str) -> Optional[str]:
    store = await ctx.get("activity")
    got = await store.assignment_of(person, ref)
    if got is None:
        return None
    other = await store.book(person, got[0])
    return other.activity.label if other else None


async def p_assign(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    _, book = await _book(ctx, person, a["activity"])
    t = await _movement(ctx, person, a["tx"])
    if t.tipo == "trasferimento":
        raise OpError("a transfer between your own accounts is never income or a cost of an activity")
    if a["category_key"] and a["category_key"] not in book.categories:
        raise OpError("that category does not exist in this activity: create it first")
    store = await ctx.get("activity")
    cur = await store.assignment_of(person, a["tx"])
    rev = _rev(a["tx"], cur)
    moved = ""
    if cur and cur[0] != a["activity"]:
        old = await _from(ctx, person, a["tx"])
        moved = f" It moves from {old}." if old else " It moves from another of your activities."
    cat = f" as {a['category_key']}" if a["category_key"] else ""
    return Prepared(rev, f"Put this movement of {abs(t.cents) / 100:.2f} on {t.day.isoformat()} in the books of {_name(book)}{cat}.{moved} "
                         "The movement itself is untouched and your spendable cash does not change; you can take it out again.")


async def e_assign(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    store, book = await _book(ctx, person, a["activity"])
    await _movement(ctx, person, a["tx"])
    if a["category_key"] and a["category_key"] not in book.categories:
        raise OpError("that category does not exist in this activity: create it first")
    cur = await store.assignment_of(person, a["tx"])
    if a.get("rev") and a["rev"] != _rev(a["tx"], cur):
        raise StaleRequest("the movement was assigned meanwhile")
    if cur == (a["activity"], a["category_key"]):
        return "It was already like that."
    await store.assign(person, a["activity"], a["tx"], a["category_key"])
    await _audit(ctx, person, "activity_assign")
    return "Done: the movement is in this activity's books."


def v_unassign(a):
    a = _base(dict(a), ("tx",))
    tx = a.get("tx")
    if not isinstance(tx, str) or not _TX.match(tx):
        raise OpError("give the movement")
    return {"tx": tx}


async def p_unassign(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    store = await ctx.get("activity")
    cur = await store.assignment_of(person, a["tx"])
    if cur is None:
        raise OpError("that movement was not assigned by you to an activity")
    old = await _from(ctx, person, a["tx"])
    return Prepared(_rev(a["tx"], cur), f"Take this movement out of the books of {old or 'its activity'}. It goes back to what the account it sits on says: another of your "
                                        "activities' rules may still claim it. Nothing else changes.")


async def e_unassign(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    store = await ctx.get("activity")
    cur = await store.assignment_of(person, a["tx"])
    if a.get("rev") and a["rev"] != _rev(a["tx"], cur):
        raise StaleRequest("the assignment changed")
    if cur is None:
        return "It was already like that."
    await store.unassign(person, a["tx"])
    await _audit(ctx, person, "activity_unassign")
    return "Done: the movement is out of the activity's books."


# ── assignment rules ────────────────────────────────────────────────────────

def v_rule_set(a):
    a = _base(dict(a), ("activity", "category_key", "conditions", "priority"))
    try:
        cond = RULES.validate(a.get("conditions"))
    except RULES.RuleError as e:
        raise OpError(str(e)) from None
    prio = _int(a, "priority", 1, 1000, "priority") if "priority" in a else 100
    return {"activity": _activity(a), "category_key": _key(a, "category_key", empty=True), "conditions": cond, "priority": prio}


def _dry(book, txs, cond, key) -> int:
    rule = RULES.Rule(0, "", key, cond)
    return sum(1 for t in txs if not t.pending and t.tipo != "trasferimento" and t.id not in book.assigned and t.id not in book.elsewhere and RULES.matches(rule, t))


async def p_rule_set(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    _, book = await _book(ctx, person, a["activity"])
    if a["category_key"] and a["category_key"] not in book.categories:
        raise OpError("that category does not exist in this activity: create it first")
    if len(book.rules) >= MAX_RULES and not any(r.conditions == a["conditions"] and r.category_key == a["category_key"] for r in book.rules):
        raise OpError(f"at most {MAX_RULES} rules per activity")
    n = _dry(book, to_plan_txs(await ctx.txs(person, HISTORY_DAYS)), a["conditions"], a["category_key"])
    rev = _rev(a["activity"], [(r.id, r.category_key, r.conditions, r.priority) for r in book.rules])
    cat = f" as {a['category_key']}" if a["category_key"] else ""
    return Prepared(rev, f"From now on, every movement that matches this rule goes in the books of {_name(book)}{cat}. In the last 400 days {n} movement(s) match. "
                         "A movement you assigned by hand keeps its assignment. The movements themselves are untouched and your spendable cash does not change.")


async def e_rule_set(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    store, book = await _book(ctx, person, a["activity"])
    if a["category_key"] and a["category_key"] not in book.categories:
        raise OpError("that category does not exist in this activity: create it first")
    if any(r.conditions == a["conditions"] and r.category_key == a["category_key"] for r in book.rules):
        return "It was already like that."
    if a.get("rev") and a["rev"] != _rev(a["activity"], [(r.id, r.category_key, r.conditions, r.priority) for r in book.rules]):
        raise StaleRequest("the rules of this activity changed")
    if len(book.rules) >= MAX_RULES:
        raise OpError(f"at most {MAX_RULES} rules per activity")
    await store.add_rule(person, a["activity"], a["category_key"], a["conditions"], a["priority"])
    await _audit(ctx, person, "activity_rule_set")
    return "Done: the rule is saved."


def v_rule_clear(a):
    a = _base(dict(a), ("activity", "rule"))
    return {"activity": _activity(a), "rule": _int(a, "rule", 1, 2**62, "rule")}


async def p_rule_clear(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    _, book = await _book(ctx, person, a["activity"])
    r = next((x for x in book.rules if x.id == a["rule"]), None)
    if r is None:
        raise OpError("that rule is not one of this activity's")
    n = _dry(book, to_plan_txs(await ctx.txs(person, HISTORY_DAYS)), r.conditions, r.category_key)
    return Prepared(_rev(a["activity"], r.id, r.conditions, r.category_key), f"Delete this rule of {_name(book)}: {n} movement(s) of the last 400 days leave its books (unless you "
                                                                           "assigned them by hand). Nothing else changes.")


async def e_rule_clear(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    store, book = await _book(ctx, person, a["activity"])
    r = next((x for x in book.rules if x.id == a["rule"]), None)
    if r is None:
        return "It was already like that."
    if a.get("rev") and a["rev"] != _rev(a["activity"], r.id, r.conditions, r.category_key):
        raise StaleRequest("the rule changed")
    await store.delete_rule(person, a["activity"], a["rule"])
    await _audit(ctx, person, "activity_rule_clear")
    return "Done: the rule is deleted."


# ── the interim tax reserve ─────────────────────────────────────────────────

def v_tax(a):
    a = _base(dict(a), ("activity", "method", "rate_bp", "amount_cents"))
    method = a.get("method")
    if method not in TAX_METHODS:
        raise OpError("method is one of " + ", ".join(TAX_METHODS))
    rate = _int(a, "rate_bp", 0, 10000, "rate_bp") if "rate_bp" in a else 0
    amount = _int(a, "amount_cents", 0, 100_000_000, "amount_cents") if "amount_cents" in a else 0
    if rate and method != "percent_of_net":
        raise OpError("rate_bp goes with percent_of_net only")
    if amount and method != "fixed_per_period":
        raise OpError("amount_cents goes with fixed_per_period only")
    if method == "percent_of_net" and not rate:
        raise OpError("give rate_bp, 1 to 10000 (basis points: 1550 is 15.5%)")
    if method == "fixed_per_period" and not amount:
        raise OpError("give amount_cents, the amount set aside for each month with activity")
    return {"activity": _activity(a), "method": method, "rate_bp": rate, "amount_cents": amount}


def _rule(a: Dict[str, Any]) -> TaxRule:
    return TaxRule(a["method"], a["rate_bp"], a["amount_cents"])


def _tuple(t: TaxRule) -> tuple:
    return (t.method, t.rate_bp, t.amount_cents)


async def p_tax(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    _, book = await _book(ctx, person, a["activity"])
    what = {"none": "No tax reserve is set aside.",
            "percent_of_net": f"Each month's positive net is multiplied by {a['rate_bp'] / 100:g}% to show what to set aside.",
            "fixed_per_period": f"{a['amount_cents'] / 100:.2f} is shown as set aside for each month with activity.",
            "computed": "The tax module will compute it; until it exists no figure is shown."}[a["method"]]
    return Prepared(_rev(a["activity"], _tuple(book.tax)), f"The tax reserve of {_name(book)}: {what} It is a stop-gap you set, not a tax calculation, and it never reduces your "
                                                           "spendable cash. ERI moves no money.")


async def e_tax(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    store, book = await _book(ctx, person, a["activity"])
    if a.get("rev") and a["rev"] != _rev(a["activity"], _tuple(book.tax)):
        raise StaleRequest("the tax reserve changed")
    if _tuple(book.tax) == _tuple(_rule(a)):
        return "It was already like that."
    await store.set_tax_rule(person, a["activity"], _rule(a))
    await _audit(ctx, person, f"activity_tax_set:{a['method']}")
    return "Done: the tax reserve is set."


for _op in (Op("activity_create", v_create, p_create, e_create), Op("activity_category_set", v_category, p_category, e_category), Op("activity_assign", v_assign, p_assign, e_assign),
            Op("activity_unassign", v_unassign, p_unassign, e_unassign), Op("activity_rule_set", v_rule_set, p_rule_set, e_rule_set), Op("activity_rule_clear", v_rule_clear, p_rule_clear, e_rule_clear),
            Op("activity_tax_set", v_tax, p_tax, e_tax)):
    registry.register_op(_op)
