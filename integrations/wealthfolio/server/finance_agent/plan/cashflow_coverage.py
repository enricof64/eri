# SPDX-License-Identifier: MPL-2.0
"""The year view and the trend alerts (docs/dev/eri-finance-cashflow.md 9.4, 9.5, 10.7, 10.9, slice CF7): the Python reference of the DETERMINISTIC core of the
`cf_coverage` op of `eri-finance-engine` (`cashflow/coverage.rs`), held to it by `shared/finance-match-golden` (kind `cf_coverage`). Pure: no I/O, no clock, integer cents.

For each big expense of the next months: the cash of its paying pool on the day before its window starts (the balance at the end of the day before, minus the pool's
buffer, plus the funds earmarked for THAT expense), projected with the observed trend of the variable spend; the margin against the expense's high amount; the status
(`short` when the median margin is negative, `watch` under 20% of the high amount or when the 10th-percentile margin is negative, else `covered`); the drivers with their
effect; the levers with their arithmetic. `paths = 0` is the single deterministic line: an item counts when `p >= 0.5`, on the middle day of its window, at its expected
amount, so p10 = p50. The seeded worlds are the engine's alone (`engine: python`, `paths: 0`, `bands: false` when it did not answer). Nothing here recommends."""
from __future__ import annotations

import calendar
from datetime import date, timedelta
from typing import Any, Dict, List, Mapping, Optional

from . import cashflow_forecast as CF

MAX_MONTHS = 18
MAX_COVERAGE_HORIZON = 600
MAX_SHIFT_DAYS = 180
MAX_HIST_MONTHS = 60
COVERED_PCT = 20
TIMING = ("a flow lands at the end of its day; the cash before an expense is the balance at the end of the day before its window starts, minus the pool's buffer, "
          "plus the funds earmarked for it")
_ALLOWED = {"today", "months", "seed", "paths", "start_balance_cents", "buffer_cents", "pools", "transfers", "earmarks", "incomes", "fixed", "big", "variable", "paydays"}


def _month_ord(d: date) -> int:
    return d.year * 12 + d.month - 1


def _end_of_month(today: date, months: int) -> date:
    idx = today.year * 12 + today.month - 1 + months - 1
    y, m = idx // 12, idx % 12 + 1
    return date(y, m, calendar.monthrange(y, m)[1])


def _ceil_div(a: int, n: int) -> int:
    return 0 if a <= 0 else (a + n - 1) // n


def _flow(prefix: str, kind: str, f: Mapping[str, Any]) -> Dict[str, Any]:
    e = f.get("expected_cents")
    out = {"id": f"{prefix}:{f.get('id')}", "kind": kind, "window": f.get("window"), "low_cents": f.get("low_cents", e), "expected_cents": e, "high_cents": f.get("high_cents", e),
           "p": f.get("p", 1.0)}
    for k in ("repeat", "pool"):
        if f.get(k) is not None:
            out[k] = f[k]
    return out


