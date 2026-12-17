# SPDX-License-Identifier: MPL-2.0
"""ERI Finance: the neutral READ contract (SPEC §900), version 1.

One UI (web, Android, iOS, the advisor sheet) calls ONLY this contract; behind
it an adapter (Wealthfolio today, Ghostfolio or the native ERI store later)
supplies the numbers. The models are plain data: nothing here knows a vendor.

Rules the models encode:
- every response carries `meta`: contract version, `as_of`, base currency, the
  `sources` of the numbers, `warnings`, `assumptions` and the adapter's
  `capabilities` (a screen hides what the adapter cannot supply);
- every TOTAL carries a `basis` (what it includes, what it leaves out, where it
  comes from, the date): two apps disagreeing on net worth is normal, the
  screen must be able to say why;
- amounts are in the base currency of `meta.currency`; fractions are ratios
  (0.052 = 5.2 %), never percentages; dates are ISO days;
- structural labels are ids (`savings`, `deficit`, ...): the client localises
  them. Names that come from the person's own data (account, category, holding)
  are strings as stored.
"""
from __future__ import annotations

from datetime import date
from typing import Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field

CONTRACT_VERSION = "1"

PERIODS = ("1D", "7D", "1M", "3M", "6M", "YTD", "1Y", "ALL")
Period = Literal["1D", "7D", "1M", "3M", "6M", "YTD", "1Y", "ALL"]
NetWorthView = Literal["total", "net", "financial"]
AllocationDimension = Literal["asset", "type", "class", "currency", "region", "sector"]
AccountKind = Literal["investment", "bank", "savings", "loan", "other"]


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Source(_M):
    id: str
    label: str
    kind: Literal["provider", "bank_feed", "manual", "computed"]
    as_of: Optional[date] = None


class Meta(_M):
    contract_version: str = CONTRACT_VERSION
    provider: str
    as_of: date
    currency: str = "EUR"
    sources: List[Source] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    assumptions: List[str] = Field(default_factory=list)
    capabilities: Dict[str, bool] = Field(default_factory=dict)


class TotalBasis(_M):
    """What a total is made of: shown under every total on every screen."""
    includes: List[str]
    excludes: List[str]
    source: str
    as_of: Optional[date] = None
    note: str = ""


# ── net worth ───────────────────────────────────────────────────────────────

class TotalLine(_M):
    view: NetWorthView
    value: float
    basis: TotalBasis


class Component(_M):
    key: str
    label: str
    kind: Literal["asset", "liability"]
    value: float
    manual: bool = False


class StaleItem(_M):
    label: str
    days: int


class HistoryPoint(_M):
    date: date
    net: float
    assets: float
    liabilities: float
    portfolio: Optional[float] = None
    net_contribution: Optional[float] = None


class NetWorth(_M):
    meta: Meta
    period: Period
    totals: List[TotalLine]
    components: List[Component]
    stale: List[StaleItem] = Field(default_factory=list)
    history: List[HistoryPoint] = Field(default_factory=list)
    change_abs: Optional[float] = None
    change_ratio: Optional[float] = None
    contributions_in_period: Optional[float] = None


# ── allocation, accounts ────────────────────────────────────────────────────

class Slice(_M):
    key: str
    label: str
    value: float
    ratio: float


class Allocation(_M):
    meta: Meta
    dimension: AllocationDimension
    total: float
    slices: List[Slice]
    coverage_ratio: Optional[float] = None
    basis: TotalBasis


class AccountSummary(_M):
    id: str
    name: str
    kind: AccountKind
    group: str = ""
    currency: str = "EUR"
    value: float
    cash: Optional[float] = None
    invested: Optional[float] = None
    wrapper: str = ""
    as_of: Optional[date] = None
    active: bool = True
    institution: Optional[str] = None


class Accounts(_M):
    meta: Meta
    accounts: List[AccountSummary]
    basis: TotalBasis


# ── investment account detail ───────────────────────────────────────────────

class Position(_M):
    symbol: str
    name: str = ""
    quantity: float
    value: float
    cost: Optional[float] = None
    gain: Optional[float] = None
    gain_ratio: Optional[float] = None
    weight: float = 0.0
    currency: str = ""
    as_of: Optional[date] = None


class Lot(_M):
    symbol: str
    opened: date
    quantity: float
    unit_cost: float


