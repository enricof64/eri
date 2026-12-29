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
from typing import Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, model_serializer

CONTRACT_VERSION = "1"
Day = date          # an alias for annotations of fields that are themselves called `date`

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
    tags: List[str] = []                          # badges the screens show: shared (joint account), card, rental (an asset's rent account)

    @model_serializer(mode="wrap")
    def _no_empty_tags(self, handler):            # an account without badges reads exactly as before the field existed
        d = handler(self)
        if not d.get("tags"):
            d.pop("tags", None)
        return d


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
    # SPEC 1010.1, optional: with a share, `amount` and `yearly` above are the viewer's part and these carry the full payment
    total_amount: Optional[float] = None
    total_yearly: Optional[float] = None
    share_percent: Optional[float] = None


class Recurring(_M):
    meta: Meta
    items: List[RecurringItem]
    yearly_active: float


PLAN_CAPABILITIES = ("transfer_links", "plan_rules", "envelopes", "subscriptions", "affordability", "daily_spend", "cashflow")   # SPEC 943.10; "cashflow": docs/dev/eri-finance-cashflow.md: default false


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


class HouseholdAssetOwner(_M):
    person: str
    share_percent: Optional[float] = None     # absent for an owner who did not agree to share
    shared: bool
    value: Optional[float] = None


class HouseholdAsset(_M):
    """A CO-OWNED asset in the household (SPEC 922.3): name, category and share-weighted values only. Optional, additive."""
    id: str
    name: str
    category: str
    currency: str
    as_of: Optional[date] = None
    owners: List[HouseholdAssetOwner]
    counted: Optional[float] = None           # counted once: the shares of the owners who agreed (or of all of them, with the `all` rule)


class HouseholdAssets(_M):
    """`GET assets/household` (SPEC 922.3): the co-owned assets of the household, a response of its own so the §917 household body is unchanged."""
    meta: Meta
    household_id: str
    assets: List[HouseholdAsset]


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

AssetCategory = Literal["real_estate", "vehicle", "watch", "precious_metal", "art", "collection", "jewellery", "business", "other", "equity_stake"]   # equity_stake: SPEC 926


class AssetOwner(_M):
    person: str
    share_percent: float


class AcquisitionLine(_M):
    """One line of the acquisition breakdown (SPEC 922.13). `amount` None = a cost known to exist and not priced yet (shown as «to add», never as 0)."""
    kind: Literal["notary", "agency", "furniture", "renovation", "tax", "other"]
    amount: Optional[float] = None
    date: Optional[Day] = None
    note: Optional[str] = None


class AssetPurchase(_M):
    price: Optional[float] = None
    date: Optional[Day] = None
    fees: Optional[float] = None
    down_payment: Optional[float] = None
    lines: List[AcquisitionLine] = Field(default_factory=list)       # SPEC 922.13, additive


class AssetLinks(_M):
    """What an asset is linked to (SPEC 922.2): ids only; the screens resolve them. A link to something the caller cannot read is absent."""
    liabilities: List[str] = Field(default_factory=list)
    accounts: List[str] = Field(default_factory=list)
    documents: List[str] = Field(default_factory=list)
    projects: List[str] = Field(default_factory=list)


class AssetValuation(_M):
    """One dated value of an asset (SPEC 922.1). `accepted=false` is a provider estimate waiting for the person's approval: it never
    changes the current value."""
    id: Optional[int] = None
    date: Day
    amount: float
    currency: str
    source: str                               # manual | purchase | appraisal | import:<id> | provider:<id>
    kind: Literal["declared", "estimate"] = "declared"
    accepted: bool = True
    note: Optional[str] = None
    low: Optional[float] = None
    high: Optional[float] = None
    method: Optional[str] = None


class AssetStake(_M):
    """SPEC 926.1: what an `equity_stake` asset says about the holding. `stake_percent` is how much of the entity the holding is (read from the
    register row when one is linked); it is NOT the owner share of the asset (`my_share_percent`), and the net worth counts `value_total` times the
    owner share only, never times the stake as well."""
    entity_id: Optional[str] = None
    entity_name: str
    stake_percent: Optional[float] = None
    shareholder_id: Optional[str] = None
    units: Optional[float] = None
    cost_basis: float                         # the initial basis adjusted by the confirmed contributions and capital returns, never below 0
    valuation_method: Literal["stake_value", "net_equity", "historical_cost"] = "stake_value"
    shareholders_summary: Optional[str] = None   # only for a member of the entity: «N holders, X% not listed», no name


