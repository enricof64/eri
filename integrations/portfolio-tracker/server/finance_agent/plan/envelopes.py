# SPDX-License-Identifier: MPL-2.0
"""Category limits and envelopes (SPEC 943.7), PURE: integer cents, no I/O, no clock (`today` is a parameter).

The caller passes transactions that ALREADY went through the single transfer filter (`plan.filters.exclude_transfers`, 943.2 principle
2): this module never decides what a transfer is. Everything is recomputed from the transactions and the definitions, so closing a month
twice gives the same result and the persisted `envelope_period.spent` is only a cache. Editing a past month's target changes that month
and the carry chain after it, nothing before."""
from __future__ import annotations

import calendar
import statistics
from dataclasses import dataclass, field
from datetime import date
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .types import PlanTx

ROLLOVERS = ("none", "carry", "cap")
KINDS = ("fixed", "flexible")
POT_ID = "_uncategorised"
MAX_CHAIN = 24                      # months of history a carry chain looks back (a longer chain starts from zero there)


@dataclass(frozen=True)
class EnvDef:
    id: str
    name: str
    category_ids: Tuple[str, ...]
    target_cents: int = 0
    kind: str = "flexible"
    rollover: str = "none"
    cap_cents: Optional[int] = None
    protect: bool = False
    position: int = 0
    archived: bool = False


@dataclass(frozen=True)
class EnvMonth:
    id: str
    name: str
    kind: str                         # fixed | flexible | system
    month: str
    target: int
    carried_in: int
    spent: int
    available: int                    # target + carried_in - spent
    remaining_ratio: Optional[float]  # available / (target + carried_in); None when there is no limit
    pace: Optional[float]             # share of the limit spent minus share of the month elapsed
    projected: Optional[int]          # projected month-end spend
    rollover: str
    category_ids: Tuple[str, ...]
    protect: bool = False
    closing: int = 0                  # what carries to the next month before the rollover rule


def check_categories(defs: Sequence[EnvDef], new: EnvDef) -> None:
    """A category in two (active) envelopes is refused at write time."""
    for d in defs:
        if d.id == new.id or d.archived or new.archived:
            continue
        both = set(d.category_ids) & set(new.category_ids)
        if both:
            raise ValueError(f"category «{sorted(both)[0]}» is already in the limit «{d.name}»")


def month_key(d: date) -> str:
    return d.strftime("%Y-%m")


def _shift(m: str, n: int) -> str:
    y, mo = int(m[:4]), int(m[5:7])
    i = y * 12 + mo - 1 + n
    return f"{i // 12:04d}-{i % 12 + 1:02d}"


def _days(m: str) -> int:
    return calendar.monthrange(int(m[:4]), int(m[5:7]))[1]


def spend_by_month(txs: Iterable[PlanTx], categories: Optional[Sequence[str]] = None, pot: Optional[set] = None) -> Dict[str, int]:
    """Net spend (cents, positive = spent; a refund in the category reduces it) per month. `categories` = the envelope's categories;
    `pot` = the categories that belong to SOME envelope (the uncategorised pot is every other outflow of kind «uscita»)."""
    out: Dict[str, int] = {}
    for t in txs:
        if t.pending:
            continue
        if categories is not None:
            if t.category not in categories:
                continue
        else:
            if t.cents >= 0 or t.tipo not in ("uscita", "") or t.category in (pot or ()):
                continue
        out[month_key(t.day)] = out.get(month_key(t.day), 0) - t.cents
    return out


def _closing_to_carry(e: EnvDef, closing: int) -> int:
    if e.rollover == "carry":
        return closing
    if e.rollover == "cap":
        return min(closing, e.cap_cents if e.cap_cents is not None else closing)
    return 0


def median_daily(spent: Dict[str, int], today: date, n: int = 3) -> int:
    """Median daily spend (cents, floored at 0) over the last `n` FULL months before today's month."""
    cur = month_key(today)
    vals = [spent.get(_shift(cur, -k), 0) / _days(_shift(cur, -k)) for k in range(1, n + 1)]
    return max(0, int(round(statistics.median(vals))))


