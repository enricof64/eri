# SPDX-License-Identifier: MPL-2.0
"""Turns the store's records into the contract's `Asset` / `Liability` models (SPEC 922.1, 922.3, 922.5). Pure over what it is given:
the routes load the records (and the loans, from the native accounts or from Wealthfolio) and call these functions."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..view import contract as C
from . import calc
from .model import AssetRec, Link, Terms, Valuation, insurance_at

PROVIDER = "wealthfolio"


@dataclass
class LoanInfo:
    id: str
    name: str
    currency: str
    residual: Optional[float]
    as_of: Optional[date]
    source: str                 # manual | bank | wealthfolio


def current_valuation(vals: Sequence[Valuation]) -> Tuple[Optional[Valuation], Optional[Valuation]]:
    """`(current, pending)`. Current = the latest ACCEPTED value by date (a declared one beats an estimate of the same day). Pending = the
    latest not-yet-accepted estimate DATED AFTER the current one: an older estimate is ignored and never changes the current value."""
    ok = [v for v in vals if v.accepted]
    cur = max(ok, key=lambda v: (v.on_date, v.kind == "declared", v.id), default=None)
    pend = [v for v in vals if not v.accepted and (cur is None or v.on_date > cur.on_date)]
    return cur, max(pend, key=lambda v: (v.on_date, v.id), default=None)


def _val(v: Valuation) -> C.AssetValuation:
    return C.AssetValuation(id=v.id or None, date=v.on_date, amount=v.amount, currency=v.currency, source=v.source, kind=v.kind,  # type: ignore[arg-type]
                            accepted=v.accepted, note=v.note or None, low=v.low, high=v.high, method=v.method or None)


def residual_of(loan: Optional[LoanInfo], t: Optional[Terms]) -> Tuple[Optional[float], Optional[date]]:
    """What is still owed, from the person's terms when they typed a residual, else from the account / provider itself."""
    if t is not None and t.principal_residual is not None:
        return t.principal_residual, t.residual_as_of
    return (loan.residual, loan.as_of) if loan else (None, None)


def compose(rec: AssetRec, vals: Sequence[Valuation], links: Sequence[Link], terms: Dict[str, Terms], loans: Dict[str, LoanInfo],
            person: str, today: date, base_value: Optional[Tuple[float, Optional[date], Optional[str], Optional[str]]] = None,
            visible_projects: Optional[Sequence[str]] = None) -> C.Asset:
    """One asset as the CALLER sees it. `base_value` = (value, as_of, source, kind) of the provider for a wrapper sidecar: a sidecar value
    dated later wins, otherwise the provider's value stands."""
    cur, pend = current_valuation(vals)
    value_total, as_of, src, kind = (cur.amount, cur.on_date, cur.source, cur.kind) if cur else (None, None, None, None)
    if base_value is not None and base_value[0] is not None and (as_of is None or (base_value[1] or date.min) >= as_of):
        value_total, as_of, src, kind = base_value
    mine = next((o.share_percent for o in rec.owners if o.person == person), None)
    value = calc.my_share(value_total, mine if mine is not None else 100.0)
    days = None if as_of is None else max(0, (today - as_of).days)
    stale = as_of is None or (days or 0) > rec.review_interval_days
    liab_ids = [l.target_id for l in links if l.kind == "liability"]
    parts = []
    for l in links:
        if l.kind != "liability":
            continue
        res, _ = residual_of(loans.get(l.target_id), terms.get(l.target_id))
        if res is not None:
            parts.append((res, l.allocation_percent))
    have_debt = bool(parts) or not liab_ids
    # A person's card shows their share of the VALUE, so it shows the same share of the DEBT: the loan is not a borrower-level record in this
    # model (it belongs to its holder's account and the household counts it once), so the asset's ownership share is the one rule for both.
    d = round(calc.my_share_of_debt(calc.debt(parts), mine), 2) if liab_ids and have_debt else None
    by_kind = lambda k: [l.target_id for l in links if l.kind == k]       # noqa: E731
    projects = [p for p in by_kind("project") if visible_projects is None or p in visible_projects]
    pu = rec.purchase or {}
    gain, gain_pct = calc.gain(value_total, pu.get("price"), mine)
    return C.Asset(
        id=rec.provider_asset_id if rec.provider_asset_id else rec.id, name=rec.name, category=rec.category,  # type: ignore[arg-type]
        subtype=rec.subtype, provider_kind=None, currency=rec.currency, status=rec.status,  # type: ignore[arg-type]
        value=value, value_as_of=as_of, value_source=src, value_kind=kind, stale=stale, stale_days=days,  # type: ignore[arg-type]
        owners=[C.AssetOwner(person=o.person, share_percent=o.share_percent) for o in rec.owners], my_share_percent=mine,
        scope=rec.scope, value_total=value_total, review_interval_days=rec.review_interval_days,
        purchase=C.AssetPurchase(price=pu.get("price"), date=calc_day(pu.get("date")), fees=pu.get("fees"), down_payment=pu.get("down_payment"),
                                   lines=[C.AcquisitionLine(kind=x["kind"], amount=x.get("amount"), date=calc_day(x.get("date")), note=x.get("note")) for x in pu.get("lines", [])]) if pu else None,
        rental=rec.rental if rec.subtype == "rental" else None, attributes=dict(rec.attributes),
        links=C.AssetLinks(liabilities=liab_ids, accounts=by_kind("account"), documents=by_kind("document"), projects=projects),
        debt=d, equity=calc.equity(value, d) if d is not None else None, ltv=calc.ltv(value, d) if d is not None else None,
        pending_estimate=_val(pend) if pend else None, gain=gain, gain_percent=gain_pct, notes=rec.notes or None,
        market_indicator=market_indicator(rec, value_total))


