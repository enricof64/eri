# SPDX-License-Identifier: MPL-2.0
"""The monthly report: «best month» (docs/dev/eri-finance-cashflow.md 17, 10.1, slice CF9). Pure, integer cents, no store and no clock: the same function backs the screen and, later, the
agent. Python on purpose (10.1: sums over the person's own movements), held to the golden kind `cf_report` of `shared/finance-match-golden` (the Rust crates do not read it).

Month by month, for ONE person's personal-pool accounts and after the own-transfer pairing (a transfer or an investment is neither income nor spending; a pending row is not counted):
`in` (income: money coming in), `bills` (the payments of the person's ACTIVE recurring items: the same merchant key on the same account), `spending` (every other outflow),
`kept = in - bills - spending`; the set-aside of the reserves is NOT in `kept`, it is reported on its own line (a plan, not a history: the cash stays where it is, so only the
current month carries it). The **best month** is the full month with movements and the highest `kept` (ties to the latest); the current month and a month the history does not cover entirely are
`full: false` and never win. The donut is where the money went (bills and spending) by envelope, the uncategorised part first; the trend is `kept` and the recurring-cost share
(`bills` over `in`, in basis points) month by month. Every number is a sum of cents."""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Mapping, Optional, Tuple

from . import income_review as IR
from .cashflow_period import _sid
from .envelopes import POT_ID

MAX_MONTHS = 24
MAX_ROWS = 200_000
MAX_CENTS = 10 ** 12
_SKIP = ("trasferimento", "investimento")


def _date(v: Any, what: str) -> date:
    try:
        return date.fromisoformat(v)
    except (TypeError, ValueError):
        raise ValueError(f"{what} must be YYYY-MM-DD") from None


def _int(v: Any, what: str, lo: int, hi: int) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise ValueError(f"{what} is a whole number from {lo} to {hi}")
    return v


