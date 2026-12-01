# SPDX-License-Identifier: AGPL-3.0-only
"""Small, exact helpers for money and dates, preinstalled in the `python` tool's
sandbox (SPEC §158). Pure standard library; numpy-financial, when installed,
offers the same formulas for arrays.

    from ericalc import payment, schedule, remaining, months_between, check_total

Rates are ANNUAL nominal percentages (3.5 = 3.5 %), paid `per_year` times a
year (12 = monthly). Amounts are rounded to cents only for display: the
schedule keeps full precision so the totals add up.
"""
from __future__ import annotations

import datetime as _dt
from typing import Any, Dict, Iterable, List, Optional, Sequence

__all__ = ["payment", "schedule", "remaining", "total_interest", "months_between",
           "add_months", "check_total", "table"]


def _r(rate_pct: float, per_year: int) -> float:
    return float(rate_pct) / 100.0 / int(per_year)


def payment(principal: float, rate_pct: float, years: float = 0, per_year: int = 12,
            n: Optional[int] = None) -> float:
    """The constant instalment of a French (fixed-instalment) amortisation:
    P·r / (1 − (1+r)^−n). `n` = number of instalments (default years·per_year)."""
    n = int(round(n if n is not None else years * per_year))
    if n <= 0:
        raise ValueError("the number of instalments must be positive")
    r = _r(rate_pct, per_year)
    if r == 0:
        return principal / n
    return principal * r / (1 - (1 + r) ** -n)


def schedule(principal: float, rate_pct: float, years: float = 0, per_year: int = 12,
             n: Optional[int] = None, instalment: Optional[float] = None,
             extra: Optional[Dict[int, float]] = None) -> List[Dict[str, float]]:
    """The amortisation table: one row per instalment with `k` (1-based),
    `instalment`, `interest`, `capital`, `extra` (prepayments by instalment
    number, e.g. {24: 10000}) and `balance` after it. Stops when repaid."""
    n = int(round(n if n is not None else years * per_year))
    r = _r(rate_pct, per_year)
    pay = instalment if instalment is not None else payment(principal, rate_pct, per_year=per_year, n=n)
    extra = extra or {}
    bal = float(principal)
    rows: List[Dict[str, float]] = []
    for k in range(1, n + 1):
        interest = bal * r
        cap = min(pay - interest, bal)
        bal -= cap
        x = min(float(extra.get(k, 0.0)), bal)
        bal -= x
        rows.append({"k": k, "instalment": cap + interest, "interest": interest, "capital": cap,
                     "extra": x, "balance": max(bal, 0.0)})
        if bal <= 1e-9:
            break
    return rows


def remaining(principal: float, rate_pct: float, years: float = 0, paid: int = 0,
              per_year: int = 12, n: Optional[int] = None) -> float:
    """Capital still owed after `paid` instalments (closed form)."""
    n = int(round(n if n is not None else years * per_year))
    r = _r(rate_pct, per_year)
    if r == 0:
        return principal * (1 - paid / n)
    pay = payment(principal, rate_pct, per_year=per_year, n=n)
    return principal * (1 + r) ** paid - pay * ((1 + r) ** paid - 1) / r


def total_interest(rows: Iterable[Dict[str, float]]) -> float:
    return sum(float(x["interest"]) for x in rows)


def add_months(d: _dt.date, months: int) -> _dt.date:
    """`d` plus `months` calendar months (the day is clipped to the month's end)."""
    y, m = divmod(d.month - 1 + int(months), 12)
    y += d.year
    m += 1
    for day in (d.day, 30, 29, 28):
        try:
            return d.replace(year=y, month=m, day=day)
        except ValueError:
            continue
    raise ValueError("invalid date")


def months_between(a: _dt.date, b: _dt.date) -> int:
    """Whole calendar months from `a` to `b` (negative if b < a)."""
    n = (b.year - a.year) * 12 + (b.month - a.month)
    if n > 0 and b.day < a.day:
        n -= 1
    elif n < 0 and b.day > a.day:
        n += 1
    return n


def check_total(parts: Dict[str, float], total: float, tol: float = 0.01,
                label: str = "total") -> str:
    """Do the parts add up to the total? Returns one line saying so, or the
    gap — a gap means a line that was not read, never something to explain away."""
    s = sum(float(v) for v in parts.values())
    gap = float(total) - s
    if abs(gap) <= tol:
        return f"OK: {' + '.join(parts)} = {s:.2f} = {label}"
    return (f"MISMATCH: {' + '.join(parts)} = {s:.2f}, {label} = {float(total):.2f}, "
            f"gap {gap:+.2f} (a line not read?)")


def table(rows: Sequence[Dict[str, Any]], cols: Optional[Sequence[str]] = None,
          digits: int = 2) -> str:
    """A Markdown table of dict rows, numbers with `digits` decimals."""
    if not rows:
        return ""
    cols = list(cols or rows[0].keys())

    def fmt(v: Any) -> str:
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return str(v)
        return str(v) if isinstance(v, int) else f"{v:,.{digits}f}"
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    out += ["| " + " | ".join(fmt(r.get(c, "")) for c in cols) + " |" for r in rows]
    return "\n".join(out)
