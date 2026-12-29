# SPDX-License-Identifier: MPL-2.0
"""Plan routes of slices B2, B5 and the server side of B6 (SPEC 943.10, 943.14).

Hidden JSON for the screens (prefix /app/view/v1): `envelopes`, `daily-spend`, `waterfall`, `affordability`; and two VISIBLE read-only
agent operations, `native_budget_status` and `native_can_i_afford` (plain text, no approval, no write). Each answers 404 unless
FINANCE_PLAN_ENABLED + the slice flag + the caller's own switch are on, so with the plan off nothing differs from today. Transactions come
from the screens' own path (`_load_txs`), which applies the single transfer filter when the transfers feature is on. The caller is the
signed identity, never a parameter: nobody reads another person's limits."""
from __future__ import annotations

import logging
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse

from ..identity import Caller
from ..native import wiring as native
from ..plan import afford as af
from ..plan import charts, flags, read_afford, read_env, registry, runtime
from ..plan import envelopes as ev
from ..plan import ops_plan  # noqa: F401  (registers the stores and ops)
from ..plan.types import PlanAccount, PlanTx, cents, to_plan_txs
from . import routes as R

router = APIRouter(prefix="/app/view/v1", include_in_schema=False)
visible = APIRouter()
log = logging.getLogger("finance-agent.view.plan-env")
_MONTH = "^\\d{4}-(0[1-9]|1[0-2])$"


async def _caller(request: Request) -> Caller:
    return R._A().identity.identify(request)


def _gate(feature: str):
    async def dep(request: Request, who: Caller = Depends(_caller)):
        await R._on(request)
        await runtime.gate(request, who.user, feature)
    return dep


def _month(m: str) -> str:
    return m or R._A().oggi().strftime("%Y-%m")


async def _txs(request: Request, who: Caller, month: str, back: int = 14, attributed: bool = True) -> List[PlanTx]:
    A = R._A()
    t = A.oggi()
    start = ev._shift(month, -back) + "-01"
    txs, _, _ = await A._load_txs(request, who, date.fromisoformat(start), t if month <= t.strftime("%Y-%m") else date(int(month[:4]), int(month[5:7]), 28))
    out = to_plan_txs(txs, native_currency())
    if attributed:                                       # docs/dev/eri-finance-settings.md 3.4: the person's part of their joint accounts, flag off = today
        from ..books import attribution
        out = await attribution.apply_for(request, who.user, out, "plan")
    return out


def native_currency() -> str:
    import os
    return os.environ.get("FINANCE_BASE_CURRENCY") or "EUR"


async def _envs(request: Request, who: Caller):
    st = await runtime.store(request, "env", registry.FACTORIES["env"])
    return await st.list(who.user), await st.overrides(who.user)


async def _accounts(request: Request, who: Caller) -> Tuple[List[PlanAccount], Dict[str, Optional[int]], Dict[str, Optional[date]]]:
    """Accounts with balances (native store only: the wrapper's bank balances are not in the feed, so they are None, never 0)."""
    A = R._A()
    st = native.get_store(request)
    accts: List[PlanAccount] = []
    bal: Dict[str, Optional[int]] = {}
    if st is not None and native.mode_for(who.user, who.wealthfolio() is not None) == "native":
        for a in await st.accounts(who.user):
            accts.append(PlanAccount(a.id, a.name, a.kind, getattr(a, "mask", "") or "", a.currency))
            bal[a.id] = None if a.balance is None else cents(a.balance)
    else:
        _, mine = A._conti(who)
        for c in mine:
            accts.append(PlanAccount(c.id, c.nome, "bank"))
            bal[c.id] = None
    fresh = await A._source(request).freshness([a.id for a in accts])
    last: Dict[str, Optional[date]] = {a.id: None for a in accts}
    for f in fresh:
        k = f.get("wealthfolio_account_id")
        if k in last and f.get("last") and (last[k] is None or f["last"] > last[k]):
            last[k] = f["last"]
    return accts, bal, last


async def _status(request, who, month: str, envelope: str = "") -> Dict[str, Any]:
    defs, ov = await _envs(request, who)
    return read_env.status(defs, ov, await _txs(request, who, month), month, R._A().oggi(), envelope)