def _compile(p: Mapping[str, Any]) -> Dict[str, Any]:
    if set(p) - _ALLOWED:
        raise ValueError("unknown fields: " + ", ".join(sorted(set(p) - _ALLOWED))[:100])
    months = CF._int(p.get("months"), "months", 1, MAX_MONTHS)
    today = CF._date(p.get("today"), "today")
    horizon = max(1, (_end_of_month(today, months) - today).days)
    big = list(p.get("big") or ())
    items = [_flow("inc", "income", f) for f in p.get("incomes") or ()] + [_flow("fix", "bill", f) for f in p.get("fixed") or ()]
    n_inc, big0 = len(p.get("incomes") or ()), len(items)
    for b in big:
        items.append({"id": f"big:{b.get('id')}", "kind": "bill", "window": b.get("window"), "low_cents": b.get("low_cents"), "expected_cents": b.get("expected_cents"),
                      "high_cents": b.get("high_cents"), "p": b.get("p", 1.0), **({"pool": b["pool"]} if b.get("pool") is not None else {})})
    fp = {"today": p.get("today"), "horizon_days": horizon, "seed": p.get("seed", 0), "paths": p.get("paths", 1000), "items": items, "transfers": list(p.get("transfers") or ()),
          "pools": list(p.get("pools") or ())}
    for k in ("start_balance_cents", "buffer_cents"):
        if p.get(k) is not None:
            fp[k] = p[k]
    c = CF.compile_(fp, MAX_COVERAGE_HORIZON)
    funded = [0] * len(big)
    for i, e in enumerate(p.get("earmarks") or ()):
        at = f"earmarks[{i}]"
        k = next((j for j, b in enumerate(big) if b.get("id") == e.get("reserve")), None)
        if k is None:
            raise ValueError(f"{at}.reserve: no big expense has this id")
        funded[k] += CF._money(e.get("funded_cents"), f"{at}.funded_cents")
    paydays = [CF._date(d, f"paydays[{i}]") for i, d in enumerate(p.get("paydays") or ())]
    var: Optional[Dict[str, Any]] = None
    v = p.get("variable")
    if v is not None:
        h = list(v.get("monthly_history_cents") or ())
        if not 3 <= len(h) <= MAX_HIST_MONTHS:
            raise ValueError(f"variable.monthly_history_cents: three to {MAX_HIST_MONTHS} full months")
        h = [CF._money(x, f"variable.monthly_history_cents[{i}]") for i, x in enumerate(h)]
        trend = v.get("trend")
        if trend not in (None, "linear_damped", "flat"):
            raise ValueError("variable.trend: trend is linear_damped or flat")
        pool = 0
        if v.get("pool") is not None:
            names = [q["id"] for q in c["pools"]]
            if v["pool"] not in names:
                raise ValueError("variable.pool: no pool has this id")
            pool = names.index(v["pool"])
        var = {"base": sorted(h[-3:])[1], "ca": h[-1] - h[-3], "linear": trend != "flat", "hist": h, "pool": pool}
    return {"c": c, "months": months, "big": big, "big0": big0, "n_inc": n_inc, "funded": funded, "paydays": paydays, "var": var}


def _projected(var: Mapping[str, Any], n: int) -> int:
    if not var["linear"]:
        return var["base"]
    w = 2 * n if n <= 3 else n + 3
    return max(0, var["base"] + CF._div_round(var["ca"] * w, 4))


def _var_line(today: date, horizon: int, amount) -> List[int]:
    line = [0] * (horizon + 1)
    m0 = _month_ord(today)
    for d in range(1, horizon + 1):
        z = today + timedelta(days=d)
        a = amount(_month_ord(z) - m0)
        dim = calendar.monthrange(z.year, z.month)[1]
        line[d] = a * z.day // dim - a * (z.day - 1) // dim
    return line


def _det_world(k: Mapping[str, Any], vt: List[int]) -> List[List[int]]:
    c = k["c"]
    today, horizon = c["today"], c["horizon"]
    last = today + timedelta(days=horizon)
    delta = [[0] * (horizon + 1) for _ in c["pools"]]
    for o in c["occs"]:
        if o["p"] >= 0.5 and o["mid"] <= last:
            d = (o["mid"] - today).days
            if o["to"] is None:
                delta[o["pool"]][d] += o["sign"] * o["exp"]
                if o["item"] >= k["big0"] and o["sign"] < 0:
                    delta[o["pool"]][d] += min(k["funded"][o["item"] - k["big0"]], o["exp"])
            elif o["to"] != o["pool"]:
                delta[o["pool"]][d] -= o["exp"]
                delta[o["to"]][d] += o["exp"]
    if k["var"] is not None:
        for d in range(1, horizon + 1):
            delta[k["var"]["pool"]][d] -= vt[d]
    out = []
    for q, dl in zip(c["pools"], delta):
        bal, line = q["start"], []
        for x in dl:
            bal += x
            line.append(bal)
        out.append(line)
    return out


