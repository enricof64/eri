# SPDX-License-Identifier: MPL-2.0
"""The short-term cash forecast (docs/dev/eri-finance-cashflow.md 9, 10.3, 10.9, slice CF6): the Python reference of the DETERMINISTIC core of the `cf_forecast` op of
`eri-finance-engine` (`cashflow.rs`), held to it by `shared/finance-match-golden` (kind `cf_forecast`). Pure: no I/O, no clock, integer cents only.

`paths = 0` is the single deterministic line: an item counts when its probability is at least one half, on the middle day of its window, at its expected amount;
the variable spend is the weekday-class mean of the history (the overall mean for a class with no day, or when the person is not weekday-aware). `p10 = p50 = p90`.
The seeded bands (`paths > 0`) are the engine's alone: the random streams are not reproduced here (the answer says `engine: python`, `paths: 0` and `bands: false`
when the engine did not answer; it never pretends). Timing: a flow lands at the END of its day, the start balance is the balance at the start of today, items
dated before today are past (a window that straddles today is cut at today) and the variable spend counts from tomorrow. Pools (10.9): `pools[{id, kind,
start_balance_cents, buffer_cents}]`, every item carries `pool`, `transfers[]` move cash between pools (inside one pool a transfer is neutral); without `pools`
there is one implicit pool and the answer has the flat shape of 10.3."""
from __future__ import annotations

import calendar
from datetime import date, timedelta
from typing import Any, Dict, List, Mapping, Optional, Tuple

MAX_ITEMS = 2000
MAX_HORIZON = 120
MAX_PATHS = 20_000
MAX_CELLS = 2_000_000
MAX_HISTORY = 800
MAX_POOLS = 8
MAX_OCCURRENCES = 20_000
MAX_CENTS = 10 ** 12
TIMING = "a flow lands at the end of its day; the start balance is the balance at the start of today; the variable spend counts from tomorrow"
KINDS = ("personal", "household", "activity", "savings")


def _int(v: Any, what: str, lo: int, hi: int) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise ValueError(f"{what} is a whole number from {lo} to {hi}")
    return v


def _money(v: Any, what: str) -> int:
    return _int(v, what, 0, MAX_CENTS)


def _date(v: Any, what: str) -> date:
    try:
        d = date.fromisoformat(v)
    except (TypeError, ValueError):
        raise ValueError(f"{what} must be YYYY-MM-DD") from None
    if not 1900 <= d.year <= 2200:
        raise ValueError(f"{what} must be YYYY-MM-DD")
    return d


