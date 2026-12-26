# SPDX-License-Identifier: MPL-2.0
"""Plain types shared by every plan slice (SPEC 943). Pure: no I/O, no clock.

Money is INTEGER CENTS inside the engines (`PlanTx.cents`), never a float, so «to the cent» is an integer comparison. A transaction's id
is the contract's own (`view/bank.to_transactions`: sha1 of account|date|amount|description plus its rank among identical rows), so a link
made in native mode and one made in wrapper mode name the same movement the screens show."""
from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .. import cashflow
from ..cashflow import Tx

LIQUIDITY = ("spendable", "reserve", "excluded")
ACCOUNT_KINDS = ("bank", "savings", "investment", "cash", "loan", "other")
_DEFAULT_ROLE = {"bank": "spendable", "cash": "spendable", "savings": "reserve", "investment": "excluded", "loan": "excluded",
                 "other": "excluded"}


def default_role(kind: str) -> str:
    return _DEFAULT_ROLE.get(kind, "excluded")


def cents(amount: float) -> int:
    return int(round(float(amount) * 100))


@dataclass(frozen=True)
class PlanAccount:
    id: str
    name: str = ""
    kind: str = "bank"
    mask: str = ""                       # last four characters at most: never a full number
    currency: str = "EUR"
    is_card: bool = False
    liquidity_role: str = ""             # '' = the default of `kind`
    holders: Tuple[str, ...] = ()        # the person's own names, for the text signal (never sent anywhere)

    @property
    def role(self) -> str:
        return self.liquidity_role if self.liquidity_role in LIQUIDITY else default_role(self.kind)


@dataclass(frozen=True)
class PlanTx:
    id: str
    day: date
    cents: int                           # signed: outflows are negative
    account: str
    desc: str = ""
    merchant: str = ""
    category: str = ""
    tipo: str = ""                       # entrata | uscita | trasferimento | investimento (cashflow's word)
    currency: str = "EUR"
    pending: bool = False
    manual_spend: bool = False           # the person categorised it as real spend: never linked


def tx_ids(txs: Sequence[Tx]) -> List[str]:
    """Same ids as `view.bank.to_transactions` for the same list (rank among identical rows)."""
    seen: Dict[str, int] = defaultdict(int)
    out = []
    for t in txs:
        raw = f"{t.account}|{t.date.isoformat()}|{t.amount:.2f}|{t.desc}"
        n = seen[raw]
        seen[raw] += 1
        out.append(hashlib.sha1(f"{raw}|{n}".encode()).hexdigest()[:12])
    return out


def to_plan_txs(txs: Sequence[Tx], currency: str = "EUR") -> List[PlanTx]:
    return [PlanTx(id=i, day=t.date, cents=cents(t.amount), account=t.account, desc=t.desc, merchant=t.merchant,
                   category=t.categoria, tipo=t.tipo, currency=currency) for i, t in zip(tx_ids(txs), txs)]


# ── business days (SPEC 943.5.2) ────────────────────────────────────────────

def is_business_day(d: date, holidays: Iterable[date] = ()) -> bool:
    return d.weekday() < 5 and d not in set(holidays)


def business_days_between(a: date, b: date, holidays: Iterable[date] = ()) -> int:
    """Whole business days from the earlier to the later date (0 = same day; a Friday to the next Monday = 1; a weekend day to the
    Monday after it = 1 when the weekend day is counted as «the next business day»). Counted from the EARLIER date."""
    if a > b:
        a, b = b, a
    hol = set(holidays)
    n, d = 0, a
    while d < b:
        d += timedelta(days=1)
        if is_business_day(d, hol):
            n += 1
    return n


@dataclass(frozen=True)
class Link:
    id: int
    person: str
    out_tx: str
    in_tx: Optional[str]
    counterpart_account: Optional[str]
    kind: str                            # internal|card_payment|sweep|investment|external_own
    status: str                          # auto|confirmed|rejected|undone|stale
    score: float = 0.0
    reason: Tuple[str, ...] = ()
    amount_cents: int = 0                # |outflow|
    out_account: str = ""
    in_account: str = ""
    out_day: Optional[date] = None
    in_day: Optional[date] = None
    fee_cents: int = 0
    fx_rate: Optional[float] = None
    fx_cost_cents: int = 0
    decided_by: str = "engine"           # engine|person|agent_card
    created_at: str = ""
    decided_at: str = ""

    @property
    def live(self) -> bool:
        return self.status in ("auto", "confirmed")
