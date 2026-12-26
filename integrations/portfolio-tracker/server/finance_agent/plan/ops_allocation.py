# SPDX-License-Identifier: MPL-2.0
"""The approved writes of the Allocation (docs/dev/eri-finance-cashflow.md 12, 18, slice CF8): `allocation_set` (the month's targets of the flexible envelopes, in one go) and
`allocation_reduce` (reduce them proportionally when they add up to more than the spendable month). Both write ONLY the envelopes' own month target (`envelope_period.target`,
`store.set_override`): one source of truth, no second table; the pool is `spendable_month` of CF5. Nothing changes silently: a reduction is a preview the person approves, and
a reserve's set-aside, a fixed bill, a goal or a debt is never touched (they are already deducted from the pool). Each op is an `opsbase.Op`: `validate`, `prepare` (revision +
preview), `execute` (idempotent; a moved revision is `StaleRequest`), audited, and undone by setting the old targets again."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from . import cashflow_allocation_read as AR, cashflow_distribute as CD, registry
from . import ops_plan  # noqa: F401  (registers the `env` and `settings` stores)
from .ops_plan import _ID, _MONTH, _audit, _base, _rev, _state, fmt
from .opsbase import Ctx, Op, OpError, Prepared, StaleRequest
from .types import to_plan_txs

MAX_TARGETS = 60


def _today(ctx: Ctx):
    """The day the person's screens call today (`oggi`) when the op runs inside a request, else the clock; a test sets `ctx.today`."""
    t = getattr(ctx, "today", None)
    if t:
        return t
    if ctx.request is not None:
        from ..view import routes as R
        return R._A().oggi()
    from datetime import date
    return date.today()
HISTORY_DAYS = 130


def _month(a: Dict[str, Any], ctx: Ctx) -> str:
    m = a.get("month")
    cur = _today(ctx).strftime("%Y-%m")
    if m is None:
        return cur
    if not isinstance(m, str) or not _MONTH.match(m):
        raise OpError("month is YYYY-MM")
    if m != cur:
        raise OpError("the Allocation is for the current month: its pool, the spendable month, exists only for it")
    return m


def v_allocation_set(a):
    a = _base(dict(a), ("month", "targets"))
    t = a.get("targets")
    if not isinstance(t, (list, tuple)) or not 1 <= len(t) <= MAX_TARGETS:
        raise OpError(f"targets is a list of 1 to {MAX_TARGETS} envelopes")
    seen, out = set(), []
    for x in t:
        if not isinstance(x, dict) or set(x) - {"id", "target_cents"}:
            raise OpError("each target is {id, target_cents}")
        i, c = x.get("id"), x.get("target_cents")
        if not isinstance(i, str) or not _ID.match(i) or i in seen:
            raise OpError("each target names its own envelope")
        if isinstance(c, bool) or not isinstance(c, int) or not 0 <= c <= 10 ** 10:
            raise OpError("target_cents is a whole number of cents, not negative")
        seen.add(i)
        out.append({"id": i, "target_cents": c})
    res: Dict[str, Any] = {"targets": out}
    if a.get("month") is not None:
        res["month"] = a["month"]
    if a.get("rev"):
        res["rev"] = str(a["rev"])
    return res


def v_allocation_reduce(a):
    a = _base(dict(a), ("month",))
    res: Dict[str, Any] = {}
    if a.get("month") is not None:
        res["month"] = a["month"]
    if a.get("rev"):
        res["rev"] = str(a["rev"])
    return res


async def _pool(ctx: Ctx, person: str) -> Optional[int]:
    """The spendable month of CF5 (None when it cannot be computed: the Allocation then compares nothing)."""
    loader = getattr(ctx, "pool_loader", None)
    if loader is not None:
        return await loader(person)
    try:
        from ..identity import Caller
        from ..plan import runtime
        from ..view import cashflow_routes as CF
        s = await runtime.person_setting(ctx.request, person)
        got = (await CF.spendable_for(ctx.request, Caller(user=person), s)).get("month")
        return int(got["spendable_month_cents"]) if got else None
    except Exception:  # noqa: BLE001 - a failed computation is «no pool», never a half-applied write
        return None


async def _facts(ctx: Ctx, person: str, month: str):
    st, defs, ov = await _state(ctx, person)
    txs = to_plan_txs(await ctx.txs(person, HISTORY_DAYS))
    if ctx.request is not None:
        from ..books import attribution
        txs = await attribution.apply_for(ctx.request, person, txs, "plan")
    rows = AR.flexible_rows(defs, ov, txs, month, _today(ctx))
    return st, rows, await _pool(ctx, person), ov


def _rev_of(month: str, pool: Optional[int], rows: List[Dict[str, Any]]) -> str:
    return _rev(month, pool, [(r["id"], r["target_cents"], r["spent_cents"]) for r in rows])