def _prob(v: Any, what: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 1:
        raise ValueError(f"{what}.p is a number from 0 to 1")
    return float(v)


def _window(w: Any, what: str) -> Tuple[date, date]:
    if not isinstance(w, (list, tuple)) or len(w) != 2:
        raise ValueError(f"{what}.window is two dates")
    a, b = _date(w[0], f"{what}.window[0]"), _date(w[1], f"{what}.window[1]")
    if b < a:
        raise ValueError(f"{what}.window ends before it starts")
    return a, b


def add_months(d: date, k: int) -> date:
    idx = d.year * 12 + d.month - 1 + k
    y, m = idx // 12, idx % 12 + 1
    if not 1 <= y <= 9999:
        raise ValueError("date out of range")
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _div_round(a: int, n: int) -> int:
    return (a + n // 2) // n if a >= 0 else -((-a + n // 2) // n)


def _expand(out: List[Dict[str, Any]], base: Dict[str, Any], w: Tuple[date, date], repeat: Any, today: date, last: date, what: str) -> None:
    every = 0
    if repeat is not None:
        if not isinstance(repeat, Mapping) or set(repeat) - {"every_months"} or not isinstance(repeat.get("every_months"), int) or isinstance(repeat.get("every_months"), bool) \
                or not 1 <= repeat["every_months"] <= 24:
            raise ValueError(f"{what}.repeat.every_months is 1 to 24")
        every = repeat["every_months"]
    k = 0
    while True:
        wa, wb = (w[0], w[1]) if not every else (add_months(w[0], k * every), add_months(w[1], k * every))
        if wa > last:
            break
        if wb >= today:
            mid = wa + timedelta(days=(wb - wa).days // 2)
            out.append({**base, "lo": max(wa, today), "mid": max(mid, today)})
            if len(out) > MAX_OCCURRENCES:
                raise ValueError(f"more than {MAX_OCCURRENCES} occurrences")
        if not every:
            break
        k += 1


def compile_(p: Mapping[str, Any], max_horizon: int = MAX_HORIZON) -> Dict[str, Any]:
    allowed = {"today", "horizon_days", "seed", "paths", "start_balance_cents", "buffer_cents", "items", "variable", "pools", "transfers", "period_days"}
    if set(p) - allowed:
        raise ValueError("unknown fields: " + ", ".join(sorted(set(p) - allowed))[:100])
    today = _date(p.get("today"), "today")
    horizon = _int(p.get("horizon_days"), "horizon_days", 1, max_horizon)
    seed = _int(p.get("seed", 0), "seed", 0, 2 ** 64 - 1)
    paths = _int(p.get("paths", 2000), "paths", 0, MAX_PATHS)
    items, transfers, pools_in = list(p.get("items") or ()), list(p.get("transfers") or ()), list(p.get("pools") or ())
    if len(items) + len(transfers) > MAX_ITEMS:
        raise ValueError(f"at most {MAX_ITEMS} items and transfers")
    if len(pools_in) > MAX_POOLS:
        raise ValueError(f"at most {MAX_POOLS} pools")
    last = today + timedelta(days=horizon)
    pools: List[Dict[str, Any]] = []
    if not pools_in:
        start = p.get("start_balance_cents", 0)
        pools.append({"id": "personal", "kind": "personal", "start": _int(start, "start_balance_cents", -MAX_CENTS, MAX_CENTS), "buffer": _money(p.get("buffer_cents", 0), "buffer_cents")})
    else:
        if p.get("start_balance_cents") is not None or p.get("buffer_cents") is not None:
            raise ValueError("give the balances in the pools, not at the top level")
        for i, q in enumerate(pools_in):
            if not q.get("id") or any(x["id"] == q["id"] for x in pools):
                raise ValueError(f"pools[{i}].id: every pool has its own id")
            if q.get("kind") not in KINDS:
                raise ValueError(f"pools[{i}].kind is personal, household, activity or savings")
            pools.append({"id": q["id"], "kind": q["kind"], "start": _int(q.get("start_balance_cents"), f"pools[{i}].start_balance_cents", -MAX_CENTS, MAX_CENTS),
                          "buffer": _money(q.get("buffer_cents", 0), f"pools[{i}].buffer_cents")})
    index = {q["id"]: k for k, q in enumerate(pools)}

    def pool_of(name: Any, what: str) -> int:
        if name is None:
            return 0
        if name not in index:
            raise ValueError(f"{what}: no pool has this id")
        return index[name]

    occs: List[Dict[str, Any]] = []
    income = bills = 0
    seen = set()
    for i, it in enumerate(items):
        at = f"items[{i}]"
        if not it.get("id") or it["id"] in seen:
            raise ValueError(f"{at}.id: every item has its own id")
        seen.add(it["id"])
        kind = it.get("kind")
        if kind not in ("income", "bill"):
            raise ValueError(f"{at}.kind is income or bill")
        income, bills = income + (kind == "income"), bills + (kind == "bill")
        low, exp, high = (_money(it.get(k), f"{at}.{k}") for k in ("low_cents", "expected_cents", "high_cents"))
        if not low <= exp <= high:
            raise ValueError(f"{at}: low_cents <= expected_cents <= high_cents")
        base = {"item": i, "pool": pool_of(it.get("pool"), f"{at}.pool"), "to": None, "exp": exp, "p": _prob(it.get("p", 1.0), at), "sign": 1 if kind == "income" else -1}
        _expand(occs, base, _window(it.get("window"), at), it.get("repeat"), today, last, at)
    tseen = set()
    for i, t in enumerate(transfers):
        at = f"transfers[{i}]"
        if not t.get("id") or t["id"] in tseen:
            raise ValueError(f"{at}.id: every transfer has its own id")
        tseen.add(t["id"])
        base = {"item": None, "pool": pool_of(t.get("from"), f"{at}.from") if t.get("from") is not None else _bad(f"{at}.from"), "to": pool_of(t.get("to"), f"{at}.to") if t.get("to") is not None else _bad(f"{at}.to"),
                "exp": _money(t.get("expected_cents"), f"{at}.expected_cents"), "p": _prob(t.get("p", 1.0), at), "sign": 0}
        _expand(occs, base, _window(t.get("window"), at), t.get("repeat"), today, last, at)
    if paths * (horizon + 1) * len(pools) > MAX_CELLS:
        raise ValueError(f"paths x (horizon_days + 1) x pools is at most {MAX_CELLS}")
    hist: List[int] = []
    classes: List[List[int]] = [[] for _ in range(7)]
    aware, vpool = True, 0
    v = p.get("variable")
    if v is not None:
        h = list(v.get("daily_history_cents") or ())
        if len(h) > MAX_HISTORY:
            raise ValueError(f"at most {MAX_HISTORY} days of history")
        first = _date(v.get("dates_from"), "variable.dates_from")
        for i, c in enumerate(h):
            c = _money(c, f"variable.daily_history_cents[{i}]")
            hist.append(c)
            classes[(first + timedelta(days=i)).weekday()].append(c)
        aware = bool(v.get("weekday_aware", True))
        vpool = pool_of(v.get("pool"), "variable.pool")
    pd = p.get("period_days")
    return {"today": today, "horizon": horizon, "seed": seed, "paths": paths, "pools": pools, "occs": occs, "hist": hist, "classes": classes, "aware": aware, "vpool": vpool,
            "income": income, "bills": bills, "transfers": len(transfers), "flat": not pools_in, "period_days": None if pd is None else _int(pd, "period_days", 0, 100_000)}


def _bad(what: str):
    raise ValueError(f"{what} is required")


def deterministic(c: Mapping[str, Any]) -> List[List[int]]:
    days = c["horizon"] + 1
    delta = [[0] * days for _ in c["pools"]]
    last = c["today"] + timedelta(days=c["horizon"])
    for o in c["occs"]:
        if o["p"] >= 0.5 and o["mid"] <= last:
            d = (o["mid"] - c["today"]).days
            if o["to"] is None:
                delta[o["pool"]][d] += o["sign"] * o["exp"]
            elif o["to"] != o["pool"]:
                delta[o["pool"]][d] -= o["exp"]
                delta[o["to"]][d] += o["exp"]
    if c["hist"]:
        overall = _div_round(sum(c["hist"]), len(c["hist"]))
        means = [overall if not k else _div_round(sum(k), len(k)) for k in c["classes"]]
        for d in range(1, c["horizon"] + 1):
            delta[c["vpool"]][d] -= means[(c["today"] + timedelta(days=d)).weekday()] if c["aware"] else overall
    out = []
    for k, q in enumerate(c["pools"]):
        bal, line = q["start"], []
        for d in delta[k]:
            bal += d
            line.append(bal)
        out.append(line)
    return out


def _pool_result(c: Mapping[str, Any], k: int, line: List[int]) -> Dict[str, Any]:
    q, today = c["pools"][k], c["today"]
    series = [{"date": (today + timedelta(days=d)).isoformat(), "p10_cents": v, "p50_cents": v, "p90_cents": v} for d, v in enumerate(line)]
    below = next(({"date": r["date"], "probability_bp": 10000} for r in series if r["p10_cents"] < q["buffer"]), None)

    def lowest(upto: int) -> Dict[str, Any]:
        at = min(range(min(upto, len(series) - 1) + 1), key=lambda i: (series[i]["p50_cents"], i))
        return {"date": series[at]["date"], "p50_cents": series[at]["p50_cents"], "p10_cents": series[at]["p10_cents"]}
    out: Dict[str, Any] = {"series": series, "lowest_day": lowest(len(series) - 1)}
    if c["period_days"] is not None:
        out["lowest_day_period"] = lowest(min(c["period_days"], 90))
    out["first_below_buffer"] = below
    out["end"] = series[-1]
    if not c["flat"]:
        return {"id": q["id"], "kind": q["kind"], **out}
    return out


def forecast(p: Mapping[str, Any]) -> Dict[str, Any]:
    """The deterministic line of the request (`paths` is read for the cell limit and answered as 0). A bad value is a ValueError."""
    c = compile_(p)
    lines = deterministic(c)
    res = [_pool_result(c, k, lines[k]) for k in range(len(c["pools"]))]
    out: Dict[str, Any] = {"as_of": c["today"].isoformat(), "estimate": True,
                           "assumptions": {"paths": 0, "seed": c["seed"], "horizon_days": c["horizon"], "weekday_aware": c["aware"], "variable_history_days": len(c["hist"]),
                                           "income_items": c["income"], "bill_items": c["bills"], "transfers": c["transfers"], "occurrences": len(c["occs"]), "timing": TIMING}}
    if c["flat"]:
        out.update(res[0])
    else:
        out["pools"] = res
    return out