def _bp(a: int, b: int) -> Optional[int]:
    return None if b <= 0 else (a * 10000 + b // 2) // b


def _month_list(today: date, months: int) -> List[Tuple[int, int]]:
    out, y, m = [], today.year, today.month
    for _ in range(months):
        out.append((y, m))
        m -= 1
        if m < 1:
            y, m = y - 1, 12
    return out[::-1]


def _review_cfg(v: Any) -> Optional[Dict[str, Any]]:
    """`review: {threshold_cents, marks {tx id: label}, confirmed_streams [ids]}`; absent = the report counts every credit (the older behaviour)."""
    if v is None:
        return None
    if not isinstance(v, dict) or set(v) - {"threshold_cents", "marks", "confirmed_streams"}:
        raise ValueError("review is {threshold_cents, marks, confirmed_streams}")
    t = _int(v.get("threshold_cents"), "review.threshold_cents", 1, MAX_CENTS)
    marks = v.get("marks") or {}
    if not isinstance(marks, dict) or any(l not in IR.LABELS for l in marks.values()):
        raise ValueError("review.marks maps a movement to income, loan, sale_proceeds or own_money")
    return {"threshold": t, "marks": marks, "streams": frozenset(str(x) for x in v.get("confirmed_streams") or ())}


def _net(slot: Dict[str, Any], cents: int) -> None:
    """A refund nets against the month's spending (never below zero) and the envelopes that carry it: the uncategorised part first, then the largest."""
    left = min(cents, slot["spending"])
    slot["refunds"] += cents
    slot["spending"] -= left
    for k in sorted(slot["env"], key=lambda k: (k != POT_ID, -slot["env"][k][1], k)):
        if left <= 0:
            break
        take = min(left, slot["env"][k][1])
        slot["env"][k][1] -= take
        left -= take


def report(p: Mapping[str, Any]) -> Dict[str, Any]:
    """`p`: `today`, `months` (1-24, the last one is the current month), `personal` (account ids), `fixed [{key, account}]`, `envelopes [{id, name, categories[]}]`, `set_aside_cents`
    (None when unknown), `history_from` (the first day the data covers, or null) and `rows [{day, cents, account, key, category, tipo, pending}]`. A bad value is a ValueError."""
    allowed = {"today", "months", "personal", "fixed", "envelopes", "set_aside_cents", "history_from", "rows", "review"}
    if set(p) - allowed:
        raise ValueError("unknown fields: " + ", ".join(sorted(set(p) - allowed))[:100])
    today = _date(p.get("today"), "today")
    months = _int(p.get("months"), "months", 1, MAX_MONTHS)
    personal = frozenset(p.get("personal") or ())
    fixed = frozenset((f.get("key"), f.get("account")) for f in p.get("fixed") or () if f.get("key"))
    envs = list(p.get("envelopes") or ())
    rows = list(p.get("rows") or ())
    if len(rows) > MAX_ROWS:
        raise ValueError(f"at most {MAX_ROWS} rows")
    set_aside = p.get("set_aside_cents")
    if set_aside is not None:
        set_aside = _int(set_aside, "set_aside_cents", 0, MAX_CENTS)
    first = None if p.get("history_from") in (None, "") else _date(p["history_from"], "history_from")
    cat_env: Dict[str, Tuple[str, str]] = {}
    seen = set()
    for i, e in enumerate(envs):
        if not e.get("id") or e["id"] in seen or e["id"] == POT_ID:
            raise ValueError(f"envelopes[{i}].id: every envelope has its own id")
        seen.add(e["id"])
        for c in e.get("categories") or ():
            cat_env.setdefault(c, (e["id"], e.get("name") or e["id"]))
    rev = _review_cfg(p.get("review"))
    wanted = _month_list(today, months)
    acc: Dict[Tuple[int, int], Dict[str, Any]] = {ym: {"in": 0, "bills": 0, "spending": 0, "env": {}, "refunds": 0, "review": 0, "review_cents": 0} for ym in wanted}
    to_review: List[Dict[str, Any]] = []
    review_total = 0
    for i, r in enumerate(rows):
        c = _int(r.get("cents"), f"rows[{i}].cents", -MAX_CENTS, MAX_CENTS)
        d = _date(r.get("day"), f"rows[{i}].day")
        slot = acc.get((d.year, d.month))
        if slot is None or r.get("pending") or r.get("tipo") in _SKIP or r.get("account") not in personal or c == 0:
            continue
        if c > 0:
            if rev is None:
                slot["in"] += c
                continue
            how = IR.classify(c, key_hint=r.get("hint") or "", category=r.get("category") or "", marked=rev["marks"].get(r.get("id") or "", ""),
                              on_schedule=_sid(r.get("key") or "", r["account"]) in rev["streams"] if r.get("key") else False, threshold=rev["threshold"])
            if how == "income":
                slot["in"] += c
            elif how == "refund":
                _net(slot, c)
            elif how == "review":
                slot["review"] += 1
                slot["review_cents"] += c
                review_total += 1
                to_review.append({"id": r.get("id") or "", "day": d.isoformat(), "cents": c, "account": r["account"]})
            continue
        kind = "bills" if (r.get("key") and (r["key"], r["account"]) in fixed) else "spending"
        slot[kind] += -c
        eid, name = cat_env.get(r.get("category") or "", (POT_ID, "uncategorised"))
        cur = slot["env"].setdefault(eid, [name, 0])
        cur[1] += -c
    rows_out: List[Dict[str, Any]] = []
    window: Dict[str, List[Any]] = {}
    for (y, m) in wanted:
        s = acc[(y, m)]
        current = (y, m) == (today.year, today.month)
        covered = first is not None and date(y, m, 1) >= first
        kept = s["in"] - s["bills"] - s["spending"]
        parts = sorted(({"id": k, "name": v[0], "cents": v[1]} for k, v in s["env"].items() if v[1] > 0), key=lambda x: (x["id"] != POT_ID, -x["cents"], x["id"]))
        for k, v in s["env"].items():
            if v[1] <= 0:
                continue
            w = window.setdefault(k, [v[0], 0])
            w[1] += v[1]
        row_out = {"month": f"{y:04d}-{m:02d}", "full": bool(covered and not current), "current": current, "in_cents": s["in"], "bills_cents": s["bills"], "spending_cents": s["spending"],
                   "kept_cents": kept, "recurring_share_bp": _bp(s["bills"], s["in"]), "set_aside_cents": set_aside if current else None, "by_envelope": parts}
        if rev is not None:
            row_out.update(refunds_cents=s["refunds"], review_count=s["review"], review_cents=s["review_cents"])
        rows_out.append(row_out)
    full = [r for r in rows_out if r["full"] and (r["in_cents"] or r["bills_cents"] or r["spending_cents"])]                # a month with no movement is not «best»
    best = None
    for r in full:
        if best is None or r["kept_cents"] >= best["kept_cents"]:                                                       # ties go to the latest
            best = r
    total = sum(v[1] for v in window.values())
    donut = [{"id": k, "name": v[0], "cents": v[1], "share_bp": _bp(v[1], total)} for k, v in sorted(window.items(), key=lambda kv: (kv[0] != POT_ID, -kv[1][1], kv[0]))]
    out = _result(rows_out, best, total, donut, today, rev, to_review, review_total)
    return out


def _result(rows_out, best, total, donut, today, rev, to_review, review_total) -> Dict[str, Any]:
    out = _base_result(rows_out, best, total, donut, today)
    if rev is not None:
        to_review.sort(key=lambda x: (x["day"], x["id"]))
        out["review"] = {"count": review_total, "threshold_cents": rev["threshold"], "items": to_review[-IR.MAX_LIST:],
                         "note": (f"{review_total} large credit{'s' if review_total != 1 else ''} not counted as income until you review {'them' if review_total != 1 else 'it'}" if review_total
                                  else "no large credit waits for a review")}
    return out


def _base_result(rows_out, best, total, donut, today) -> Dict[str, Any]:
    return {"months": rows_out, "best_month": None if best is None else {"month": best["month"], "kept_cents": best["kept_cents"]},
            "donut": {"total_cents": total, "parts": donut},
            "trend": {"kept": [{"month": r["month"], "cents": r["kept_cents"]} for r in rows_out], "recurring_share": [{"month": r["month"], "bp": r["recurring_share_bp"]} for r in rows_out]},
            "as_of": today.isoformat(), "set_aside_note": "the reserves' set-aside is a plan, shown for the current month only; it is not in `kept`"}
