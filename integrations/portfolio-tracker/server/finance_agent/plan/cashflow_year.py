# SPDX-License-Identifier: MPL-2.0
"""The year view of the big expenses and its margins (docs/dev/eri-finance-cashflow.md 9.4, 9.5, 10.7, slice CF7). Feeds the `cf_coverage` op from what the person has and turns its
answer into the screen's: for every big expense of the next 12 months (up to 18) the date window, the expected amount with its range, the probability, the reserve and what is
funded, the projected cash of its paying pool on the day before it, the status (`covered`, `watch`, `short`), the monthly set-aside it needs, and the explanation (the numbers come from
code: the dominant driver, how much short, and the three levers with their arithmetic). Read only: nothing is moved, nothing is stored, no other number changes.

The big expenses are the accepted reserves, plus any confirmed recurring item above `big_expense_ratio` of the monthly spendable (default 50%); the other confirmed items are the
repeating `fixed` bills of the months, and an irregular bucket enters as its monthly set-aside. Income, the household contribution, the goal contributions and the debt minimums are
the ones of the cash forecast (`cashflow_forecast_read.assemble`: the same list). The variable spend is the last full months of the personal pool (9.1) with its observed trend."""
from __future__ import annotations

import hashlib
from datetime import date, timedelta
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from . import cashflow_forecast_read as FR, cashflow_occurrence as CO, cashflow_reserves as CRes
from .cashflow_annual import _CAD
from .cashflow_coverage import _end_of_month
from .cashflow_forecast import add_months

DATED = ("quarterly", "semiannual", "annual")
MAX_MONTHS = 18
DEFAULT_MONTHS = 12
HISTORY_MONTHS = 12


def seed_of(person: str, today: date) -> int:
    return int(hashlib.sha1(f"cov|{person}|{today.isoformat()}".encode()).hexdigest()[:12], 16)


def monthly_history(rows: Iterable[Tuple[date, int, str, str]], fixed: Iterable[Tuple[str, str]], personal: Iterable[str], today: date, max_months: int = HISTORY_MONTHS) -> List[int]:
    """The variable spend of the personal pool per FULL calendar month, oldest first (the months the history covers entirely, at most `max_months`): outflows after the own-transfer
    pairing, without transfers, investments, pending rows and the payments of the active recurring items (9.1). Fewer than three full months is none."""
    fx, acc = frozenset(fixed), frozenset(personal)
    rows = list(rows)
    if not rows:
        return []
    first = min(d for d, _, _, _ in rows)
    months: List[Tuple[int, int]] = []
    y, m = today.year, today.month
    for _ in range(max_months):
        m -= 1
        if m < 1:
            y, m = y - 1, 12
        if date(y, m, 1) < first:
            break
        months.append((y, m))
    months.reverse()
    tot = {ym: 0 for ym in months}
    for d, c, k, a in rows:
        if a in acc and c < 0 and (d.year, d.month) in tot and not (k and (k, a) in fx):
            tot[(d.year, d.month)] -= c
    out = [tot[ym] for ym in months]
    return out if len(out) >= 3 else []


def _flow(i: Mapping[str, Any]) -> Dict[str, Any]:
    f = {"id": i["id"], "window": list(i["window"]), "expected_cents": i["expected_cents"], "low_cents": i.get("low_cents", i["expected_cents"]),
         "high_cents": i.get("high_cents", i["expected_cents"]), "p": i.get("p", 1.0), "pool": i.get("pool", "personal")}
    if "repeat" in i:
        f["repeat"] = dict(i["repeat"])
    return f


def _steps(first: date, months: int, last: date) -> List[date]:
    out, k = [], 0
    while True:
        d = add_months(first, k * months)
        if d > last:
            return out
        out.append(d)
        k += 1