class MarketIndicator(_M):
    """SPEC 922.6, display only: area x a price per square metre the PERSON typed from a public source. It is never a valuation, never stored as one, never in a total;
    it appears beside the declared value, and only when the person typed both numbers."""
    amount: float
    per_m2: float
    area_m2: float
    currency: str
    source: Optional[str] = None
    as_of: Optional[str] = None
    versus_declared_percent: Optional[float] = None    # (indicator - value of the whole asset) / value of the whole asset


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
    # SPEC 922 phases 1-8, all optional (additive inside v1): present only where the ERI store (native, or the sidecar of the wrapper) knows them
    scope: Optional[str] = None
    value_total: Optional[float] = None       # the whole asset; `value` is the caller's share of it
    review_interval_days: Optional[int] = None
    purchase: Optional[AssetPurchase] = None
    rental: Optional[Dict[str, Any]] = None
    attributes: Dict[str, Any] = Field(default_factory=dict)
    links: Optional[AssetLinks] = None
    debt: Optional[float] = None              # Σ residual × allocation% of the linked liabilities
    equity: Optional[float] = None            # value (my share) - debt
    ltv: Optional[float] = None               # debt / value, percent
    pending_estimate: Optional[AssetValuation] = None
    gain: Optional[float] = None              # my share of (value_total - purchase price); None without both
    gain_percent: Optional[float] = None      # (value_total - price) / price, percent
    notes: Optional[str] = None               # the person's own free text
    market_indicator: Optional[MarketIndicator] = None
    stake: Optional[AssetStake] = None        # SPEC 926: only for an `equity_stake`, only with FINANCE_ENTITIES_ENABLED


class AssetTotal(_M):
    currency: str
    value: float
    count: int


class AssetGroup(_M):
    """One section of the asset list (SPEC 922.1): its subtotals per currency are over the same assets the grand total counts, so the sections add up to `totals`."""
    key: Literal["property", "investment_property", "vehicles", "valuables", "holdings"]
    asset_ids: List[str] = Field(default_factory=list)       # the assets of the section, in list order (all statuses; the subtotals count `held` ones with a value)
    totals: List[AssetTotal] = Field(default_factory=list)   # one per currency: never mixed
    count_no_value: int = 0                                  # held assets of the section with no accepted value (in no subtotal)


class Assets(_M):
    meta: Meta
    assets: List[Asset]
    totals: List[AssetTotal]                  # one per currency: never mixed
    basis: TotalBasis
    groups: Optional[List[AssetGroup]] = None   # additive inside v1: absent on an older server, a client then draws the flat list


class AssetDetail(_M):
    meta: Meta
    asset: Asset


class InsuranceStep(_M):
    effective_from: date
    monthly: float


class Liability(_M):
    id: str
    name: str
    currency: str
    principal_residual: Optional[float] = None    # what is still owed, positive
    residual_as_of: Optional[date] = None
    source: Literal["manual", "bank", "wealthfolio"] = "wealthfolio"
    stale: bool = False
    stale_days: Optional[int] = None
    # SPEC 922.2 liability terms, optional: what the person (or the bank) told ERI about the loan
    principal_initial: Optional[float] = None
    rate_annual: Optional[float] = None
    rate_kind: Optional[Literal["fixed", "variable"]] = None
    instalment: Optional[float] = None
    instalment_every: Optional[Literal["month", "quarter", "year"]] = None
    maturity_date: Optional[date] = None
    next_due: Optional[date] = None
    insurance_monthly: Optional[float] = None               # the loan insurance in force today, apart from the instalment (principal + interest)
    insurance_steps: List[InsuranceStep] = Field(default_factory=list)
    asset_ids: List[str] = Field(default_factory=list)       # the assets this liability is linked to


class Liabilities(_M):
    meta: Meta
    liabilities: List[Liability]
    totals: List[AssetTotal]
    basis: TotalBasis


class AssetValuations(_M):
    meta: Meta
    asset_id: str
    valuations: List[AssetValuation]
    basis: TotalBasis


class AssetMonth(_M):
    month: str                                # YYYY-MM
    income: float
    costs: float
    net: float