async def _due_items(request, who: Caller, txs: List[PlanTx], today: date) -> List[af.DueItem]:
    """Active recurring items of the subscriptions slice (B4) as the affordability terms R/E need them; empty when it cannot be read."""
    from ..plan import ops_rules, read_subs  # noqa: F401  (registers the 'subs' store)
    try:
        st = await runtime.store(request, "subs", registry.FACTORIES["subs"])
        v = await read_subs.subscriptions_view(st, who.user, txs, today, with_flags=False, roll_dates=False)
    except Exception:  # noqa: BLE001 - a store that is down leaves the answer to say «no recurring payments known»
        return []
    return [af.DueItem(date.fromisoformat(r["next_due"]), cents(r["amount"]), r["state"], "out", r["name"])
            for r in v["items"] if r.get("next_due") and r["state"] in ("active", "confirmed")]


async def _afford(request, who, amount: str, day: str, category: str, with_income: bool) -> Dict[str, Any]:
    try:
        amt = ops_plan.money(amount, "amount")
        target = date.fromisoformat(day) if day else None
    except (ops_plan.OpError, ValueError) as e:
        raise HTTPException(422, str(e)[:120] if isinstance(e, ops_plan.OpError) else "date is YYYY-MM-DD") from None
    if amt <= 0:
        raise HTTPException(422, "amount must be positive")
    t = R._A().oggi()
    month = t.strftime("%Y-%m")
    setting = await runtime.person_setting(request, who.user)
    defs, ov = await _envs(request, who)
    txs = await _txs(request, who, month)
    rows = ev.month_view(defs, txs, month, t, ov)
    env_id = next((d.id for d in defs if category and (d.name.lower() == category.lower() or category in d.category_ids)), "")
    accts, bal, last = await _accounts(request, who)
    from ..books import attribution
    bal = await attribution.scale_balances(request, who.user, bal, t)        # cash on a joint account at the person's share, like their spending
    due = list(getattr(request.app.state, "plan_due_items", None) or [])
    if not due and flags.feature("SUBSCRIPTIONS") and (await runtime.person_setting(request, who.user)).enabled:
        due = await _due_items(request, who, txs, t)
    inp = read_afford.build(setting, accts, bal, last, txs, rows, t, amt, target, env_id, with_income, due,
                            stale_days=flags.stale_days(), base_currency=native_currency())
    return af.afford(inp)


@router.get("/envelopes", dependencies=[Depends(_gate("ENVELOPES"))])
async def envelopes(request: Request, month: str = Query("", pattern=f"^({_MONTH[1:-1]})?$"), who: Caller = Depends(_caller)):
    out = await _status(request, who, _month(month))
    sp = await _spendable_block(request, who, out)
    if sp is not None:                      # CF5: ONLY with the cash-flow plan part on; with it off the answer is byte-identical to before
        out = {**out, "spendable": sp}
    return out


