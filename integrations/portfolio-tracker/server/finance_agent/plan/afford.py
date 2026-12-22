# SPDX-License-Identifier: MPL-2.0
"""«Can I afford X?» (SPEC 943.9). PURE and READ-ONLY: `afford()` takes plain inputs and returns the steps and a verdict; it has no store
handle, no clock and no network, so it cannot write or reserve anything. Integer cents. Never a bare yes/no: every term comes with its
basis, the assumptions and what is missing. Not advice: arithmetic with its basis."""
from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Dict, List, Optional, Sequence, Tuple

LIVE_STATES = ("active", "confirmed")
MIN_HORIZON_DAYS = 7


@dataclass(frozen=True)
class DueItem:
    """A recurring or subscription item (W-A's `recurring_item`): `cents` positive; `direction` out|in."""
    next_due: date
    cents: int
    state: str = "active"            # candidate|active|paused|ended|dismissed (+ 'confirmed')
    direction: str = "out"
    merchant_label: str = ""
    envelope_id: Optional[str] = None
    charged_this_cycle: bool = False


@dataclass(frozen=True)
class AfEnvelope:
    id: str
    name: str
    kind: str                        # fixed | flexible | system
    protect: bool
    available: int
    daily_rate: int                  # median daily spend of its last three full months (cents)
    target: int = 0


@dataclass(frozen=True)
class Feed:
    label: str
    as_of: Optional[date]            # last booked day; None = unknown


@dataclass(frozen=True)
class AffordInputs:
    today: date
    amount: int                                  # X, positive cents
    liquidity: Optional[int]                     # L (None = no balances available)
    feeds: Sequence[Feed] = ()
    reserve: int = 0                             # reserve accounts total, shown; counted only with include_reserve
    include_reserve: bool = False
    buffer: int = 0                              # B
    target_date: Optional[date] = None
    due: Sequence[DueItem] = ()
    envelopes: Sequence[AfEnvelope] = ()
    pending_cards: int = 0                       # C
    include_variable: bool = True
    with_income: bool = False
    envelope_id: Optional[str] = None
    foreign: Sequence[str] = ()                  # currencies converted at the day rate
    missing: Sequence[str] = ()
    stale_days: int = 3
    maybe_labels: Sequence[str] = ()             # «maybe» subscriptions: listed, not subtracted


def month_end(d: date) -> date:
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def horizon(today: date, due: Sequence[DueItem], target: Optional[date] = None) -> Tuple[date, str]:
    """The next expected income date, else the month end; never shorter than 7 days; an explicit future date extends it."""
    ins = sorted(i.next_due for i in due if i.direction == "in" and i.state in LIVE_STATES and i.next_due > today)
    h, basis = (ins[0], "next expected income") if ins else (month_end(today), "end of the month")
    floor = today + timedelta(days=MIN_HORIZON_DAYS)
    if h < floor:
        h, basis = floor, "7-day minimum"
    if target and target > h:
        h, basis = target, "the date asked"
    return h, basis


def _window(i: DueItem, today: date, h: date) -> bool:
    return i.state in LIVE_STATES and not i.charged_this_cycle and today < i.next_due <= h