class AssetProfitability(_M):
    """SPEC 922.5: over the CONFIRMED movements only, in the asset's currency. Insufficient data is `None` with a warning, never 0."""
    meta: Meta
    asset_id: str
    date_from: date
    date_to: date
    currency: str
    rent_received: Optional[float] = None
    costs_by_kind: Dict[str, float] = Field(default_factory=dict)
    noi: Optional[float] = None
    gross_yield: Optional[float] = None       # percent, on `reference`
    net_yield: Optional[float] = None
    gross_yield_purchase: Optional[float] = None
    net_yield_purchase: Optional[float] = None
    cash_on_cash: Optional[float] = None
    cash_base: Optional[Literal["average_equity", "down_payment", "equity"]] = None
    versus_expected: Optional[float] = None   # a ratio: 0.05 = 5 % above the expected rent
    reference: Optional[Literal["value", "purchase"]] = None
    vacancy_months: List[str] = Field(default_factory=list)
    n_confirmed: int = 0
    n_unconfirmed: int = 0
    # SPEC 922.5 (rental analysis, 2026-12-29), additive: where the income came from, month by month, and what is left after the loan
    income_by_kind: Dict[str, float] = Field(default_factory=dict)         # rent (fixed lease) | rent_short (short-term stays)
    monthly: List[AssetMonth] = Field(default_factory=list)                # every month of the period, zeros included; costs exclude the loan
    months: Optional[int] = None
    months_with_income: Optional[int] = None
    financing: Optional[float] = None                                      # interest + principal paid in the period
    cash_flow: Optional[float] = None                                      # noi - financing
    monthly_avg_noi: Optional[float] = None                                # noi / months: the figure to put next to the salary
    # SPEC 926.1, for a stake only (the rental fields above stay null): over the period, except the last four which run since the first movement
    distributions_received: Optional[float] = None
    yield_on_cost: Optional[float] = None     # percent
    yield_on_value: Optional[float] = None
    total_gain: Optional[float] = None
    multiple: Optional[float] = None          # (value + received) / invested
    money_weighted_return: Optional[float] = None   # annualised percent; None with fewer than two flows
    basis: TotalBasis


class AssetAcquisition(_M):
    """SPEC 922.13: what the property cost to get. `total` = price + the old lump `fees` + every priced line; it is the cost basis of the yields."""
    price: Optional[float] = None
    fees: Optional[float] = None
    lines: List[AcquisitionLine] = Field(default_factory=list)
    lines_total: Optional[float] = None
    total: Optional[float] = None
    complete: bool = False
    missing: List[str] = Field(default_factory=list)                 # kinds of the lines still to price


class AssetLine(_M):
    id: int
    section: Literal["cost", "income"]
    kind: str
    amount: float
    date: Day
    until: Optional[Day] = None
    every: Optional[Literal["month", "quarter", "year"]] = None
    note: Optional[str] = None


class AssetReturnYear(_M):
    year: int
    months: int
    partial: bool
    income: Optional[float] = None
    operating_costs: Optional[float] = None
    interest: Optional[float] = None
    principal: Optional[float] = None
    noi: Optional[float] = None
    net_after_interest: Optional[float] = None
    cash_flow: Optional[float] = None
    gross_yield: Optional[float] = None
    net_yield: Optional[float] = None
    missing: List[str] = Field(default_factory=list)


class AssetReturn(_M):
    """SPEC 922.13: the cost and return of a property over its whole holding, and year by year, from the acquisition breakdown, the confirmed linked
    movements and the dated lines the person typed. Whatever is not known is `None` and named in `missing` / `meta.warnings`, never 0."""
    meta: Meta
    asset_id: str
    currency: str
    acquisition: AssetAcquisition
    start: Optional[Day] = None
    end: Optional[Day] = None
    years_held: Optional[float] = None
    has_loan: bool = False
    income: Optional[float] = None
    income_by_kind: Dict[str, float] = Field(default_factory=dict)
    operating_costs: Optional[float] = None
    costs_by_kind: Dict[str, float] = Field(default_factory=dict)
    interest: Optional[float] = None
    noi: Optional[float] = None
    net_after_interest: Optional[float] = None
    avg_gross_yield: Optional[float] = None                         # percent per year on the acquisition cost
    avg_net_yield: Optional[float] = None
    avg_net_yield_after_interest: Optional[float] = None
    cash_invested: Optional[float] = None
    cash_on_cash: Optional[float] = None
    cumulative_cash_flow: Optional[float] = None
    payback_progress: Optional[float] = None
    payback_date: Optional[Day] = None
    payback_years_remaining: Optional[float] = None
    by_year: List[AssetReturnYear] = Field(default_factory=list)
    missing: List[str] = Field(default_factory=list)                # running costs with no record at all
    lines: List[AssetLine] = Field(default_factory=list)
    monthly_running_cost: Optional[float] = None                    # the last twelve months of operating costs / 12
    yearly_running_cost: Optional[float] = None
    n_confirmed: int = 0
    n_lines: int = 0
    basis: TotalBasis


class AssetTransaction(_M):
    id: str
    link_id: int
    day: Optional[date] = None
    amount: Optional[float] = None
    description: Optional[str] = None
    cost_kind: str = ""
    origin: Literal["manual", "rule", "account_default"] = "manual"
    confirmed: bool = True


class AssetTransactions(_M):
    meta: Meta
    asset_id: str
    transactions: List[AssetTransaction]
    n_confirmed: int
    n_unconfirmed: int


