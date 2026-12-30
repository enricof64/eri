# SPDX-License-Identifier: MPL-2.0
"""Feeds the cash forecast and the calendar from what the person has (docs/dev/eri-finance-cashflow.md 7, 9, 3.5, 10.9, slice CF6). The calendar and the forecast read the
SAME item list, so they cannot disagree: the occurrences of CF3 (expected and late bills, manual-paid ones the bank has not booked yet, recurring income), the confirmed income
schedules, the standing own transfers (the household contribution and the contribution to a goal's savings account), the debt minimums and the variable spend of the last
12 months. Roles are pools (3.9): the personal pool is income + spending, the household pool the shared account, savings, one activity pool; every item is paid from the pool
of its account. Read only, nothing is moved: reserve set-asides are earmarks, never outflows, and are returned as their own line.

`assemble` returns the `cf_forecast` request (`params`) and the items the calendar lists; `present` turns the engine's answer into the screen's: `low`, `expected` and
`high` are the 10th, 50th and 90th percentile (the deterministic line has the three equal)."""
from __future__ import annotations

import hashlib
from datetime import date, timedelta
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from . import cashflow_occurrence as CO, cashflow_spendable_read as CSR, cashflow_sweep as SW, recurring_share as RS
from .cashflow_forecast import add_months
from .merchants import normalise
from .types import PlanAccount, PlanTx

HISTORY_DAYS = 365
MAX_HISTORY = 800
LIVE = ("expected", "late")
POOL_ORDER = ("personal", "personal_income", "household", "activity", "savings")
TOP_UP_MONTHS = 3


def seed_of(person: str, today: date) -> int:
    """One seed per person and day: the same request gives the same bytes within a day, another day another world."""
    return int(hashlib.sha1(f"{person}|{today.isoformat()}".encode()).hexdigest()[:12], 16)


def pool_name(pool: str) -> Optional[str]:
    if pool in ("personal", "personal_income", "household", "savings"):
        return pool
    return "activity" if pool.startswith("activity") else None