def market_indicator(rec: AssetRec, value_total: Optional[float]) -> Optional[C.MarketIndicator]:
    """Real estate only, and only when the person typed `area_m2` and `ref_price_m2` (a positive number each): area x price. Optional `ref_price_source` and
    `ref_price_date` say where and when the price comes from. No network, no stored value: it never reaches a total or the valuation history."""
    if rec.category != "real_estate":
        return None
    at = rec.attributes or {}
    try:
        area, price = float(at.get("area_m2")), float(at.get("ref_price_m2"))
    except (TypeError, ValueError):
        return None
    if not (0 < area <= 100000 and 0 < price <= 10_000_000):
        return None
    amount = round(area * price, 2)
    vs = round((amount - value_total) / value_total * 100.0, 1) if value_total and value_total > 0 else None
    src, when = at.get("ref_price_source"), at.get("ref_price_date")
    return C.MarketIndicator(amount=amount, per_m2=round(price, 2), area_m2=round(area, 2), currency=rec.currency,
                             source=str(src)[:200] if src else None, as_of=str(when)[:10] if when else None, versus_declared_percent=vs)


def calc_day(v: Any) -> Optional[date]:
    try:
        return v if isinstance(v, date) else date.fromisoformat(str(v)) if v else None
    except ValueError:
        return None


def totals(rows: Sequence[C.Asset]) -> List[C.AssetTotal]:
    by: Dict[str, List[float]] = {}
    for r in rows:
        if r.value is not None and r.status == "held":
            by.setdefault(r.currency, []).append(r.value)
    return [C.AssetTotal(currency=c, value=round(sum(v), 2), count=len(v)) for c, v in sorted(by.items())]


SECTIONS = ("property", "investment_property", "vehicles", "valuables", "holdings")
_VALUABLES = ("watch", "jewellery", "art", "collection", "precious_metal")


def section_of(category: str, subtype: Optional[str]) -> str:
    """The section of the Beni list an asset sits in. A let property is an investment; any other property (also one the provider gave with no
    subtype) is plain property; a category this code does not know is `holdings`, never dropped."""
    if category == "real_estate":
        return "investment_property" if subtype == "rental" else "property"
    if category == "vehicle":
        return "vehicles"
    return "valuables" if category in _VALUABLES else "holdings"


def groups(rows: Sequence[C.Asset], counted: Optional[Sequence[C.Asset]] = None, total_fn: Any = None) -> List[C.AssetGroup]:
    """Sections in a fixed order, empty ones left out. `counted` is the rows the grand total counts (an asset held by an entity is listed but not
    counted): the subtotals use it, so per currency they add up to `totals(counted)`. `total_fn` is the function that made the grand total (default `totals`)."""
    total_fn = total_fn or totals
    ids = {a.id for a in (rows if counted is None else counted)}
    out = []
    for key in SECTIONS:
        mine = [a for a in rows if section_of(a.category, a.subtype) == key]
        if mine:
            out.append(C.AssetGroup(key=key, asset_ids=[a.id for a in mine], totals=total_fn([a for a in mine if a.id in ids]),  # type: ignore[arg-type]
                                    count_no_value=sum(1 for a in mine if a.id in ids and a.status == "held" and a.value is None)))
    return out


