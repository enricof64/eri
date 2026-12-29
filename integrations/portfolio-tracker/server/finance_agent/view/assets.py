# SPDX-License-Identifier: MPL-2.0
"""ERI Finance: the per-asset read of the wrapper (SPEC 922 slice 1). READ ONLY, a pure pass-through of Wealthfolio.

Wealthfolio's net-worth call folds every manually valued asset into a category line («Properties»). The assets themselves are separate
rows of `GET /assets` (each with a `kind`) and their valuation is the latest quote (`POST /market-data/quotes/latest`). This module
turns those two reads into the contract's `Asset` / `Liability` models. It receives a `ReadOnlyWealthfolio`: it cannot write.

What Wealthfolio does NOT say is left absent, never guessed: owners and shares, residence-vs-rental, a watch versus any other
collectible, a loan's link to its property, the review interval. Those belong to the ERI sidecar of a later slice.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from .. import portfolio
from .contract import (Asset, AssetDetail, AssetTotal, Assets, Liabilities, Liability, Meta, Source, TotalBasis)

STALE_DAYS = 90        # Wealthfolio flagged a 94-day-old valuation as stale; a manual value older than a quarter is shown as old

# Wealthfolio's `kind` (upper case) -> the contract's category. COLLECTIBLE stays `collection`: a watch is not distinguishable.
CATEGORY = {"PROPERTY": "real_estate", "VEHICLE": "vehicle", "COLLECTIBLE": "collection", "PRECIOUS_METAL": "precious_metal",
            "OTHER": "other"}
LIABILITY_KIND = "LIABILITY"


def _name(a: Dict[str, Any]) -> str:
    return str(a.get("name") or a.get("displayCode") or a.get("instrumentSymbol") or a.get("id") or "?")


def _quote(q: Optional[Dict[str, Any]]) -> Tuple[Optional[float], Optional[date]]:
    if not q or q.get("close") is None:
        return None, None
    return portfolio.f(q.get("close")), portfolio.day(q.get("timestamp") or q.get("date"))


def _age(as_of: Optional[date], today: date) -> Tuple[bool, Optional[int]]:
    if as_of is None:
        return True, None
    days = max(0, (today - as_of).days)
    return days > STALE_DAYS, days


def _asset(a: Dict[str, Any], q: Optional[Dict[str, Any]], today: date, base: str) -> Asset:
    v, d = _quote(q)
    stale, days = _age(d, today)
    manual = str(a.get("quoteMode") or "").upper() == "MANUAL"
    return Asset(id=str(a.get("id")), name=_name(a), category=CATEGORY[str(a.get("kind")).upper()],
                 provider_kind=str(a.get("kind")).upper(), currency=str((q or {}).get("currency") or a.get("quoteCcy") or base),
                 status="held" if a.get("isActive", True) is not False else "archived",
                 value=round(v, 2) if v is not None else None, value_as_of=d,
                 value_source=("manual" if manual else "provider") if v is not None else None,
                 value_kind="declared" if v is not None and manual else None, stale=stale, stale_days=days)


def _liability(a: Dict[str, Any], q: Optional[Dict[str, Any]], today: date, base: str) -> Liability:
    v, d = _quote(q)
    stale, days = _age(d, today)
    return Liability(id=str(a.get("id")), name=_name(a), currency=str((q or {}).get("currency") or a.get("quoteCcy") or base),
                     principal_residual=round(abs(v), 2) if v is not None else None, residual_as_of=d, stale=stale, stale_days=days)


def _totals(rows: List[Any], key: str) -> List[AssetTotal]:
    by: Dict[str, List[float]] = {}
    for r in rows:
        v = getattr(r, key)
        if v is not None:
            by.setdefault(r.currency, []).append(v)
    return [AssetTotal(currency=c, value=round(sum(v), 2), count=len(v)) for c, v in sorted(by.items())]


def _meta(today: date, base: str, warnings: List[str]) -> Meta:
    return Meta(provider="wealthfolio", as_of=today, currency=base,
                sources=[Source(id="wealthfolio", label="Wealthfolio", kind="provider", as_of=today)], warnings=warnings,
                assumptions=["each value is the latest valuation stored in Wealthfolio, in the asset's own currency, not converted"],
                capabilities={"assets": True, "liabilities": True})


async def _load(wf: Any) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    rows = [a for a in await wf.assets() if str(a.get("kind") or "").upper() in CATEGORY or str(a.get("kind") or "").upper() == LIABILITY_KIND]
    quotes = await wf.latest_quotes([str(a.get("id")) for a in rows])
    return rows, quotes


def _warn(items: List[Any], noun: str) -> List[str]:
    out = []
    novalue = sum(1 for i in items if (getattr(i, "value", None) if hasattr(i, "value") else i.principal_residual) is None)
    if novalue:
        out.append(f"{novalue} {noun}(s) with no valuation stored")
    old = [i for i in items if i.stale and i.stale_days is not None]
    if old:
        w = max(old, key=lambda i: i.stale_days)
        out.append(f"{len(old)} {noun}(s) with an old valuation (oldest: {w.name}, {w.stale_days} days)")
    return out


async def read_assets(wf: Any, today: date, base: str, category: str = "", status: str = "") -> Assets:
    rows, quotes = await _load(wf)
    items = [_asset(a, quotes.get(str(a.get("id"))), today, base) for a in rows if str(a.get("kind")).upper() in CATEGORY]
    items.sort(key=lambda x: (x.category, x.name.lower()))
    if category:
        items = [i for i in items if i.category == category]
    if status:
        items = [i for i in items if i.status == status]
    dates = [i.value_as_of for i in items if i.value_as_of]
    basis = TotalBasis(includes=[f"{i.name} ({i.value_as_of.isoformat() if i.value_as_of else 'no date'})" for i in items if i.value is not None],
                       excludes=[i.name for i in items if i.value is None] + ["liabilities", "investment accounts"],
                       source="Wealthfolio", as_of=min(dates) if dates else None,
                       note="values are the latest valuation stored, per currency, not converted; the date of each is its own")
    from ..assets import service
    return Assets(meta=_meta(today, base, _warn(items, "asset")), assets=items, totals=_totals(items, "value"), basis=basis,
                  groups=service.groups(items, total_fn=lambda rs: _totals(rs, "value")))


async def read_asset(wf: Any, asset_id: str, today: date, base: str) -> Optional[AssetDetail]:
    got = await read_assets(wf, today, base)
    hit = next((a for a in got.assets if a.id == asset_id), None)
    return AssetDetail(meta=got.meta, asset=hit) if hit else None


async def read_liabilities(wf: Any, today: date, base: str) -> Liabilities:
    rows, quotes = await _load(wf)
    items = [_liability(a, quotes.get(str(a.get("id"))), today, base) for a in rows if str(a.get("kind")).upper() == LIABILITY_KIND]
    items.sort(key=lambda x: x.name.lower())
    dates = [i.residual_as_of for i in items if i.residual_as_of]
    basis = TotalBasis(includes=[i.name for i in items if i.principal_residual is not None],
                       excludes=[i.name for i in items if i.principal_residual is None],
                       source="Wealthfolio", as_of=min(dates) if dates else None,
                       note="the residual is the latest value stored for the liability; instalments, rate and the link to a property are not read")
    return Liabilities(meta=_meta(today, base, _warn(items, "liability")), liabilities=items,
                       totals=_totals(items, "principal_residual"), basis=basis)
