# SPDX-License-Identifier: MPL-2.0
"""The income model, first slice (docs/dev/eri-finance-cashflow.md 25, CF16 + the first part of CF19, 27.4): income sources with versions and components, income SHARED
by a pair or a household, the expected credits they produce, the validators of a confirmed version, and the interim tax reserve on income that feeds the forecast.
Pure except for `tax_reserve`, which asks the tax module (and so the Rust engine) for the figure. Integer cents and basis points, half up, deterministic: no clock, no
float, no random draw.

What is NOT here, on purpose (later slices): reading documents, the encrypted extracted fields, the review screens, reconciliation of expected against received and the
reimbursements. Components and versions are what the person confirmed by hand. No tax value lives in this file: the reserve is the engine's, from the shipped packs, or
the stop-gap percentage the person set, labelled as such; with neither there is no figure.

A source belongs to its OWNER; `shares` splits it between people in basis points (the owner is one of them, the shares sum to 10000). A person sees only THEIR share of
each amount: never the other person's share, the gross or the components of a source that is not theirs."""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

SOURCE_KINDS = ("employer", "side_activity", "benefit", "other")
COMPONENT_KINDS = ("bonus", "overtime", "allowance", "extra_month", "other")
NATURES = ("fixed", "variable")
FREQUENCIES = ("monthly", "biweekly", "weekly")
STEP_DAYS = {"weekly": 7, "biweekly": 14}
MAX_CENTS = 10 ** 13
MAX_ITEMS = 1500                                       # the forecast takes 2000 items in all: the income model never fills it
CURRENCY = re.compile(r"^[A-Z]{3}$")
TAX_KIND = re.compile(r"^([a-z][a-z0-9_]{0,63})?$")    # a base of the pack (`employment`...): the pack's own vocabulary, never a country in code
TOLERANCE_MIN_CENTS = 100                              # 25.3: net = gross - deductions within max(1.00, 0.5%)
TOLERANCE_BP = 50
PLAUSIBLE_CHANGE_BP = 2500                             # 25.3: a change of more than 25% against the previous version is flagged
NOT_ADVICE = "estimate, not tax advice"


@dataclass(frozen=True)
class Component:
    kind: str                                          # bonus | overtime | allowance | extra_month | other
    nature: str                                        # fixed | variable
    cents: int                                         # the expected NET amount that lands, per occurrence
    low_cents: int = 0
    high_cents: int = 0
    month: int = 0                                     # 0 = with every pay date, 1-12 = once, in that month
    p_bp: int = 10000                                  # the probability it lands, in basis points


@dataclass(frozen=True)
class Version:
    valid_from: date
    currency: str
    pay_frequency: str
    anchor_date: date                                  # a usual pay date: the day of the month (monthly) or the first date of the cycle (weekly, biweekly)
    gross_cents: int
    net_cents: int
    deductions_cents: int = 0                          # everything between gross and net (tax, contributions)
    withheld_cents: int = 0                            # the income-tax part of it, per pay date
    components: Tuple[Component, ...] = ()
    id: int = 0


@dataclass(frozen=True)
class Source:
    id: int
    owner: str
    label: str = ""
    kind: str = "employer"
    account_id: str = ""                               # an account of role `income` (3.9); empty when not linked
    tax_kind: str = ""                                 # the pack's name for this income (`employment`...); empty = not in the tax reserve
    state: str = "active"
    versions: Tuple[Version, ...] = ()                 # ascending by valid_from; history is never edited
    shares: Tuple[Tuple[str, int], ...] = ()           # ((person, share_bp), ...); empty = all of it is the owner's


