# SPDX-License-Identifier: MPL-2.0
"""Records and validation of the native asset store (SPEC 922.2). Plain dataclasses; `clean_*` raise `ValueError` with a safe sentence."""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .calc import ACQ_KINDS, COST_KINDS, INCOME_KINDS, line_kinds

CATEGORIES = ("real_estate", "vehicle", "watch", "precious_metal", "art", "collection", "jewellery", "business", "other")
STAKE_CATEGORY = "equity_stake"       # SPEC 926: allowed only with FINANCE_ENTITIES_ENABLED


def allowed_categories():
    """The categories a write may name: SPEC 922's nine, plus `equity_stake` while the entities flag is on (flag off: exactly what it was)."""
    from ..entities import enabled
    return CATEGORIES + (STAKE_CATEGORY,) if enabled() else CATEGORIES


SUBTYPES = ("residence_primary", "residence_secondary", "rental", "for_sale", "land", "garage", "other")
STATUSES = ("held", "sold", "archived")
LINK_KINDS = ("liability", "account", "document", "project", "transaction", "invoice_payment")
DOC_ROLES = ("deed", "insurance", "invoice", "lease", "certificate", "tax", "other")
ORIGINS = ("manual", "rule", "account_default")
VAL_KINDS = ("declared", "estimate")
CCY = re.compile(r"^[A-Z]{3}$")
ID = re.compile(r"^[A-Za-z0-9_.:\-]{1,100}$")


def new_id() -> str:
    return "ast_" + uuid.uuid4().hex[:12]


@dataclass(frozen=True)
class Owner:
    person: str
    share_percent: float


@dataclass
class AssetRec:
    id: str
    scope: str                                   # person:<p> | joint:<group>
    person: str                                  # the creator
    name: str
    category: str
    currency: str
    status: str = "held"
    subtype: Optional[str] = None
    acquired_on: Optional[date] = None
    disposed_on: Optional[date] = None
    purchase: Optional[Dict[str, Any]] = None
    rental: Optional[Dict[str, Any]] = None
    attributes: Dict[str, Any] = field(default_factory=dict)
    review_interval_days: int = 365
    notes: str = ""
    provider: Optional[str] = None               # the wrapper sidecar (SPEC 922.2): the asset's name and value come from the provider
    provider_asset_id: Optional[str] = None
    owners: Tuple[Owner, ...] = ()


@dataclass
class Valuation:
    asset_id: str
    on_date: date
    amount: float
    currency: str
    source: str = "manual"
    kind: str = "declared"
    accepted: bool = True
    note: str = ""
    low: Optional[float] = None
    high: Optional[float] = None
    method: str = ""
    created_by: str = ""
    id: int = 0


@dataclass
class Terms:
    account_id: str
    person: str
    principal_initial: Optional[float] = None
    principal_residual: Optional[float] = None
    residual_as_of: Optional[date] = None
    rate_annual: Optional[float] = None
    rate_kind: Optional[str] = None
    instalment: Optional[float] = None
    instalment_every: Optional[str] = None
    maturity_date: Optional[date] = None
    next_due: Optional[date] = None
    source: str = "manual"
    insurance: Tuple[Tuple[date, float], ...] = ()    # (effective_from, monthly amount) steps, ascending; stored apart from the terms


def insurance_at(steps: Sequence[Tuple[date, float]], day: date) -> float:
    """The monthly insurance in force on `day`: the latest step whose date is on or before it (0 before the first step)."""
    cur = 0.0
    for d, v in sorted(steps):
        if d <= day:
            cur = v
    return cur


MAX_INSURANCE_STEPS = 8


def clean_insurance(v: Any) -> Tuple[Tuple[date, float], ...]:
    """A list of `{"from": YYYY-MM-DD, "monthly": amount}` (or `[date, amount]`) steps -> ascending (date, amount). Dates are distinct, amounts >= 0; `[]` clears."""
    if not isinstance(v, (list, tuple)) or len(v) > MAX_INSURANCE_STEPS:
        raise ValueError(f"insurance is a list of up to {MAX_INSURANCE_STEPS} steps")
    out: Dict[date, float] = {}
    for e in v:
        if isinstance(e, dict):
            if set(e) - {"from", "monthly"}:
                raise ValueError("an insurance step has `from` and `monthly`")
            d, m = e.get("from"), e.get("monthly")
        elif isinstance(e, (list, tuple)) and len(e) == 2:
            d, m = e
        else:
            raise ValueError("an insurance step has `from` and `monthly`")
        day_ = day(d, "insurance.from", allow_none=False)
        if day_ in out:
            raise ValueError("two insurance steps start on the same date")
        out[day_] = float(money(m, "insurance.monthly"))
    return tuple(sorted(out.items()))