def basis(rows: Sequence[C.Asset], source: str) -> C.TotalBasis:
    """SPEC 922.1: names the assets in a total with the date of each value and the ones left out (no value, or only an unaccepted estimate)."""
    held = [r for r in rows if r.status == "held"]
    inc = [f"{r.name} ({r.value_as_of.isoformat() if r.value_as_of else 'no date'})" for r in held if r.value is not None]
    exc = [r.name for r in held if r.value is None] + [f"{r.name} (estimate not approved)" for r in held if r.pending_estimate]
    dates = [r.value_as_of for r in held if r.value_as_of]
    return C.TotalBasis(includes=inc, excludes=exc + ["liabilities", "investment accounts"], source=source, as_of=min(dates) if dates else None,
                        note="my share of each value, in the asset's own currency, not converted; the date of each is its own; an estimate counts only once approved")


def warnings(rows: Sequence[C.Asset]) -> List[str]:
    out = []
    nov = sum(1 for r in rows if r.value is None)
    if nov:
        out.append(f"{nov} asset(s) with no valuation stored")
    old = [r for r in rows if r.stale and r.stale_days is not None and r.value is not None]
    if old:
        w = max(old, key=lambda r: r.stale_days or 0)
        out.append(f"{len(old)} asset(s) overdue for a new value (oldest: {w.name}, {w.stale_days} days)")
    pend = sum(1 for r in rows if r.pending_estimate)
    if pend:
        out.append(f"{pend} estimate(s) waiting for approval")
    return out


def liabilities(loans: Dict[str, LoanInfo], terms: Dict[str, Terms], links: Sequence[Link], today: date, stale_days: int = 90) -> List[C.Liability]:
    to_assets: Dict[str, List[str]] = {}
    for l in links:
        if l.kind == "liability" and l.asset_id:
            to_assets.setdefault(l.target_id, []).append(l.asset_id)
    out = []
    for lid, loan in sorted(loans.items(), key=lambda kv: kv[1].name.lower()):
        t = terms.get(lid)
        res, as_of = residual_of(loan, t)
        days = None if as_of is None else max(0, (today - as_of).days)
        out.append(C.Liability(
            id=lid, name=loan.name, currency=loan.currency, principal_residual=None if res is None else round(abs(res), 2), residual_as_of=as_of,
            source=(t.source if t else loan.source), stale=as_of is None or (days or 0) > stale_days, stale_days=days,  # type: ignore[arg-type]
            principal_initial=t.principal_initial if t else None, rate_annual=t.rate_annual if t else None,
            rate_kind=t.rate_kind if t else None, instalment=t.instalment if t else None,  # type: ignore[arg-type]
            instalment_every=t.instalment_every if t else None, maturity_date=t.maturity_date if t else None,  # type: ignore[arg-type]
            next_due=t.next_due if t else None,
            insurance_monthly=insurance_at(t.insurance, today) if t and t.insurance else None,
            insurance_steps=[C.InsuranceStep(effective_from=d, monthly=v) for d, v in (t.insurance if t else ())],
            asset_ids=sorted(set(to_assets.get(lid, [])))))
    return out


def average_equity(vals: Sequence[Valuation], share: Optional[float], debt: Optional[float], start: date, end: date) -> Optional[float]:
    """SPEC 922.5: the average of `value (my share) - debt` over the period, sampled on the first day of each month (and the last day).
    The value on a day is the latest ACCEPTED valuation on or before it; a day before the first valuation is not sampled. The debt is
    TODAY's residual for every sample (the residual's own history is not stored), which the basis note says. `None` without a sample."""
    ok = [v for v in vals if v.accepted]
    days = [date(y, m, 1) for y, m in ((int(k[:4]), int(k[5:])) for k in calc.month_keys(start, end))]
    days = [d for d in days if d >= start] + [end]
    out = []
    for d in days:
        got = [v for v in ok if v.on_date <= d]
        if not got:
            continue
        mine = calc.my_share(max(got, key=lambda v: (v.on_date, v.id)).amount, 100.0 if share is None else share)
        out.append(mine - (debt or 0.0))
    return round(sum(out) / len(out), 2) if out else None