def _elapsed(m: str, today: date) -> float:
    cur = month_key(today)
    if m < cur:
        return 1.0
    if m > cur:
        return 0.0
    return today.day / _days(m)


def envelope_chain(e: EnvDef, spent: Dict[str, int], month: str, today: date,
                   overrides: Optional[Dict[str, int]] = None, first: Optional[str] = None) -> EnvMonth:
    """The envelope's figures for `month`, walking the carry chain from its first month (the earliest of `first`, its overrides and its
    spending, at most MAX_CHAIN months back)."""
    overrides = overrides or {}
    seeds = [m for m in list(spent) + list(overrides) + ([first] if first else []) if m <= month]
    start = max(min(seeds), _shift(month, -MAX_CHAIN)) if seeds else month
    carried, m = 0, start
    while True:
        target = overrides.get(m, e.target_cents)
        sp = spent.get(m, 0)
        limit = target + carried
        closing = limit - sp
        if m == month:
            el = _elapsed(m, today)
            rate = median_daily(spent, today)
            days_left = max(0, _days(m) - (today.day if m == month_key(today) else (_days(m) if m < month_key(today) else 0)))
            proj = sp if m < month_key(today) else sp + rate * days_left
            return EnvMonth(e.id, e.name, e.kind, m, target, carried, sp, closing,
                            round(closing / limit, 6) if limit > 0 else None,
                            round(sp / limit - el, 6) if limit > 0 else None, int(proj), e.rollover, e.category_ids, e.protect, closing)
        carried = _closing_to_carry(e, closing)
        m = _shift(m, 1)


def month_view(defs: Sequence[EnvDef], txs: Sequence[PlanTx], month: str, today: date,
               overrides: Optional[Dict[str, Dict[str, int]]] = None) -> List[EnvMonth]:
    """The system «uncategorised» pot FIRST, then the active envelopes by position. `overrides[env_id][month] = target cents`."""
    overrides = overrides or {}
    active = sorted((d for d in defs if not d.archived), key=lambda d: (d.position, d.name))
    used = {c for d in active for c in d.category_ids}
    pot_spent = spend_by_month(txs, None, used)
    pot = EnvDef(POT_ID, "uncategorised", (), 0, "flexible", "none")
    p = envelope_chain(pot, pot_spent, month, today)
    rows = [EnvMonth(p.id, p.name, "system", month, 0, 0, p.spent, -p.spent, None, None, p.projected, "none", (), False, -p.spent)]
    for d in active:
        rows.append(envelope_chain(d, spend_by_month(txs, d.category_ids), month, today, overrides.get(d.id)))
    return rows


def suggest_limits(txs: Sequence[PlanTx], today: date, existing: Sequence[EnvDef] = ()) -> List[Dict[str, object]]:
    """«Set Groceries to 420?»: per category, the median of the last three FULL months' net spend (never the partial month), rounded to
    a whole currency unit, for categories that were spent in at least one of those months. Sorted by size."""
    cur = month_key(today)
    months = [_shift(cur, -k) for k in (1, 2, 3)]
    per: Dict[str, Dict[str, int]] = {}
    for t in txs:
        if t.pending or t.cents >= 0 or t.tipo not in ("uscita", "") or month_key(t.day) not in months:
            continue
        per.setdefault(t.category or "", {}).setdefault(month_key(t.day), 0)
        per[t.category or ""][month_key(t.day)] -= t.cents
    have = {c: d.target_cents for d in existing if not d.archived for c in d.category_ids}
    out = []
    for cat, by in per.items():
        if not cat:
            continue
        med = int(round(statistics.median([by.get(m, 0) for m in months]) / 100.0)) * 100
        if med > 0:
            out.append({"category": cat, "suggested": med, "current": have.get(cat)})
    return sorted(out, key=lambda r: (-r["suggested"], r["category"]))
