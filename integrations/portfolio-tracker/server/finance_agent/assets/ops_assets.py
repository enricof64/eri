# SPDX-License-Identifier: MPL-2.0
"""The approved writes of the assets layer (SPEC 922.8), on the same `Op` shape as the plan layer (`plan/opsbase.py`): `prepare`
validates, reads the revision of what the write touches and returns a safe preview; `execute` re-reads it and raises `StaleRequest` when
it moved. Every op is idempotent. An agent write is a card (brain-assist); a screen's direct edit calls the same `execute`.

Previews carry a category and the figures the person must approve, never a name (names of art or jewellery do not travel).
The assets store is `ctx.get('assets')`; loans and movements come from loaders the route puts on the context
(`ctx.loans_loader(person)`, `ctx.joint_loader(person)`), so the tests inject them and nothing here reads a network."""
from __future__ import annotations

import os
from datetime import date, timedelta
from typing import Any, Awaitable, Callable, Dict, List, Optional

from ..native.store import StoreError
from ..plan.opsbase import Ctx, Op, OpError, Prepared, StaleRequest
from ..plan.types import to_plan_txs
from . import calc, model as M
from .service import LoanInfo

MAX_BATCH = 25


def _wrap(fn):
    async def run(*a, **k):
        try:
            return await fn(*a, **k)
        except ValueError as e:
            raise OpError(str(e)[:200]) from None
        except StoreError as e:
            raise OpError(str(e)[:200]) from None
    return run


def _val(fn):
    def run(a):
        try:
            return fn(a)
        except ValueError as e:
            raise OpError(str(e)[:200]) from None
    return run


def _only(a: Dict[str, Any], allowed: set, required: set = frozenset()) -> Dict[str, Any]:
    extra = set(a) - allowed - {"rev"}
    if extra:
        raise OpError("unknown field(s): " + ", ".join(sorted(extra))[:80])
    missing = [k for k in required if a.get(k) in (None, "")]
    if missing:
        raise OpError(f"{missing[0]} is required")
    return dict(a)


async def _store(ctx: Ctx):
    return await ctx.get("assets")


async def _rec(ctx: Ctx, person: str, asset_id: str) -> M.AssetRec:
    s = await _store(ctx)
    r = await s.asset(person, str(asset_id)) or await s.by_provider(person, "wealthfolio", str(asset_id))
    if r is None:
        raise OpError("finance.asset_not_found")           # also for somebody else's asset: existence is never revealed
    return r


async def loans_of(ctx: Ctx, person: str) -> Dict[str, LoanInfo]:
    f: Optional[Callable[[str], Awaitable[Dict[str, LoanInfo]]]] = getattr(ctx, "loans_loader", None)
    return await f(person) if f else {}


async def joint_accounts(ctx: Ctx, person: str) -> set:
    f = getattr(ctx, "joint_loader", None)
    return set(await f(person)) if f else set()


def today(ctx: Ctx) -> date:
    f = getattr(ctx, "today", None)
    return f() if f else date.today()


def _not_stake(rec: M.AssetRec) -> None:
    """SPEC 926: a stake's movements are dividends, contributions and the like (`stake_link_transaction`); the rental cost kinds and rules are not for it."""
    if rec.category == M.STAKE_CATEGORY:
        raise ValueError("a stake takes its movements with the stake operations")


OWN_USE = ("residence_primary", "residence_secondary", "garage")


def _use_check(rec: M.AssetRec, kind: Optional[str]) -> None:
    """A property declared for the owner's own use takes only what belongs to the property: condominium (ordinary and extraordinary) and works, plus the loan.
    Bills, insurance and the furniture are the owner's own costs. A let property, or one with no declared use, takes every kind (what was linked before is untouched)."""
    if rec.category == "real_estate" and rec.subtype in OWN_USE and kind in calc.COST_KINDS and kind not in calc.RESIDENCE_COSTS + calc.FINANCING:
        raise ValueError(f"{kind} is not a cost of a property for your own use: condominium and works only")


async def _check_rev(ctx: Ctx, person: str, rec: M.AssetRec, a: Dict[str, Any]) -> None:
    if a.get("rev") and a["rev"] != await (await _store(ctx)).rev(person, rec.id):
        raise StaleRequest("the asset changed since the request")


async def _prep(ctx: Ctx, person: str, rec: Optional[M.AssetRec], preview: str) -> Prepared:
    return Prepared(rev=await (await _store(ctx)).rev(person, rec.id) if rec else "new", preview=preview)


# ── asset_create / asset_update / asset_delete ──────────────────────────────

CREATE_KEYS = {"name", "category", "currency", "subtype", "owners", "scope", "value", "value_date", "purchase", "rental", "attributes",
               "review_interval_days", "notes", "provider_asset_id", "status", "acquired_on"}


