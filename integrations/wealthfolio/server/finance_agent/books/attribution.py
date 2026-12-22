# SPDX-License-Identifier: MPL-2.0
"""Slice C, attribution of joint-account spending (docs/dev/eri-finance-settings.md section 3.4).

The operator's scope file declares a joint account and its holders (SPEC 917). This module adds what each holder CHOOSES for their OWN views:
«of the spending on that account I count P% (optionally per category) in my budgets». It is a private VIEW parameter, independent per person:
two holders may choose figures that do not add up to 100, the server never compares them and NEVER returns another holder's value. The agreed
split between the two (who owes whom) stays the SPEC 920 settlement, untouched.

Default (no row): an equal share among the holders, 100/n (50% for two), derived from the number of holders, never stored.
Resolution for a movement of account A, category C, on day D: the row of (person, A, C) valid on D, else the row of (person, A, all categories)
valid on D, else the default. Outflows and inflows are scaled alike (a refund nets the spend it reverses).
Maths: exact fractions, integer cents, half-even per movement; a month total is the sum of the rounded parts, so the lines and the total agree.
Dated rows, never edited in place: a change closes the previous row at the new day; a past month keeps the percentage it had."""
from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from ..native.store import StoreError
from ..plan.opsbase import Op, OpError, Prepared
from ..plan.types import PlanTx
from . import registry
from .ctx import BooksCtx
from .store_c import AttributionStore, Param, PgAttribution, frac  # noqa: F401  registers the store
from .util import need_rev, only, text

HUNDRED = Fraction(100)
MAX_AHEAD_DAYS = 366


def default_percent(holders: int) -> Fraction:
    return HUNDRED / max(1, holders)


def percent_on(rows: Sequence[Param], account_id: str, category: str, day: date, holders: int) -> Tuple[Fraction, str]:
    """(percent, source) with source `category` | `account` | `default`."""
    mine = [r for r in rows if r.account_id == account_id and r.covers(day)]
    for src, cat in (("category", category), ("account", "")):
        if src == "category" and not category:
            continue
        hit = next((r for r in mine if r.category.lower() == cat.lower()), None)
        if hit is not None:
            return hit.percent, src
    return default_percent(holders), "default"


def scale(cents: int, pct: Fraction) -> int:
    """The person's part of one movement: half-even to the cent, symmetric for outflows and inflows. Exact: a float never decides a cent."""
    return int(round(Fraction(cents) * pct / HUNDRED))


def apply(txs: Sequence[PlanTx], rows: Sequence[Param], joint: Mapping[str, int]) -> List[PlanTx]:
    """The same movements with `cents` scaled to the caller's part on the joint accounts they hold; every other movement untouched.
    Ids, dates, categories and descriptions never change."""
    if not joint:
        return list(txs)
    out: List[PlanTx] = []
    for t in txs:
        n = joint.get(t.account)
        if n is None or n < 2:
            out.append(t)
            continue
        pct, _ = percent_on(rows, t.account, t.category, t.day, n)
        out.append(t if pct == HUNDRED else replace(t, cents=scale(t.cents, pct)))
    return out


# ── the ops ─────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _percent(v: Any) -> Fraction:
    if isinstance(v, bool) or not isinstance(v, (str, int)):
        raise OpError("percent is a number from 0 to 100 written as text, for example \"60\" or \"33.3333\"")
    try:
        d = Decimal(str(v).strip())
    except InvalidOperation:
        raise OpError("percent is a number from 0 to 100 written as text, for example \"60\" or \"33.3333\"") from None
    if not d.is_finite() or d < 0 or d > 100 or d != d.quantize(Decimal("0.0001")):
        raise OpError("percent is from 0 to 100 with at most four decimals")
    return Fraction(d)


def _day(v: Any) -> Optional[date]:
    if v in (None, ""):
        return None
    try:
        return date.fromisoformat(str(v))
    except ValueError:
        raise OpError("valid_from is a day written YYYY-MM-DD") from None


def _v_set(a: Dict[str, Any]) -> Dict[str, Any]:
    only(a, ("account_id", "percent", "category", "valid_from"), "attribution_set")
    out: Dict[str, Any] = {"account_id": text(a.get("account_id"), 100, "account_id"), "percent": _percent_text(_percent(a.get("percent")))}
    out["category"] = text(a.get("category"), 60, "category", empty=True) if a.get("category") else ""
    d = _day(a.get("valid_from"))
    if d is not None:
        out["valid_from"] = d.isoformat()
    return out


def _percent_text(f: Fraction) -> str:
    return str((Decimal(f.numerator) / Decimal(f.denominator)).quantize(Decimal("0.0001")).normalize()) if f.denominator != 1 else str(f.numerator)


def _v_reset(a: Dict[str, Any]) -> Dict[str, Any]:
    only(a, ("account_id", "category", "valid_from"), "attribution_reset")
    out: Dict[str, Any] = {"account_id": text(a.get("account_id"), 100, "account_id"), "category": text(a.get("category"), 60, "category", empty=True) if a.get("category") else ""}
    d = _day(a.get("valid_from"))
    if d is not None:
        out["valid_from"] = d.isoformat()
    return out


def _canon(rows: Sequence[Param], category: str) -> str:
    """The casing the person first used for that category on this account: one key, never two rows that differ only by case."""
    return next((r.category for r in rows if r.category.lower() == category.lower()), category)


def _today(ctx: BooksCtx) -> date:
    if ctx.today is not None:
        return ctx.today
    from ..view import routes as R
    return R._A().oggi()