class Movement(_M):
    id: str
    date: date
    type: str
    symbol: str = ""
    quantity: Optional[float] = None
    price: Optional[float] = None
    amount: float
    fee: float = 0.0
    currency: str = "EUR"
    note: str = ""


class Dividend(_M):
    date: date
    symbol: str
    amount: float


class Returns(_M):
    """Two different questions, never merged: TWR is the strategy (flows
    removed), MWR is the investor (timing of the money counts)."""
    period: Period
    twr: Optional[float] = None
    twr_annualised: Optional[float] = None
    mwr_annualised: Optional[float] = None
    twr_label: str = "time-weighted"
    mwr_label: str = "money-weighted"
    source: Literal["provider", "computed", "none"] = "none"
    unrealised_gain: Optional[float] = None
    realised_gain: Optional[float] = None
    dividends: Optional[float] = None
    fees: Optional[float] = None
    notes: List[str] = Field(default_factory=list)


class InvestmentAccount(_M):
    meta: Meta
    account: AccountSummary
    basis: TotalBasis
    positions: List[Position]
    returns: Returns
    lots: List[Lot] = Field(default_factory=list)
    movements: List[Movement] = Field(default_factory=list)
    dividends: List[Dividend] = Field(default_factory=list)


class Mover(_M):
    symbol: str
    name: str = ""
    value: float
    change_abs: float
    change_ratio: Optional[float] = None


class Movers(_M):
    meta: Meta
    period: Period
    best: List[Mover]
    worst: List[Mover]


class Goal(_M):
    name: str
    target: float
    current: float
    progress: float
    target_date: Optional[date] = None
    achieved: bool = False
    on_track: Optional[bool] = None


class Goals(_M):
    meta: Meta
    goals: List[Goal]


# ── bank feed: transactions, flows, budget ──────────────────────────────────

class Transaction(_M):
    id: str
    date: date
    amount: float
    description: str
    merchant: str = ""
    category: str = ""
    type: Literal["income", "expense", "transfer", "investment"]
    account_id: str
    account_name: str = ""
    joint: bool = False


class DayGroup(_M):
    date: date
    total: float
    items: List[Transaction]


class BankAccount(_M):
    meta: Meta
    account_id: str
    account_name: str
    balance: Optional[float] = None
    basis: TotalBasis
    days: List[DayGroup]
    count: int
    matched: int
    total_in: float
    total_out: float
    categories: List[str] = Field(default_factory=list)


class MonthFlow(_M):
    month: str
    income: float
    expenses: float
    net: float
    invested: float
    savings_ratio: Optional[float] = None
    count: int = 0


class Cashflow(_M):
    meta: Meta
    start: date
    end: date
    months: List[MonthFlow]
    income: float
    expenses: float
    invested: float
    average_income: Optional[float] = None
    average_expenses: Optional[float] = None
    basis: TotalBasis


class CategorySpend(_M):
    category: str
    amount: float
    ratio: float
    previous: float = 0.0
    change_ratio: Optional[float] = None
    trend: List[float] = Field(default_factory=list)


class Categories(_M):
    meta: Meta
    start: date
    end: date
    total: float
    previous_total: float
    categories: List[CategorySpend]
    basis: TotalBasis


class SankeyNode(_M):
    id: str
    label: str
    kind: Literal["income", "hub", "expense", "invested", "savings", "deficit"]


class SankeyLink(_M):
    source: str
    target: str
    value: float


class Sankey(_M):
    meta: Meta
    start: date
    end: date
    nodes: List[SankeyNode]
    links: List[SankeyLink]
    income: float
    outflow: float
    basis: TotalBasis


class RecurringItem(_M):
    merchant: str
    category: str
    cadence: str
    amount: float
    fixed: bool
    yearly: float
    count: int
    last: date
    next: Optional[date] = None
    active: bool = True
    joint: bool = False


class Recurring(_M):
    meta: Meta
    items: List[RecurringItem]
    yearly_active: float


PLAN_CAPABILITIES = ("transfer_links", "plan_rules", "envelopes", "subscriptions", "affordability", "daily_spend")   # SPEC 943.10: default false


