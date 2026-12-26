# SPDX-License-Identifier: MPL-2.0
"""Occurrence states of the recurring items (docs/dev/eri-finance-cashflow.md 7, 8, slice CF3). The occurrences are DERIVED at read time from the person's
ACTIVE recurring items (8.1: a cache, rebuilt to the same rows); only the person's decisions are stored (`store_occ`). The match itself is the
`expected_match` op (`cashflow_match`, Rust or the Python reference). Read only: nothing here writes a transaction, moves a number or creates a reserve.

Window of an occurrence: its due date plus or minus 10 days for annual and semiannual items, 2 days for the others, 1 for weekly; the grace is
max(3 days, 10% of the cadence) (8.3). Amount range: a monthly-or-faster item uses [min, max] of its last six booked amounts when they vary (7), else
the last amount as a point; a longer one is the last amount minus 15% to plus 15%, raised to the planned amount the person accepted. An item whose first
payment is after the due date has no occurrence for it, so nothing is ever «late» before the item existed. The person's edited month and day move the
anchor of an annual or semiannual item.

Reach (a deviation from 8.1, which says [today - 45, today + 120]): an occurrence AFTER the item's last seen payment is kept until it can no longer be
`missing` (due + 1.6 cadences, annual due + 45 days, plus its window), else `missing` could never be reached for a cycle longer than a month and the annual
`late` (window end + grace) would be skipped; the ones up to the last payment keep the 45 days."""
from __future__ import annotations

import calendar
from datetime import date, timedelta
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from . import cashflow_match
from .merchants import normalise
from .cashflow_annual import _CAD
from .cashflow_expected import _missing_after as cashflow_expected_missing
from .store_occ import Decision, OccStore, rev_of
from .store_subs import Item
from .subscriptions import _add_months
from .types import PlanTx

BACK_DAYS = 45                 # 8.1: [today - 45, today + 120]
FORWARD_DAYS = 120
HISTORY_DAYS = 340             # the movements the matcher needs: the widest reach (semiannual: due + 291 + 11) plus its margin
MAX_PER_ITEM = 400
STATES = ("expected", "paid", "changed", "early", "late", "missing", "duplicate", "skipped", "manual_paid", "suggested", "review")


def _anchor(it: Item, long_cycle: bool) -> Optional[date]:
    """The date the cycles are counted from: `next_due`, else the last payment; the person's edited day (any cadence) and month (annual and semiannual) win."""
    base = None
    for v in (it.next_due, it.last_seen):
        if v:
            try:
                base = date.fromisoformat(v)
                break
            except ValueError:
                continue
    if base is None:
        return None
    edit = (it.flags or {}).get("edit") or {}
    month = edit.get("month") if long_cycle and isinstance(edit.get("month"), int) and 1 <= edit["month"] <= 12 else base.month
    day = edit.get("day") if isinstance(edit.get("day"), int) and 1 <= edit["day"] <= 31 else base.day
    return date(base.year, month, min(day, calendar.monthrange(base.year, month)[1]))


def _edited_cents(it: Item) -> Optional[int]:
    c = ((it.flags or {}).get("edit") or {}).get("amount_cents")
    return int(c) if isinstance(c, int) and not isinstance(c, bool) and c > 0 else None


def _cents(it: Item) -> int:
    return _edited_cents(it) or int(round(it.last_amount * 100))


def _range(it: Item, cadence_days: int, recent: Sequence[int] = ()):
    """(low, expected, high) in cents. The person's EDITED amount wins over everything the detector or the history says: a point for a monthly-or-faster
    item, plus or minus 15% for a longer one, with no detector range and no planned amount (they described the old amount)."""
    e = _cents(it)
    if e <= 0:
        return None
    edited = _edited_cents(it) is not None
    if cadence_days < 180:
        last = [c for c in recent[-6:] if c > 0]
        return (min(min(last), e), e, max(max(last), e)) if len(last) >= 2 and not edited else (e, e, e)
    low, high = (e * 85 + 50) // 100, (e * 115 + 50) // 100
    if edited:
        return low, e, high
    if it.amount_low and it.amount_high:                       # the detector's own range (5.4), stored with the item since CF4
        low, high = it.amount_low, it.amount_high
    planned = (it.flags or {}).get("planned_cents")
    return min(low, e), e, max(high, e, planned if isinstance(planned, int) and planned > 0 else 0)


def _reach(nominal: int, half: int) -> int:
    """Days back an occurrence after the last payment stays listed: it can still be `late` or `missing`."""
    after = cashflow_expected_missing(nominal)
    return max(BACK_DAYS, after + half + 1)


