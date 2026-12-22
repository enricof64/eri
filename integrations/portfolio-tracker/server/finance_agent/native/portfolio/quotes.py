# SPDX-License-Identifier: MPL-2.0
"""One-time quote import for the native portfolio (SPEC 942.5): the backfill that does not depend on any provider.

A local CSV file, header required, columns ``date,isin_or_symbol,price,currency`` (ISO dates, a dot as the decimal separator,
``currency`` may be empty = the instrument's). Each row is matched to one of the PERSON'S instruments by ISIN or ticker alias; a
row that matches none is reported by its line number and skipped, never guessed. Rows are stored as the person's own word
(kind ``manual``, source ``manual``, owned by the person: nobody else's valuation changes) or, with ``kind="derived"``, as derived
closes. A manual quote wins over a provider close of the same day; running the file again replaces the same (person, listing,
day) rows, so it is idempotent. The price is stored AS GIVEN: for a percent-quoted bond held as nominal, write the fraction
(0.86125) or pass ``factor=0.01`` with the percent file. Nothing here reads or writes Wealthfolio.
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional, Tuple

from ...market import core
from .store import Instrument, PortfolioError, PortfolioStore, StoredPrice, utcnow
from .types import PriceKind, PricePoint

MAX_BYTES = 1_048_576
MAX_ROWS = 20_000
COLUMNS = ("date", "isin_or_symbol", "price", "currency")
_CCY = re.compile(r"^[A-Za-z]{3}$")


@dataclass
class QuotePlan:
    rows: List[Tuple[Instrument, StoredPrice]] = field(default_factory=list)
    bad_lines: List[int] = field(default_factory=list)          # a line that is not a valid quote
    unknown_lines: List[int] = field(default_factory=list)      # a valid quote whose identifier is none of the person's instruments

    def summary(self) -> Dict[str, int]:
        return {"rows": len(self.rows), "bad": len(self.bad_lines), "unknown_identifier": len(self.unknown_lines),
                "instruments": len({i.id for i, _ in self.rows})}


async def _resolve(store: PortfolioStore, person: str, ident: str, cache: Dict[str, Optional[str]]) -> Optional[str]:
    key = ident.upper()
    if key not in cache:
        found = None
        for scheme in (("isin",) if core.ISIN_RE.match(key) else ()) + ("ticker",):
            found = await store.find_alias(person, scheme, key, "")
            if found:
                break
        cache[key] = found
    return cache[key]


async def plan_quotes(store: PortfolioStore, person: str, data: bytes, *, kind: str = "manual", factor: Decimal = Decimal(1),
                      today: Optional[date] = None) -> QuotePlan:
    if kind not in ("manual", "derived"):
        raise PortfolioError("an imported quote is manual or derived")
    if len(data) > MAX_BYTES:
        raise PortfolioError("the file is too large")
    if not factor.is_finite() or factor <= 0:
        raise PortfolioError("the factor must be positive")
    today = today or utcnow().date()
    reader = csv.reader(io.StringIO(data.decode("utf-8-sig", "replace")))
    head = next(reader, None)
    if head is None or tuple(h.strip().lower() for h in head[:4]) != COLUMNS:
        raise PortfolioError("the first line must be: " + ",".join(COLUMNS))
    plan = QuotePlan()
    insts = {i.id: i for i in await store.instruments(person)}
    cache: Dict[str, Optional[str]] = {}
    for n, row in enumerate(reader, 2):
        if not any(c.strip() for c in row):
            continue
        if n - 1 > MAX_ROWS:
            raise PortfolioError("too many rows")
        if len(row) < 3:
            plan.bad_lines.append(n)
            continue
        try:
            day = date.fromisoformat(row[0].strip())
            price = Decimal(row[2].strip()) * factor
        except (ValueError, InvalidOperation):
            plan.bad_lines.append(n)
            continue
        ccy = (row[3].strip() if len(row) > 3 else "").upper()
        ident = row[1].strip()
        if not price.is_finite() or price <= 0 or day > today or not ident or (ccy and not _CCY.match(ccy)):
            plan.bad_lines.append(n)
            continue
        iid = await _resolve(store, person, ident, cache)
        inst = insts.get(iid) if iid else None
        if inst is None:
            plan.unknown_lines.append(n)
            continue
        k = PriceKind(kind)
        pt = PricePoint(inst.listing, day, price.quantize(Decimal("1e-8")), ccy or inst.currency.upper(), False,
                        "manual" if k == PriceKind.MANUAL else "csv_import", k)
        plan.rows.append((inst, StoredPrice(pt, utcnow(), False, person)))
    return plan


async def commit_quotes(store: PortfolioStore, person: str, plan: QuotePlan) -> int:
    """Write the planned rows and dirty the accounts that hold each instrument from its earliest imported day."""
    from .entry import touch_instrument
    if not plan.rows:
        return 0
    await store.put_prices([p for _, p in plan.rows])
    first: Dict[str, date] = {}
    for inst, p in plan.rows:
        first[inst.id] = min(first.get(inst.id, p.point.day), p.point.day)
    for iid, day in first.items():
        await touch_instrument(store, person, iid, day)
    return len(plan.rows)
