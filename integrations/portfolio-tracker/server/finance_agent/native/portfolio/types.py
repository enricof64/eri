# SPDX-License-Identifier: MPL-2.0
"""Shared types of the native portfolio engine (SPEC 942, slice P1). SMALL AND STABLE ON PURPOSE: slices P2-P6 build on it.

Conventions, written once:
- Money, quantities, prices, rates and weights are `Decimal`. A `float` is refused (`dec`), never silently converted.
  Only `view/engine.py` (the single implementation of the returns) receives floats, at the boundary in `perf_inputs`.
- A day is a business `date` in the account's time zone. A flow lands at the END of its day (SPEC 900 / 942.6).
- `Activity.amount` is the cash actually paid or received, NET of fee and tax already applied (942.3.3), as a
  magnitude (>= 0): the type gives the direction. Exceptions with a signed amount: CONVERSION legs and
  ADJUSTMENT/subtype `cash`. `fee` and `tax` explain the amount and are never subtracted a second time. When
  `amount` is 0 the engine derives it: BUY `quantity*unit_price + fee`, SELL `quantity*unit_price - fee - tax`.
- `Activity.fx_rate` is base-currency units per ONE unit of `Activity.currency` (None: the engine asks the FX source).
  `FxPoint.rate` is `quote` units per ONE unit of `base`.
- `Activity.instrument` is an opaque key; prices are looked up by that same key (P3 maps it to a listing).
- A SELL beyond the held quantity is a short only when `subtype == "short"`; otherwise it is refused as
  `finance.portfolio_oversold`. SPLIT carries `split_ratio` (new units per old unit: 2 = two-for-one, 0.1 = reverse 1:10).
- Derived objects (Lot, Disposal, PositionDay, SnapshotDay) are recomputable at any time; Activity is the only fact.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Any, Dict, Iterable, List, Optional, Protocol, Sequence, Tuple

ZERO = Decimal(0)
ONE = Decimal(1)
DUST = Decimal("1e-8")          # a remainder under this is dust (942.4)
FINGERPRINT_VERSION = 1


def dec(x: Any) -> Decimal:
    """Decimal from str / int / Decimal. A float is a bug in the caller (money never goes through binary floats)."""
    if isinstance(x, Decimal):
        return x
    if isinstance(x, bool) or isinstance(x, float):
        raise TypeError("money, quantities and rates are Decimal, str or int, never float")
    return Decimal(x)


class StrEnum(str, Enum):
    def __str__(self) -> str:  # pragma: no cover - cosmetic
        return str(self.value)


class ActivityType(StrEnum):
    BUY = "BUY"
    SELL = "SELL"
    DIVIDEND = "DIVIDEND"
    INTEREST = "INTEREST"
    FEE = "FEE"
    TAX = "TAX"
    SPLIT = "SPLIT"
    TRANSFER_IN = "TRANSFER_IN"
    TRANSFER_OUT = "TRANSFER_OUT"
    DEPOSIT = "DEPOSIT"
    WITHDRAWAL = "WITHDRAWAL"
    CONVERSION = "CONVERSION"
    CREDIT = "CREDIT"
    ADJUSTMENT = "ADJUSTMENT"


class CostMethod(StrEnum):
    FIFO = "fifo"
    AVERAGE = "average"
    LIFO = "lifo"
    HIFO = "hifo"


class ValueStatus(StrEnum):
    FRESH = "fresh"        # a close for the day itself
    CARRIED = "carried"    # last known close, within the stale window
    STALE = "stale"        # older than the window
    MISSING = "missing"    # no price (or no FX path): excluded from the total
    MANUAL = "manual"      # a manual quote for the day


class Flow(StrEnum):
    EXTERNAL = "external"
    INTERNAL = "internal"


class Side(StrEnum):
    LONG = "long"
    SHORT = "short"


# Subtypes understood by the engine (anything else on an ADJUSTMENT is refused as `finance.portfolio_subtype`).
ADJ_CASH = "cash"                # signed cash correction or opening cash balance: an external flow
ADJ_OPEN_LOT = "open_lot"        # opens a lot (quantity, unit_price or amount): an external in-kind flow
ADJ_CLOSE_LOT = "close_lot"      # relieves lots by the method, no gain: an external in-kind flow
ADJ_REDUCE_COST = "reduce_cost"  # lowers the cost of an instrument's lots by `amount` (spin-off template), no flow
CREDIT_BONUS = "bonus"           # CREDIT that counts as new capital; any other subtype is a rebate (income)
SHORT = "short"                  # SELL subtype: allow going short


@dataclass(frozen=True)
class Activity:
    """One fact of the ledger (942.3.3). Superseded or voided rows are dropped by `lots.effective`."""
    id: str
    account_id: str
    day: date
    type: ActivityType
    seq: int = 0
    instrument: Optional[str] = None
    quantity: Decimal = ZERO
    unit_price: Decimal = ZERO
    amount: Decimal = ZERO
    fee: Decimal = ZERO
    tax: Decimal = ZERO
    currency: str = ""
    fx_rate: Optional[Decimal] = None
    flow: Flow = Flow.EXTERNAL
    pair_id: Optional[str] = None
    split_ratio: Optional[Decimal] = None
    subtype: Optional[str] = None
    note: str = field(default="", repr=False)    # never logged
    source: str = ""
    fingerprint: str = ""
    supersedes: Optional[str] = None
    voided: bool = False


@dataclass(frozen=True)
class Lot:
    """A lot as of the end of the replay (942.3.4). `quantity_open` is positive for both sides; `side` says which."""
    id: str
    account_id: str
    instrument: str
    opened_on: date
    quantity_open: Decimal
    quantity_initial: Decimal
    unit_cost: Decimal                      # cost_total / quantity_open, in `currency`; ZERO when closed
    cost_total: Decimal                     # remaining cost (long) or remaining credit received (short), in `currency`
    cost_total_base: Optional[Decimal]      # same at the acquisition rate; None when no rate was available
    fee_capitalised: Decimal
    side: Side
    origin_activity_id: str
    currency: str
    fx_open: Optional[Decimal] = None       # base per unit of `currency` at acquisition


class DisposalKind(StrEnum):
    SALE = "sale"            # realises a gain or loss
    COVER = "cover"          # a buy that closes a short: realises
    TRANSFER = "transfer"    # units leave through a transfer out or an adjustment: no gain
    CARRIED = "carried"      # internal transfer out: the lot moves with its cost and date, no gain


@dataclass(frozen=True)
class Disposal:
    """Cost relieved from ONE lot by ONE activity (942.3.4). realised = proceeds - cost_relieved."""
    id: str
    lot_id: str
    activity_id: str
    account_id: str
    instrument: str
    day: date
    kind: DisposalKind
    quantity: Decimal
    cost_relieved: Decimal
    cost_relieved_base: Optional[Decimal]
    proceeds: Decimal
    proceeds_base: Optional[Decimal]
    realised: Decimal
    realised_base: Optional[Decimal]
    realised_alt: Decimal = ZERO            # SECOND figure: moving-average cost (942.16 decision 1), local currency
    realised_alt_base: Optional[Decimal] = None
    currency: str = ""
    opened_on: Optional[date] = None
    side: Side = Side.LONG


@dataclass(frozen=True)
class PositionDay:
    """A position valued on one day (942.3.4). `value*` are None when the status is `missing` (excluded from totals)."""
    account_id: str
    instrument: str
    day: date
    quantity: Decimal                        # negative for a short
    cost_total: Decimal                      # in `currency`
    cost_total_base: Optional[Decimal]
    currency: str
    value: Optional[Decimal]                 # quantity * price, in `currency`
    value_base: Optional[Decimal]
    value_status: ValueStatus
    price: Optional[Decimal] = None
    price_as_of: Optional[date] = None       # date of the close used (older than `day` when carried or stale)
    flags: Tuple[str, ...] = ()              # e.g. "manual_price", "fx_missing", "adjusted_mix"


@dataclass(frozen=True)
class SnapshotDay:
    """An account (or a merged scope) on one day, in base currency (942.3.4)."""
    account_id: str
    day: date
    cash: Dict[str, Decimal]                 # by currency, local amounts
    cash_value: Decimal                      # base; unconvertible currencies excluded
    positions_value: Decimal                 # base; `missing` positions excluded, shorts negative
    total_value: Decimal
    net_contribution: Decimal                # cumulative external flow, base
    flow: Decimal                            # external flow of THIS day, base
    status: ValueStatus                      # worst status of the day (fresh/manual < carried < stale < missing)
    excluded: int = 0                        # positions or cash balances left out of the total
    flags: Tuple[str, ...] = ()

    @property
    def complete(self) -> bool:
        return self.status in (ValueStatus.FRESH, ValueStatus.MANUAL, ValueStatus.CARRIED)


class PriceKind(StrEnum):
    PROVIDER = "provider"
    MANUAL = "manual"
    DERIVED = "derived"


@dataclass(frozen=True)
class PricePoint:
    listing: str
    day: date
    close: Decimal
    currency: str
    adjusted: bool = False
    source: str = ""
    kind: PriceKind = PriceKind.PROVIDER


@dataclass(frozen=True)
class FxPoint:
    base: str
    quote: str
    day: date
    rate: Decimal                            # 1 base = rate quote
    source: str = ""


class PriceSource(Protocol):
    """What the engine needs from prices; implemented by the store (P3) and by `valuation.InMemoryPrices`. No provider call."""

    def on(self, instrument: str, day: date) -> Optional[PricePoint]:
        """The close dated exactly `day` (a manual quote wins over a provider quote of the same day)."""

    def last_before(self, instrument: str, day: date) -> Optional[PricePoint]:
        """The latest close dated strictly before `day`."""


class FxSource(Protocol):
    def before(self, base: str, quote: str, day: date) -> Optional[FxPoint]:
        """Latest observation dated on or before `day` for exactly this pair and direction."""

    def after(self, base: str, quote: str, day: date) -> Optional[FxPoint]:
        """Earliest observation dated strictly after `day` for exactly this pair and direction."""


def _canon(x: Decimal) -> str:
    """1, 1.0 and 1.00 hash alike."""
    d = dec(x)
    if d == 0:
        return "0"
    return format(d.normalize(), "f")


def fingerprint(a: Activity, rank: int = 0, version: int = FINGERPRINT_VERSION) -> str:
    """Idempotency key (942.3.3): version byte FIRST, so a rule change adds rows and never merges silently. Independent of
    id, seq, source and note. `rank` is the position among identical rows of one file or feed (two identical same-day
    trades stay two)."""
    if version != 1:
        raise ValueError(f"unknown fingerprint version {version}")
    raw = "|".join((str(version), a.account_id, a.day.isoformat(), a.type.value, a.instrument or "cash",
                    _canon(a.quantity), _canon(a.unit_price), _canon(a.amount), (a.currency or "").upper(), str(rank)))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def with_fingerprints(rows: Iterable[Activity]) -> List[Activity]:
    """Fill `fingerprint` for a batch (rank = occurrence among identical rows, in input order). Re-importing the
    same batch yields the same fingerprints; an overlapping batch yields the same ones for the common rows."""
    seen: Dict[str, int] = {}
    out: List[Activity] = []
    for a in rows:
        base = fingerprint(a, 0)
        rank = seen.get(base, 0)
        seen[base] = rank + 1
        out.append(replace(a, fingerprint=fingerprint(a, rank)))
    return out