async def _spendable_block(request: Request, who: Caller, status: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The budget consumes the spendable month (docs/dev/eri-finance-cashflow.md 0.1, 12): the pool, what the flexible limits already hold and the remainder. It is the
    pool of `cashflow/spendable`, never recomputed here. Only for the current month, and only with the cash-flow PLAN part on for this person; any failure leaves the status as it was."""
    if status.get("month") != R._A().oggi().strftime("%Y-%m") or not await runtime.cashflow_on(request, who.user, "PLAN"):
        return None
    try:
        from . import cashflow_routes as CF
        got = (await CF.spendable_for(request, who, await runtime.person_setting(request, who.user))).get("month")
    except Exception as e:  # noqa: BLE001 - the envelope screen never breaks because of the cash-flow layer
        log.warning("spendable block unavailable (%s)", type(e).__name__)
        return None
    if not got:
        return None
    held = sum(cents(e["target"] or 0) for e in status["envelopes"] if e["kind"] == "flexible")
    pool = got["spendable_month_cents"]
    return {"spendable_month_cents": pool, "allocated_flexible_cents": held, "remainder_cents": pool - held, "source": "cashflow/spendable", "estimate": True}


@router.get("/daily-spend", dependencies=[Depends(_gate("CHARTS"))])
async def daily_spend(request: Request, month: str = Query("", pattern=f"^({_MONTH[1:-1]})?$"), who: Caller = Depends(_caller)):
    m = _month(month)
    s = await runtime.person_setting(request, who.user)
    return charts.daily_spend(await _txs(request, who, m, 1), m, s.week_start)


@router.get("/daily-spend/day", dependencies=[Depends(_gate("CHARTS"))])
async def daily_spend_day(request: Request, day: str = Query(..., pattern=r"^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$"), who: Caller = Depends(_caller)):
    """The movements behind one heatmap cell. Same transactions, same single transfer filter as `daily-spend`."""
    m = day[:7]
    accts, _, _ = await _accounts(request, who)
    return charts.day_movements(await _txs(request, who, m, 1, attributed=False), day, {a.id: a.name for a in accts})


@router.get("/waterfall", dependencies=[Depends(_gate("CHARTS"))])
async def waterfall(request: Request, month: str = Query("", pattern=f"^({_MONTH[1:-1]})?$"), who: Caller = Depends(_caller)):
    m = _month(month)
    defs, _ = await _envs(request, who) if flags.feature("ENVELOPES") else ([], {})
    fixed = [c for d in defs if not d.archived and d.kind == "fixed" for c in d.category_ids]
    return charts.waterfall(await _txs(request, who, m, 1), m, fixed)


@router.get("/affordability", dependencies=[Depends(_gate("AFFORD"))])
async def affordability(request: Request, amount: str = Query(..., max_length=20), date_: str = Query("", alias="date", max_length=10),
                        category: str = Query("", max_length=60), with_income: bool = False, who: Caller = Depends(_caller)):
    return await _afford(request, who, amount, date_, category, with_income)


# ── visible agent reads (plain text) ────────────────────────────────────────

def _eur(c: Optional[int]) -> str:
    return "-" if c is None else f"{c / 100:.2f}"


@visible.get("/native/plan/budget-status", operation_id="native_budget_status", dependencies=[Depends(_gate("ENVELOPES"))],
             response_class=PlainTextResponse, summary="The month's category limits: target, spent, available, pace and projection, with suggested limits")
async def native_budget_status(request: Request, month: str = Query("", pattern=f"^({_MONTH[1:-1]})?$"), envelope: str = Query("", max_length=60),
                               who: Caller = Depends(_caller)):
    m = _month(month)
    s = await _status(request, who, m, envelope)
    lines = [f"Budget: ERI plan, month {m}."]
    for e in s["envelopes"]:
        pace = "" if e["pace"] is None else f", pace {e['pace']:+.2f} (ahead of the calendar when positive)"
        lines.append(f"- {e['name']} [{e['kind']}]: target {e['target']:.2f}, carried in {e['carried_in']:.2f}, spent {e['spent']:.2f}, "
                     f"available {e['available']:.2f}{pace}, projected month-end spend {e['projected']:.2f}.")
    if not envelope and s["suggested"]:
        lines.append("Suggested limits (median of the last three full months): " + "; ".join(
            f"{x['category']} {x['suggested']:.2f}" + ("" if x["current"] is None else f" (now {x['current']:.2f})") for x in s["suggested"][:8]) + ".")
    lines.append("Basis: " + " ".join(s["basis"]))
    return "\n".join(lines)


@visible.get("/native/plan/can-i-afford", operation_id="native_can_i_afford", dependencies=[Depends(_gate("AFFORD"))],
             response_class=PlainTextResponse, summary="Can I afford this amount? The steps, a verdict and what is assumed or missing (read only, not advice)")
async def native_can_i_afford(request: Request, amount: str = Query(..., max_length=20), date_: str = Query("", alias="date", max_length=10),
                              category: str = Query("", max_length=60), with_income: bool = False, who: Caller = Depends(_caller)):
    r = await _afford(request, who, amount, date_, category, with_income)
    out = list(r["notices"]) + [r["text"]]
    for s in r["steps"]:
        out.append(f"  {s['term']}: {s['cents'] / 100:+.2f} ({s['basis']})")
    out.append("Assumptions: " + "; ".join(r["assumptions"]) + ".")
    if r["missing"]:
        out.append("Missing: " + "; ".join(r["missing"]) + ".")
    return "\n".join(out)


def install_visible(app: Any) -> None:
    """Registered on the app itself; LISTED in the OpenAPI document only while the plan is on (see `plan_install`)."""
    from . import plan_install
    plan_install.install(app, visible)
