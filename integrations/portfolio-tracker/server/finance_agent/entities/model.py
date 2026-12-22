# SPDX-License-Identifier: MPL-2.0
"""Records and validation of the entities store (SPEC 926.2). Plain dataclasses; `clean_*` raise `ValueError` with a safe sentence:
a sentence NEVER carries a name, a label, a percentage or an amount the person typed (SPEC 926.3, privacy)."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any, Dict, List, Optional

from ..assets import model as M

KINDS = ("company", "vehicle", "partnership", "other")
STATUSES = ("active", "closed")
HOLDER_KINDS = ("eri_member", "external", "treasury")
METHODS = ("stake_value", "net_equity", "historical_cost")
ROLES = ("owner", "member")
HOLD_KINDS = ("asset", "account")


def new_id(prefix: str) -> str:
    return prefix + "_" + uuid.uuid4().hex[:12]


@dataclass
class EntityRec:
    id: str
    name: str
    kind: str
    currency: str
    created_by: str
    status: str = "active"
    equity: Optional[float] = None
    equity_as_of: Optional[date] = None


@dataclass
class Member:
    entity_id: str
    person: str
    role: str = "member"
    accepted: bool = False
    invited_by: str = ""


@dataclass
class Shareholder:
    id: str
    entity_id: str
    kind: str
    percent: float
    as_of: date
    person: Optional[str] = None
    label: Optional[str] = None
    units: Optional[float] = None
    unit_nominal: Optional[float] = None
    note: Optional[str] = None


@dataclass
class StakeRec:
    asset_id: str
    entity_name: str
    entity_id: Optional[str] = None
    stake_percent: Optional[float] = None       # typed, only when no register row is linked
    shareholder_id: Optional[str] = None
    units: Optional[float] = None
    cost_basis: float = 0.0                     # the INITIAL basis
    valuation_method: str = "stake_value"


@dataclass
class LoanRec:
    id: str
    asset_id: str
    principal_initial: float
    principal_residual: float
    residual_as_of: date
    entity_id: Optional[str] = None
    rate_annual: Optional[float] = None
    maturity_date: Optional[date] = None
    subordinated: bool = False


@dataclass
class Holding:
    entity_id: str
    kind: str
    ref_id: str
    person: str


def pct_any(v: Any, field_: str) -> float:
    """A register percentage: 0 to 100 inclusive, up to four decimals."""
    try:
        x = float(str(v).replace(",", "."))
    except ValueError:
        raise ValueError(f"{field_} is not a number") from None
    if x != x or not 0 <= x <= 100:
        raise ValueError(f"{field_} is between 0 and 100")
    return round(x, 4)


def qty(v: Any, field_: str) -> Optional[float]:
    if v in (None, ""):
        return None
    try:
        x = float(str(v).replace(",", "."))
    except ValueError:
        raise ValueError(f"{field_} is not a number") from None
    if x != x or x < 0 or x > 1e12:
        raise ValueError(f"{field_} is out of range")
    return round(x, 4)


def clean_register_row(r: Any) -> Dict[str, Any]:
    """`{holder: eri_member|external|treasury, person?, label?, percent, units?, unit_nominal?, as_of?, note?}`."""
    if not isinstance(r, dict):
        raise ValueError("a register row is an object")
    extra = set(r) - {"holder", "person", "label", "percent", "units", "unit_nominal", "as_of", "note", "shareholder_id", "remove"}
    if extra:
        raise ValueError("a register row has unknown fields")
    kind = r.get("holder")
    if kind not in HOLDER_KINDS:
        raise ValueError("holder: " + " | ".join(HOLDER_KINDS))
    out: Dict[str, Any] = {"kind": kind, "remove": bool(r.get("remove"))}
    if r.get("shareholder_id"):
        if not M.ID.match(str(r["shareholder_id"])):
            raise ValueError("shareholder_id is not valid")
        out["id"] = str(r["shareholder_id"])
    if kind == "eri_member":
        if r.get("person"):                                   # absent = the caller (filled in by the operation)
            out["person"] = M.text(r.get("person"), "person", 64).lower()
    elif r.get("person"):
        raise ValueError("only an ERI member has a person")
    if r.get("label") not in (None, ""):
        out["label"] = M.text(r["label"], "label", 120)
    if not out["remove"]:
        out["percent"] = pct_any(r.get("percent"), "percent")
    out["units"], out["unit_nominal"] = qty(r.get("units"), "units"), qty(r.get("unit_nominal"), "unit_nominal")
    out["as_of"] = M.day(r.get("as_of"), "as_of")
    if r.get("note") not in (None, ""):
        out["note"] = M.text(r["note"], "note", 300)
    return out


def clean_loan(a: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    out["principal_initial"] = M.money(a.get("principal_initial"), "principal_initial")
    out["principal_residual"] = M.money(a.get("principal_residual"), "principal_residual")
    out["residual_as_of"] = M.day(a.get("residual_as_of"), "residual_as_of", allow_none=False)
    if a.get("rate_annual") not in (None, ""):
        r = M.money(a["rate_annual"], "rate_annual")
        if r is None or r > 100:
            raise ValueError("rate_annual is between 0 and 100")
        out["rate_annual"] = r
    out["maturity_date"] = M.day(a.get("maturity_date"), "maturity_date")
    out["subordinated"] = bool(a.get("subordinated"))
    return out


@dataclass
class FlowRec:
    asset_id: str
    tx_id: str
    kind: str
    day: date
    amount: float