class Envelope(_M):
    """A category limit of the month (SPEC 943.7). Optional on `Budget`: a client that does not know it ignores the field."""
    id: Optional[str] = None
    name: str
    kind: Literal["fixed", "flexible", "system"] = "flexible"
    target: float
    carried_in: float = 0.0
    spent: float
    available: float
    pace: Optional[float] = None               # share of the limit spent minus share of the month elapsed (positive = ahead of pace)
    projected: Optional[float] = None          # projected month-end spend
    rollover: Literal["none", "carry", "cap"] = "none"
    category_ids: List[str] = Field(default_factory=list)


class Budget(_M):
    """Month overview. `envelopes` is empty until a provider or the native
    store supplies them (capability `envelopes`)."""
    meta: Meta
    month: str
    money_in: float
    money_out: float
    recurring: float
    savings: float
    savings_ratio: Optional[float] = None
    envelopes: List[Union[Envelope, dict]] = Field(default_factory=list)
    categories: List[CategorySpend] = Field(default_factory=list)
    basis: TotalBasis


class AttentionCard(_M):
    kind: Literal["stale_prices", "frozen_account", "consent_expiring", "anomaly", "missing_price", "negative_cash"]
    severity: Literal["info", "warn", "alert"]
    title: str
    detail: str = ""
    account_id: Optional[str] = None
    since: Optional[date] = None


class Attention(_M):
    meta: Meta
    cards: List[AttentionCard]


class Overview(_M):
    """What the Today screen needs in one call (no screen makes ten)."""
    meta: Meta
    net_worth: NetWorth
    goals: List[Goal]
    attention: List[AttentionCard]
    movers: Optional[Movers] = None


# ── household (SPEC §917) ───────────────────────────────────────────────────

class HouseholdMember(_M):
    """One adult of the household. The figures exist only when THAT person turned sharing on: otherwise they are
    absent (`None`), never zero. Nothing else of a person is ever here: no account, movement, category or merchant."""
    person: str
    is_me: bool = False
    shared: bool = False
    waiting: bool = False                 # sharing is on but their first figures have not arrived yet
    total: Optional[float] = None         # personal accounts only; joint accounts are listed apart
    net: Optional[float] = None
    financial: Optional[float] = None
    as_of: Optional[date] = None
    stale_days: Optional[int] = None


class HouseholdJoint(_M):
    """A joint account, listed once whoever of the holders published it."""
    id: str
    name: str
    kind: AccountKind
    value: float
    holders: List[str]
    counted: bool
    reason: str = ""                      # `not_all_holders_shared` when it is left out of the totals


class Household(_M):
    meta: Meta
    household_id: str
    my_sharing: bool
    members: List[HouseholdMember]
    totals: List[TotalLine]               # of what is shared: the members who agreed and the joint accounts all holders agreed to
    joint: List[HouseholdJoint]


# ── shared expenses, split rule and settle-up (SPEC §920) ───────────────────

class SplitRule(_M):
    """How the shared expenses are split, and who agreed. A rule proposed by one adult is in force for the others only
    once every adult agreed to it (`agreed`)."""
    kind: Literal["equal", "income-proportional", "by-category"]
    cadence: Literal["weekly", "monthly", "quarterly"]
    buckets: List[str]
    shares: Dict[str, Dict[str, float]] = Field(default_factory=dict)       # by-category: bucket -> person -> percent
    agreed: bool
    waiting_for: List[str] = Field(default_factory=list)
    proposed_by: str = ""
    rev: int = 0
    is_default: bool = True


class SplitWeight(_M):
    person: str
    percent: float                        # the proportional rule shows the weights, never the incomes they come from


class SharedExpense(_M):
    """What a payer chose to share: day, amount, a bucket of the household's own list and a note they typed. Never the
    payer's category or merchant: the model has no field for them."""
    id: int
    paid_by: str
    day: date
    amount: float
    bucket: str
    note: str = ""
    mine: bool = False


class SplitMember(_M):
    person: str
    is_me: bool = False
    income_declared: bool = False         # whether, not how much
    paid: float
    owed: Optional[float] = None          # None while the rule cannot be applied (an income is missing)
    net: Optional[float] = None           # positive = is owed money, negative = owes


class SplitTransfer(_M):
    from_person: str
    to_person: str
    amount: float


