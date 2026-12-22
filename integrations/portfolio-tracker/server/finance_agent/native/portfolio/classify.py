# SPDX-License-Identifier: MPL-2.0
"""Classification precedence for allocation by region, sector, class, type and currency (SPEC 942.7). PURE.

Candidates come from the data layer (never from a provider call here): a manual assignment of the person, the justETF page
parse, the quote provider's profile. `resolve` picks, FIELD BY FIELD, the best source in this order: manual > justetf >
yahoo (profile) > any other source > nothing (`unclassified`). A manual value always wins, whatever its date; an automatic
value older than `REFRESH_DAYS` (7) still counts but is reported as stale so the screen can say so. Allocation is always
today's classification applied to the as-of positions (a change of an ETF's published weights never rewrites history).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Dict, Iterable, List, Mapping, Optional, Tuple

from .types import ZERO
from .valuation import Classification

PRECEDENCE = ("manual", "justetf", "yahoo")
REFRESH_DAYS = 7


@dataclass(frozen=True)
class ClassRecord:
    """What ONE source says about ONE instrument; every field may be empty (the source does not know)."""
    instrument: str
    source: str
    as_of: Optional[date] = None
    name: str = ""
    kind: str = ""
    asset_class: str = ""
    currency: str = ""
    regions: Mapping[str, Decimal] = field(default_factory=dict)
    sectors: Mapping[str, Decimal] = field(default_factory=dict)


@dataclass(frozen=True)
class Resolved:
    classes: Dict[str, Classification]
    stale: List[str]                       # instruments whose region or sector weights come from an old automatic record
    has_regions: bool
    has_sectors: bool


def _rank(source: str) -> int:
    s = (source or "").lower()
    return PRECEDENCE.index(s) if s in PRECEDENCE else len(PRECEDENCE)


def _clean(w: Mapping[str, Decimal]) -> Dict[str, Decimal]:
    return {str(k): Decimal(v) for k, v in w.items() if k and Decimal(v) > ZERO}


def resolve(records: Iterable[ClassRecord], today: date) -> Resolved:
    by: Dict[str, List[ClassRecord]] = {}
    for r in records:
        by.setdefault(r.instrument, []).append(r)
    classes: Dict[str, Classification] = {}
    stale: List[str] = []
    for inst in sorted(by):
        # best source first, then the newest record of that source
        recs = sorted(by[inst], key=lambda r: (_rank(r.source), -(r.as_of.toordinal() if r.as_of else 0)))

        def pick(attr: str) -> Tuple[object, Optional[ClassRecord]]:
            for r in recs:
                v = getattr(r, attr)
                v = _clean(v) if isinstance(v, Mapping) else v
                if v:
                    return v, r
            return ({} if attr in ("regions", "sectors") else ""), None

        name, _ = pick("name")
        kind, _ = pick("kind")
        cls, _ = pick("asset_class")
        ccy, _ = pick("currency")
        regions, rr = pick("regions")
        sectors, sr = pick("sectors")
        classes[inst] = Classification(name=str(name), kind=str(kind), asset_class=str(cls), currency=str(ccy),
                                       regions=regions, sectors=sectors)          # type: ignore[arg-type]
        for r in (rr, sr):
            if r is not None and r.source.lower() != "manual" and (r.as_of is None or (today - r.as_of).days > REFRESH_DAYS):
                if inst not in stale:
                    stale.append(inst)
    return Resolved(classes, stale, any(c.regions for c in classes.values()), any(c.sectors for c in classes.values()))