async def assemble(*, person: str, today: date, months: int, pay: Mapping[str, Any], txs: Sequence[Any], accounts: Mapping[str, Any], balances: Mapping[str, Optional[int]],
                   last_booked: Mapping[str, Optional[date]], roles: Iterable[Tuple[str, str, Optional[int]]], schedules: Sequence[Any], items_store, occ_store, reserve_store,
                   goal_store, pairs: Sequence[Mapping[str, Any]], buffer_cents: int, monthly_ref_cents: Optional[int], ratio_bp: int = 5000, paths: int = 1000, auto: bool = False,
                   holidays: Iterable[date] = (), stale_days: int = 3, min_runway: int = 3, cap_bp: int = 1500, attr=None, env=None, transport=None, sweep_months: int = 0,
                   shares: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """The `cf_coverage` request (`params`) and what the screen needs to label it (`meta`). `monthly_ref_cents` is the person's monthly spendable (None: only the reserves are
    big expenses)."""
    months = max(1, min(MAX_MONTHS, months))
    last = _end_of_month(today, months)
    built = await FR.assemble(person=person, today=today, days=max(7, (last - today).days), paths=0, pay=pay, txs=txs, accounts=accounts, balances=balances, last_booked=last_booked,
                              roles=roles, schedules=schedules, items_store=items_store, occ_store=occ_store, reserve_store=reserve_store, goal_store=goal_store, pairs=pairs,
                              buffer_cents=buffer_cents, auto=auto, holidays=holidays, stale_days=stale_days, attr=attr, env=env, transport=transport, sweep_months=sweep_months, shares=shares)
    base = built["params"]
    pool_ids = {q["id"] for q in base["pools"]}
    listed = built["listed"]
    incomes = [_flow(i) for i in listed if i.get("_source") in ("income", "sweep") and "from" not in i]
    fixed = [_flow({**i, "id": f"{i['_source']}:{i['id']}"}) for i in listed if i.get("_source") in ("goal", "debt") and i.get("kind") == "bill"]
    # a late bill or one marked paid and not yet booked is owed now
    fixed += [_flow({**i, "window": [today.isoformat()] * 2, "id": "owed:" + i["id"]}) for i in listed if i.get("_source") == "item" and i.get("kind") == "bill"
              and (i.get("_state") == "late" or i["id"].endswith(":manual"))]
    transfers = [{k: v for k, v in t.items() if not k.startswith("_")} for t in listed if "from" in t]
    items = await items_store.items(person)
    funded: Dict[str, int] = {}
    for e in await reserve_store.earmarks(person):
        funded[e.sid] = funded.get(e.sid, 0) + e.amount_cents
    from . import cashflow_spendable_read as CSR
    pools = CSR.pools_of(accounts, roles)
    threshold = (ratio_bp * monthly_ref_cents) // 10000 if monthly_ref_cents and monthly_ref_cents > 0 else None
    big: List[Dict[str, Any]] = []
    earmarks: List[Dict[str, Any]] = []
    meta: Dict[str, Dict[str, Any]] = {}
    notes: List[str] = []
    buckets: List[Dict[str, Any]] = []
    for it in sorted(items, key=lambda i: i.sid):
        if it.state != "active" or it.direction != "out":
            continue
        label = it.user_label or it.key or it.sid
        pool = FR.pool_name(pools.get(it.account, {}).get("pool", "personal" if not pools else "other"))
        if pool is None or pool not in pool_ids:
            continue
        if it.reserve_mode == "smoothed" and it.cadence == "irregular":
            yearly = CRes._bucket_cents(it)
            if yearly > 0:
                monthly = -(-yearly // 12)
                first = date(today.year + (today.month == 12), today.month % 12 + 1, 1)
                fixed.append({"id": f"bucket:{it.sid}", "window": [first.isoformat()] * 2, "expected_cents": monthly, "low_cents": monthly, "high_cents": monthly, "p": 1.0, "pool": pool,
                              "repeat": {"every_months": 1}})
                buckets.append({"id": it.sid, "label": label, "monthly_cents": monthly, "yearly_cents": yearly})
            continue
        if it.cadence not in _CAD:
            continue
        nominal, step, per_year = _CAD[it.cadence]
        rng = CO._range(it, nominal)
        due = CO.next_due(it, today)
        if rng is None or due is None:
            continue
        low, exp, high = rng
        if step == 0:                                                   # weekly: its monthly equivalent, as a monthly bill
            m_cents = (exp * per_year + 6) // 12
            fixed.append({"id": f"item:{it.sid}", "window": [due.isoformat()] * 2, "expected_cents": m_cents, "low_cents": m_cents, "high_cents": m_cents, "p": 1.0, "pool": pool,
                          "repeat": {"every_months": 1}})
            continue
        half = 10 if nominal >= 180 else 2
        reserved = it.reserve_mode == "sinking" and it.cadence in DATED
        is_big = reserved or (threshold is not None and high >= threshold and nominal >= 90)
        if not is_big:
            fixed.append({"id": f"item:{it.sid}", "window": [(due - timedelta(days=half)).isoformat(), (due + timedelta(days=half)).isoformat()], "expected_cents": exp, "low_cents": low,
                          "high_cents": high, "p": 1.0, "pool": pool, "repeat": {"every_months": step}})
            continue
        if reserved:
            planned = CRes._planned(it)
            high = max(high, planned)
            exp = max(exp, min(high, planned))
        for n, d in enumerate(_steps(due, step, last)):
            bid = it.sid if n == 0 else f"{it.sid}@{n + 1}"
            big.append({"id": bid, "window": [(d - timedelta(days=half)).isoformat(), (d + timedelta(days=half)).isoformat()], "low_cents": low, "expected_cents": exp,
                        "high_cents": high, "p": 1.0, "pool": pool})
            meta[bid] = {"sid": it.sid, "label": label, "kind": "reserve" if reserved else "big", "reserve": reserved, "occurrence": n + 1}
            if n == 0 and funded.get(it.sid, 0) > 0:
                earmarks.append({"reserve": bid, "funded_cents": funded[it.sid]})
    hist: List[int] = []
    pa = {a for a, p in pools.items() if p["pool"] == "personal"}
    if pa:
        from .merchants import normalise
        rows = [(t.day, t.cents, normalise(t.desc or t.merchant).key, t.account) for t in txs if not t.pending and t.tipo not in ("trasferimento", "investimento")]
        hist = monthly_history(rows, [(i.key, i.account) for i in items if i.state == "active" and i.direction == "out" and i.key], pa, today)
    gaps = list(built["gaps"])
    params: Dict[str, Any] = {"today": today.isoformat(), "months": months, "seed": seed_of(person, today), "paths": paths, "pools": base["pools"], "transfers": transfers,
                              "incomes": incomes, "fixed": fixed, "big": big, "earmarks": earmarks,
                              "paydays": [d.isoformat() for d in CRes.upcoming_paydays(pay, today, holidays)]}
    if hist:
        params["variable"] = {"monthly_history_cents": hist, "trend": "linear_damped", "pool": "personal" if "personal" in pool_ids else base["pools"][0]["id"]}
    else:
        gaps.append("fewer than three full months of spending history: the projection carries only the known bills and income")
    if threshold is None:
        notes.append("no monthly spendable is known yet: only your reserves are listed as big expenses")
    return {"params": params, "meta": meta, "buckets": buckets, "notes": notes + built["notes"], "gaps": gaps, "stale": built["stale"], "threshold_cents": threshold}


def _ceil(a: int, n: int) -> int:
    return 0 if a <= 0 else -(-a // n)


def _euro(c: int) -> str:
    return f"{abs(c) / 100:,.2f}"


DRIVER_TEXT = {"variable_trend": "your variable spending is rising by about {pm} a month ({effect} more before then)",
               "earlier_big_expense": "an earlier big expense takes about {effect} from the same cash",
               "income_below_plan": "income is not certain: about {effect} less than planned is expected before then"}


def explanation(b: Mapping[str, Any], label: str, today: date) -> Dict[str, Any]:
    """Why, how much short and the three levers with their arithmetic (9.5, point 4). Numbers from the engine's drivers and levers; ERI does not recommend, it shows them."""
    if b["status"] == "covered":
        return {"status": "covered", "text": f"{label}: the projected cash covers it with a margin of {_euro(b['margin_p50_cents'])}."}
    lv = b["levers"] or {}
    why = [DRIVER_TEXT[d["kind"]].format(pm=_euro(d["cents_per_month"]), effect=_euro(d["effect_cents"])) for d in b["drivers"]]
    opts = []
    if lv.get("extra_per_payday_cents") is not None:
        opts.append({"kind": "set_aside_more", "per_payday_cents": lv["extra_per_payday_cents"], "text": f"set aside {_euro(lv['extra_per_payday_cents'])} more each payday"})
    if lv.get("max_variable_per_day_cents") is not None:
        opts.append({"kind": "hold_variable_spending", "max_per_day_cents": lv["max_variable_per_day_cents"],
                     "text": f"hold your variable spending to {_euro(lv['max_variable_per_day_cents'])} a day until then"})
    if lv.get("shift_days") is not None:
        opts.append({"kind": "move_the_date", "days": lv["shift_days"], "text": f"moving the date by {lv['shift_days']} days would cover it"})
    head = "short by" if b["margin_p50_cents"] < 0 else "tight, with a margin of"
    return {"status": b["status"], "why": why, "short_by": {"p50_cents": max(0, -b["margin_p50_cents"]), "p10_cents": max(0, -b["margin_p10_cents"])}, "options": opts,
            "text": f"{label}: projected cash before it is {_euro(b['cash_before_p50_cents'])}, {head} {_euro(abs(b['margin_p50_cents']))}"
                    + (f" ({_euro(max(0, -b['margin_p10_cents']))} short in a poor case)" if b["margin_p10_cents"] < 0 else "") + "."}


def present(res: Mapping[str, Any], built: Mapping[str, Any], today: date) -> Dict[str, Any]:
    meta, params = built["meta"], built["params"]
    by_id = {b["id"]: b for b in params["big"]}
    rows: List[Dict[str, Any]] = []
    strip: Dict[str, Dict[str, Any]] = {}
    for b in res["big"]:
        m, src = meta[b["id"]], by_id[b["id"]]
        a = date.fromisoformat(b["window"][0])
        days = (a - today).days
        months_to = max(1, _ceil(max(days, 0), 30))
        need = (b["levers"] or {}).get("need_cents", 0)
        row = {"id": b["id"], "ref": b["id"], "label": m["label"], "kind": m["kind"], "reserve": m["reserve"], "window": b["window"], "days": days, "expected_cents": src["expected_cents"],
               "low_cents": src["low_cents"], "high_cents": src["high_cents"], "probability_bp": int(round(src["p"] * 10000)), "pool": b["pool"], "funded_cents": b["funded_cents"],
               "cash_at_date_p50_cents": b["cash_before_p50_cents"], "cash_at_date_p10_cents": b["cash_before_p10_cents"], "margin_p50_cents": b["margin_p50_cents"],
               "margin_p10_cents": b["margin_p10_cents"], "status": b["status"], "monthly_set_aside_needed_cents": _ceil(need, months_to), "first_short_month": b["first_short_month"],
               "drivers": b["drivers"], "levers": b["levers"], "explanation": explanation(b, m["label"], today)}
        rows.append(row)
        mid = date.fromisoformat(b["window"][0]) + timedelta(days=(date.fromisoformat(b["window"][1]) - date.fromisoformat(b["window"][0])).days // 2)
        key = f"{mid.year:04d}-{mid.month:02d}"
        s = strip.setdefault(key, {"month": key, "big_total_cents": 0, "count": 0})
        s["big_total_cents"] += src["expected_cents"]
        s["count"] += 1
    rows.sort(key=lambda r: (r["window"][0], r["id"]))
    return {"as_of": res["as_of"], "engine": res["engine"], "bands": res["bands"], "estimate": True, "assumptions": res["assumptions"], "months": params["months"],
            "big": rows, "month_strip": [strip[k] for k in sorted(strip)], "pools": res["pools"], "skipped": res["skipped"], "buckets": built["buckets"], "stale": built["stale"],
            "data_gaps": built["gaps"], "notes": built["notes"], "threshold_cents": built["threshold_cents"]}


def alert_items(year: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """The big expenses of the year view as the alert rules read them (`cashflow_alerts`): a reference, the label, the date, the days, the status and the numbers."""
    return [{"ref": f"trend:{r['id']}", "kind": "trend", "label": r["label"], "date": r["window"][0], "days": r["days"], "status": r["status"], "margin_p50_cents": r["margin_p50_cents"],
             "cash_p50_cents": r["cash_at_date_p50_cents"], "high_cents": r["high_cents"], "behind_cents": 0} for r in year["big"]]


def reserve_items(reserves: Mapping[str, Any], today: date) -> List[Dict[str, Any]]:
    """The reserves of `cashflow_reserves.read` as nudge items (6.5): `watch` when the reserve is `behind` its plan (a short runway with something still to set aside)."""
    out = []
    for r in reserves.get("reserves", ()):
        due = date.fromisoformat(r["due"])
        out.append({"ref": f"reserve:{r['sid']}", "kind": "reserve", "label": r["label"], "date": r["due"], "days": (due - today).days, "status": "watch" if r["status"] == "behind" else "covered",
                    "margin_p50_cents": None, "cash_p50_cents": 0, "high_cents": int(round(r["planned"] * 100)), "behind_cents": int(round(r["need"] * 100))})
    return out