class SplitBalance(_M):
    id: str                               # what a settle-up must quote: it names the open expenses and the rule
    computed: bool
    reason: str = ""
    due: bool = False                     # an open expense belongs to a period that has ended
    period_start: date
    period_end: date
    open: int
    members: List[SplitMember]
    transfers: List[SplitTransfer]        # one net transfer between two adults


class SplitSettlement(_M):
    id: int
    created_by: str
    created: date
    period: str
    count: int
    transfers: List[SplitTransfer]
    can_reopen: bool = False


class HouseholdSplit(_M):
    meta: Meta
    household_id: str
    rule: SplitRule
    weights: Optional[List[SplitWeight]] = None
    expenses: List[SharedExpense]         # the open ones
    balance: SplitBalance
    settlements: List[SplitSettlement]    # the last ones, newest first


# ── assets, «Beni» (SPEC 922 slice 1, wrapper, read only) ───────────────────

AssetCategory = Literal["real_estate", "vehicle", "watch", "precious_metal", "art", "collection", "jewellery", "business", "other"]


class AssetOwner(_M):
    person: str
    share_percent: float


class Asset(_M):
    """One asset as the provider states it. Everything the provider does not say is `None`/empty, never guessed: Wealthfolio has a
    `kind` (property, vehicle, collectible...) but no owners, no residence/rental subtype and no review interval, so those stay absent
    until the ERI sidecar (SPEC 922.2) supplies them."""
    id: str
    name: str
    category: AssetCategory
    subtype: Optional[str] = None
    provider_kind: Optional[str] = None       # the provider's own label, e.g. PROPERTY
    currency: str
    status: Literal["held", "sold", "archived"] = "held"
    value: Optional[float] = None             # the latest valuation, in `currency` (the person's own Wealthfolio: their value)
    value_as_of: Optional[date] = None
    value_source: Optional[str] = None        # manual | provider
    value_kind: Optional[Literal["declared", "estimate"]] = None
    stale: bool = False
    stale_days: Optional[int] = None
    owners: List[AssetOwner] = Field(default_factory=list)
    my_share_percent: Optional[float] = None


class AssetTotal(_M):
    currency: str
    value: float
    count: int


class Assets(_M):
    meta: Meta
    assets: List[Asset]
    totals: List[AssetTotal]                  # one per currency: never mixed
    basis: TotalBasis


class AssetDetail(_M):
    meta: Meta
    asset: Asset


class Liability(_M):
    id: str
    name: str
    currency: str
    principal_residual: Optional[float] = None    # what is still owed, positive
    residual_as_of: Optional[date] = None
    source: Literal["manual", "bank", "wealthfolio"] = "wealthfolio"
    stale: bool = False
    stale_days: Optional[int] = None


class Liabilities(_M):
    meta: Meta
    liabilities: List[Liability]
    totals: List[AssetTotal]
    basis: TotalBasis


class DayMovement(_M):
    id: str
    amount_cents: int                          # positive: money that left
    description: str
    category: Optional[str] = None
    account: str


class DayMovements(_M):
    """SPEC 943.14: the outflows behind one cell of the daily-spend heatmap (additive, optional route `daily-spend/day`)."""
    day: date
    items: List[DayMovement]
    total: int                                 # cents, the whole day even when `items` is capped
    count: int
    basis: str


MODELS = (Meta, NetWorth, Allocation, Accounts, InvestmentAccount, Movers, Goals, BankAccount, Cashflow,
          Categories, Sankey, Recurring, Budget, Attention, Overview, Household, HouseholdSplit, Assets, AssetDetail, Liabilities, DayMovements)


def json_schema() -> dict:
    """The versioned JSON Schema of every response, with shared definitions."""
    defs: Dict[str, dict] = {}
    out: Dict[str, dict] = {}
    for m in MODELS:
        sch = m.model_json_schema(ref_template="#/$defs/{model}")
        for k, v in (sch.pop("$defs", {}) or {}).items():
            defs[k] = v
        out[m.__name__] = sch
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", "title": "ERI Finance read contract",
            "contract_version": CONTRACT_VERSION, "responses": out, "$defs": dict(sorted(defs.items()))}


if __name__ == "__main__":      # python3 -m finance_agent.view.contract > ../contract/finance-read-v1/schema.json
    import json
    print(json.dumps(json_schema(), indent=1, sort_keys=True))