def _fields(a: Dict[str, Any], person: str, base: Optional[M.AssetRec] = None) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    if "name" in a:
        out["name"] = M.text(a["name"], "name", 120)
    if "category" in a:
        if a["category"] not in M.allowed_categories():
            raise ValueError("category: " + " | ".join(M.CATEGORIES))
        if a["category"] == M.STAKE_CATEGORY or (base is not None and base.category == M.STAKE_CATEGORY):
            raise ValueError("a stake is created and changed with the stake operations (SPEC 926)")
        out["category"] = a["category"]
    if "subtype" in a:
        if a["subtype"] not in (None, "") and a["subtype"] not in M.SUBTYPES:
            raise ValueError("subtype: " + " | ".join(M.SUBTYPES))
        out["subtype"] = a["subtype"] or None
    if "status" in a:
        if a["status"] not in M.STATUSES:
            raise ValueError("status: " + " | ".join(M.STATUSES))
        out["status"] = a["status"]
    if "purchase" in a:
        out["purchase"] = M.clean_purchase(a["purchase"]) or None
    if "rental" in a:
        out["rental"] = M.clean_rental(a["rental"]) if a["rental"] else None
    if "attributes" in a:
        out["attributes"] = M.clean_attributes(a["attributes"])
    if "review_interval_days" in a:
        n = int(a["review_interval_days"])
        if not 1 <= n <= 3660:
            raise ValueError("review_interval_days is between 1 and 3660")
        out["review_interval_days"] = n
    if "notes" in a:
        out["notes"] = M.text(a["notes"], "notes", 2000, required=False)
    if "acquired_on" in a:
        out["acquired_on"] = M.day(a["acquired_on"], "acquired_on")
    if "owners" in a:
        out["owners"] = M.clean_owners(a["owners"], person)
    sub = out.get("subtype", base.subtype if base else None)
    pur = out["purchase"] if "purchase" in out else (base.purchase if base else None)
    if any(x.get("kind") == "furniture" for x in (pur or {}).get("lines", [])) and sub != "rental" and person != "_":
        raise ValueError("furniture and fit-out is a cost of a let property only")
    if (out.get("attributes") or {}).get("appurtenance_of") and (out.get("attributes") or {}).get("appurtenance_of") == (base.id if base else None):
        raise ValueError("a property cannot be its own appurtenance")
    if out.get("rental") and sub != "rental":
        raise ValueError("the rental block needs subtype=rental")
    if sub == "rental" and (out.get("category", base.category if base else "real_estate")) != "real_estate":
        raise ValueError("only real estate can be a rental")
    if out.get("subtype") and (out.get("category", base.category if base else "real_estate")) != "real_estate":
        raise ValueError("subtype is for real estate")
    return out


def _v_create(a: Dict[str, Any]) -> Dict[str, Any]:
    a = _only(a, CREATE_KEYS, {"name", "category", "currency"})
    _fields(a, "_")                                   # validation only (the owners default is applied again with the caller)
    M.currency(a["currency"])
    if a.get("scope") and not (a["scope"].startswith("person:") or a["scope"].startswith("joint:")):
        raise OpError("scope is person:<name> or joint:<group>")
    if a.get("value") not in (None, ""):
        M.money(a["value"], "value")
    M.day(a.get("value_date"), "value_date")
    return a