class AssetDocument(_M):
    id: str
    role: str = "other"
    available: bool = True                    # False: the document reader is off or the document is gone («unavailable»)
    title: Optional[str] = None
    date: Optional[Day] = None
    amount: Optional[float] = None
    due_date: Optional[Day] = None            # `Day`, not `date`: a field called `date` hides the type inside this class
    state: Optional[Literal["paid", "unpaid"]] = None
    paid_on: Optional[Day] = None


class AssetDocuments(_M):
    meta: Meta
    asset_id: str
    documents: List[AssetDocument]


class ReconciliationPair(_M):
    document_id: str
    transaction_id: str
    amount: float
    document_date: Optional[date] = None
    transaction_day: Optional[date] = None
    score: float


class Reconciliation(_M):
    meta: Meta
    asset_id: Optional[str] = None
    pairs: List[ReconciliationPair]
    unpaid_documents: List[str]
    unmatched_transactions: List[str]
    tolerance_percent: float
    window_days: int




# ── participations and companies (SPEC 926): entities, registers, shareholder loans ──

class RegisterRow(_M):
    """One line of an entity's register. `holder_label` of an external holder is the free label the owner typed (or a generic word) and the row is
    flagged `third_party`: an exported label is somebody else's data. Only members of the entity ever receive a register."""
    holder_label: str
    kind: Literal["me", "eri_member", "external", "treasury"]
    percent: float
    units: Optional[float] = None
    as_of: Optional[date] = None
    third_party: bool = False


class EntityHeld(_M):
    """An asset or an account an entity holds (SPEC 926.2). A value is given only for an item the CALLER can read: another member's is `None`."""
    kind: Literal["asset", "account"]
    id: str
    name: Optional[str] = None
    value: Optional[float] = None
    currency: Optional[str] = None
    mine: bool = False


class EntityLookThrough(_M):
    """Information BESIDE the personal total (SPEC 926.1): what the entity holds, as far as the caller can read it. Never added to any total."""
    items: List[EntityHeld]
    totals: List[AssetTotal]
    basis: TotalBasis


class Entity(_M):
    id: str
    name: str
    kind: Literal["company", "vehicle", "partnership", "other"]
    currency: str
    status: Literal["active", "closed"] = "active"
    role: Literal["owner", "member"]
    accepted: bool = True                     # false: an invitation; then nothing below the name is given
    equity: Optional[float] = None            # the net equity the owner declared (the whole entity, not the caller's part)
    equity_as_of: Optional[date] = None
    basis: Optional[TotalBasis] = None
    holders: List[RegisterRow] = Field(default_factory=list, alias="register")     # `register` is a method of pydantic's metaclass: the JSON key stays `register`
    unlisted_percent: Optional[float] = None
    members: List[str] = Field(default_factory=list)


class Entities(_M):
    meta: Meta
    entities: List[Entity]
    basis: TotalBasis


class EntityDetail(_M):
    meta: Meta
    entity: Entity
    look_through: Optional[EntityLookThrough] = None


class EntityRegister(_M):
    meta: Meta
    entity_id: str
    holders: List[RegisterRow] = Field(alias="register")
    unlisted_percent: float
    basis: TotalBasis


class EntityAccounts(_M):
    meta: Meta
    entity_id: str
    look_through: EntityLookThrough


class StakeDetail(_M):
    meta: Meta
    asset_id: str
    stake: AssetStake
    value_total: Optional[float] = None
    value: Optional[float] = None             # the caller's share of `value_total`: the figure the net worth counts
    currency: str
    net_equity_estimate: Optional[float] = None   # entity equity times the stake, floored at 0: offered only as a pending estimate
    basis: TotalBasis


class ShareholderLoan(_M):
    id: str
    asset_id: str
    entity_id: Optional[str] = None
    principal_initial: float
    principal_residual: float
    residual_as_of: date
    rate_annual: Optional[float] = None
    maturity_date: Optional[date] = None
    subordinated: bool = False
    stale: bool = False


class ShareholderLoans(_M):
    """A receivable at its residual, NOT discounted, with the credit risk of the company, listed apart from the stake and not part of any total."""
    meta: Meta
    asset_id: str
    currency: str
    loans: List[ShareholderLoan]
    total_residual: Optional[float] = None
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
          Categories, Sankey, Recurring, Budget, Attention, Overview, Household, HouseholdSplit, Assets, AssetDetail, Liabilities,
          AssetValuations, AssetProfitability, AssetReturn, AssetTransactions, AssetDocuments, Reconciliation, HouseholdAssets, DayMovements,
          Entities, EntityDetail, EntityRegister, EntityAccounts, StakeDetail, ShareholderLoans)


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