def _where(rows, pool) -> str:
    held = sum(r["target_cents"] for r in rows)
    if pool is None:
        return f"Allocated {fmt(held)}; the spendable month cannot be computed now, so nothing is compared."
    if held > pool:
        return f"Allocated {fmt(held)} of a spendable month of {fmt(pool)}: {fmt(held - pool)} above it. Nothing is forced; you can reduce proportionally or edit by hand."
    return f"Allocated {fmt(held)} of a spendable month of {fmt(pool)}; {fmt(pool - held)} stays unassigned, and that is fine."


async def _wanted(rows, a):
    by = {r["id"]: r for r in rows}
    for x in a["targets"]:
        if x["id"] not in by:
            raise OpError("one of the envelopes is not an active flexible envelope of yours: fixed bills, reserves, goals and debts are not edited here")
    return by


async def p_allocation_set(ctx, person, a):
    m = _month(a, ctx)
    _, rows, pool, _ov = await _facts(ctx, person, m)
    by = await _wanted(rows, a)
    new = [dict(r, target_cents=next((x["target_cents"] for x in a["targets"] if x["id"] == r["id"]), r["target_cents"])) for r in rows]
    lines = [f"{by[x['id']]['name']} {fmt(by[x['id']]['target_cents'])} -> {fmt(x['target_cents'])}" for x in a["targets"] if x["target_cents"] != by[x["id"]]["target_cents"]]
    head = f"Targets for {m}: " + ("; ".join(lines) if lines else "no change") + ". "
    return Prepared(_rev_of(m, pool, rows), head + _where(new, pool) + " Reserves, fixed bills, goals and debts are not touched.")


async def e_allocation_set(ctx, person, a):
    m = _month(a, ctx)
    st, rows, pool, _ov = await _facts(ctx, person, m)
    by = await _wanted(rows, a)
    todo = [x for x in a["targets"] if x["target_cents"] != by[x["id"]]["target_cents"]]
    if not todo:
        return "It was already like that."
    if a.get("rev") and a["rev"] != _rev_of(m, pool, rows):
        raise StaleRequest("the targets, the spending or the spendable month changed")
    for x in todo:
        await st.set_override(person, x["id"], m, None if x["target_cents"] == by[x["id"]]["base_target_cents"] else x["target_cents"])
    await _audit(ctx, person, f"allocation_set n={len(todo)}")
    return f"Done: {len(todo)} target(s) of {m} are set."


def _plan(rows, pool):
    if pool is None:
        raise OpError("the spendable month cannot be computed now: there is nothing to reduce against")
    return CD.reduce_proportionally(pool, [{"id": r["id"], "target_cents": r["target_cents"], "spent_cents": max(0, r["spent_cents"])} for r in rows])


async def p_allocation_reduce(ctx, person, a):
    m = _month(a, ctx)
    _, rows, pool, _ov = await _facts(ctx, person, m)
    red = _plan(rows, pool)
    if red["over_cents"] == 0:
        raise OpError("your allocation fits your spendable month: there is nothing to reduce")
    name = {r["id"]: r["name"] for r in rows}
    lines = [f"{name[r['id']]} {fmt(r['target_cents'])} -> {fmt(r['new_cents'])}" for r in red["rows"] if r["cut_cents"]]
    tail = " It fits the spendable month." if red["fits"] else f" Even at what is already spent it stays {fmt(red['unfit_cents'])} above it: edit by hand."
    return Prepared(_rev_of(m, pool, rows), f"Reduce {m} proportionally by {fmt(red['cut_cents'])} (never below what is already spent): " + "; ".join(lines) + "." + tail
                    + " Reserves, fixed bills, goals and debts are not touched.")


async def e_allocation_reduce(ctx, person, a):
    m = _month(a, ctx)
    st, rows, pool, _ov = await _facts(ctx, person, m)
    red = _plan(rows, pool)
    if red["over_cents"] == 0:
        return "It was already like that."
    if a.get("rev") and a["rev"] != _rev_of(m, pool, rows):
        raise StaleRequest("the targets, the spending or the spendable month changed")
    base = {r["id"]: r["base_target_cents"] for r in rows}
    done = [r for r in red["rows"] if r["cut_cents"]]
    for r in done:
        await st.set_override(person, r["id"], m, None if r["new_cents"] == base[r["id"]] else r["new_cents"])
    await _audit(ctx, person, f"allocation_reduce n={len(done)}")
    return f"Done: {len(done)} target(s) of {m} are reduced by {fmt(red['cut_cents'])}."


for _op in (Op("allocation_set", v_allocation_set, p_allocation_set, e_allocation_set), Op("allocation_reduce", v_allocation_reduce, p_allocation_reduce, e_allocation_reduce)):
    registry.register_op(_op)