@dataclass
class Link:
    kind: str
    target_id: str
    asset_id: Optional[str] = None
    role: str = ""
    allocation_percent: Optional[float] = None
    cost_kind: str = ""
    origin: str = "manual"
    confirmed: bool = True
    created_by: str = ""
    id: int = 0


@dataclass
class Rule:
    asset_id: str
    person: str
    match: Dict[str, Any]
    cost_kind: str
    enabled: bool = True
    id: int = 0


def text(v: Any, field_: str, n: int, required: bool = True) -> str:
    s = str(v or "").strip()
    if required and not s:
        raise ValueError(f"{field_} is required")
    if len(s) > n:
        raise ValueError(f"{field_} is too long")
    return s


def money(v: Any, field_: str, allow_none: bool = False, positive: bool = False) -> Optional[float]:
    if v is None or v == "":
        if allow_none:
            return None
        raise ValueError(f"{field_} is required")
    try:
        x = float(str(v).replace(",", "."))
    except ValueError:
        raise ValueError(f"{field_} is not a number") from None
    if x != x or abs(x) > 1e12 or (positive and x <= 0) or x < 0:
        raise ValueError(f"{field_} is out of range")
    return round(x, 2)


def day(v: Any, field_: str, allow_none: bool = True) -> Optional[date]:
    if v in (None, ""):
        if allow_none:
            return None
        raise ValueError(f"{field_} is required")
    try:
        return v if isinstance(v, date) else date.fromisoformat(str(v))
    except ValueError:
        raise ValueError(f"{field_} is YYYY-MM-DD") from None


def pct(v: Any, field_: str) -> float:
    x = money(v, field_)
    if x is None or not 0 < x <= 100:
        raise ValueError(f"{field_} is between 0 and 100")
    return x


def currency(v: Any) -> str:
    c = str(v or "").strip().upper()
    if not CCY.match(c):
        raise ValueError("currency is a 3-letter code")
    return c


def clean_owners(owners: Any, me: str) -> Tuple[Owner, ...]:
    rows = owners if isinstance(owners, list) and owners else [{"person": me, "share_percent": 100}]
    out, seen = [], set()
    for o in rows:
        if not isinstance(o, dict):
            raise ValueError("owners is a list of {person, share_percent}")
        p = text(o.get("person"), "owner person", 64).lower()
        if p in seen:
            raise ValueError("an owner is listed twice")
        seen.add(p)
        out.append(Owner(p, pct(o.get("share_percent"), "share_percent")))
    if sum(o.share_percent for o in out) > 100.0 + 1e-9:
        raise ValueError("the shares add up to more than 100%")
    return tuple(out)


RENTAL_KEYS = {"rent_expected_monthly", "lease_start", "lease_end", "tenant", "rent_account", "deposit", "expected_costs", "mode", "income_keywords", "rent_day", "activity_id"}
RENTAL_MODES = ("fixed", "short_term", "mixed")


def clean_rental(r: Any) -> Dict[str, Any]:
    """The rental block (SPEC 922.4): only when `subtype=rental`. `tenant` is free text and never leaves the person's own screens."""
    if not isinstance(r, dict):
        raise ValueError("rental is an object")
    extra = set(r) - RENTAL_KEYS
    if extra:
        raise ValueError("rental has unknown fields")
    out: Dict[str, Any] = {}
    for k in ("rent_expected_monthly", "deposit"):
        if r.get(k) not in (None, ""):
            out[k] = money(r[k], k)
    for k in ("lease_start", "lease_end"):
        d = day(r.get(k), k)
        if d:
            out[k] = d.isoformat()
    if out.get("lease_start") and out.get("lease_end") and out["lease_end"] < out["lease_start"]:
        raise ValueError("lease_end is before lease_start")
    if r.get("tenant"):
        out["tenant"] = text(r["tenant"], "tenant", 120)
    if r.get("rent_account"):
        out["rent_account"] = text(r["rent_account"], "rent_account", 100)
    if r.get("mode") not in (None, ""):
        if r["mode"] not in RENTAL_MODES:
            raise ValueError("mode: " + " | ".join(RENTAL_MODES))
        out["mode"] = r["mode"]
    if r.get("rent_day") not in (None, ""):
        try:
            day_of = int(r["rent_day"])
        except (TypeError, ValueError):
            raise ValueError("rent_day is a day of the month, 1 to 31") from None
        if not 1 <= day_of <= 31:
            raise ValueError("rent_day is a day of the month, 1 to 31")
        out["rent_day"] = day_of
    kws = r.get("income_keywords") or []
    if not isinstance(kws, list) or len(kws) > 10:
        raise ValueError("income_keywords is a list of up to 10 short texts")
    clean = []
    for k in kws:
        k = text(k, "income keyword", 40).lower()
        if len(k) < 3:
            raise ValueError("an income keyword is at least 3 characters")
        if k not in clean:
            clean.append(k)
    if clean:
        out["income_keywords"] = clean
    if r.get("activity_id") not in (None, ""):
        try:
            aid = int(r["activity_id"])
        except (TypeError, ValueError):
            raise ValueError("activity_id is the number of a cash-flow activity") from None
        if aid < 1:
            raise ValueError("activity_id is the number of a cash-flow activity")
        out["activity_id"] = aid
    costs = []
    for c in r.get("expected_costs") or []:
        if not isinstance(c, dict) or c.get("kind") not in COST_KINDS or c.get("every") not in ("month", "quarter", "year"):
            raise ValueError("expected_costs is a list of {kind, amount, every: month|quarter|year}")
        costs.append({"kind": c["kind"], "amount": money(c.get("amount"), "amount"), "every": c["every"]})
    if costs:
        out["expected_costs"] = costs[:20]
    return out