def _money(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= MAX_CENTS


def _div_round(a: int, n: int) -> int:
    return (a + n // 2) // n


# ── validators (25.3) ─────────────────────────────────────────────────────────────

def check_version(v: Version, previous: Optional[Version] = None, existing: Iterable[date] = ()) -> Dict[str, Any]:
    """`{ok, checks[{code, level (ok|warn|fail), detail}]}`. A `fail` blocks the confirmation; a `warn` is shown. Details carry numbers (cents), never a value the person typed as text."""
    out: List[Dict[str, Any]] = []

    def add(code: str, level: str, detail: str = "") -> None:
        out.append({"code": code, "level": level, "detail": detail})

    for name in ("gross_cents", "net_cents", "deductions_cents", "withheld_cents"):
        if not _money(getattr(v, name)):
            add("amount", "fail", name + " is whole cents, 0 or more")
    if not out:
        tol = max(TOLERANCE_MIN_CENTS, _div_round(v.gross_cents * TOLERANCE_BP, 10000))
        gap = abs(v.gross_cents - v.deductions_cents - v.net_cents)
        add("net", "ok" if gap <= tol else "fail", "" if gap <= tol else f"net differs from gross minus deductions by {gap} cents (tolerance {tol})")
        add("withheld", "ok" if v.withheld_cents <= v.deductions_cents else "fail", "" if v.withheld_cents <= v.deductions_cents else "the tax withheld is more than all the deductions")
    add("currency", "ok" if isinstance(v.currency, str) and CURRENCY.match(v.currency) else "fail")
    add("frequency", "ok" if v.pay_frequency in FREQUENCIES else "fail")
    add("dates", "ok" if isinstance(v.valid_from, date) and isinstance(v.anchor_date, date) else "fail")
    for i, c in enumerate(v.components):
        good = (c.kind in COMPONENT_KINDS and c.nature in NATURES and _money(c.cents) and _money(c.low_cents) and _money(c.high_cents)
                and c.low_cents <= c.cents <= c.high_cents and 0 <= c.month <= 12 and isinstance(c.p_bp, int) and 0 <= c.p_bp <= 10000
                and (c.kind != "extra_month" or c.month >= 1) and (c.nature == "variable" or (c.low_cents == c.cents == c.high_cents)))
        add("component", "ok" if good else "fail", "" if good else f"component {i} is not valid (kind, nature, low <= expected <= high, month, probability)")
    if isinstance(v.valid_from, date) and v.valid_from in set(existing):
        add("duplicate", "fail", "a version with this start date exists: a change is a new version with a later start")
    if previous is not None and isinstance(v.valid_from, date):
        if v.valid_from <= previous.valid_from:
            add("order", "fail", "a version starts after the previous one")
        elif previous.net_cents > 0 and _money(v.net_cents) and abs(v.net_cents - previous.net_cents) * 10000 > previous.net_cents * PLAUSIBLE_CHANGE_BP:
            add("plausibility", "warn", "the net changes by more than 25% against the previous version")
    return {"ok": not any(c["level"] == "fail" for c in out), "checks": out}


def check_shares(owner: str, shares: Mapping[str, int]) -> Optional[str]:
    """None when valid, else a safe sentence: the owner is one of the people, every share 0..10000, the sum exactly 10000."""
    if owner not in shares:
        return "the owner has a share too"
    if any(not isinstance(p, str) or not p for p in shares):
        return "every share names a person"
    if any(isinstance(b, bool) or not isinstance(b, int) or not 0 <= b <= 10000 for b in shares.values()):
        return "a share is basis points from 0 to 10000"
    if sum(shares.values()) != 10000:
        return "the shares sum to 10000 basis points"
    return None


# ── pairs and shared income ───────────────────────────────────────────────────────

def share_bp(src: Source, person: str) -> int:
    if not src.shares:
        return 10000 if person == src.owner else 0
    return dict(src.shares).get(person, 0)


def person_cents(src: Source, cents: int, person: str) -> int:
    """The part of ONE amount that is `person`'s. The split is by largest remainder over every sharer, so the parts sum to the amount to the cent whoever asks; a tie goes to
    the owner, then by person key. Same answer for every caller, which is what keeps a pair's two views consistent."""
    if not src.shares:
        return cents if person == src.owner else 0
    people = sorted(dict(src.shares), key=lambda p: (p != src.owner, p))
    base = {p: cents * dict(src.shares)[p] // 10000 for p in people}
    left = cents - sum(base.values())
    order = sorted(people, key=lambda p: (-(cents * dict(src.shares)[p] % 10000), p != src.owner, p))
    for p in order[:left]:
        base[p] += 1
    return base.get(person, 0)


# ── the calendar ──────────────────────────────────────────────────────────────────

def version_at(src: Source, day: date) -> Optional[Version]:
    cur = None
    for v in src.versions:
        if v.valid_from <= day:
            cur = v
    return cur


def _month_day(y: int, m: int, d: int) -> date:
    return date(y, m, min(d, calendar.monthrange(y, m)[1]))


def pay_dates(src: Source, first: date, last: date) -> List[Tuple[date, Version]]:
    """The expected pay dates of the source in [first, last], each with the version in force that day. Monthly: the anchor's day of the month (the last day of a short month);
    weekly or biweekly: the anchor plus whole cycles. A version ends where the next one starts."""
    out: List[Tuple[date, Version]] = []
    vs = list(src.versions)
    for i, v in enumerate(vs):
        end = vs[i + 1].valid_from - timedelta(days=1) if i + 1 < len(vs) else last
        a, b = max(first, v.valid_from), min(last, end)
        if b < a:
            continue
        if v.pay_frequency == "monthly":
            y, m = a.year, a.month
            while date(y, m, 1) <= b:
                d = _month_day(y, m, v.anchor_date.day)
                if a <= d <= b:
                    out.append((d, v))
                y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        else:
            step = STEP_DAYS[v.pay_frequency]
            d = v.anchor_date + timedelta(days=step * -((v.anchor_date - a).days // step))     # the first date of the cycle on or after `a`
            while d <= b:
                out.append((d, v))
                d += timedelta(days=step)
    return out


def _lands(c: Component, day: date, month_seen: set, sid: int, idx: int) -> bool:
    """A component with a month lands once, on the first pay date of that month; month 0 lands with every pay date."""
    if c.month == 0:
        return True
    key = (sid, idx, day.year, day.month)
    if day.month != c.month or key in month_seen:
        return False
    month_seen.add(key)
    return True


def forecast_items(sources: Sequence[Source], person: str, today: date, days: int, pool_of: Optional[Mapping[str, str]] = None) -> Tuple[List[Dict[str, Any]], List[str]]:
    """The income items of `cf_forecast` (docs 10.3, 25.4/25.7) for `person`, from the confirmed versions: the fixed net as a certain item on each pay date, every component
    as its own item (variable ones with their low/high and probability, an extra month on the date it lands). Only the person's share. Items carry `_source: income_model`
    (the caller strips keys starting with `_` before the engine). With no versions there are no items and the notes say the forecast stays on the transactions."""
    items: List[Dict[str, Any]] = []
    notes: List[str] = []
    last = today + timedelta(days=days)
    seen: set = set()
    for src in sources:
        if src.state != "active" or share_bp(src, person) == 0 or not src.versions:
            continue
        pool = (pool_of or {}).get(src.account_id)
        for d, v in pay_dates(src, today, last):
            def item(tag: str, kind_cents: Tuple[int, int, int], p_bp: int) -> None:
                low, exp, high = (person_cents(src, c, person) for c in kind_cents)
                if exp == 0 and high == 0:
                    return
                row: Dict[str, Any] = {"id": f"income_model:{src.id}:{tag}:{d.isoformat()}", "kind": "income", "window": [d.isoformat(), d.isoformat()], "low_cents": low,
                                       "expected_cents": exp, "high_cents": high, "p": p_bp / 10000, "_label": src.label if person == src.owner else "income", "_source": "income_model", "_account": src.account_id,
                                       "_primary": tag == "net", "_date": d.isoformat()}
                if pool:
                    row["pool"] = pool
                items.append(row)
            item("net", (v.net_cents,) * 3, 10000)
            for i, c in enumerate(v.components):
                if c.p_bp and _lands(c, d, seen, src.id, i):
                    item(f"c{i}", (c.low_cents, c.cents, c.high_cents), c.p_bp)
            if len(items) > MAX_ITEMS:
                raise ValueError(f"more than {MAX_ITEMS} income occurrences")
    if not items:
        notes.append("no confirmed income version: the forecast stays on the income guessed from the transactions")
    else:
        notes.append("income model: " + str(sum(1 for s in sources if s.state == "active" and share_bp(s, person) and s.versions)) + " source(s) from confirmed versions")
    return items, notes


# ── the interim tax reserve (27.4) ────────────────────────────────────────────────

def _gross_equiv(cents: int, v: Version) -> int:
    """The gross that gave `cents` of net, in the ratio of the version itself (an extra month or a bonus is taxed like the pay it comes with); the net when the version has no net."""
    return cents if v.net_cents <= 0 else _div_round(cents * v.gross_cents, v.net_cents)


def annual_incomes(sources: Sequence[Source], person: str, year: int) -> Tuple[List[Dict[str, Any]], List[str], int]:
    """The `incomes` of the tax estimate for the income year `year` (all pay dates of the year, past and future: the estimate is of the whole year), grouped by `tax_kind`, with
    the person's share of every amount; `(incomes, notes, annual_net_cents)`. A source with no `tax_kind` is not in the estimate and the notes say so. The low/high are given only
    when a variable component widens the range."""
    first, last = date(year, 1, 1), date(year, 12, 31)
    acc: Dict[str, Dict[str, int]] = {}
    notes: List[str] = []
    net_total = 0
    seen: set = set()
    for src in sources:
        if src.state != "active" or share_bp(src, person) == 0 or not src.versions:
            continue
        for d, v in pay_dates(src, first, last):
            g = person_cents(src, v.gross_cents, person)
            lo = hi = ex = g
            n = person_cents(src, v.net_cents, person)
            for i, c in enumerate(v.components):
                if not c.p_bp or not _lands(c, d, seen, src.id, i):
                    continue
                if c.p_bp == 10000:                                   # a component that may not land has a low of nothing
                    lo += person_cents(src, _gross_equiv(c.low_cents, v), person)
                ex += person_cents(src, _div_round(_gross_equiv(c.cents, v) * c.p_bp, 10000), person)
                hi += person_cents(src, _gross_equiv(c.high_cents, v), person)
                n += person_cents(src, _div_round(c.cents * c.p_bp, 10000), person)
            net_total += n
            if not src.tax_kind:
                continue
            a = acc.setdefault(src.tax_kind, {"gross": 0, "low": 0, "high": 0, "withheld": 0})
            a["gross"] += ex
            a["low"] += lo
            a["high"] += hi
            a["withheld"] += person_cents(src, v.withheld_cents, person)
    if any(s.state == "active" and share_bp(s, person) and s.versions and not s.tax_kind for s in sources):
        notes.append("a source has no tax kind: it is not in the tax estimate")
    out = []
    for k in sorted(acc):
        a = acc[k]
        row: Dict[str, Any] = {"kind": k, "gross_cents": a["gross"], "withheld_cents": a["withheld"]}
        if a["low"] != a["gross"] or a["high"] != a["gross"]:
            row["gross_low_cents"], row["gross_high_cents"] = min(a["low"], a["gross"]), max(a["high"], a["gross"])
        out.append(row)
    return out, notes, net_total


async def tax_reserve(tax_store, sources: Sequence[Source], person: str, year: int, today: date, *, interim_rate_bp: int = 0, env=None, transport=None) -> Dict[str, Any]:
    """The tax-on-income reserve for the income year. The figure is the engine's (`tax_estimate` on the incomes of the model, the shipped pack of the person's country):
    `{state: ok, source: engine, monthly_cents, planned_cents, due_by, months_left, schedule}`. With no engine, no profile or no pack the tax module says so and, ONLY if the person
    set a stop-gap percentage, the reserve is that percentage of the average monthly net, labelled `interim_percent`; otherwise there is no figure (`monthly_cents` null)."""
    from ..tax import service
    incomes, notes, net_total = annual_incomes(sources, person, year)
    base: Dict[str, Any] = {"estimate": True, "disclaimer": NOT_ADVICE, "tax_year": year, "notes": notes, "monthly_cents": None, "planned_cents": None, "source": None}
    if not incomes:
        return {**base, "state": "no_income", "notes": notes + ["no income with a tax kind: nothing to reserve for"]}
    ans = await service.read(tax_store, person, year, today, env=env, transport=transport, incomes=incomes)
    if ans.get("state") == "ok" and isinstance(ans.get("reserve"), dict):
        r = ans["reserve"]
        return {**base, "state": "ok", "source": "engine", "monthly_cents": r.get("monthly_cents"), "planned_cents": r.get("planned_cents"), "due_by": r.get("due_by"),
                "months_left": r.get("months_left"), "schedule": ans.get("schedule", []), "balance_cents": ans.get("balance_cents"), "pack": ans.get("pack")}
    if interim_rate_bp > 0 and 0 < interim_rate_bp <= 10000:
        monthly = _div_round(_div_round(net_total, 12) * interim_rate_bp, 10000)
        return {**base, "state": "interim", "source": "interim_percent", "monthly_cents": monthly, "planned_cents": monthly * 12, "reason": ans.get("state"),
                "notes": notes + [f"interim reserve: {interim_rate_bp / 100:g}% of the average monthly net, a stop-gap you set, not a tax calculation"]}
    return {**base, "state": ans.get("state", "unavailable"), "reason": ans.get("reason"), "message": ans.get("message")}


def tax_items(res: Mapping[str, Any], today: date, days: int) -> List[Dict[str, Any]]:
    """The balance of the estimate as a BILL of the forecast on its window (27.4: tax payments are bills in the pool that pays them; a refund is not counted: the rule of 9.3,
    never in the headline until it has landed). Only an engine answer has a date; an interim percentage has none, so it makes no bill and only the monthly reserve."""
    out: List[Dict[str, Any]] = []
    if res.get("source") != "engine":
        return out
    last = today + timedelta(days=days)
    for s in res.get("schedule") or ():
        c = s.get("cents")
        if s.get("kind") != "balance" or not isinstance(c, Mapping):
            continue
        try:
            a, b = date.fromisoformat(s["from"]), date.fromisoformat(s["to"])
        except (KeyError, TypeError, ValueError):
            continue
        low, exp, high = (max(0, int(c.get(k, 0))) for k in ("low", "expected", "high"))
        if high <= 0 or b < today or a > last:
            continue
        out.append({"id": f"income_model:tax:{a.isoformat()}", "kind": "bill", "window": [a.isoformat(), b.isoformat()], "low_cents": min(low, exp), "expected_cents": exp,
                    "high_cents": max(high, exp), "p": 1.0, "_label": "tax", "_source": "income_model", "_account": "", "_driver": "tax"})
    return out


def view(src: Source, person: str) -> Dict[str, Any]:
    """What `person` may see of a source. The owner sees it whole; a person it is only SHARED with sees the kind, their share and their part of the net: never the label, the
    account, the gross, the deductions, the components or the other people's shares (25.8: not visible to the household unless shared explicitly, and then only the part shared)."""
    now = src.versions[-1] if src.versions else None
    if person == src.owner:
        return {"id": src.id, "owner": True, "label": src.label, "kind": src.kind, "account_id": src.account_id, "tax_kind": src.tax_kind, "state": src.state,
                "shares": [{"person": p, "share_bp": b} for p, b in src.shares],
                "versions": [{"valid_from": v.valid_from.isoformat(), "currency": v.currency, "pay_frequency": v.pay_frequency, "gross_cents": v.gross_cents, "net_cents": v.net_cents,
                              "deductions_cents": v.deductions_cents, "withheld_cents": v.withheld_cents, "components": len(v.components)} for v in src.versions]}
    return {"id": src.id, "owner": False, "kind": src.kind, "state": src.state, "share_bp": share_bp(src, person),
            "net_cents": person_cents(src, now.net_cents, person) if now else None, "currency": now.currency if now else None, "pay_frequency": now.pay_frequency if now else None}


async def model_for_forecast(income_store, tax_store, person: str, today: date, days: int, *, interim_rate_bp: int = 0, env=None, transport=None) -> Optional[Dict[str, Any]]:
    """What `cashflow_forecast_read.assemble(income_model=...)` takes: `{income, bills, notes, reserve}`, or None when the person has no confirmed version (the forecast then
    stays on the transactions, exactly as without the flag). `reserve` is the tax reserve of the income year of today (the engine's figure, or the labelled stop-gap, or no figure)."""
    sources = await income_store.sources(person)
    items, notes = forecast_items(sources, person, today, days)
    if not items:
        return None
    reserve = await tax_reserve(tax_store, sources, person, today.year, today, interim_rate_bp=interim_rate_bp, env=env, transport=transport)
    return {"income": items, "bills": tax_items(reserve, today, days), "notes": notes, "reserve": {k: reserve.get(k) for k in ("state", "source", "monthly_cents", "planned_cents", "due_by", "tax_year", "disclaimer")}}