def _from(ctx: BooksCtx, a: Dict[str, Any]) -> date:
    today = _today(ctx)
    d = date.fromisoformat(a["valid_from"]) if a.get("valid_from") else today
    if d < today.replace(day=1):
        raise OpError("a change cannot reach back before the first day of this month: closed months keep the percentage they had")
    if d > today + timedelta(days=MAX_AHEAD_DAYS):
        raise OpError("a change can be scheduled one year ahead at most")
    return d


async def _holders(ctx: BooksCtx, person: str, account_id: str) -> int:
    """How many holders the joint account has, when the PERSON is one of them. Anything else is just as unknown (404 semantics)."""
    j = await ctx.joint(person)
    if account_id not in j:
        raise OpError("that account was not found among your joint accounts")
    return j[account_id]


def _show(p: Fraction) -> str:
    return f"{float(p):g}%"


async def _p_set(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Prepared:
    n = await _holders(ctx, person, a["account_id"])
    d = _from(ctx, a)
    st = await ctx.get("attribution")
    cur, src = percent_on(await st.rows(person, a["account_id"]), a["account_id"], a["category"], d, n)
    new = _percent(a["percent"])
    where = f" for «{a['category']}»" if a["category"] else ""
    if cur == new and src != "default":
        return Prepared(await st.rev(person, a["account_id"]), "That is already your percentage: nothing changes.")
    return Prepared(await st.rev(person, a["account_id"]), f"From {d.isoformat()} you count {_show(new)} of the spending on this joint account{where} "
                    f"in your own budgets (now {_show(cur)}). Only your views change: what the other holder counts, and what you owe each other, do not.")


async def _e_set(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> str:
    n = await _holders(ctx, person, a["account_id"])
    d = _from(ctx, a)
    st = await ctx.get("attribution")
    new = _percent(a["percent"])
    rows = await st.rows(person, a["account_id"])
    openr = next((r for r in rows if r.category.lower() == a["category"].lower() and r.valid_to is None), None)
    if openr is not None and openr.percent == new and openr.valid_from <= d:
        return "That is already your percentage: nothing changed."
    need_rev(a, await st.rev(person, a["account_id"]))
    try:
        await st.set(person, a["account_id"], _canon(rows, a["category"]), new, d)
    except StoreError as e:                                                 # a change that would start before the one it follows
        if "before" in str(e):
            raise OpError("a change cannot start before the one it follows: pick a later day") from None
        raise
    return "Your percentage is saved."


async def _p_reset(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> Prepared:
    n = await _holders(ctx, person, a["account_id"])
    d = _from(ctx, a)
    st = await ctx.get("attribution")
    if not any(r.category.lower() == a["category"].lower() and r.valid_to is None for r in await st.rows(person, a["account_id"])):
        return Prepared(await st.rev(person, a["account_id"]), "You are already on the default share: nothing changes.")
    return Prepared(await st.rev(person, a["account_id"]), f"From {d.isoformat()} go back to the default: an equal share among the {n} holders.")


async def _e_reset(ctx: BooksCtx, person: str, a: Dict[str, Any]) -> str:
    await _holders(ctx, person, a["account_id"])
    d = _from(ctx, a)
    st = await ctx.get("attribution")
    if not any(r.category.lower() == a["category"].lower() and r.valid_to is None for r in await st.rows(person, a["account_id"])):
        return "You are already on the default share: nothing changed."
    need_rev(a, await st.rev(person, a["account_id"]))
    await st.reset(person, a["account_id"], _canon(await st.rows(person, a["account_id"]), a["category"]), d)
    return "You are back on the default share."


for _op in (Op("attribution_set", _v_set, _p_set, _e_set), Op("attribution_reset", _v_reset, _p_reset, _e_reset)):
    registry.register_op(_op)


# ── the read ────────────────────────────────────────────────────────────────────────────────────────────────────────────

async def attribution_view(ctx: BooksCtx, person: str) -> Dict[str, Any]:
    """The caller's own joint accounts, their rows with history, and the value in force today. Never another holder's figures; the number of
    holders is a count, never their names."""
    j = await ctx.joint(person)
    st = await ctx.get("attribution")
    today = _today(ctx)
    names = {}
    try:
        nat = await ctx.get("native")
        names = {a.id: a.name for a in await nat.accounts(person)}
    except Exception:  # noqa: BLE001 - the names are a convenience (the wrapper has no native store)
        names = {}
    out = []
    for aid, n in sorted(j.items()):
        rows = await st.rows(person, aid)
        pct, src = percent_on(rows, aid, "", today, n)
        out.append({"account_id": aid, "name": names.get(aid, aid), "holders": n, "default_percent": float(default_percent(n)),
                    "now": {"percent": float(pct), "source": src},
                    "rows": [{"category": r.category or None, "percent": float(r.percent), "valid_from": r.valid_from.isoformat(),
                              "valid_to": r.valid_to.isoformat() if r.valid_to else None} for r in rows]})
    return {"accounts": out, "applies_to_budgets": ctx.attribution_in_budgets(),
            "basis": "This is YOUR share, for your own budgets only. Nobody else sees it, it does not change what you owe each other, and the "
                     "default is an equal share among the holders."}


async def apply_for(request: Any, person: str, txs: List[PlanTx]) -> List[PlanTx]:
    """The hook of the plan's budget reads (`view/plan_env_routes._txs`): the caller's part of their joint accounts, only while
    `FINANCE_BOOKS_ATTRIBUTION` is on. A store that is down leaves the numbers as they were (never a broken screen)."""
    from . import flags
    if not flags.attribution():
        return txs
    ctx = BooksCtx(request=request)
    try:
        joint = await ctx.joint(person)
        if not joint:
            return txs
        return apply(txs, await (await ctx.get("attribution")).rows(person), joint)
    except StoreError:
        return txs