def _dues(it: Item, cad: str, today: date, half: int) -> List[date]:
    nominal, months, _per = _CAD[cad]
    a = _anchor(it, nominal >= 180)
    if a is None:
        return []
    last = date.fromisoformat(it.last_seen) if it.last_seen else None
    lo, hi = today - timedelta(days=_reach(nominal, half)), today + timedelta(days=FORWARD_DAYS)
    near = today - timedelta(days=BACK_DAYS)
    step = (lambda d, k: d + timedelta(days=7 * k)) if months == 0 else (lambda d, k: _add_months(d, months * k, a.day))
    k = 0
    while step(a, k) >= lo and k > -MAX_PER_ITEM:
        k -= 1
    out: List[date] = []
    first = date.fromisoformat(it.first_seen) if it.first_seen else None
    for i in range(k, k + 2 * MAX_PER_ITEM):
        d = step(a, i)
        if d > hi:
            break
        if d >= lo and (first is None or d >= first) and (d >= near or last is None or d > last):
            out.append(d)
    return out


def next_due(it: Item, today: date) -> Optional[date]:
    """The next due date of a dated item on or after today (any distance: an annual item is more than 120 days away for most of the year)."""
    if it.cadence not in _CAD:
        return None
    nominal, months, _per = _CAD[it.cadence]
    a = _anchor(it, nominal >= 180)
    if a is None:
        return None
    step = (lambda k: a + timedelta(days=7 * k)) if months == 0 else (lambda k: _add_months(a, months * k, a.day))
    k = -MAX_PER_ITEM
    while step(k) < today and k < MAX_PER_ITEM:
        k += 1
    return step(k)


def derive(items: Iterable[Item], decisions: Sequence[Decision], today: date, history: Optional[Mapping[tuple, Sequence[int]]] = None) -> List[Dict[str, Any]]:
    """The expected occurrences (the JSON shape of the `expected_match` op) of the active recurring items, with the person's decisions folded in."""
    by: Dict[tuple, List[Decision]] = {}
    for d in decisions:
        by.setdefault((d.sid, d.due), []).append(d)
    out: List[Dict[str, Any]] = []
    for it in sorted(items, key=lambda i: i.sid):
        if it.state != "active" or it.cadence not in _CAD:
            continue
        nominal = _CAD[it.cadence][0]
        rng = _range(it, nominal, (history or {}).get((it.key, it.account, it.direction or "out"), ()))
        if rng is None:
            continue
        half = 10 if nominal >= 180 else (1 if nominal <= 7 else 2)
        for due in _dues(it, it.cadence, today, half):
            o: Dict[str, Any] = {"id": f"{it.sid}:{due.isoformat()}", "item": it.sid, "direction": it.direction or "out", "from": (due - timedelta(days=half)).isoformat(),
                                 "to": (due + timedelta(days=half)).isoformat(), "due": due.isoformat(), "low_cents": rng[0], "expected_cents": rng[1],
                                 "high_cents": rng[2], "key": it.key, "account": it.account, "cadence_days": nominal}
            rej: List[str] = []
            for d in by.get((it.sid, due), ()):
                if d.decision in ("skipped", "manual_paid"):
                    o["decided"] = d.decision
                    o["decided_on"] = d.decided_on.isoformat() if d.decided_on else None
                    if d.amount_cents:
                        o["manual_cents"] = d.amount_cents
                    if d.paid_on:
                        o["paid_on"] = d.paid_on.isoformat()
                elif d.decision == "confirmed":
                    o["confirmed_tx"] = d.tx_id
                elif d.decision == "rejected":
                    rej.append(d.tx_id)
            if rej:
                o["rejected"] = sorted(rej)
            out.append(o)
    return out


