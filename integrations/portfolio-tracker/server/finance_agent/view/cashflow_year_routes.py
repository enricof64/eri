# SPDX-License-Identifier: MPL-2.0
"""Cash-flow layer, slice CF7 (docs/dev/eri-finance-cashflow.md 6.5, 9.4, 9.5, 10.7): the year view of the big expenses and the trend alerts. Hidden routes:

* `GET /cashflow/year?months=` behind `FINANCE_PLAN_CASHFLOW_YEAR`: the next 12 months (up to 18) of big expenses with the projected cash before each, its status, the monthly
  set-aside it needs and why; the month strip. Read only.
* `GET /cashflow/alerts` behind `FINANCE_PLAN_CASHFLOW_ALERTS` (and the year part): the person's alert settings, the derived cards (always, notified or not), what is due now,
  and the memory of what was sent. Read only.
* `POST /cashflow/alerts/run` behind the same: one pass for the caller (the host's nightly job and the one after a sync call it per person): decides, delivers ONE digest through
  brain-assist's notify, keeps the rows only when it was delivered. With the notification switches off it delivers nothing.

Writes are the person's own: the thresholds, quiet hours and switches go through `PUT /native/plan/setting`; a snooze is the approved op `alert_snooze`."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from ..identity import Caller
from ..plan import cashflow_alerts as AL, flags, registry, runtime
from ..plan import ops_cashflow, store_alert, store_goal, store_subs  # noqa: F401  register the stores
from . import cashflow_routes as CF, routes as R

router = APIRouter(prefix="/app/view/v1", include_in_schema=False)
PATHS = 1000


async def _caller(request: Request) -> Caller:
    return R._A().identity.identify(request)


async def _on(request: Request) -> None:
    await R._on(request)


async def _gate(request: Request, who: Caller, *parts: str):
    """404 unless the master flag, `FINANCE_PLAN_CASHFLOW`, every named part and the person's own cash-flow switch are on."""
    s = await runtime.gate(request, who.user, "CASHFLOW")
    if not (s.cashflow_enabled and all(flags.cashflow_part(p) for p in parts)):
        raise HTTPException(404, "the cash-flow layer is not turned on for this person")
    return s


async def _monthly_ref(request: Request, who: Caller, s) -> Optional[int]:
    """The person's monthly spendable (the base of `big_expense_ratio`), from the CF5 computation when that part is on; None otherwise (the reserves are still big expenses)."""
    if not flags.cashflow_part("PLAN"):
        return None
    try:
        out = await CF.spendable_for(request, who, s)
        m = (out.get("month") or {}).get("spendable_month_cents")
        return int(m) if isinstance(m, int) else None
    except Exception:  # noqa: BLE001 - a failed spendable never takes the year view down
        return None


async def year_for(request: Request, who: Caller, s, months: int, paths: int = PATHS, env=None, transport=None) -> Dict[str, Any]:
    from ..books import attribution
    from . import recurring_shares
    from ..plan import cashflow_engine, cashflow_pairs, cashflow_spendable_read as CSR, cashflow_year as CY, loaders, read_afford
    from . import plan_env_routes as PE
    today, txs, pay, setting = await CF._reserve_facts(request, who)
    accounts = await loaders.accounts_of(request, who.user)
    _accts, bal, last = await PE._accounts(request, who)
    bal = await attribution.scale_balances(request, who.user, bal, today)
    st = await runtime.store(request, "roles", registry.FACTORIES["roles"])
    roles = [(r.account_id, r.role, r.activity_id) for r in await st.roles(who.user) if r.account_id in accounts] if flags.cashflow_part("ROLES") else []
    A = R._A()
    raw, _stats, _c = await A._load_txs(request, who, today - timedelta(days=CSR.FLOW_BACK_DAYS), today, pairs=False)
    links = await loaders.link_store(request)
    found = await cashflow_pairs.propose(links, st, who.user, raw, accounts, today)
    pairs = list(found.get("pairs", ()))
    pairs += [{"out_account": l.out_account, "in_account": l.in_account, "amount_cents": l.amount_cents, "out_day": l.out_day.isoformat()}
              for l in await links.links(who.user, ("confirmed",)) if "cashflow_pair" in l.reason and l.out_day]
    buffer = int(round(setting.buffer_value * 100)) if setting.buffer_mode == "amount" else int(round(setting.buffer_value * read_afford.essential_month(txs, today)))
    built = await CY.assemble(person=who.user, today=today, months=months, pay=pay, txs=txs, accounts=accounts, balances=bal, last_booked=last, roles=roles,
                              schedules=await st.schedules(who.user), items_store=await runtime.store(request, "subs", registry.FACTORIES["subs"]),
                              occ_store=await runtime.store(request, "occ", registry.FACTORIES["occ"]), reserve_store=await runtime.store(request, "reserve", registry.FACTORIES["reserve"]),
                              goal_store=await runtime.store(request, "goalsrc", registry.FACTORIES["goalsrc"]), pairs=pairs, buffer_cents=buffer,
                              monthly_ref_cents=await _monthly_ref(request, who, s), ratio_bp=setting.big_expense_ratio_bp, paths=paths, auto=bool(s.transfers_auto),
                              holidays=flags.holidays(), stale_days=flags.stale_days(), min_runway=setting.min_runway_periods, cap_bp=setting.irregular_cap_bp, env=env,
                              transport=transport, attr=await attribution.household_attr(request, who.user),
                              sweep_months=flags.sweep_months() if flags.cashflow_part("SWEEP") else 0,
                              shares=await recurring_shares.load(request, who.user, today))       # the quota of the recurring rows (SPEC 1010.1)
    try:
        res = await cashflow_engine.coverage(built["params"], env=env, transport=transport)
    except ValueError as e:
        raise HTTPException(422, str(e)[:200]) from None
    year = CY.present(res, built, today)
    year["_today"] = today
    year["_facts"] = (txs, pay, setting)
    return year


