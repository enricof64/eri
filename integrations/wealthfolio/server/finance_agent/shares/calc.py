# SPDX-License-Identifier: MPL-2.0
"""Share maths, exact. Money is integer cents, shares are `Fraction` (a percent typed with at most 4 decimals, or a quota `units / units_total`),
so no float ever decides a cent. Pure functions, no store."""
from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from fractions import Fraction
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

HUNDRED = Fraction(100)
UNLISTED = "unlisted"
MAX_CENTS = 10 ** 14


def cents_of(v) -> int:
    """A typed amount (str, int, float) to cents, half-even; refuses NaN, infinity, a negative or an absurd value."""
    try:
        d = Decimal(str(v).strip())
    except InvalidOperation:
        raise ValueError("amount: not a number") from None
    if not d.is_finite() or d < 0:
        raise ValueError("amount: must be zero or more")
    if d > MAX_CENTS // 100:
        raise ValueError("amount: too large")
    c = int((d * 100).quantize(Decimal(1), rounding=ROUND_HALF_EVEN))
    if c > MAX_CENTS:
        raise ValueError("amount: too large")
    return c


def money(cents: int) -> float:
    return cents / 100.0


def percent_of(v) -> Fraction:
    """A typed percent, 0 < p <= 100, at most 4 decimals (the database column is numeric(7,4))."""
    try:
        d = Decimal(str(v).strip())
    except InvalidOperation:
        raise ValueError("percent: not a number") from None
    if not d.is_finite() or d <= 0 or d > 100 or d != d.quantize(Decimal("0.0001")):
        raise ValueError("percent: more than 0 and at most 100, four decimals at most")
    return Fraction(d)


def fraction_text(f: Fraction) -> str:
    """The exact decimal text of a percent that has at most 4 decimals (what the column stores)."""
    return str((Decimal(f.numerator) / Decimal(f.denominator)).quantize(Decimal("0.0001")))


def quota_percent(units: Fraction, units_total: Fraction) -> Fraction:
    return units / units_total * HUNDRED


def allocate(cents: int, weights: Sequence[Tuple[str, Fraction]]) -> Dict[str, int]:
    """Split `cents` by `weights` (percent, sum <= 100) by the largest remainder. The part that no weight claims (100 - sum) is returned under
    `unlisted`, so the parts ALWAYS add up to `cents`. Ties go to the smaller key: the result does not depend on the order of `weights`.
    Nobody is more than one cent from the exact share."""
    if cents < 0:
        raise ValueError("cents must be zero or more")
    keys = [k for k, _ in weights]
    if len(set(keys)) != len(keys) or UNLISTED in keys:
        raise ValueError("duplicate holder")
    if any(w <= 0 for _, w in weights):
        raise ValueError("a weight must be positive")
    rest = HUNDRED - sum((w for _, w in weights), Fraction(0))
    if rest < 0:
        raise ValueError("the shares add up to more than 100")
    full = sorted(list(weights) + ([(UNLISTED, rest)] if rest > 0 else []), key=lambda kw: kw[0])
    exact = {k: Fraction(cents) * w / HUNDRED for k, w in full}
    out = {k: int(e) for k, e in exact.items()}                       # floor (e >= 0)
    left = cents - sum(out.values())
    order = sorted(exact, key=lambda k: (-(exact[k] - out[k]), k))
    for k in order[:left]:
        out[k] += 1
    return out


def within_one_cent(cents: int, weights: Sequence[Tuple[str, Fraction]], got: Dict[str, int]) -> bool:
    return all(abs(got.get(k, 0) - Fraction(cents) * w / HUNDRED) < 1 for k, w in weights)


def total_ok(percents: Iterable[Fraction]) -> bool:
    """Σ <= 100, exactly. Less than 100 is allowed (the rest is `unlisted`), more is refused and never rescaled."""
    return sum(percents, Fraction(0)) <= HUNDRED


def unlisted(percents: Iterable[Fraction]) -> Fraction:
    return max(Fraction(0), HUNDRED - sum(percents, Fraction(0)))


def pct_float(f: Fraction) -> float:
    return float(Decimal(f.numerator) / Decimal(f.denominator))


def units_of(v) -> Fraction:
    """A typed number of units (a quota numerator or denominator): more than 0, at most 4 decimals."""
    try:
        d = Decimal(str(v).strip())
    except InvalidOperation:
        raise ValueError("units: not a number") from None
    if not d.is_finite() or d <= 0 or d > Decimal("1e12") or d != d.quantize(Decimal("0.0001")):
        raise ValueError("units: more than 0, four decimals at most")
    return Fraction(d)