def _crate_shape(o: Mapping[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in o.items() if k not in ("manual_cents", "paid_on")}


def _history(txs: Sequence[PlanTx]) -> Dict[tuple, List[int]]:
    """The booked amounts (cents, oldest first) per (merchant key, account, direction) that the amount range of a monthly item is read from."""
    out: Dict[tuple, List[int]] = {}
    for t in sorted(txs, key=lambda t: (t.day, t.id)):
        if t.pending or t.tipo in ("trasferimento", "investimento") or t.cents == 0:
            continue
        k = normalise(t.desc or t.merchant).key
        if k:
            out.setdefault((k, t.account, "out" if t.cents < 0 else "in"), []).append(abs(t.cents))
    return out


async def read(items_store, occ_store: OccStore, person: str, txs: Sequence[PlanTx], today: date, *, auto: bool = False, env=None, transport=None) -> Dict[str, Any]:
    """The person's occurrences with their states. `txs` are the person's rows AFTER the own-transfer pairing (a paired leg is retagged «trasferimento» and
    never matches, 24.1). `auto` is the transfers opt-in of the plan setting: off, a good match is only `suggested`."""
    items = await items_store.items(person)
    decisions = await occ_store.decisions(person)
    occs = derive(items, decisions, today, _history(txs))
    if not occs:
        return {"as_of": today.isoformat(), "engine": "none", "auto": auto, "occurrences": [], "counts": {}}
    res = await cashflow_match.expected_match([_crate_shape(o) for o in occs], txs, today, auto=auto, env=env, transport=transport)
    label = {i.sid: (i.user_label or i.key) for i in items}
    mt = {m["occ"]: m for m in res["matches"]}
    un = {u["occ"]: u["state"] for u in res["unmatched_occurrences"]}
    rows = []
    for o in occs:
        m = mt.get(o["id"])
        row = {"occ": o["id"], "sid": o["item"], "label": label.get(o["item"], ""), "due": o["due"], "window": {"from": o["from"], "to": o["to"]},
               "expected": round(o["expected_cents"] / 100, 2), "low": round(o["low_cents"] / 100, 2), "high": round(o["high_cents"] / 100, 2),
               "direction": o["direction"], "state": m["state"] if m else un[o["id"]]}
        if m:
            row.update({"tx": m["tx"], "score": m["score_bp"] / 10000, "delta": round(m["delta_cents"] / 100, 2), "days_late": m["days_late"],
                        "confirmed": bool(m["auto"]), "extra_txs": m["extra_txs"]})
            if m.get("would_be"):
                row["would_be"] = m["would_be"]
        if o.get("manual_cents"):
            row["manual_paid_amount"] = round(o["manual_cents"] / 100, 2)
        if o.get("paid_on"):
            row["manual_paid_on"] = o["paid_on"]
        rows.append(row)
    counts: Dict[str, int] = {}
    for r in rows:
        counts[r["state"]] = counts.get(r["state"], 0) + 1
    return {"as_of": today.isoformat(), "engine": res["engine"], "auto": auto, "occurrences": rows, "counts": counts}


def decision_rev(decisions: Sequence[Decision], sid: str, due: date) -> str:
    return rev_of([d for d in decisions if (d.sid, d.due) == (sid, due)])


# ── regularity from the occurrence states (5.8, 8.3) ──────────────────────────────────────────────────────────

def states_into_regularity(profile: Mapping[str, Any], cadence: str, rows: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """The regularity profile with what the DATES cannot see added: the cycles after the last booked payment. `late_n` and `missing_n` of the profile are
    derived from the booked history, which only shows a gap between two payments; a cycle that has had no payment AT ALL since the last one is invisible
    to it. The occurrence states fill exactly that: the trailing occurrences are the ones due after the last one the bank has a movement for (state paid,
    changed, early, duplicate, suggested or review), and each trailing `late` adds to `late_n` and each `missing` to `missing_n`; the class is re-evaluated
    by the same rules. The cycles inside the history keep their date-derived counts (a state never overrides a cycle that has a payment). Definitions
    reconciled: 5.8 «missing» is a skipped cycle between two payments, 8.3 «missing» is nothing for 1.6 cadences (annual: 45 days); a trailing cycle can
    only be the second, a gap only the first, so the two never count the same cycle."""
    booked = [r["due"] for r in rows if r["state"] in ("paid", "changed", "early", "duplicate", "suggested", "review")]
    cut = max(booked) if booked else ""
    late = sum(1 for r in rows if r["due"] > cut and r["state"] == "late")
    miss = sum(1 for r in rows if r["due"] > cut and r["state"] == "missing")
    out = dict(profile)
    out["states"] = {"late": late, "missing": miss}
    if not (late or miss) or profile["class"] in ("stopped", "new"):
        return out
    scale = max(1, _CAD[cadence][0] // 30)
    n_late, n_miss = profile["late_n"] + late, profile["missing_n"] + miss
    last_late = (profile["class"] == "at_risk" and profile["missing_n"] == 0) or bool(late or miss)
    spread, cv, yoy, best = profile["date_spread_cd"], profile["amount_cv_bp"], profile["drift_bp"], profile["rises"]
    if n_miss >= 1 or last_late:
        cls = "at_risk"
    elif spread > 500 * scale or n_late >= 3:
        cls = "irregular_timing"
    elif abs(yoy) >= 300 or best >= 3:
        cls = "drifting"
    elif spread <= 200 * scale and cv <= 200 and n_late == 0:
        cls = "regular"
    elif spread > 200 * scale or n_late >= 1:
        cls = "irregular_timing"
    else:
        cls = "variable_amount"
    out.update({"late_n": n_late, "missing_n": n_miss, "class": cls})
    return out
