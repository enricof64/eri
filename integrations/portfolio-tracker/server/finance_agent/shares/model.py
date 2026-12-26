# SPDX-License-Identifier: MPL-2.0
"""Records of the shared-ownership layer. Plain dataclasses; a `ShareError` carries a STABLE CODE and never a name, a label, a percentage or an amount."""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date
from fractions import Fraction
from typing import Dict, List, Optional

from . import calc

KINDS = ("liability", "asset", "stake", "other")
FLOW_KINDS = ("repayment", "interest", "cost", "income")
STATES = ("proposed", "accepted", "declined", "revoked", "asserted", "left")
COUNTING = ("proposed", "accepted", "asserted")        # reserve part of the 100%
HOLDING = ("accepted", "asserted")                     # actually hold it (what a net worth counts)
FREEZE_REASONS = ("dispute", "deceased", "departed")
REFS = ("asset", "account")

NOT_FOUND = "finance.share_not_found"
FORBIDDEN = "finance.share_forbidden"
FROZEN = "finance.share_frozen"
CAPACITY = "finance.share_capacity"
INVALID = "finance.share_invalid"
CONFLICT = "finance.share_conflict"
PENDING = "finance.share_pending"
REF_TAKEN = "finance.share_ref_taken"


class ShareError(Exception):
    """Message = one of the codes above."""


def new_id(prefix: str) -> str:
    return prefix + "_" + uuid.uuid4().hex[:12]


@dataclass
class Item:
    id: str
    owner: str
    kind: str
    label: str
    currency: str
    created_at: date
    units_total: Optional[Fraction] = None
    status: str = "active"            # active | frozen | closed
    freeze_reason: str = ""
    frozen_by: str = ""


@dataclass
class Share:
    id: str
    item_id: str
    holder_kind: str                  # brain_person | external
    state: str
    valid_from: date
    proposed_by: str
    person: Optional[str] = None
    label: Optional[str] = None
    percent: Optional[Fraction] = None
    units: Optional[Fraction] = None
    valid_to: Optional[date] = None   # exclusive
    visibility: str = "own"           # own | all
    supersedes: str = ""
    decided_on: Optional[date] = None
    local_ref_kind: str = ""
    local_ref_id: str = ""


@dataclass
class Value:
    item_id: str
    on_date: date
    cents: int
    created_by: str


@dataclass
class ValueProposal:
    """A holder's proposed total. The accepted total stays what everybody reads until the author accepts it."""
    id: str
    item_id: str
    on_date: date
    cents: int
    proposed_by: str
    state: str = "proposed"           # proposed | accepted | rejected
    decided_on: Optional[date] = None


@dataclass
class Rule:
    id: str
    item_id: str
    valid_from: date
    parts: Dict[str, Fraction]        # holder key -> percent, the sum is exactly 100
    created_by: str


@dataclass
class Flow:
    id: str
    item_id: str
    on_date: date
    kind: str
    cents: int
    parts: Dict[str, int]
    created_by: str


@dataclass
class Audit:
    item_id: str
    actor: str
    action: str
    share_id: str = ""
    on: Optional[date] = None


@dataclass
class Bundle:
    item: Item
    shares: List[Share] = field(default_factory=list)
    values: List[Value] = field(default_factory=list)
    proposals: List[ValueProposal] = field(default_factory=list)
    rules: List[Rule] = field(default_factory=list)
    flows: List[Flow] = field(default_factory=list)
    audit: List[Audit] = field(default_factory=list)


def pct(item: Item, s: Share) -> Fraction:
    """The share as a percent: typed, or a quota over the item's units."""
    if s.percent is not None:
        return s.percent
    if s.units is None or item.units_total is None:
        raise ShareError(INVALID)
    return calc.quota_percent(s.units, item.units_total)


def key_of(shares: List[Share], s: Share) -> str:
    """A holder's stable key across versions of the share: `p:<person>`, or `x:<id of the first row of an external holder>`."""
    if s.holder_kind == "brain_person":
        return "p:" + (s.person or "former")
    by = {x.id: x for x in shares}
    cur, seen = s, set()
    while cur.supersedes and cur.supersedes in by and cur.id not in seen:
        seen.add(cur.id)
        cur = by[cur.supersedes]
    return "x:" + cur.id


def live(s: Share, d: date) -> bool:
    return s.valid_from <= d and (s.valid_to is None or d < s.valid_to)