@_wrap
async def _p_create(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    f = _fields(a, person)
    pv = await _prep(ctx, person, None, f"Add a {f['category'].replace('_', ' ')}" + (f" with a first value of {M.money(a['value'], 'value')} {M.currency(a['currency'])}" if a.get("value") not in (None, "") else "") + ".")
    return Prepared(rev="new:" + M.new_id(), preview=pv.preview)          # the id the asset WILL have is frozen on the card: a replay finds it and adds nothing


@_wrap
async def _x_create(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    s = await _store(ctx)
    f = _fields(a, person)
    owners = f.pop("owners", None) or M.clean_owners(None, person)
    if person not in {o.person for o in owners}:
        raise ValueError("you must be one of the owners")
    scope = a.get("scope") or ("person:" + person if len(owners) == 1 else "joint:" + "+".join(sorted(o.person for o in owners)))
    if scope.startswith("joint:") and len(owners) < 2:
        raise ValueError("a joint asset has at least two owners")
    rid = str(a.get("rev") or "")
    new_id = rid[4:] if rid.startswith("new:") and M.ID.match(rid[4:]) else M.new_id()
    if await s.asset(person, new_id) is not None:
        return "That asset was already added."                          # idempotent: the same frozen card twice changes nothing
    pid = str(a.get("provider_asset_id") or "").strip() or None
    if pid:
        got = await s.by_provider(person, "wealthfolio", pid)
        if got is not None:
            return "That asset already has its ERI details."          # idempotent: the same call twice changes nothing
    rec = M.AssetRec(id=new_id, scope=scope, person=person, name=f["name"], category=f["category"], currency=M.currency(a["currency"]),
                     owners=owners, provider="wealthfolio" if pid else None, provider_asset_id=pid,
                     **{k: v for k, v in f.items() if k not in ("name", "category")})
    await s.save_asset(person, rec)
    if a.get("value") not in (None, ""):
        await s.add_valuation(person, M.Valuation(rec.id, M.day(a.get("value_date"), "value_date") or today(ctx), M.money(a["value"], "value"),
                                                  rec.currency, "manual", "declared", True))
    return "Asset added."


# update
UPDATE_KEYS = (CREATE_KEYS - {"currency", "value", "value_date", "scope", "provider_asset_id"}) | {"asset"}


def _v_update(a: Dict[str, Any]) -> Dict[str, Any]:
    a = _only(a, UPDATE_KEYS, {"asset"})
    _fields({k: v for k, v in a.items() if k != "asset"}, "_")
    return a


@_wrap
async def _p_update(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    rec = await _rec(ctx, person, a["asset"])
    f = _fields({k: v for k, v in a.items() if k not in ("asset", "rev")}, person, rec)
    return await _prep(ctx, person, rec, f"Change {', '.join(sorted(f)) or 'nothing'} of a {rec.category.replace('_', ' ')}.")


@_wrap
async def _x_update(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    rec = await _rec(ctx, person, a["asset"])
    await _check_rev(ctx, person, rec, a)
    f = _fields({k: v for k, v in a.items() if k not in ("asset", "rev")}, person, rec)
    owners = f.pop("owners", None)
    new = M.AssetRec(**{**rec.__dict__, **f, "owners": owners or rec.owners})
    if owners and person not in {o.person for o in owners}:
        raise ValueError("you cannot remove yourself from the owners")
    if new.subtype != "rental" and "subtype" in f:
        pass                                           # changing the subtype keeps the rental block (SPEC 922.4); it is only read for a rental
    await (await _store(ctx)).save_asset(person, new)
    return "Asset updated."


def _v_delete(a: Dict[str, Any]) -> Dict[str, Any]:
    return _only(a, {"asset"}, {"asset"})


@_wrap
async def _p_delete(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    rec = await _rec(ctx, person, a["asset"])
    return await _prep(ctx, person, rec, f"Remove a {rec.category.replace('_', ' ')} with its values and links. No movement is touched.")


@_wrap
async def _x_delete(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    rec = await _rec(ctx, person, a["asset"])
    await _check_rev(ctx, person, rec, a)
    await (await _store(ctx)).delete_asset(person, rec.id)
    return "Asset removed."


# ── values ──────────────────────────────────────────────────────────────────

def _v_value(a: Dict[str, Any]) -> Dict[str, Any]:
    a = _only(a, {"asset", "amount", "date", "note", "source"}, {"asset", "amount"})
    M.money(a["amount"], "amount")
    M.day(a.get("date"), "date")
    if a.get("source", "manual") not in ("manual", "purchase", "appraisal"):
        raise OpError("source: manual | purchase | appraisal")
    return a


@_wrap
async def _p_value(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    rec = await _rec(ctx, person, a["asset"])
    d = M.day(a.get("date"), "date") or today(ctx)
    return await _prep(ctx, person, rec, f"Record a value of {M.money(a['amount'], 'amount')} {rec.currency} dated {d.isoformat()} for a {rec.category.replace('_', ' ')}.")


@_wrap
async def _x_value(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    rec = await _rec(ctx, person, a["asset"])
    s = await _store(ctx)
    d, amt, src = M.day(a.get("date"), "date") or today(ctx), M.money(a["amount"], "amount"), a.get("source", "manual")
    same = [v for v in await s.valuations(person, rec.id) if v.on_date == d and v.amount == amt and v.source == src and v.accepted]
    if same:
        return "That value is already recorded."                    # idempotent
    await _check_rev(ctx, person, rec, a)
    await s.add_valuation(person, M.Valuation(rec.id, d, amt, rec.currency, src, "declared", True, M.text(a.get("note"), "note", 300, required=False)))
    return "Value recorded."


def _v_accept(a: Dict[str, Any]) -> Dict[str, Any]:
    a = _only(a, {"asset", "valuation_id"}, {"asset", "valuation_id"})
    int(a["valuation_id"])
    return a


async def _pending(ctx: Ctx, person: str, a: Dict[str, Any]):
    rec = await _rec(ctx, person, a["asset"])
    v = next((x for x in await (await _store(ctx)).valuations(person, rec.id) if x.id == int(a["valuation_id"])), None)
    if v is None:
        raise OpError("finance.asset_not_found")
    return rec, v


@_wrap
async def _p_accept(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    rec, v = await _pending(ctx, person, a)
    return await _prep(ctx, person, rec, f"Approve the estimate of {v.amount} {v.currency} dated {v.on_date.isoformat()} ({v.source}) as the value of a {rec.category.replace('_', ' ')}.")


@_wrap
async def _x_accept(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    rec, v = await _pending(ctx, person, a)
    if v.accepted:
        return "That estimate is already approved."
    await _check_rev(ctx, person, rec, a)
    await (await _store(ctx)).accept_valuation(person, rec.id, v.id)
    return "Estimate approved."


@_wrap
async def _p_ignore(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    rec, v = await _pending(ctx, person, a)
    return await _prep(ctx, person, rec, f"Discard the estimate of {v.amount} {v.currency} dated {v.on_date.isoformat()}.")


@_wrap
async def _x_ignore(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    rec, v = await _pending(ctx, person, a)
    if v.accepted:
        raise ValueError("only a pending estimate can be discarded")
    await _check_rev(ctx, person, rec, a)
    await (await _store(ctx)).drop_pending(person, rec.id, v.id)
    return "Estimate discarded."


# ── liabilities ─────────────────────────────────────────────────────────────

def _v_liab(a: Dict[str, Any]) -> Dict[str, Any]:
    a = _only(a, {"asset", "liability", "allocation_percent", "remove"}, {"asset", "liability"})
    if a.get("allocation_percent") not in (None, ""):
        M.pct(a["allocation_percent"], "allocation_percent")
    return a


@_wrap
async def _p_liab(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    rec = await _rec(ctx, person, a["asset"])
    loans = await loans_of(ctx, person)
    if str(a["liability"]) not in loans:
        raise ValueError("finance.asset_link_invalid")
    al = M.pct(a["allocation_percent"], "allocation_percent") if a.get("allocation_percent") not in (None, "") else None
    await _alloc_ok(ctx, person, str(a["liability"]), rec.id, al, bool(a.get("remove")))
    return await _prep(ctx, person, rec, ("Unlink" if a.get("remove") else "Link") + f" a loan {'to' if not a.get('remove') else 'from'} a {rec.category.replace('_', ' ')}"
                       + (f", counting {al}% of it" if al else "") + ".")


async def _alloc_ok(ctx: Ctx, person: str, liab: str, asset_id: str, al: Optional[float], remove: bool) -> None:
    if remove:
        return
    others = [l for l in await (await _store(ctx)).links(person, None, "liability") if l.target_id == liab and l.asset_id != asset_id]
    if not calc.split_ok([l.allocation_percent or 100.0 for l in others] + [al or 100.0]):
        raise ValueError("finance.asset_link_invalid: the shares of one loan across assets add up to more than 100%")


@_wrap
async def _x_liab(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    rec = await _rec(ctx, person, a["asset"])
    s = await _store(ctx)
    liab = str(a["liability"])
    existing = next((l for l in await s.links(person, rec.id, "liability") if l.target_id == liab), None)
    if a.get("remove"):
        if existing:
            await s.delete_link(person, existing.id)
        return "Loan unlinked."
    if liab not in await loans_of(ctx, person):
        raise ValueError("finance.asset_link_invalid")
    al = M.pct(a["allocation_percent"], "allocation_percent") if a.get("allocation_percent") not in (None, "") else None
    if existing and existing.allocation_percent == al:
        return "That loan is already linked."
    await _alloc_ok(ctx, person, liab, rec.id, al, False)
    await _check_rev(ctx, person, rec, a)
    if existing:
        await s.delete_link(person, existing.id)
    await s.add_link(person, M.Link("liability", liab, rec.id, "", al))
    return "Loan linked."


def _v_terms(a: Dict[str, Any]) -> Dict[str, Any]:
    a = _only(a, {"liability", "principal_initial", "principal_residual", "residual_as_of", "rate_annual", "rate_kind", "instalment",
                  "instalment_every", "maturity_date", "next_due", "insurance"}, {"liability"})
    if "insurance" in a:
        M.clean_insurance(a["insurance"])
    for k in ("principal_initial", "principal_residual", "instalment"):
        if a.get(k) not in (None, ""):
            M.money(a[k], k)
    if a.get("rate_annual") not in (None, ""):
        r = M.money(a["rate_annual"], "rate_annual")
        if r > 100:
            raise OpError("rate_annual is a percentage")
    if a.get("rate_kind") not in (None, "", "fixed", "variable") or a.get("instalment_every") not in (None, "", "month", "quarter", "year"):
        raise OpError("rate_kind: fixed | variable; instalment_every: month | quarter | year")
    for k in ("residual_as_of", "maturity_date", "next_due"):
        M.day(a.get(k), k)
    return a


@_wrap
async def _p_terms(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    if str(a["liability"]) not in await loans_of(ctx, person):
        raise ValueError("finance.asset_link_invalid")
    return Prepared(rev="terms", preview="Save the terms of a loan (residual, rate, instalment, insurance, dates).")


@_wrap
async def _x_terms(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    loans = await loans_of(ctx, person)
    lid = str(a["liability"])
    if lid not in loans:
        raise ValueError("finance.asset_link_invalid")
    s = await _store(ctx)
    cur = (await s.terms(person)).get(lid) or M.Terms(lid, person, source=loans[lid].source if loans[lid].source in ("bank", "wealthfolio") else "manual")
    new = M.Terms(lid, person,
                  *(M.money(a[k], k, True) if k in a else getattr(cur, k) for k in ("principal_initial", "principal_residual")),
                  M.day(a["residual_as_of"], "residual_as_of") if "residual_as_of" in a else cur.residual_as_of,
                  M.money(a["rate_annual"], "rate_annual", True) if "rate_annual" in a else cur.rate_annual,
                  (a["rate_kind"] or None) if "rate_kind" in a else cur.rate_kind,
                  M.money(a["instalment"], "instalment", True) if "instalment" in a else cur.instalment,
                  (a["instalment_every"] or None) if "instalment_every" in a else cur.instalment_every,
                  M.day(a["maturity_date"], "maturity_date") if "maturity_date" in a else cur.maturity_date,
                  M.day(a["next_due"], "next_due") if "next_due" in a else cur.next_due, cur.source)
    if "principal_residual" in a and "residual_as_of" not in a:
        new.residual_as_of = today(ctx)
    await s.put_terms(person, new)
    if "insurance" in a:
        await s.put_insurance(person, lid, M.clean_insurance(a["insurance"]))
    return "Loan terms saved."


# ── movements, rules, confirmation ──────────────────────────────────────────

async def _movements(ctx: Ctx, person: str, days: int = 400):
    base = os.environ.get("FINANCE_BASE_CURRENCY") or "EUR"
    return to_plan_txs(await ctx.txs(person, days), base)


def _v_tx(a: Dict[str, Any]) -> Dict[str, Any]:
    a = _only(a, {"asset", "transactions", "cost_kind", "remove"}, {"asset", "transactions"})
    t = a["transactions"]
    if not isinstance(t, list) or not 1 <= len(t) <= MAX_BATCH or not all(isinstance(x, str) and M.ID.match(x) for x in t):
        raise OpError(f"transactions is a list of 1 to {MAX_BATCH} movement ids")
    if not a.get("remove") and a.get("cost_kind") not in calc.COST_KINDS + calc.INCOME_KINDS:
        raise OpError("cost_kind: " + " | ".join(calc.INCOME_KINDS + calc.COST_KINDS))
    return a


async def _eligible(ctx: Ctx, person: str, rec: M.AssetRec, ids: List[str]):
    """Movements of accounts the caller can read; for a joint asset ONLY movements of a joint account (SPEC 922.5)."""
    by = {t.id: t for t in await _movements(ctx, person)}
    miss = [i for i in ids if i not in by]
    if miss:
        raise ValueError("a movement is not one of your readable movements")
    if rec.scope.startswith("joint:"):
        joint = await joint_accounts(ctx, person)
        if any(by[i].account not in joint for i in ids):
            raise ValueError("a joint asset can only take movements of a joint account")
    return [by[i] for i in ids]


@_wrap
async def _p_tx(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    rec = await _rec(ctx, person, a["asset"])
    _not_stake(rec)
    rows = await _eligible(ctx, person, rec, a["transactions"])
    if not a.get("remove"):
        _use_check(rec, a["cost_kind"])
        _kind_sign(a["cost_kind"], rows)
    s = await _store(ctx)
    for l in await s.links(person, None, "transaction"):
        if l.target_id in a["transactions"] and l.asset_id != rec.id and not a.get("remove"):
            raise ValueError("a movement is already linked to another asset")
    return await _prep(ctx, person, rec, ("Unlink" if a.get("remove") else f"Link as {a['cost_kind']}") + f" {len(rows)} movement(s) {'from' if a.get('remove') else 'to'} a {rec.category.replace('_', ' ')}.")


def _kind_sign(kind: str, rows) -> None:
    if kind in calc.INCOME_KINDS and any(r.cents <= 0 for r in rows):
        raise ValueError("rent is an incoming movement")
    if kind in calc.COST_KINDS and any(r.cents > 0 for r in rows) and kind not in ("other",):
        raise ValueError(f"{kind} is an outgoing movement")


@_wrap
async def _x_tx(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    rec = await _rec(ctx, person, a["asset"])
    _not_stake(rec)
    s = await _store(ctx)
    mine = {l.target_id: l for l in await s.links(person, rec.id, "transaction")}
    if a.get("remove"):
        for i in a["transactions"]:
            if i in mine:
                await s.delete_link(person, mine[i].id)
        return "Movements unlinked."
    rows = await _eligible(ctx, person, rec, a["transactions"])
    _kind_sign(a["cost_kind"], rows)
    await _check_rev(ctx, person, rec, a)
    n = 0
    for r in rows:
        cur = mine.get(r.id)
        if cur and cur.cost_kind == a["cost_kind"] and cur.confirmed:
            continue
        if cur:
            await s.delete_link(person, cur.id)
        await s.add_link(person, M.Link("transaction", r.id, rec.id, cost_kind=a["cost_kind"], origin="manual", confirmed=True))
        n += 1
    return f"{n} movement(s) linked." if n else "Those movements are already linked."


def _v_default(a: Dict[str, Any]) -> Dict[str, Any]:
    a = _only(a, {"asset", "account", "cost_kind", "remove"}, {"asset", "account"})
    if not a.get("remove") and a.get("cost_kind") not in calc.COST_KINDS + calc.INCOME_KINDS:
        raise OpError("cost_kind: " + " | ".join(calc.INCOME_KINDS + calc.COST_KINDS))
    return a


async def _readable_account(ctx: Ctx, person: str, rec: M.AssetRec, account: str) -> None:
    accts = await ctx.accounts(person)
    if str(account) not in accts:
        raise ValueError("an account you cannot read")
    if rec.scope.startswith("joint:") and str(account) not in await joint_accounts(ctx, person):
        raise ValueError("a joint asset can only take a joint account")


@_wrap
async def _p_default(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    rec = await _rec(ctx, person, a["asset"])
    _not_stake(rec)
    if not a.get("remove"):
        _use_check(rec, a.get("cost_kind"))
    await _readable_account(ctx, person, rec, a["account"])
    return await _prep(ctx, person, rec, ("Stop" if a.get("remove") else "Start") + f" treating the movements of one account as {a.get('cost_kind', 'linked')} of a {rec.category.replace('_', ' ')}; each one waits for your confirmation.")


@_wrap
async def _x_default(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    rec = await _rec(ctx, person, a["asset"])
    _not_stake(rec)
    s = await _store(ctx)
    await _readable_account(ctx, person, rec, a["account"])
    cur = next((l for l in await s.links(person, rec.id, "account") if l.target_id == str(a["account"])), None)
    if a.get("remove"):
        if cur:
            await s.delete_link(person, cur.id)
        return "Account unlinked."
    if cur is None:
        await s.add_link(person, M.Link("account", str(a["account"]), rec.id, cost_kind=a["cost_kind"], origin="account_default", confirmed=True))
    n = await apply_defaults(ctx, person, rec, a["account"], a["cost_kind"])
    return f"{n} movement(s) proposed for your confirmation."


async def apply_defaults(ctx: Ctx, person: str, rec: M.AssetRec, account: str, kind: str) -> int:
    s = await _store(ctx)
    taken = {l.target_id for l in await s.links(person, None, "transaction")}
    n = 0
    for t in await _movements(ctx, person):
        if t.account != str(account) or t.id in taken or (kind in calc.INCOME_KINDS) != (t.cents > 0) and kind != "other":
            continue
        try:
            await s.add_link(person, M.Link("transaction", t.id, rec.id, cost_kind=kind, origin="account_default", confirmed=False))
            n += 1
        except StoreError:
            continue
    return n


RULE_KEYS = {"asset", "account", "contains", "category", "min", "max", "cost_kind", "delete_rule"}


def _v_rule(a: Dict[str, Any]) -> Dict[str, Any]:
    a = _only(a, RULE_KEYS, {"asset"})
    if a.get("delete_rule") is None:
        if a.get("cost_kind") not in calc.COST_KINDS + calc.INCOME_KINDS:
            raise OpError("cost_kind: " + " | ".join(calc.INCOME_KINDS + calc.COST_KINDS))
        if not (a.get("account") or a.get("contains") or a.get("category")):
            raise OpError("a rule needs an account, a category or a text to match")
        if a.get("category") and len(str(a["category"]).strip()) > 80:
            raise OpError("the category is at most 80 characters")
        if a.get("contains") and len(str(a["contains"]).strip()) < 3:
            raise OpError("the text to match is at least 3 characters")
        for k in ("min", "max"):
            if a.get(k) not in (None, ""):
                M.money(a[k], k)
    else:
        int(a["delete_rule"])
    return a


def rule_matches(m: Dict[str, Any], t: Any) -> bool:
    if m.get("account") and t.account != m["account"]:
        return False
    if m.get("contains") and str(m["contains"]).lower() not in f"{t.desc} {t.merchant}".lower():
        return False
    if m.get("category") and str(m["category"]).strip().lower() != str(getattr(t, "category", "") or "").strip().lower():
        return False
    amt = abs(t.cents) / 100.0
    return not ((m.get("min") is not None and amt < m["min"]) or (m.get("max") is not None and amt > m["max"]))


@_wrap
async def _p_rule(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    rec = await _rec(ctx, person, a["asset"])
    _not_stake(rec)
    if a.get("delete_rule") is not None:
        return await _prep(ctx, person, rec, "Delete a movement rule of a " + rec.category.replace("_", " ") + ".")
    _use_check(rec, a["cost_kind"])
    if a.get("account"):
        await _readable_account(ctx, person, rec, a["account"])
    m = _match(a)
    n = await _count(ctx, person, rec, m, a["cost_kind"])
    return await _prep(ctx, person, rec, f"Add a rule: matching movements become {a['cost_kind']} of a {rec.category.replace('_', ' ')}. Dry run: {n} existing movement(s) would be proposed for confirmation.")


def _match(a: Dict[str, Any]) -> Dict[str, Any]:
    return {k: (M.money(a[k], k) if k in ("min", "max") else str(a[k]).strip()) for k in ("account", "contains", "category", "min", "max") if a.get(k) not in (None, "")}


async def _candidates(ctx: Ctx, person: str, rec: M.AssetRec, m: Dict[str, Any], kind: str):
    s = await _store(ctx)
    taken = {l.target_id for l in await s.links(person, None, "transaction")}
    joint = await joint_accounts(ctx, person) if rec.scope.startswith("joint:") else None
    out = []
    for t in await _movements(ctx, person):
        if t.id in taken or not rule_matches(m, t) or (joint is not None and t.account not in joint):
            continue
        if (kind in calc.INCOME_KINDS) != (t.cents > 0) and kind != "other":
            continue
        out.append(t)
    return out


async def _count(ctx, person, rec, m, kind) -> int:
    return len(await _candidates(ctx, person, rec, m, kind))


@_wrap
async def _x_rule(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    rec = await _rec(ctx, person, a["asset"])
    _not_stake(rec)
    s = await _store(ctx)
    if a.get("delete_rule") is not None:
        await s.delete_rule(person, int(a["delete_rule"]))
        return "Rule deleted."
    if a.get("account"):
        await _readable_account(ctx, person, rec, a["account"])
    m = _match(a)
    if not any(r.match == m and r.cost_kind == a["cost_kind"] for r in await s.rules(person, rec.id)):
        await s.add_rule(person, M.Rule(rec.id, person, m, a["cost_kind"]))
    n = 0
    for t in await _candidates(ctx, person, rec, m, a["cost_kind"]):
        try:
            await s.add_link(person, M.Link("transaction", t.id, rec.id, cost_kind=a["cost_kind"], origin="rule", confirmed=False))
            n += 1
        except StoreError:
            continue
    return f"Rule saved; {n} movement(s) proposed for your confirmation."


def _v_confirm(a: Dict[str, Any]) -> Dict[str, Any]:
    a = _only(a, {"asset", "link_ids", "reject"}, {"asset"})
    ids = a.get("link_ids")
    if ids is not None and (not isinstance(ids, list) or len(ids) > 100 or not all(isinstance(i, int) for i in ids)):
        raise OpError("link_ids is a list of up to 100 ids; leave it out to take every pending one")
    return a


@_wrap
async def _p_confirm(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    rec = await _rec(ctx, person, a["asset"])
    n = len(await _pending_links(ctx, person, rec, a))
    return await _prep(ctx, person, rec, f"{'Reject' if a.get('reject') else 'Confirm'} {n} proposed movement link(s) of a {rec.category.replace('_', ' ')}.")


async def _pending_links(ctx, person, rec, a):
    ids = a.get("link_ids")
    return [l for l in await (await _store(ctx)).links(person, rec.id, "transaction") if not l.confirmed and (ids is None or l.id in ids)]


@_wrap
async def _x_confirm(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    rec = await _rec(ctx, person, a["asset"])
    s = await _store(ctx)
    todo = await _pending_links(ctx, person, rec, a)
    for l in todo:
        await (s.delete_link(person, l.id) if a.get("reject") else s.set_confirmed(person, l.id, True))
    return f"{len(todo)} link(s) {'rejected' if a.get('reject') else 'confirmed'}."


# ── documents and projects ──────────────────────────────────────────────────

def _v_doc(a: Dict[str, Any]) -> Dict[str, Any]:
    a = _only(a, {"asset", "document", "role", "remove"}, {"asset", "document"})
    if not M.ID.match(str(a["document"])) or a.get("role", "other") not in M.DOC_ROLES:
        raise OpError("document is an id (paperless:<id>); role: " + " | ".join(M.DOC_ROLES))
    return a


def _v_project(a: Dict[str, Any]) -> Dict[str, Any]:
    a = _only(a, {"asset", "project", "remove"}, {"asset", "project"})
    if not M.ID.match(str(a["project"])):
        raise OpError("project is a project id")
    return a


def _simple_link(kind: str, key: str, noun: str):
    @_wrap
    async def prep(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
        rec = await _rec(ctx, person, a["asset"])
        return await _prep(ctx, person, rec, ("Unlink" if a.get("remove") else "Link") + f" a {noun} {'from' if a.get('remove') else 'to'} a {rec.category.replace('_', ' ')}.")

    @_wrap
    async def run(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
        rec = await _rec(ctx, person, a["asset"])
        s = await _store(ctx)
        cur = next((l for l in await s.links(person, rec.id, kind) if l.target_id == str(a[key])), None)
        if a.get("remove"):
            if cur:
                await s.delete_link(person, cur.id)
            return f"{noun.capitalize()} unlinked."
        if cur is None:
            await s.add_link(person, M.Link(kind, str(a[key]), rec.id, role=a.get("role", "other") if kind == "document" else ""))
        return f"{noun.capitalize()} linked."
    return prep, run


_p_doc, _x_doc = _simple_link("document", "document", "document")
_p_proj, _x_proj = _simple_link("project", "project", "project")


# ── ask the providers the person opted into ────────────────────────────────

def _v_refresh(a: Dict[str, Any]) -> Dict[str, Any]:
    return _only(a, {"asset"}, {"asset"})


@_wrap
async def _p_refresh(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    rec = await _rec(ctx, person, a["asset"])
    return await _prep(ctx, person, rec, "Ask the estimate providers you turned on for a " + rec.category.replace("_", " ") + ". Nothing counts until you approve it.")


@_wrap
async def _x_refresh(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    from . import valuation
    if not valuation.enabled():
        raise ValueError("valuation providers are off on this server")
    rec = await _rec(ctx, person, a["asset"])
    r = await valuation.refresh(await _store(ctx), person, rec, today(ctx))
    return f"{r['added']} new estimate(s)" + (f", {r['errors']} provider(s) did not answer" if r["errors"] else "") + "."


# ── invoice <-> payment (SPEC 922.7) ────────────────────────────────────────

def _v_pay(a: Dict[str, Any]) -> Dict[str, Any]:
    a = _only(a, {"asset", "document", "transaction", "remove"}, {"asset", "document", "transaction"})
    if not M.ID.match(str(a["document"])) or not M.ID.match(str(a["transaction"])):
        raise OpError("document and transaction are ids")
    return a


@_wrap
async def _p_pay(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    rec = await _rec(ctx, person, a["asset"])
    s = await _store(ctx)
    if not any(l.target_id == str(a["document"]) for l in await s.links(person, rec.id, "document")):
        raise ValueError("the document is not linked to this asset")
    if not any(l.target_id == str(a["transaction"]) and l.confirmed for l in await s.links(person, rec.id, "transaction")):
        raise ValueError("the movement is not a confirmed movement of this asset")
    return await _prep(ctx, person, rec, ("Unmark" if a.get("remove") else "Mark") + " one invoice as paid by one movement of a " + rec.category.replace("_", " ") + ".")


@_wrap
async def _x_pay(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    rec = await _rec(ctx, person, a["asset"])
    s = await _store(ctx)
    key = f"{a['document']}|{a['transaction']}"
    cur = next((l for l in await s.links(person, rec.id, "invoice_payment") if l.target_id == key), None)
    if a.get("remove"):
        if cur:
            await s.delete_link(person, cur.id)
        return "Payment unmarked."
    if not any(l.target_id == str(a["document"]) for l in await s.links(person, rec.id, "document")):
        raise ValueError("the document is not linked to this asset")
    if cur is None:
        await s.add_link(person, M.Link("invoice_payment", key, rec.id))
    return "Invoice marked as paid."


# ── provider settings ───────────────────────────────────────────────────────

def _v_est(a: Dict[str, Any]) -> Dict[str, Any]:
    a = _only(a, {"asset", "provider", "enabled", "auto_accept"}, {"asset", "provider"})
    if not M.ID.match(str(a["provider"])):
        raise OpError("provider is a provider id")
    return a


@_wrap
async def _p_est(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    rec = await _rec(ctx, person, a["asset"])
    return await _prep(ctx, person, rec, f"Estimates from one provider {'on' if a.get('enabled', True) else 'off'}"
                       + (", approved automatically" if a.get("auto_accept") else ", each one waits for your approval") + f" for a {rec.category.replace('_', ' ')}.")


@_wrap
async def _x_est(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    rec = await _rec(ctx, person, a["asset"])
    await (await _store(ctx)).put_val_setting(person, rec.id, str(a["provider"]), bool(a.get("enabled", True)), bool(a.get("auto_accept", False)))
    return "Estimate setting saved."


# ── dated running-cost and income lines (SPEC 922.13) ───────────────────────

LINE_KEYS = {"asset", "section", "kind", "amount", "date", "until", "every", "note", "delete_line"}


def _v_line(a: Dict[str, Any]) -> Dict[str, Any]:
    a = _only(a, LINE_KEYS, {"asset"})
    if a.get("delete_line") is not None:
        try:
            int(a["delete_line"])
        except (TypeError, ValueError):
            raise OpError("delete_line is the number of a line") from None
    else:
        M.clean_line(a, "x", "rental")                      # the kind is checked against the use of the property when it is prepared
    return a


@_wrap
async def _p_line(ctx: Ctx, person: str, a: Dict[str, Any]) -> Prepared:
    rec = await _rec(ctx, person, a["asset"])
    _not_stake(rec)
    if a.get("delete_line") is not None:
        return await _prep(ctx, person, rec, "Delete a dated line of a " + rec.category.replace("_", " ") + ".")
    n = M.clean_line(a, rec.id, rec.subtype)
    return await _prep(ctx, person, rec, f"Add a dated {n.section} line ({n.kind}, {n.amount}{', every ' + n.every if n.every else ''}) to a {rec.category.replace('_', ' ')}.")


@_wrap
async def _x_line(ctx: Ctx, person: str, a: Dict[str, Any]) -> str:
    rec = await _rec(ctx, person, a["asset"])
    _not_stake(rec)
    await _check_rev(ctx, person, rec, a)
    s = await _store(ctx)
    if a.get("delete_line") is not None:
        await s.delete_line(person, rec.id, int(a["delete_line"]))
        return "Line deleted."
    n = M.clean_line(a, rec.id, rec.subtype)
    if not any((x.section, x.kind, x.amount, x.on_date, x.until, x.every) == (n.section, n.kind, n.amount, n.on_date, n.until, n.every) for x in await s.lines(person, rec.id)):
        await s.add_line(person, n)
    return "Line saved."


_ALL = [Op("asset_line_set", _val(_v_line), _p_line, _x_line), Op("asset_create", _val(_v_create), _p_create, _x_create), Op("asset_update", _val(_v_update), _p_update, _x_update),
       Op("asset_delete", _val(_v_delete), _p_delete, _x_delete), Op("asset_set_value", _val(_v_value), _p_value, _x_value),
       Op("asset_accept_estimate", _val(_v_accept), _p_accept, _x_accept), Op("asset_ignore_estimate", _val(_v_accept), _p_ignore, _x_ignore),
       Op("asset_link_liability", _val(_v_liab), _p_liab, _x_liab), Op("asset_liability_terms", _val(_v_terms), _p_terms, _x_terms),
       Op("asset_link_transaction", _val(_v_tx), _p_tx, _x_tx), Op("asset_account_default", _val(_v_default), _p_default, _x_default),
       Op("asset_rule_set", _val(_v_rule), _p_rule, _x_rule), Op("asset_confirm_links", _val(_v_confirm), _p_confirm, _x_confirm),
       Op("asset_refresh_estimates", _val(_v_refresh), _p_refresh, _x_refresh), Op("asset_confirm_payment", _val(_v_pay), _p_pay, _x_pay), Op("asset_link_document", _val(_v_doc), _p_doc, _x_doc), Op("asset_link_project", _val(_v_project), _p_proj, _x_proj),
       Op("asset_estimate_setting", _val(_v_est), _p_est, _x_est)]
ASSET_OPS: Dict[str, Op] = {o.name: o for o in _ALL}      # its OWN table: the plan routes never see (nor gate) these
# the ops the AGENT may propose (a card): the rest (delete, terms, rule delete) are the person's own screens
AGENT_OPS = ("asset_create", "asset_set_value", "asset_link_transaction", "asset_link_document", "asset_link_liability", "asset_accept_estimate")


# What a phone approval card says. The card's body travels in the push, and SPEC 922.3 keeps values, debts and names out of every push, so
# this is ONE generic sentence per operation: no figure, no name. The figures are in the preview, which only the person's own screens show.
CARD_TEXT = {
    "asset_create": "Add an asset to your assets.", "asset_update": "Change the details of one of your assets.", "asset_delete": "Remove one of your assets.",
    "asset_set_value": "Record a new value for one of your assets.", "asset_accept_estimate": "Approve an estimate for one of your assets.",
    "asset_ignore_estimate": "Discard an estimate for one of your assets.", "asset_link_liability": "Link a loan to one of your assets.",
    "asset_liability_terms": "Save the terms of one of your loans.", "asset_link_transaction": "Link movements to one of your assets.",
    "asset_account_default": "Propose the movements of an account for one of your assets.", "asset_rule_set": "Change a movement rule of one of your assets.",
    "asset_confirm_links": "Confirm proposed movements of one of your assets.", "asset_link_document": "Link a document to one of your assets.",
    "asset_link_project": "Link a project to one of your assets.", "asset_confirm_payment": "Mark an invoice of one of your assets as paid.",
    "asset_refresh_estimates": "Ask the estimate providers for one of your assets.",
    "asset_line_set": "Change a dated cost or income line of one of your assets.",
    "asset_estimate_setting": "Change how estimates are handled for one of your assets.",
}
assert set(CARD_TEXT) == set(ASSET_OPS)