def coverage(p: Mapping[str, Any]) -> Dict[str, Any]:
    """The deterministic answer of the request (`paths` is read for the cell limit and answered as 0). A bad value is a ValueError."""
    k = _compile(p)
    c, months, funded = k["c"], k["months"], k["funded"]
    today, horizon = c["today"], c["horizon"]
    last = today + timedelta(days=horizon)
    var = k["var"]
    vt = _var_line(today, horizon, lambda j: _projected(var, j + 1)) if var else []
    vf = _var_line(today, horizon, lambda j: var["base"]) if var else []
    det = _det_world(k, vt)
    pools, p50_at = [], []
    for q, line in zip(c["pools"], det):
        rows = []
        for j in range(months):
            end = _end_of_month(today, j + 1)
            v = line[(end - today).days]
            rows.append({"month": f"{end.year:04d}-{end.month:02d}", "date": end.isoformat(), "p10_cents": v, "p50_cents": v, "p90_cents": v})
        p50_at.append([r["p50_cents"] for r in rows])
        pools.append({"id": q["id"], "kind": q["kind"], "months": rows})
    big_out, skipped = [], []
    for bi, b in enumerate(k["big"]):
        me = k["big0"] + bi
        o = next((x for x in c["occs"] if x["item"] == me), None)
        if o is None:
            skipped.append({"id": b["id"], "reason": "outside_the_months_or_past"})
            continue
        pool, rf = o["pool"], o["lo"]
        idx = (rf - today).days
        buffer, f, high = c["pools"][pool]["buffer"], funded[bi], b["high_cents"]
        before = c["pools"][pool]["start"] if idx <= 0 else det[pool][idx - 1]
        cash = before - buffer + f
        m = cash - high
        thr = CF._div_round(high * COVERED_PCT, 100)
        status = "short" if m < 0 else ("watch" if m < thr else "covered")
        first_short = None
        for j in range(months):
            end = _end_of_month(today, j + 1)
            if _month_ord(end) > _month_ord(rf):
                break
            if p50_at[pool][j] - buffer + f < high:
                first_short = f"{end.year:04d}-{end.month:02d}"
                break
        months_to = max(1, _ceil_div(max(idx, 0), 30))
        drivers: List[Dict[str, Any]] = []
        if var and var["pool"] == pool and var["linear"]:
            eff = sum(vt[d] - vf[d] for d in range(1, max(idx, 1)))
            if eff > 0:
                drivers.append({"kind": "variable_trend", "cents_per_month": CF._div_round(var["ca"], 2), "effect_cents": eff})
        earlier = sum(q["exp"] - min(funded[q["item"] - k["big0"]], q["exp"]) for q in c["occs"]
                      if q["item"] is not None and q["item"] >= k["big0"] and q["item"] != me and q["pool"] == pool and q["p"] >= 0.5 and q["mid"] < rf and q["mid"] <= last)
        if earlier > 0:
            drivers.append({"kind": "earlier_big_expense", "cents_per_month": CF._div_round(earlier, months_to), "effect_cents": earlier})
        gap = sum(CF._div_round(q["exp"] * (10000 - int(q["p"] * 10000 + 0.5)), 10000) for q in c["occs"]
                  if q["item"] is not None and q["item"] < k["n_inc"] and q["pool"] == pool and q["mid"] < rf and q["p"] < 1.0)
        if gap > 0:
            drivers.append({"kind": "income_below_plan", "cents_per_month": CF._div_round(gap, months_to), "effect_cents": gap})
        drivers.sort(key=lambda d: (-d["effect_cents"], d["kind"]))
        levers = None
        if status != "covered":
            need = max(thr - m, -m, 0)                  # det: p10 == p50, so -m10 == -m
            n_pay = sum(1 for d in k["paydays"] if today < d < rf)
            n = n_pay if n_pay > 0 else months_to
            maxvar = None
            if var and var["pool"] == pool and idx > 1:
                maxvar = max(0, sum(vt[d] for d in range(1, idx)) - need) // (idx - 1)
            own_counted = o["p"] >= 0.5 and o["mid"] <= last
            own_net = o["exp"] - min(f, o["exp"])
            own_idx = (o["mid"] - today).days
            shift = None
            for s in range(1, min(MAX_SHIFT_DAYS, horizon - idx) + 1):
                kk = idx + s
                bal = det[pool][kk - 1] + (own_net if own_counted and own_idx <= kk - 1 else 0)
                if bal - buffer + f - high >= thr:
                    shift = s
                    break
            levers = {"need_cents": need, "extra_per_payday_cents": _ceil_div(need, n), "max_variable_per_day_cents": maxvar, "shift_days": shift}
        big_out.append({"id": b["id"], "pool": c["pools"][pool]["id"], "window": [rf.isoformat(), b["window"][1]], "high_cents": high, "funded_cents": f,
                        "cash_before_p50_cents": cash, "cash_before_p10_cents": cash, "margin_p50_cents": m, "margin_p10_cents": m, "status": status,
                        "first_short_month": first_short, "drivers": drivers, "levers": levers})
    trend = "none" if var is None else ("linear_damped" if var["linear"] else "flat")
    return {"as_of": today.isoformat(), "estimate": True,
            "assumptions": {"paths": 0, "seed": c["seed"], "months": months, "horizon_days": horizon, "trend": trend, "variable_months": len(var["hist"]) if var else 0,
                            "big_items": len(k["big"]), "occurrences": len(c["occs"]), "timing": TIMING},
            "pools": pools, "big": big_out, "skipped": skipped}
