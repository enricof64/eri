# SPDX-License-Identifier: AGPL-3.0-only
"""Provider-neutral records of the native store (SPEC §904). Plain dataclasses: no framework, no network."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Dict, List, Optional

KINDS = ("bank", "savings", "investment", "cash", "loan", "other")
STATES = ("ok", "error", "expired", "pending")


@dataclass(frozen=True)
class Institution:
    id: str
    name: str
    country: str
    provider: str
    logo_url: str = ""          # given by the provider at run time, cached on the device: never shipped in the repository
    max_consent_days: Optional[int] = None


@dataclass(frozen=True)
class ConsentStart:
    url: str                    # where the person goes to give the consent at their bank
    state: str                  # opaque value that comes back with the code: ties the callback to the person
    valid_until: Optional[datetime] = None


@dataclass
class Connection:
    id: str                     # provider session id
    provider: str
    institution_id: str
    institution_name: str
    person: str
    consent_expires_at: Optional[datetime] = None
    state: str = "ok"
    last_ok_at: Optional[datetime] = None
    last_error: str = ""


@dataclass
class FeedAccount:
    uid: str                    # the provider's account uid (changes when the person re-links: see cashflow.dedupe)
    name: str
    currency: str = "EUR"
    mask: str = ""              # last four characters only: the full IBAN is never stored
    kind: str = "bank"


@dataclass
class FeedBalance:
    account_uid: str
    amount: float
    currency: str
    as_of: Optional[date] = None


@dataclass
class FeedTransaction:
    account_uid: str
    booked_at: date
    amount: float               # signed: outflows are negative
    currency: str = "EUR"
    counterparty: str = ""
    description: str = ""
    uid: str = ""               # the provider's own id when it has one
    fingerprint: str = ""
    kind: str = ""              # DEPOSIT / WITHDRAWAL / TRANSFER_OUT / FEE / TAX when the source says (never BUY/SELL)


@dataclass
class StoredAccount:
    id: str
    person: str
    name: str
    kind: str = "bank"
    currency: str = "EUR"
    tipo: str = "personale"     # personale | cointestato
    titolari: tuple = ()
    connection_id: str = ""
    source_uid: str = ""
    mask: str = ""
    institution: str = ""
    balance: Optional[float] = None
    balance_at: Optional[date] = None
    manual: bool = False        # the balance was typed or imported, not fed by a provider
    active: bool = True


@dataclass
class StoredGoal:
    id: str
    person: str
    name: str
    target: float
    target_date: Optional[date] = None
    started: Optional[date] = None
    account_ids: List[str] = field(default_factory=list)
    achieved: bool = False


@dataclass
class Health:
    account_id: str
    last_data_at: Optional[date] = None
    last_ok_at: Optional[datetime] = None
    consent_expires_at: Optional[datetime] = None
    state: str = "ok"
    note: str = ""


def fingerprint(account: str, booked: date, amount: float, text: str, rank: int = 0) -> str:
    """Stable id of a movement: its own fields plus its rank among identical ones in the same statement,
    so re-importing the same file, or two overlapping files, never counts a movement twice."""
    folded = " ".join((text or "").upper().split())
    raw = f"{account}|{booked.isoformat()}|{amount:.2f}|{folded}|{rank}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def with_fingerprints(account: str, txs: List[FeedTransaction]) -> List[FeedTransaction]:
    """Fill `fingerprint` on every row; identical rows get consecutive ranks (two coffees stay two)."""
    seen: Dict[tuple, int] = {}
    out = []
    for t in txs:
        key = (t.booked_at, round(t.amount, 2), " ".join((t.description or t.counterparty).upper().split()))
        n = seen.get(key, 0)
        seen[key] = n + 1
        t.fingerprint = t.fingerprint or fingerprint(account, t.booked_at, t.amount, t.description or t.counterparty, n)
        out.append(t)
    return out


@dataclass
class HouseholdShare:
    """What ONE person agreed to share with their household (SPEC §917): totals only, never a movement, a category
    or a merchant. Joint accounts are listed apart (id, name, kind, value, holders) so the household counts each
    once, whoever of the holders published it."""
    person: str
    include: bool = False
    as_of: Optional[date] = None
    currency: str = "EUR"
    assets: float = 0.0
    liabilities: float = 0.0
    financial: float = 0.0
    joint: List[Dict] = field(default_factory=list)