PURCHASE_LINES_MAX = 20


def clean_purchase(p: Any) -> Dict[str, Any]:
    """`lines` (SPEC 922.13) is the acquisition breakdown: `[{kind, amount|null, date, note}]`. `amount: null` is a cost still to price (the furniture
    bought later); a cost that does not exist (no agency) is simply not listed. `fees` stays the old single lump."""
    if not isinstance(p, dict) or set(p) - {"price", "date", "fees", "down_payment", "lines"}:
        raise ValueError("purchase is {price, date, fees, down_payment, lines}")
    out: Dict[str, Any] = {}
    for k in ("price", "fees", "down_payment"):
        if p.get(k) not in (None, ""):
            out[k] = money(p[k], k)
    d = day(p.get("date"), "purchase date")
    if d:
        out["date"] = d.isoformat()
    if p.get("lines") not in (None, ""):
        rows = p["lines"]
        if not isinstance(rows, list) or len(rows) > PURCHASE_LINES_MAX:
            raise ValueError(f"lines is a list of up to {PURCHASE_LINES_MAX} acquisition lines")
        lines = []
        for x in rows:
            if not isinstance(x, dict) or set(x) - {"kind", "amount", "date", "note"} or x.get("kind") not in ACQ_KINDS:
                raise ValueError("a purchase line is {kind: " + " | ".join(ACQ_KINDS) + ", amount, date, note}")
            row: Dict[str, Any] = {"kind": x["kind"], "amount": money(x.get("amount"), "amount", allow_none=True)}
            ld = day(x.get("date"), "line date")
            if ld:
                row["date"] = ld.isoformat()
            if x.get("note"):
                row["note"] = text(x["note"], "note", 200)
            lines.append(row)
        if lines:
            out["lines"] = lines
    return out


LINE_SECTIONS = ("cost", "income")
LINE_EVERY = ("month", "quarter", "year")


@dataclass
class Line:
    """A dated fact the person typed about a property that no bank movement carries: a running cost, a rent period, an old platform payout (SPEC 922.13).
    One amount on `on_date`, or a series (`every`) from `on_date` to `until`. Never added on top of a linked movement of the same thing: see the docs."""
    asset_id: str
    section: str                                  # cost | income
    kind: str                                     # a COST_KINDS key, or an INCOME_KINDS key
    amount: float
    on_date: date
    until: Optional[date] = None
    every: Optional[str] = None
    note: str = ""
    created_by: str = ""
    id: int = 0


def clean_line(a: Any, asset_id: str, subtype: Optional[str] = "rental") -> Line:
    section = a.get("section")
    if section not in LINE_SECTIONS:
        raise ValueError("section: " + " | ".join(LINE_SECTIONS))
    kinds = INCOME_KINDS if section == "income" else line_kinds(subtype)
    if a.get("kind") not in kinds:
        raise ValueError("kind: " + " | ".join(kinds))
    amount = money(a.get("amount"), "amount")
    if amount is None or amount <= 0:
        raise ValueError("amount is a positive number")
    on = day(a.get("date"), "date", allow_none=False)
    until = day(a.get("until"), "until")
    every = a.get("every") or None
    if every is not None and every not in LINE_EVERY:
        raise ValueError("every: " + " | ".join(LINE_EVERY))
    if until is not None and (every is None or until < on):
        raise ValueError("until needs every, and is not before the date")
    return Line(asset_id, section, a["kind"], amount, on, until, every, text(a.get("note"), "note", 200, required=False))


def clean_attributes(a: Any) -> Dict[str, Any]:
    """Descriptive fields only (they are what a valuation provider may receive): short strings and numbers, no nesting."""
    if not isinstance(a, dict) or len(a) > 30:
        raise ValueError("attributes is a flat object of up to 30 entries")
    out = {}
    for k, v in a.items():
        if not re.match(r"^[a-z][a-z0-9_]{0,39}$", str(k)) or not isinstance(v, (str, int, float)) or isinstance(v, bool):
            raise ValueError("an attribute is a lowercase key with a short text or number")
        out[str(k)] = v if not isinstance(v, str) else text(v, "attribute", 200, required=False)
    return out