def split_pools(pools: Mapping[str, Mapping[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """`split_personal` (3.9): the accounts the person tagged ONLY as income form the pool `personal_income`; every other account of the personal pool, the ones tagged as
    spending (with or without income) and the untagged ones, stay in `personal`. Both are of kind `personal`; the standing top-up joins them (`top_up`)."""
    return {a: ({**i, "pool": "personal_income"} if i["pool"] == "personal" and "income" in i.get("roles", ()) and "spending" not in i.get("roles", ()) else dict(i)) for a, i in pools.items()}


def top_up(pairs: Sequence[Mapping[str, Any]], pools: Mapping[str, Mapping[str, Any]], today: date, first_day: Optional[date]) -> Optional[Tuple[int, date, bool]]:
    """The standing top-up of the spending pool from the income pool: the person's own transfers `personal_income` -> `personal` of the last three full months (a pool
    flow after the pairing of 24.1: never income, never spend). `(monthly cents, the next usual day, already booked this month)`, None when none was seen."""
    flows = [f for f in CSR._flow_pairs(pairs, pools) if f[2] == "personal_income" and f[3] == "personal"]
    full = [(y, m) for y, m in CSR._months(today, TOP_UP_MONTHS) if first_day is None or date(y, m, 1) >= first_day]
    by_month: Dict[Tuple[int, int], int] = {}
    for d, c, _a, _b in flows:
        by_month[(d.year, d.month)] = by_month.get((d.year, d.month), 0) + c
    seen = [by_month[k] for k in full if k in by_month]
    if not seen:
        return None
    days = sorted(d.day for d, _, _, _ in flows if (d.year, d.month) in full)
    due = CSR._clamp(today.year, today.month, days[len(days) // 2])
    booked = (today.year, today.month) in by_month
    if due < today or booked:
        due = CSR._clamp(today.year + (today.month == 12), today.month % 12 + 1, days[len(days) // 2])
    return sum(seen) // len(seen), due, booked


def variable_history(rows: Iterable[Tuple[date, int, str, str]], fixed: Iterable[Tuple[str, str]], personal: Iterable[str], today: date) -> Tuple[List[int], Optional[date]]:
    """The daily variable spend of the personal pool over the last 12 months (9.1): outflows after the own-transfer pairing, without transfers, investments, pending rows
    and the payments of the active recurring items (fixed costs), a day with no spend counting as 0. `(values, the date of the first value)`; empty when the history
    does not cover a full week."""
    fx, acc = frozenset(fixed), frozenset(personal)
    rows = list(rows)
    if not rows:
        return [], None
    first = max(min(d for d, _, _, _ in rows), today - timedelta(days=HISTORY_DAYS))
    n = (today - first).days
    if n < 7:
        return [], None
    n = min(n, MAX_HISTORY)
    start = today - timedelta(days=n)
    per = [0] * n
    for d, c, k, a in rows:
        if a in acc and c < 0 and start <= d < today and not (k and (k, a) in fx):
            per[(d - start).days] -= c
    return per, start


def _income_items(schedules: Sequence[Any], streams: Sequence[Mapping[str, Any]], today: date, last: date, hol: frozenset) -> Tuple[List[Dict[str, Any]], List[str]]:
    by = {s["id"]: s for s in streams}
    out: List[Dict[str, Any]] = []
    notes: List[str] = []
    for sch in sorted(schedules, key=lambda s: s.stream_id):
        s = by.get(sch.stream_id)
        if s is None:
            notes.append("a confirmed income schedule has no stream in the history now: it is not in the forecast")
            continue
        if sch.rule_kind == "irregular":
            notes.append("an irregular income is not in the forecast")
            continue
        cents = int(s["median_cents"])
        jit = max(0, int(sch.jitter_days or 0))
        y, m = today.year, today.month
        dates: List[date] = []
        if sch.rule_kind == "every_n_weeks":
            dates = CSR._income_dates(sch, s, today, last, hol)
        else:
            while date(y, m, 1) <= last:
                dates += CSR._income_dates(sch, s, date(y, m, 1), date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1), hol)
                y, m = y + (m == 12), m % 12 + 1
        conf = max(0.5, min(0.99, (sch.confidence_bp if sch.confidence_bp is not None else 9000) / 10000))
        for i, d in enumerate(sorted(x for x in dates if today - timedelta(days=jit) <= x <= last)):
            out.append({"id": f"income:{sch.stream_id}:{i}", "kind": "income", "window": [(d - timedelta(days=jit)).isoformat(), (d + timedelta(days=jit)).isoformat()],
                        "low_cents": cents, "expected_cents": cents, "high_cents": cents, "p": conf, "_label": s["key"], "_source": "income", "_account": sch.account_id,
                        "_state": "expected", "_primary": sch.is_primary, "_date": d.isoformat()})
    return out, notes


async def assemble(*, person: str, today: date, days: int, paths: int, pay: Mapping[str, Any], txs: Sequence[PlanTx], accounts: Mapping[str, PlanAccount],
                   balances: Mapping[str, Optional[int]], last_booked: Mapping[str, Optional[date]], roles: Iterable[Tuple[str, str, Optional[int]]], schedules: Sequence[Any],
                   items_store, occ_store, reserve_store, goal_store, pairs: Sequence[Mapping[str, Any]], buffer_cents: int = 0, auto: bool = False, holidays: Iterable[date] = (),
                   stale_days: int = 3, split_personal: bool = False, attr=None, env=None, transport=None, income_model: Optional[Mapping[str, Any]] = None, sweep_months: int = 0,
                   shares: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    hol = frozenset(holidays)
    last = today + timedelta(days=days)
    pools = merged = CSR.pools_of(accounts, roles)
    if split_personal:
        pools = split_pools(pools)
    L, stale, missing = CSR.liquidity(accounts, pools, balances, last_booked, today, stale_days)
    gaps = list(missing)
    start: Dict[str, int] = {}
    for a, info in sorted(pools.items()):
        name = pool_name(info["pool"])
        if name is None or a not in accounts or accounts[a].is_card:
            continue
        if name in ("personal", "personal_income"):
            if info["liquidity"] != "spendable":
                continue
            if split_personal:
                start[name] = start.get(name, 0) + (balances.get(a) or 0)       # a balance that is missing is already in `gaps` (CSR.liquidity)
            else:
                start["personal"] = L or 0
            continue
        b = balances.get(a)
        if b is None:
            gaps.append(f"{accounts[a].name or a} has no balance: its pool starts at zero")
        start[name] = start.get(name, 0) + (b or 0)
    start.setdefault("personal", 0)
    order = [n for n in POOL_ORDER if n in start]
    pool_rows = [{"id": n, "kind": "personal" if n == "personal_income" else n, "start_balance_cents": start[n], "buffer_cents": buffer_cents if n == "personal" else 0} for n in order]
    items_in = await items_store.items(person)
    item_of = {i.sid: i for i in items_in}
    recent = [t for t in txs if (today - t.day).days <= CO.HISTORY_DAYS]
    occ = await CO.read(items_store, occ_store, person, recent, today, auto=auto, env=env, transport=transport)
    goals = await goal_store.goals(person)
    debts = RS.scale_debts(await goal_store.debts(person), (shares or {}).get("loans", ()))       # SPEC 1010.1: a loan's instalment at the person's quota
    carried = {g.recurring_sid for g in goals if g.recurring_sid} | {d.recurring_sid for d in debts if d.recurring_sid}
    items: List[Dict[str, Any]] = []
    cents = lambda v: int(round(v * 100))   # noqa: E731
    for r in occ["occurrences"]:
        it = item_of.get(r["sid"])
        if it is None:
            continue
        name = pool_name(pools.get(it.account, {}).get("pool", "personal" if not pools else "other"))
        if name is None or name not in start:
            continue
        due = date.fromisoformat(r["due"])
        kind = "income" if r["direction"] == "in" else "bill"
        mine = lambda v, _r=r, _it=it: RS.occurrence_part(cents(_r["expected"]), cents(v), {"direction": _r["direction"], "cadence": _it.cadence, "account_id": _it.account}, today, shares)  # noqa: E731
        base = {"id": r["occ"], "kind": kind, "pool": name, "p": 1.0, "_label": r["label"], "_source": "item", "_account": it.account, "_state": r["state"], "_sid": r["sid"],
                "_covered": "goal" if r["sid"] in {g.recurring_sid for g in goals} else ("debt" if r["sid"] in carried else "")}
        if r["state"] == "manual_paid" and name == "personal" and kind == "bill":
            c = mine(r.get("manual_paid_amount", r["expected"]))
            items.append({**base, "id": r["occ"] + ":manual", "window": [today.isoformat()] * 2, "low_cents": c, "expected_cents": c, "high_cents": c})
            continue
        if r["state"] not in LIVE:
            continue
        w = [max(date.fromisoformat(r["window"]["from"]), today).isoformat(), r["window"]["to"]] if r["state"] == "expected" else [today.isoformat()] * 2
        if date.fromisoformat(w[1]) < today or date.fromisoformat(w[0]) > last:
            continue
        items.append({**base, "window": w, "low_cents": mine(r["low"]), "expected_cents": mine(r["expected"]), "high_cents": mine(r["high"])})
    inc, notes = _income_items(schedules, pay.get("streams", ()), today, last, hol)
    if income_model and income_model.get("income"):                       # CF16: confirmed income versions take precedence over the income guessed from the transactions (25.4a)
        inc, notes = [dict(i) for i in income_model["income"]], list(income_model.get("notes", ()))
    for i in inc:
        i["pool"] = (lambda p: p if p in start else "personal")(pool_name(pools.get(i["_account"], {}).get("pool", "personal")) or "personal")
    items += inc
    items += [{**b, "pool": "personal"} for b in (income_model or {}).get("bills", ())]       # the tax balance on its window, a bill of the pool that pays (27.4)
    transfers: List[Dict[str, Any]] = []
    pay_dates = sorted(date.fromisoformat(i["_date"]) for i in inc if i["_primary"])
    first_pay = pay_dates[0] if pay_dates else None
    h = CSR.household(pairs, merged, txs, today, min((t.day for t in txs), default=None), attr)
    if "household" in start and h.basis != "none" and h.monthly_cents > 0:
        due = h.due if h.basis == "transfer" and h.due else date(today.year + (today.month == 12), today.month % 12 + 1, 1)
        if h.basis == "transfer" and h.booked_this_month and due.month == today.month:
            due = add_months(due, 1)
        transfers.append({"id": "household", "from": "personal", "to": "household", "window": [due.isoformat()] * 2, "expected_cents": h.monthly_cents, "p": 1.0,
                          "repeat": {"every_months": 1}, "_label": "household contribution" + ((" (your attributed share)" if h.attributed else f" (assumed {h.assumed_bp / 100:g}% share)") if h.basis == "share" else ""), "_source": "household"})
    if split_personal and "personal_income" in start:
        tu = top_up(pairs, pools, today, min((t.day for t in txs), default=None))
        if tu is not None and tu[0] > 0:
            transfers.append({"id": "top_up", "from": "personal_income", "to": "personal", "window": [tu[1].isoformat()] * 2, "expected_cents": tu[0], "p": 1.0,
                              "repeat": {"every_months": 1}, "_label": "top-up of the spending accounts", "_source": "top_up"})
        else:
            notes.append("the personal pool is split but no standing top-up from the income accounts was seen in the last three full months: the spending accounts run on their own balance and may look short")
    day_one = date(today.year + (today.month == 12), today.month % 12 + 1, 1)
    for g in goals:
        if g.achieved or g.recurring_sid:
            continue
        when = [(d, False) for d in pay_dates] if g.kind == "per_payday" and pay_dates else [(first_pay or day_one, True)]       # a per-payday goal at every payday, a monthly one once a month
        for n, (due, monthly) in enumerate(when):
            row = {"id": f"goal:{g.goal_id}:{n}", "window": [due.isoformat()] * 2, "p": 1.0, "_label": g.name, "_source": "goal", **({"repeat": {"every_months": 1}} if monthly else {})}
            if "savings" in start:
                transfers.append({**row, "from": "personal", "to": "savings", "expected_cents": g.contribution_cents})
            else:
                items.append({**row, "kind": "bill", "pool": "personal", "low_cents": g.contribution_cents, "expected_cents": g.contribution_cents, "high_cents": g.contribution_cents,
                              "_account": "", "_state": "expected"})
    for d in debts:
        if d.recurring_sid:
            continue
        due = d.next_due
        if due is None and d.due_day:
            due = CSR._clamp(today.year, today.month, d.due_day)
            if due < today:
                due = CSR._clamp(today.year + (today.month == 12), today.month % 12 + 1, d.due_day)
        if due is None:
            notes.append("a debt minimum has no date: it is not in the forecast")
            continue
        out_cents = d.min_payment_cents + d.insurance_cents(due)       # the insurance in force at the next due date, apart from principal + interest
        items.append({"id": f"debt:{d.id}", "kind": "bill", "pool": "personal", "window": [due.isoformat()] * 2, "low_cents": out_cents, "expected_cents": out_cents,
                      "high_cents": out_cents, "p": 1.0, "repeat": {"every_months": 1}, "_label": d.label or "debt", "_source": "debt", "_account": "", "_state": "expected"})
    if sweep_months:                                                       # the side activity's sweeps to the personal pool, learned from history (cashflow_sweep)
        learned = SW.learn(pairs, pools, today, sweep_months)
        notes += SW.notes_for(learned, today)
        if learned is not None:
            row = SW.forecast_item(learned, today, "activity" in start)
            (transfers if "from" in row else items).append(row)
    pa = {a for a, p in pools.items() if p["pool"] == "personal"}
    rows = [(t.day, t.cents, normalise(t.desc or t.merchant).key, t.account) for t in txs if not t.pending and t.tipo not in ("trasferimento", "investimento")]
    hist, first = variable_history(rows, [(i.key, i.account) for i in items_in if i.state == "active" and i.direction == "out" and i.key], pa, today)
    clean_items = [{k: v for k, v in i.items() if not k.startswith("_")} for i in items]
    clean_tr = [{k: v for k, v in t.items() if not k.startswith("_")} for t in transfers]
    params: Dict[str, Any] = {"today": today.isoformat(), "horizon_days": days, "seed": seed_of(person, today), "paths": paths, "pools": pool_rows, "items": clean_items,
                              "transfers": clean_tr, "period_days": int(pay["period"]["days_left"])}
    if hist:
        params["variable"] = {"daily_history_cents": hist, "dates_from": first.isoformat(), "weekday_aware": True, "pool": "personal"}
    else:
        gaps.append("no variable spending history: the forecast carries only the known bills and income")
    funded = sum(e.amount_cents for e in await reserve_store.earmarks(person))
    return {"params": params, "listed": items + transfers, "notes": notes, "gaps": gaps, "stale": stale, "earmarked_cents": funded}


def warning(low: Mapping[str, Any], buffer_cents: int) -> Dict[str, Any]:
    """3.5: words, never colour alone, and a statement about the forecast; it says nothing about what to do."""
    d, p50, p10 = low["date"], low["p50_cents"], low["p10_cents"]
    if p50 < 0:
        return {"level": "below_zero", "date": d, "text": f"your cash may go below zero on {d}"}
    if p50 < buffer_cents:
        return {"level": "below_buffer", "date": d, "text": f"your lowest day is below your buffer on {d}"}
    if p10 < buffer_cents:
        return {"level": "may_dip", "date": d, "text": f"your lowest day may dip below your buffer on {d}"}
    return {"level": "none", "date": d, "text": ""}


def _row(r: Mapping[str, Any]) -> Dict[str, Any]:
    return {"date": r["date"], "low_cents": r["p10_cents"], "expected_cents": r["p50_cents"], "high_cents": r["p90_cents"]}


def present(res: Mapping[str, Any], built: Mapping[str, Any], buffer_cents: int, today: date) -> Dict[str, Any]:
    """The screen's answer: per pool the bands (`low` = p10, `expected` = p50, `high` = p90), the lowest day with its words, the first day under the buffer, and the
    calendar (the same items, by week, with the personal pool's expected balance at the end of the week)."""
    pools = []
    for p in res["pools"]:
        low = p["lowest_day"]
        pools.append({"id": p["id"], "kind": p["kind"], "series": [_row(r) for r in p["series"]], "lowest_day": low, "lowest_day_period": p.get("lowest_day_period"),
                      "first_below_buffer": p["first_below_buffer"], "end": _row(p["end"]), "warning": warning(low, buffer_cents if p["id"] == "personal" else 0)})
    personal = next((p for p in res["pools"] if p["id"] == "personal"), None)
    bal = {r["date"]: r["p50_cents"] for r in personal["series"]} if personal else {}
    weeks: Dict[str, Dict[str, Any]] = {}
    for i in built["listed"]:
        d = date.fromisoformat(i["window"][0]) + timedelta(days=(date.fromisoformat(i["window"][1]) - date.fromisoformat(i["window"][0])).days // 2)
        d = max(d, today)
        if "repeat" in i:
            continue
        w = d - timedelta(days=d.weekday())
        row = {"date": d.isoformat(), "label": i.get("_label", ""), "kind": i.get("kind", "transfer"), "pool": i.get("pool", i.get("from", "")), "source": i.get("_source", ""),
               "state": i.get("_state", "expected"), "expected_cents": i["expected_cents"], "low_cents": i.get("low_cents", i["expected_cents"]),
               "high_cents": i.get("high_cents", i["expected_cents"]), "probability_bp": int(round(i["p"] * 10000))}
        weeks.setdefault(w.isoformat(), {"week_start": w.isoformat(), "items": []})["items"].append(row)
    ends = sorted(bal)
    calendar = []
    for k in sorted(weeks):
        wk = weeks[k]
        end = (date.fromisoformat(k) + timedelta(days=6)).isoformat()
        at = max((d for d in ends if d <= end), default=None)
        wk["items"].sort(key=lambda r: (r["date"], r["label"]))
        wk["balance_after_cents"] = bal.get(at) if at else None
        calendar.append(wk)
    return {"as_of": res["as_of"], "engine": res["engine"], "bands": res["bands"], "estimate": True, "assumptions": res["assumptions"], "pools": pools, "calendar": calendar,
            "earmarked_cents": built["earmarked_cents"], "stale": built["stale"], "data_gaps": built["gaps"], "notes": built["notes"]}
