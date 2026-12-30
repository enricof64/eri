# SPDX-License-Identifier: MPL-2.0
"""Cash-flow layer, slice CF0 (docs/dev/eri-finance-cashflow.md): ONE hidden route, the status of the layer.

It answers 404 unless the master flag, `FINANCE_PLAN_CASHFLOW` and the caller's own plan switch are on (the same gate as every plan route), and
then reports which parts are on. Nothing is computed here and nothing is written: the later slices add their routes behind the same gate."""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Request

from ..identity import Caller
from ..plan import flags, registry, runtime
from ..plan import ops_cashflow, store_subs  # noqa: F401  register the `roles` and `subs` stores
from . import routes as R

router = APIRouter(prefix="/app/view/v1", include_in_schema=False)


async def _caller(request: Request) -> Caller:
    return R._A().identity.identify(request)


async def _on(request: Request) -> None:
    await R._on(request)


@router.get("/cashflow/status", dependencies=[Depends(_on)])
async def status(request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    s = await runtime.gate(request, who.user, "CASHFLOW")
    if not s.cashflow_enabled:
        raise HTTPException(404, "the cash-flow layer is not turned on for this person")
    return {"capability": "cashflow", "parts": {p.lower(): flags.cashflow_part(p) for p in flags.CASHFLOW_PARTS},
            "setting": {"period_mode": s.period_mode, "notify_trend": s.notify_trend, "quiet_from": s.quiet_from, "quiet_to": s.quiet_to}}


# ── CF1: the pay period and the account roles (docs/dev/eri-finance-cashflow.md 3.1, 3.9, 4) ───────────────────────────────

HISTORY_DAYS = 400


async def _gate_roles(request: Request, who: Caller):
    """404 unless the master flag, `FINANCE_PLAN_CASHFLOW`, `FINANCE_PLAN_CASHFLOW_ROLES` and the person's own cash-flow switch are on."""
    s = await runtime.gate(request, who.user, "CASHFLOW")
    if not (s.cashflow_enabled and flags.cashflow_part("ROLES")):
        raise HTTPException(404, "the cash-flow layer is not turned on for this person")
    return s


async def _facts(request: Request, who: Caller):
    from datetime import timedelta
    from ..plan import loaders
    from ..plan.types import to_plan_txs
    A = R._A()
    today = A.oggi()
    rows, _stats, _c = await A._load_txs(request, who, today - timedelta(days=HISTORY_DAYS), today)
    accounts = await loaders.accounts_of(request, who.user)
    return today, to_plan_txs(rows), accounts


def _stream_view(s: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": s["id"], "label": s["key"], "account": s["account"], "rule": s["rule"], "anchor": s["anchor"], "jitter_days": s["jitter_days"],
            "confidence": s["confidence"], "primary": s["primary"], "occurrences": s["n"], "last": s["last_date"], "next": s["next_date"],
            "typical": round(s["median_cents"] / 100, 2)}


@router.get("/cashflow/period", dependencies=[Depends(_on)])
async def period(request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """The pay period (start, end, days left, basis) derived from the income account, with the income streams it came from. Read only."""
    from ..plan import cashflow_match
    s = await _gate_roles(request, who)
    today, txs, accounts = await _facts(request, who)
    st = await runtime.store(request, "roles", registry.FACTORIES["roles"])
    roles, sched = await st.roles(who.user), await st.schedules(who.user)
    pick = next((x.stream_id for x in sched if x.is_primary), "")
    income = [r.account_id for r in roles if r.role == "income"]
    res = await cashflow_match.pay_period(txs, list(accounts.values()), today, holidays=flags.holidays(), mode=s.period_mode, day=s.period_day,
                                          primary=pick, income=income)
    p = res["period"]
    return {"capability": "cashflow", "as_of": today.isoformat(), "engine": res["engine"], "period": {**p, "confidence": p["confidence"]},
            "streams": [_stream_view(x) for x in res["streams"]], "income_accounts": income, "estimate": False,
            "basis": "Derived from the credits of your income accounts (transfers between your own accounts, refunds and pending movements left out)."}


@router.get("/cashflow/roles", dependencies=[Depends(_on)])
async def roles(request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """The roles the person confirmed (an account may carry several: `roles`, with `role` the first of them) with how they resolve at read time, and,
    for the other accounts, what ERI suggests with its reasons. A suggestion is never applied."""
    from ..plan import cashflow_match, cashflow_period as CP
    s = await _gate_roles(request, who)
    today, txs, accounts = await _facts(request, who)
    st = await runtime.store(request, "roles", registry.FACTORIES["roles"])
    rows = [r for r in await st.roles(who.user) if r.account_id in accounts]
    mine: Dict[str, list] = {}
    for r in rows:
        mine.setdefault(r.account_id, []).append(r)
    pick = next((x.stream_id for x in await st.schedules(who.user) if x.is_primary), "")
    income = sorted(a for a, rs in mine.items() if any(r.role == "income" for r in rs))
    per = await cashflow_match.pay_period(txs, list(accounts.values()), today, holidays=flags.holidays(), mode="auto", primary=pick, income=income)
    sug = await cashflow_match.account_roles(txs, list(accounts.values()), per["streams"], today,
                                             flagged=[a for a, rs in mine.items() if any(r.role == "side_activity" for r in rs)])
    name = lambda a: accounts[a].name if a in accounts else ""   # noqa: E731
    res = CP.resolve_roles((r.account_id, r.role, r.activity_id) for r in rows)
    return {"capability": "cashflow", "as_of": today.isoformat(), "engine": sug["engine"],
            "roles": [{"account": a, "name": name(a), "role": sorted((r.role for r in rs), key=CP.ROLES.index)[0], "roles": sorted((r.role for r in rs), key=CP.ROLES.index),
                       "origin": rs[0].origin, "resolved": res.get(a)} for a, rs in sorted(mine.items())],
            "suggestions": [{"account": x["account"], "name": name(x["account"]), "role": x["role"], "roles": x.get("roles", []), "confidence": x["confidence"],
                             "reasons": x["reasons"]} for x in sug["suggestions"] if x["account"] in accounts and x["account"] not in mine],
            "unassigned": sorted(a for a in accounts if a not in mine and not accounts[a].is_card and a not in {x["account"] for x in sug["suggestions"]}),
            "note": "Nothing is applied until you confirm a role (finance_plan_write: role_set)."}


@router.get("/cashflow/transfers", dependencies=[Depends(_on)])
async def transfers(request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """Transfers between the person's own accounts (docs/dev/eri-finance-cashflow.md 24.1): the unambiguous pairs (neutral from now on, nothing stored),
    the confirm queue (every option, none chosen) and the pairs the person confirmed. Read only: confirming or refusing is the approved op
    `pair_confirm` / `pair_clear`."""
    from ..plan import cashflow_pairs
    from ..plan.types import to_plan_txs
    from datetime import timedelta
    await _gate_roles(request, who)
    A = R._A()
    today = A.oggi()
    rows, _stats, _c = await A._load_txs(request, who, today - timedelta(days=cashflow_pairs.HISTORY_DAYS), today, pairs=False)
    from ..plan import loaders
    accounts = await loaders.accounts_of(request, who.user)
    links = await loaders.link_store(request)
    st = await runtime.store(request, "roles", registry.FACTORIES["roles"])
    res = cashflow_pairs.named(await cashflow_pairs.propose(links, st, who.user, rows, accounts, today), accounts)
    stored = [{"out_tx": l.out_tx, "in_tx": l.in_tx, "kind": l.kind, "status": l.status, "amount": round(l.amount_cents / 100, 2),
               "out_name": accounts[l.out_account].name if l.out_account in accounts else "", "in_name": accounts[l.in_account].name if l.in_account in accounts else "",
               "out_day": l.out_day.isoformat() if l.out_day else "", "in_day": l.in_day.isoformat() if l.in_day else ""}
              for l in await links.links(who.user, ("auto", "confirmed")) if "cashflow_pair" in l.reason]
    return {"capability": "cashflow", "as_of": today.isoformat(), **res, "confirmed": stored,
            "note": "Both legs of a pair are left out of income, spending, spendable, budget, flows and reserves. A queue entry needs your confirmation "
                    "(finance_plan_write: pair_confirm); nothing is paired for you when more than one movement could be the other leg."}


# ── CF2: the annual and irregular recurring costs (docs/dev/eri-finance-cashflow.md 5) ─────────────────────────────────────

async def _gate_reserves(request: Request, who: Caller):
    """404 unless the master flag, `FINANCE_PLAN_CASHFLOW`, `FINANCE_PLAN_CASHFLOW_RESERVES` and the person's own cash-flow switch are on."""
    s = await runtime.gate(request, who.user, "CASHFLOW")
    if not (s.cashflow_enabled and flags.cashflow_part("RESERVES")):
        raise HTTPException(404, "the cash-flow layer is not turned on for this person")
    return s


async def _recurring_facts(request: Request, who: Caller):
    from datetime import timedelta
    from ..plan import cashflow_recurring as CR
    from ..plan.types import to_plan_txs
    A = R._A()
    today = A.oggi()
    rows, _stats, _c = await A._load_txs(request, who, today - timedelta(days=CR.HISTORY_DAYS), today, force_pairs=True)
    return today, to_plan_txs(rows)


@router.get("/cashflow/recurring", dependencies=[Depends(_on)])
async def recurring(request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """The review queue: annual and irregular candidates with their range, season, drift and reasons, and the regularity profiles. Read only: a
    candidate is never counted and never creates a reserve; accepting is the approved op `recurring_set`."""
    from ..plan import cashflow_recurring as CR
    await _gate_reserves(request, who)
    today, txs = await _recurring_facts(request, who)
    store = await runtime.store(request, "subs", registry.FACTORIES["subs"])
    occ = await _occurrence_rows(request, who, today, txs, store)
    return {"capability": "cashflow", **await CR.queue(store, who.user, txs, today, occurrences=occ)}


# ── CF3: occurrence states of the recurring items (docs/dev/eri-finance-cashflow.md 7, 8) ─────────────────────────────────

async def _occurrence_rows(request: Request, who: Caller, today, txs, store):
    """The person's occurrence rows (late, missing, changed...), from the SAME rows the screens read (own transfers already paired and left out)."""
    from datetime import timedelta
    from ..native.store import StoreError
    from ..plan import cashflow_occurrence as CO
    try:
        occ = await runtime.store(request, "occ", registry.FACTORIES["occ"])
        s = await runtime.person_setting(request, who.user)
        recent = [t for t in txs if (today - t.day).days <= CO.HISTORY_DAYS]
        return (await CO.read(store, occ, who.user, recent, today, auto=bool(s.transfers_auto)))["occurrences"]
    except StoreError:
        return None             # the decisions are not reachable: the profiles stay as the dates show them


async def _occurrence_facts(request: Request, who: Caller):
    from datetime import timedelta
    from ..plan import cashflow_occurrence as CO
    from ..plan.types import to_plan_txs
    A = R._A()
    today = A.oggi()
    rows, _stats, _c = await A._load_txs(request, who, today - timedelta(days=CO.HISTORY_DAYS), today, force_pairs=True)
    return today, to_plan_txs(rows)


@router.get("/cashflow/occurrences", dependencies=[Depends(_on)])
async def occurrences(request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """The expected payments of the person's ACTIVE recurring items between 45 days ago and 120 days ahead, each with its state: expected, paid, changed,
    early, late, missing, duplicate, skipped, manual_paid, and `suggested` or `review` when ERI proposes a movement and waits for the person. Read only:
    marking a bill as paid, skipping, confirming or refusing a movement is the approved op `occurrence_set`. Nothing is counted in any number yet."""
    from ..plan import cashflow_occurrence as CO
    s = await _gate_reserves(request, who)
    today, txs = await _occurrence_facts(request, who)
    items = await runtime.store(request, "subs", registry.FACTORIES["subs"])
    occ = await runtime.store(request, "occ", registry.FACTORIES["occ"])
    got = await CO.read(items, occ, who.user, txs, today, auto=bool(s.transfers_auto))
    return {"capability": "cashflow", **got,
            "basis": "Derived from your active recurring items and the booked payments of your accounts (transfers between your own accounts left out). "
                     "A suggested payment waits for your confirmation unless automatic matching is on."}


# ── CF4: the reserves and the cap on the irregular costs (docs/dev/eri-finance-cashflow.md 5.5, 6) ───────────────────────

async def _reserve_facts(request: Request, who: Caller):
    """(today, the person's rows after the own-transfer pairing over the last 4 months, the pay-period answer, the plan setting)."""
    from datetime import timedelta
    from ..plan import cashflow_match
    from ..plan.types import to_plan_txs
    A = R._A()
    today = A.oggi()
    rows, _stats, _c = await A._load_txs(request, who, today - timedelta(days=400), today, force_pairs=True)
    txs = to_plan_txs(rows)
    from ..plan import loaders
    accounts = await loaders.accounts_of(request, who.user)
    st = await runtime.store(request, "roles", registry.FACTORIES["roles"])
    s = await runtime.person_setting(request, who.user)
    roles = await st.roles(who.user)
    pick = next((x.stream_id for x in await st.schedules(who.user) if x.is_primary), "")
    income = sorted({r.account_id for r in roles if r.role == "income"})
    pay = await cashflow_match.pay_period(txs, list(accounts.values()), today, holidays=flags.holidays(), mode=s.period_mode, day=s.period_day, primary=pick, income=income)
    return today, txs, pay, s


@router.get("/cashflow/reserves", dependencies=[Depends(_on)])
async def reserves(request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """The reserves the person switched on: per reserve the planned amount, the due date, what is earmarked and funded, what to set aside this payday, the status;
    the irregular costs with their cap against discretionary spending. An estimate, read only: switching a reserve on is the approved op `reserve_set`, an earmark on a
    savings account is `earmark_set`. Nothing is moved and no other number changes."""
    from ..plan import cashflow_reserves as CRes
    s = await _gate_reserves(request, who)
    today, txs, pay, setting = await _reserve_facts(request, who)
    items = await runtime.store(request, "subs", registry.FACTORIES["subs"])
    res = await runtime.store(request, "reserve", registry.FACTORIES["reserve"])
    got = await CRes.read(items, res, who.user, txs, today, pay, holidays=flags.holidays(), min_runway=s.min_runway_periods, cap_bp=s.irregular_cap_bp)
    return {"capability": "cashflow", **got}


# ── CF5: the spendable amount (docs/dev/eri-finance-cashflow.md 3.2, 3.8, 3.9) ────────────────────────────────────────────

async def _gate_plan(request: Request, who: Caller):
    """404 unless the master flag, `FINANCE_PLAN_CASHFLOW`, `FINANCE_PLAN_CASHFLOW_PLAN` and the person's own cash-flow switch are on."""
    s = await runtime.gate(request, who.user, "CASHFLOW")
    if not (s.cashflow_enabled and flags.cashflow_part("PLAN")):
        raise HTTPException(404, "the cash-flow layer is not turned on for this person")
    return s


async def spendable_for(request: Request, who: Caller, s) -> Dict[str, Any]:
    """The spendable amount of the person: ONE computation, read by the route, by the budget's envelope status and by whatever comes next (the Allocation). Read only."""
    from datetime import timedelta
    from ..books import attribution
    from . import recurring_shares
    from ..plan import cashflow_pairs, cashflow_spendable as CS, cashflow_spendable_read as CSR, loaders, store_goal  # noqa: F401  (registers the `goalsrc` store)
    from ..plan import envelopes as ev
    from . import plan_env_routes as PE
    today, txs, pay, setting = await _reserve_facts(request, who)
    accounts = await loaders.accounts_of(request, who.user)
    _accts, bal, last = await PE._accounts(request, who)
    bal = await attribution.scale_balances(request, who.user, bal, today)
    st = await runtime.store(request, "roles", registry.FACTORIES["roles"])
    roles = [(r.account_id, r.role, r.activity_id) for r in await st.roles(who.user) if r.account_id in accounts] if flags.cashflow_part("ROLES") else []
    schedules = await st.schedules(who.user)
    A = R._A()
    raw, _stats, _c = await A._load_txs(request, who, today - timedelta(days=CSR.FLOW_BACK_DAYS), today, pairs=False)
    links = await loaders.link_store(request)
    found = await cashflow_pairs.propose(links, st, who.user, raw, accounts, today)
    pairs = list(found.get("pairs", ()))
    pairs += [{"out_account": l.out_account, "in_account": l.in_account, "amount_cents": l.amount_cents, "out_day": l.out_day.isoformat()}
              for l in await links.links(who.user, ("confirmed",)) if "cashflow_pair" in l.reason and l.out_day]
    env_rows = []
    if await runtime.is_on(request, who.user, "ENVELOPES"):
        defs, ov = await PE._envs(request, who)
        env_rows = ev.month_view(defs, await PE._txs(request, who, today.strftime("%Y-%m")), today.strftime("%Y-%m"), today, ov)
    got = await CSR.assemble(person=who.user, today=today, pay=pay, txs=txs, accounts=accounts, balances=bal, last_booked=last, roles=roles, schedules=schedules,
                             items_store=await runtime.store(request, "subs", registry.FACTORIES["subs"]), occ_store=await runtime.store(request, "occ", registry.FACTORIES["occ"]),
                             reserve_store=await runtime.store(request, "reserve", registry.FACTORIES["reserve"]), goal_store=await runtime.store(request, "goalsrc", registry.FACTORIES["goalsrc"]),
                             pairs=pairs, env_rows=env_rows, auto=bool(s.transfers_auto), holidays=flags.holidays(), min_runway=s.min_runway_periods, cap_bp=s.irregular_cap_bp,
                             stale_days=flags.stale_days(), month_mode=s.month_mode, activity_sweep_cents=s.activity_sweep_cents,
                             attr=await attribution.household_attr(request, who.user), sweep_months=flags.sweep_months() if flags.cashflow_part("SWEEP") else 0,
                             shares=await recurring_shares.load(request, who.user, today))       # the quota of the recurring rows (SPEC 1010.1)
    out = CS.spendable(got["inputs"])
    out["notes"] = out["notes"] + got["notes"]
    out["engine"] = got["engine"]
    out["as_of"] = today.isoformat()
    return out


@router.get("/cashflow/spendable", dependencies=[Depends(_on)])
async def spendable(request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """The spendable amount: «available until payday» (cash, with the daily allowance) and «spendable this month» (the income plan), with every term and the bills,
    reserves, goals and debts behind them. Money is whole cents. An estimate, read only: nothing is moved and no other number changes; the terms come from the personal pool
    (the roles you confirmed), the occurrences of your recurring items, your reserves, a goal's standing contribution (`goal_contribution_set`) and a debt's minimum (`debt_terms_set`)."""
    s = await _gate_plan(request, who)
    return {"capability": "cashflow", "unit": "cents", **await spendable_for(request, who, s),
            "basis": "Computed once, on the cash side, from the accounts of your personal pool. The buffer and your usual variable spending are not in the headline. "
                     "Transfers between your own accounts are neither income nor spending."}