def _public(year: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in year.items() if not k.startswith("_")}


@router.get("/cashflow/year", dependencies=[Depends(_on)])
async def year(request: Request, months: int = Query(12, ge=1, le=18), who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """The big expenses of the next `months` months (12 by default, up to 18): per expense its date window, expected amount and range, probability, reserve and funded part, the
    projected cash of its paying pool on the day before, the margin, the status (`covered`, `watch`, `short`), the monthly set-aside it needs and the explanation (the dominant
    driver and the three levers, with their arithmetic); the month strip of the big totals and each pool's month-end cash. An estimate, read only; money is whole cents."""
    s = await _gate(request, who, "YEAR")
    return {"capability": "cashflow", "unit": "cents", **_public(await year_for(request, who, s, months)),
            "basis": "Built from your reserves, recurring bills, income and the trend of your variable spending over the last full months. It is a projection with its assumptions, "
                     "not a promise: it shows the numbers and the levers, it does not recommend."}


async def _items(request: Request, who: Caller, s, y: Dict[str, Any]):
    from ..plan import cashflow_reserves as CRes, cashflow_year as CY
    items = CY.alert_items(y)
    if flags.cashflow_part("RESERVES"):
        txs, pay, setting = y["_facts"]
        got = await CRes.read(await runtime.store(request, "subs", registry.FACTORIES["subs"]), await runtime.store(request, "reserve", registry.FACTORIES["reserve"]), who.user, txs,
                              y["_today"], pay, holidays=flags.holidays(), min_runway=setting.min_runway_periods, cap_bp=setting.irregular_cap_bp)
        items += CY.reserve_items(got, y["_today"])
    return items


def _now(request: Request) -> datetime:
    f = getattr(request.app.state, "cf_now", None)
    return f() if callable(f) else datetime.now(timezone.utc)


@router.get("/cashflow/alerts", dependencies=[Depends(_on)])
async def alerts(request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """Your alert settings, the derived cards (shown whether or not you turned notifications on), what would be sent now and why it waits (quiet hours, the daily cap, a snooze),
    and what was sent before. Read only."""
    s = await _gate(request, who, "YEAR", "ALERTS")
    y = await year_for(request, who, s, 12)
    k = AL.knobs_of(y["_facts"][2])
    store = await runtime.store(request, "alert", registry.FACTORIES["alert"])
    now = _now(request)
    d = AL.decide(await _items(request, who, s, y), await store.states(who.user), k, now, y["_today"])
    return {"capability": "cashflow", "unit": "cents", "estimate": True, "as_of": y["as_of"],
            "setting": {"notify_trend": k.trend, "notify_reserve": k.reserve, "quiet_from": k.quiet_from, "quiet_to": k.quiet_to, "tz": k.tz or "UTC", "short_days": k.short_days,
                        "watch_days": k.watch_days, "final_days": k.final_days, "last_days": k.last_days, "daily_cap": k.daily_cap, "repeat_days": k.repeat_days,
                        "reserve_lead_days": k.reserve_lead_days},
            "quiet_now": AL.in_quiet(now, k), "cards": d["cards"], "due": d["due"], "back_on_track": d["back"], "deferred": d["deferred"],
            "state": [{"item": r.item_ref, "last_status": r.last_status, "last_sent_at": r.last_sent_at.isoformat() if r.last_sent_at else None, "last_margin_cents": r.last_margin_cents,
                       "threshold": r.last_threshold, "snoozed_until": r.snoozed_until.isoformat() if r.snoozed_until else None} for r in await store.states(who.user)],
            "basis": "The cards come from the projection of the year view; they are estimates. A notification goes out only if you turned it on, never in quiet hours, and at most "
                     f"{k.daily_cap} a day."}


@router.post("/cashflow/alerts/run", dependencies=[Depends(_on)])
async def alerts_run(request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    """One pass of the alerts for YOU: evaluates, and, if you turned the notifications on and it is not quiet, delivers one digest through ERI's notifications. The host calls it
    once a night and after a sync, for each person who turned the layer on. It stores nothing unless the digest was delivered, and sends nothing twice."""
    s = await _gate(request, who, "YEAR", "ALERTS")
    setting = await runtime.person_setting(request, who.user)
    if not (setting.notify_trend or setting.notify_reserve):
        return {"capability": "cashflow", "enabled": False, "delivered": False, "items": 0, "back_on_track": 0, "deferred": None, "cards": 0}
    y = await year_for(request, who, s, 12)
    notifier = getattr(request.app.state, "cf_notifier", None)
    if notifier is None:
        from ..native.syncjob import AssistNotifier
        notifier = AssistNotifier.from_env()
    store = await runtime.store(request, "alert", registry.FACTORIES["alert"])
    res = await AL.deliver(store, who.user, await _items(request, who, s, y), AL.knobs_of(y["_facts"][2]), _now(request), y["_today"], notifier)
    return {"capability": "cashflow", **res}