def afford(x: AffordInputs) -> Dict:
    notices: List[str] = []
    stale = [f.label for f in x.feeds if f.as_of is None or (x.today - f.as_of).days > x.stale_days]
    if stale:
        notices.append("Some data is older than %d days (%s): the answer may be out of date." % (x.stale_days, ", ".join(stale)))
    missing = list(x.missing)
    assumptions = ["expected income is " + ("counted" if x.with_income else "not counted"),
                   "variable spending is " + ("estimated from the last three full months" if x.include_variable else "not estimated"),
                   "«maybe» subscriptions are listed, not subtracted"]
    if x.foreign:
        assumptions.append("converted at the day rate: " + ", ".join(sorted(set(x.foreign))))
    if x.liquidity is None:
        missing.append("no balance of a spendable account is available")
        return {"verdict": "unknown", "text": "I cannot answer: no balance of a spendable account is available.", "notices": notices,
                "steps": [], "assumptions": assumptions, "missing": missing, "as_of": x.today.isoformat(), "stale": stale,
                "reserve": x.reserve, "after": None, "envelope": None}
    h, hbasis = horizon(x.today, x.due, x.target_date)
    due_out = [i for i in x.due if i.direction == "out" and _window(i, x.today, h)]
    R = sum(i.cents for i in due_out)
    backed: Dict[str, int] = {}
    for i in due_out:
        if i.envelope_id:
            backed[i.envelope_id] = backed.get(i.envelope_id, 0) + i.cents
    committed = [e for e in x.envelopes if e.kind != "system" and (e.protect or e.kind == "fixed")]
    E = sum(max(0, e.available - backed.get(e.id, 0)) for e in committed)
    days = max(0, (h - x.today).days)
    cid = {e.id for e in committed}
    V = sum(max(0, min(e.available, e.daily_rate * days)) for e in x.envelopes if e.kind != "system" and e.id not in cid) if x.include_variable else 0
    I = sum(i.cents for i in x.due if i.direction == "in" and _window(i, x.today, h)) if x.with_income else 0
    L = x.liquidity + (x.reserve if x.include_reserve else 0)
    B, C, X = x.buffer, x.pending_cards, x.amount
    safe = L + I - B - R - E - V - C
    after = safe - X
    hard = L + I - R - E - X                           # without the buffer and the variable estimate
    if after >= 0.10 * B:
        v, t = "room", "Yes, with room: after %s you would still have %s above your buffer until %s."
    elif after >= 0:
        v, t = "tight", "Tight: it fits, but only %s would remain above your buffer until %s."
    elif hard >= 0:
        v, t = "buffer", "Not without using your buffer: you would be %s into the buffer you set (the buffer is yours to decide)."
    else:
        v, t = "no", "No: it would leave the account %s short before %s."
    m = lambda c: f"{c / 100:.2f}"   # noqa: E731
    text = {"room": lambda: t % (m(X), m(after), h), "tight": lambda: t % (m(after), h),
            "buffer": lambda: t % m(-after), "no": lambda: t % (m(-hard), h)}[v]()
    steps = [{"term": "L", "label": "liquidity (spendable accounts)" + (" + reserve" if x.include_reserve else ""), "cents": L,
              "basis": "balances as of their last booked day"}]
    if x.with_income:
        steps.append({"term": "I", "label": "expected income", "cents": I, "basis": "recurring income due before the horizon"})
    steps += [{"term": "B", "label": "safety buffer", "cents": -B, "basis": "your plan setting"},
              {"term": "R", "label": "recurring and subscriptions due", "cents": -R, "basis": f"{len(due_out)} active item(s) due before {h}"},
              {"term": "E", "label": "protected and fixed limits still unspent", "cents": -E, "basis": f"{len(committed)} limit(s), amounts already in R counted once"},
              {"term": "V", "label": "expected variable spending", "cents": -V, "basis": f"{days} day(s) to {h} at the median daily rate" if x.include_variable else "switched off"},
              {"term": "C", "label": "card settlements pending", "cents": -C, "basis": "unallocated card lump, if known"},
              {"term": "safe", "label": "safe to spend", "cents": safe, "basis": "L - B - R - E - V - C"},
              {"term": "X", "label": "the amount", "cents": -X, "basis": "what you asked"},
              {"term": "after", "label": "after", "cents": after, "basis": f"until {h} ({hbasis})"}]
    env = None
    if x.envelope_id:
        e = next((e for e in x.envelopes if e.id == x.envelope_id), None)
        if e is None:
            missing.append("the limit asked for does not exist")
        else:
            env = {"name": e.name, "available_before": e.available, "available_after": e.available - X, "target": e.target}
            text += f" This takes «{e.name}» from {m(e.available)} to {m(e.available - X)} (you set {m(e.target)})."
    if x.reserve and not x.include_reserve:
        notices.append(f"Reserve accounts hold {m(x.reserve)}, not counted.")
    if x.maybe_labels:
        notices.append(f"Possible subscriptions not counted: {len(x.maybe_labels)}.")
    return {"verdict": v, "text": text, "notices": notices, "steps": steps, "assumptions": assumptions, "missing": missing,
            "as_of": x.today.isoformat(), "horizon": h.isoformat(), "stale": stale, "reserve": x.reserve, "after": after,
            "safe_to_spend": safe, "envelope": env,
            "feeds": [{"label": f.label, "as_of": f.as_of.isoformat() if f.as_of else None} for f in x.feeds]}
