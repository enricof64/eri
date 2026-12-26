# SPDX-License-Identifier: MPL-2.0
"""Goal and debt what-ifs (docs/dev/eri-finance-cashflow.md Appendix A, slice CF13): the Python reference of the `cf_goal_eta` and `cf_debt_payoff` ops of
`eri-finance-engine` (`appendix.rs`), held to it by `shared/finance-match-golden` (kinds `cf_goal_eta` and `cf_debt_payoff`). Pure: no I/O, no clock, no floating
point; every figure is a whole number of cents and every division rounds half away from zero (every amount here is non negative, so half up).

`cf_goal_eta` (A.1). A balance `current_cents` earns, on each calendar day from `today`, `round(balance * annual_rate_bp / 3_650_000)` (nominal annual rate, daily
compounding on actual days over 365) at the START of the day's balance; a contribution `contribution_cents + extra` lands at the END of each payday (so a contribution
of the day earns from the next day). With a zero rate the final balance is the start balance plus the sum of the contributions. The ETA is the first day the balance
is at or over the target. `required_per_payday_cents` is the smallest contribution per payday that reaches the target on `target_date`, found on the same integer
simulation (a closed form at rate 0: `ceil((target - current) / paydays)`).

`cf_debt_payoff` (A.2). Month 1 is `start`. Each month, on every open debt in the order of the request: interest `round(balance * apr_bp / 120_000)` is added to the
opening balance, then the minimum (capped at the balance) is paid. What the extra and the freed minimums add up to goes to the first open debt of the strategy, and
what it does not use cascades to the next one the same month; ties are broken by the smaller id. The order is re-read every month from the CURRENT balances
(`snowball`) or the rates (`avalanche`); `custom` follows `order[]` and then the ids not listed. A debt that never amortises (its minimum does not cover its
interest and nothing else reaches it) says so. The baseline is the same debts with no extra and no rolling. Nothing is advice and nothing is written."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Dict, List, Mapping, Optional

MAX_CENTS = 10 ** 12
MAX_BALANCE = 10 ** 15                    # a balance past this is refused: a request that overflows is a request that is wrong
MAX_PAYDAYS = 2000
MAX_SPAN_DAYS = 7305                      # about 20 years
MAX_WHAT_IF = 20
MAX_DEBTS = 50
MAX_MONTHS = 1200
SCHEDULE_ROWS = 600
RATE_MAX_BP = 10_000
APR_MAX_BP = 100_000
DAY_DEN = 3_650_000                       # 10_000 bp x 365 days
MONTH_DEN = 120_000                       # 10_000 bp x 12 months
STRATEGIES = ("snowball", "avalanche", "custom")


def _int(v: Any, what: str, lo: int, hi: int) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise ValueError(f"{what} is a whole number from {lo} to {hi}")
    return v


def _date(v: Any, what: str) -> date:
    try:
        if not isinstance(v, str) or len(v) != 10 or v[4] != "-" or v[7] != "-" or not v.isascii():
            raise ValueError
        d = date.fromisoformat(v)
    except (TypeError, ValueError):
        raise ValueError(f"{what} must be YYYY-MM-DD") from None
    if not 1900 <= d.year <= 2200:
        raise ValueError(f"{what} must be YYYY-MM-DD")
    return d


def _half_up(num: int, den: int) -> int:
    return (num + den // 2) // den


def _ceil(num: int, den: int) -> int:
    return -((-num) // den)


def _only(p: Mapping[str, Any], allowed: set, what: str) -> None:
    extra = set(p) - allowed
    if extra:
        raise ValueError(f"{what}: unknown field {sorted(extra)[0]}")


# ── A.1 goals ────────────────────────────────────────────────────────────────

def compile_goal(p: Mapping[str, Any]) -> Dict[str, Any]:
    if not isinstance(p, Mapping):
        raise ValueError("params is an object")
    _only(p, {"today", "target_cents", "current_cents", "contribution_cents", "paydays", "annual_rate_bp", "target_date", "what_if"}, "params")
    today = _date(p.get("today"), "today")
    target = _int(p.get("target_cents"), "target_cents", 1, MAX_CENTS)
    cur = _int(p.get("current_cents", 0), "current_cents", 0, MAX_CENTS)
    contrib = _int(p.get("contribution_cents", 0), "contribution_cents", 0, MAX_CENTS)
    rate = _int(p.get("annual_rate_bp", 0), "annual_rate_bp", 0, RATE_MAX_BP)
    raw = p.get("paydays", [])
    if not isinstance(raw, (list, tuple)) or len(raw) > MAX_PAYDAYS:
        raise ValueError(f"paydays is a list of at most {MAX_PAYDAYS} dates")
    days = sorted({d for d in (_date(x, "paydays[]") for x in raw) if d >= today})       # a date before today is past; a repeated date is one payday
    if days and (days[-1] - today).days > MAX_SPAN_DAYS:
        raise ValueError(f"paydays reach further than {MAX_SPAN_DAYS} days")
    td = _date(p["target_date"], "target_date") if p.get("target_date") is not None else None
    wi = p.get("what_if", [])
    if not isinstance(wi, (list, tuple)) or len(wi) > MAX_WHAT_IF:
        raise ValueError(f"what_if is a list of at most {MAX_WHAT_IF} items")
    extras = []
    for i, w in enumerate(wi):
        if not isinstance(w, Mapping):
            raise ValueError(f"what_if[{i}] is an object")
        _only(w, {"extra_cents"}, f"what_if[{i}]")
        extras.append(_int(w.get("extra_cents"), f"what_if[{i}].extra_cents", 0, MAX_CENTS))
    return {"today": today, "target": target, "cur": cur, "contrib": contrib, "rate": rate, "days": days, "td": td, "extras": extras}


def _run(c: Mapping[str, Any], per: int, until: Optional[date] = None) -> Dict[str, Any]:
    """The balance day by day. `until` stops the run (the end of that day) when given; else it runs through the last payday."""
    bal, today, days, rate, target = c["cur"], c["today"], c["days"], c["rate"], c["target"]
    paid = set(days)
    last = until if until is not None else (days[-1] if days else today)
    eta: Optional[date] = today if bal >= target else None
    periods = 0 if eta is not None else None
    n = 0
    d = today
    while d <= last:
        if rate:
            bal += _half_up(bal * rate, DAY_DEN)
        if d in paid:
            bal += per
            n += 1
        if bal > MAX_BALANCE:
            raise ValueError("the balance grows past what this calculation holds")
        if eta is None and bal >= target:
            eta, periods = d, n
        d += timedelta(days=1)
    return {"eta": eta, "periods": periods, "final": bal, "n": n}


def _view(r: Mapping[str, Any]) -> Dict[str, Any]:
    return {"eta": r["eta"].isoformat() if r["eta"] else None, "periods": r["periods"], "final_cents": r["final"]}


def _required(c: Mapping[str, Any]) -> Optional[int]:
    td = c["td"]
    if td is None:
        return None
    n = sum(1 for d in c["days"] if d <= td)
    if c["cur"] >= c["target"]:
        return 0
    if n == 0 or td < c["today"]:
        return None
    if not c["rate"]:
        return _ceil(c["target"] - c["cur"], n)
    lo, hi = 0, _ceil(c["target"] - c["cur"], n)             # interest only adds: this per payday always reaches it
    while lo < hi:
        mid = (lo + hi) // 2
        if _run(c, mid, td)["final"] >= c["target"]:
            hi = mid
        else:
            lo = mid + 1
    return lo


def goal_eta(p: Mapping[str, Any]) -> Dict[str, Any]:
    c = compile_goal(p)
    base = _run(c, c["contrib"])
    req = _required(c)
    out: Dict[str, Any] = {"estimate": True, "today": c["today"].isoformat(), "target_cents": c["target"], "current_cents": c["cur"],
                           "contribution_cents": c["contrib"], "annual_rate_bp": c["rate"], "paydays": len(c["days"]), **_view(base),
                           "target_date": c["td"].isoformat() if c["td"] else None, "required_per_payday_cents": req, "what_if": []}
    for x in c["extras"]:
        r = _run(c, c["contrib"] + x)
        saved = (base["eta"] - r["eta"]).days if base["eta"] and r["eta"] else None
        gap = None if req is None else max(0, req - (c["contrib"] + x))
        out["what_if"].append({"extra_cents": x, **_view(r), "days_saved": saved, "required_per_payday_cents": req, "gap_per_payday_cents": gap})
    return out


# ── A.2 debts ────────────────────────────────────────────────────────────────

def compile_debt(p: Mapping[str, Any]) -> Dict[str, Any]:
    if not isinstance(p, Mapping):
        raise ValueError("params is an object")
    _only(p, {"start", "debts", "strategy", "order", "extra_cents", "roll_freed_minimums", "max_months"}, "params")
    s = p.get("start")
    if not isinstance(s, str) or len(s) != 7 or s[4] != "-" or not s.isascii():
        raise ValueError("start is a month, YYYY-MM")
    y, m = _int(int(s[:4]) if s[:4].isdigit() else None, "start", 1900, 2200), _int(int(s[5:]) if s[5:].isdigit() else None, "start", 1, 12)
    strategy = p.get("strategy", "avalanche")
    if strategy not in STRATEGIES:
        raise ValueError("strategy is snowball, avalanche or custom")
    extra = _int(p.get("extra_cents", 0), "extra_cents", 0, MAX_CENTS)
    roll = p.get("roll_freed_minimums", True)
    if not isinstance(roll, bool):
        raise ValueError("roll_freed_minimums is true or false")
    mx = _int(p.get("max_months", 600), "max_months", 1, MAX_MONTHS)
    raw = p.get("debts")
    if not isinstance(raw, (list, tuple)) or not 1 <= len(raw) <= MAX_DEBTS:
        raise ValueError(f"debts is a list of 1 to {MAX_DEBTS}")
    debts: List[Dict[str, Any]] = []
    seen = set()
    for i, d in enumerate(raw):
        if not isinstance(d, Mapping):
            raise ValueError(f"debts[{i}] is an object")
        _only(d, {"id", "balance_cents", "apr_bp", "min_payment_cents", "due_day"}, f"debts[{i}]")
        id_ = d.get("id")
        if not isinstance(id_, str) or not 1 <= len(id_) <= 64 or id_ in seen:
            raise ValueError(f"debts[{i}].id is a distinct string of 1 to 64 characters")
        seen.add(id_)
        due = d.get("due_day")
        if due is not None:
            _int(due, f"debts[{i}].due_day", 1, 31)
        debts.append({"id": id_, "balance": _int(d.get("balance_cents"), f"debts[{i}].balance_cents", 0, MAX_CENTS), "apr": _int(d.get("apr_bp", 0), f"debts[{i}].apr_bp", 0, APR_MAX_BP),
                      "min": _int(d.get("min_payment_cents", 0), f"debts[{i}].min_payment_cents", 0, MAX_CENTS)})
    order = p.get("order", [])
    if strategy == "custom":
        if not isinstance(order, (list, tuple)) or any(not isinstance(o, str) or o not in seen for o in order) or len(set(order)) != len(order):
            raise ValueError("order is a list of distinct debt ids")
    elif order not in ([], None):
        raise ValueError("order is only for the custom strategy")
    return {"y": y, "m": m, "debts": debts, "strategy": strategy, "order": list(order or []), "extra": extra, "roll": roll, "max": mx}


def _month_label(y: int, m: int, k: int) -> str:
    idx = y * 12 + (m - 1) + k
    return f"{idx // 12:04d}-{idx % 12 + 1:02d}"


def _rank(strategy: str, order: List[str], d: Mapping[str, Any], bal: Mapping[str, int]):
    if strategy == "snowball":
        return (bal[d["id"]], d["id"])
    if strategy == "avalanche":
        return (-d["apr"], d["id"])
    return (order.index(d["id"]) if d["id"] in order else len(order), d["id"])


def _simulate(c: Mapping[str, Any], extra: int, roll: bool, rows: bool) -> Dict[str, Any]:
    debts = c["debts"]
    bal = {d["id"]: d["balance"] for d in debts}
    paid_month: Dict[str, int] = {d["id"]: 0 for d in debts if d["balance"] == 0}
    interest = {d["id"]: 0 for d in debts}
    freed = 0
    schedule: List[Dict[str, Any]] = []
    months = 0
    for k in range(1, c["max"] + 1):
        open_ = [d for d in debts if bal[d["id"]] > 0]
        if not open_:
            break
        months = k
        paid_now = 0
        interest_now = 0
        newly: List[str] = []
        for d in open_:
            i = _half_up(bal[d["id"]] * d["apr"], MONTH_DEN)
            bal[d["id"]] += i
            interest[d["id"]] += i
            interest_now += i
            if bal[d["id"]] > MAX_BALANCE:
                raise ValueError("a balance grows past what this calculation holds")
        for d in open_:
            pay = min(d["min"], bal[d["id"]])
            bal[d["id"]] -= pay
            paid_now += pay
        pool = extra + (freed if roll else 0)
        for d in sorted((d for d in open_ if bal[d["id"]] > 0), key=lambda d: _rank(c["strategy"], c["order"], d, bal)):
            if pool <= 0:
                break
            pay = min(pool, bal[d["id"]])
            bal[d["id"]] -= pay
            pool -= pay
            paid_now += pay
        for d in open_:
            if bal[d["id"]] == 0:
                paid_month[d["id"]] = k
                newly.append(d["id"])
        if roll:
            freed += sum(d["min"] for d in open_ if d["id"] in newly)
        if rows and len(schedule) < SCHEDULE_ROWS:
            schedule.append({"month": _month_label(c["y"], c["m"], k - 1), "interest_cents": interest_now, "paid_cents": paid_now, "balance_cents": sum(bal.values()),
                             "balances": [{"id": d["id"], "balance_cents": bal[d["id"]]} for d in debts]})
    done = all(v == 0 for v in bal.values())
    return {"months": months if done else None, "done": done, "interest": sum(interest.values()), "per": {d["id"]: {"paid_month": paid_month.get(d["id"]), "interest": interest[d["id"]]} for d in debts},
            "schedule": schedule, "ran": months}


def debt_payoff(p: Mapping[str, Any]) -> Dict[str, Any]:
    c = compile_debt(p)
    run = _simulate(c, c["extra"], c["roll"], True)
    base = _simulate(c, 0, False, False)
    rows = []
    for d in c["debts"]:
        r = run["per"][d["id"]]
        month = r["paid_month"] if r["paid_month"] is not None else None
        zero = d["balance"] == 0
        covers = _half_up(d["balance"] * d["apr"], MONTH_DEN) < d["min"] or d["balance"] == 0
        status = "paid" if (month is not None or zero) else ("beyond_max_months" if covers else "never_amortises")
        rows.append({"id": d["id"], "payoff_month": _month_label(c["y"], c["m"], month - 1) if month else None, "payoff_months": month or None, "interest_cents": r["interest"], "status": status})
    closed = sorted((r for r in rows if r["payoff_months"]), key=lambda r: (r["payoff_months"], r["id"]))
    saved_m = base["months"] - run["months"] if base["done"] and run["done"] else None
    saved_i = base["interest"] - run["interest"] if base["done"] and run["done"] else None
    return {"estimate": True, "start": f"{c['y']:04d}-{c['m']:02d}", "strategy": c["strategy"], "extra_cents": c["extra"], "roll_freed_minimums": c["roll"], "max_months": c["max"],
            "debts": rows, "closure_order": [r["id"] for r in closed],
            "totals": {"months": run["months"], "interest_cents": run["interest"], "all_paid": run["done"]},
            "baseline": {"months": base["months"], "interest_cents": base["interest"], "all_paid": base["done"]},
            "months_saved": saved_m, "interest_saved_cents": saved_i,
            "schedule": run["schedule"], "schedule_truncated": run["ran"] > SCHEDULE_ROWS}
