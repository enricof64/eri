# SPDX-License-Identifier: MPL-2.0
"""The native portfolio store (SPEC 942.3, slice P3): instruments, activities, prices, FX, coverage, settings and the derived
valuation tables, in two implementations of one interface.

`MemoryPortfolioStore` serves the tests and offline demos (it holds the same quantised `Decimal`s the database would);
`PgPortfolioStore` is Postgres through the SAME login role and lazily imported psycopg as `native.store.PgStore` (it refuses to
run as a superuser, it never builds SQL from text, and only the vetted statements below run). `PgMarketLedger` is the
Postgres `MarketLedger` of the provider registry (`finance.market_call` and friends); the registry calls its ledger from
synchronous code, so it uses a synchronous psycopg connection and turns EVERY database problem into
`LedgerUnavailable`, which the registry answers by making no call at all (fail closed, as §932).

Rules kept here, once:
* every read and write takes the PERSON and filters on it; somebody else's account, instrument or manual quote is invisible;
* money, quantities and prices are `Decimal`, quantised to what the column holds (8 places, rates 12) on write in BOTH
  backends, so the memory twin and Postgres agree; nothing is ever rounded to cents;
* provider prices and FX are shared market data (person ''), a manual quote carries its owner;
* the ledger is append-only in spirit: a correction is a new row with `supersedes`, a void is a flag; derived rows
  (lots, disposals, positions, snapshots) are replaced wholesale and may be dropped and rebuilt at any time.
"""
from __future__ import annotations

import abc
import copy
import json
import os
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timezone
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from ...market.budget import LedgerUnavailable
from ...market.registry import MarketSettings
from ..store import CONN_OPTIONS, PgStore, StoreError
from .matching import LotMatch, OverMatched, check_caps
from .types import (Activity, ActivityType, CostMethod, Disposal, DisposalKind, Flow, FxPoint, Lot, PositionDay,
                    PriceKind, PricePoint, Side, SnapshotDay, ValueStatus)

SCHEMA_PORTFOLIO_FILE = Path(__file__).resolve().parent.parent / "schema_portfolio.sql"
ROLLBACK_PORTFOLIO_FILE = Path(__file__).resolve().parent.parent / "schema_portfolio_rollback.sql"
SCHEMA_SCALE_FILE = Path(__file__).resolve().parent.parent / "schema_portfolio_scale.sql"
ROLLBACK_SCALE_FILE = Path(__file__).resolve().parent.parent / "schema_portfolio_scale_rollback.sql"
SCHEMA_CLASS_FILE = Path(__file__).resolve().parent.parent / "schema_portfolio_class.sql"
ROLLBACK_CLASS_FILE = Path(__file__).resolve().parent.parent / "schema_portfolio_class_rollback.sql"
SCHEMA_MATCH_FILE = Path(__file__).resolve().parent.parent / "schema_portfolio_match.sql"
ROLLBACK_MATCH_FILE = Path(__file__).resolve().parent.parent / "schema_portfolio_match_rollback.sql"

KINDS = ("equity", "etf", "fund", "bond", "cash_equivalent", "crypto", "metal", "manual")
TRACKING = ("activities", "holdings")


def portfolio_enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    """`FINANCE_PORTFOLIO_ENABLED` needs `FINANCE_NATIVE_ENABLED` (SPEC 942.2 principle 7). Off by default."""
    e = os.environ if env is None else env
    on = ("1", "true", "yes", "on")
    return (e.get("FINANCE_PORTFOLIO_ENABLED") or "").strip().lower() in on and \
        (e.get("FINANCE_NATIVE_ENABLED") or "").strip().lower() in on


class PortfolioError(StoreError):
    """A refusal with a message that is safe to print (no row content)."""


# ── quantisation (what the column holds) ─────────────────────────────────────

_P8, _P12 = Decimal("1e-8"), Decimal("1e-12")


def q8(x: Optional[Decimal]) -> Optional[Decimal]:
    return None if x is None else x.quantize(_P8, rounding=ROUND_HALF_EVEN)


def q12(x: Optional[Decimal]) -> Optional[Decimal]:
    return None if x is None else x.quantize(_P12, rounding=ROUND_HALF_EVEN)


def _d(x: Any) -> Optional[Decimal]:
    return None if x is None else (x if isinstance(x, Decimal) else Decimal(str(x)))


# ── records ──────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Instrument:
    id: str
    person: str
    currency: str
    kind: str = "equity"
    name: str = ""
    isin: str = ""
    ticker: str = ""
    exchange_mic: str = ""
    figi: str = ""
    listing: str = ""                       # what is priced; derived by `listing_key` when empty
    provider_symbols: Mapping[str, str] = field(default_factory=dict)
    asset_class: str = ""
    quote_mode: str = "provider"            # provider | manual (a manual instrument never reaches a provider)
    country: str = ""
    quote_scale: Decimal = Decimal(1)       # unit of the LATEST-quote source: 0.01 = percent of nominal to a fraction, 1 = as quoted
    class_source: str = ""                  # who chose kind/asset_class: "" never classified, "auto" a rule (taxonomy.infer), "manual" the person


def listing_key(i: Instrument) -> str:
    """ticker@mic, else isin:<ISIN>, else inst:<id>. A manually quoted instrument is always inst:<id>."""
    if i.quote_mode == "manual":
        return f"inst:{i.id}"
    if i.ticker:
        return f"{i.ticker.upper()}@{i.exchange_mic.upper()}" if i.exchange_mic else i.ticker.upper()
    if i.isin:
        return f"isin:{i.isin.upper()}"
    return f"inst:{i.id}"


@dataclass(frozen=True)
class PortfolioAccount:
    account_id: str
    person: str
    base_currency: str = "EUR"
    cost_basis_method: CostMethod = CostMethod.FIFO
    tracking: str = "activities"
    cash_managed: bool = True
    tax_wrapper: str = ""
    opened_on: Optional[date] = None
    dirty_from: Optional[date] = None       # the recompute watermark: derived rows from this day are stale


@dataclass(frozen=True)
class StoredPrice:
    point: PricePoint
    fetched_at: datetime
    suspect: bool = False
    person: str = ""                        # '' = shared market data; a manual quote carries its owner


@dataclass(frozen=True)
class StoredFx:
    point: FxPoint
    fetched_at: datetime
    person: str = ""


@dataclass(frozen=True)
class CoverageRow:
    key: str
    from_day: date
    to_day: date
    source: str = ""
    status: str = "ok"                      # ok | no_data
    checked_at: Optional[datetime] = None


@dataclass(frozen=True)
class SplitEvent:
    instrument: str
    day: date
    ratio: Decimal
    source: str = "manual"


@dataclass(frozen=True)
class DerivedAccount:
    """What a recompute writes for one account."""
    lots: Sequence[Lot] = ()
    disposals: Sequence[Disposal] = ()
    positions: Sequence[PositionDay] = ()
    snapshots: Sequence[SnapshotDay] = ()


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ── row mapping, shared by both backends ─────────────────────────────────────

def _id(s: Any) -> Any:
    return s


def activity_row(a: Activity, person: str, created_by: str = "", created_at: Optional[datetime] = None) -> Dict[str, Any]:
    return {"id": a.id, "person": person, "account_id": a.account_id, "day": a.day, "seq": a.seq, "type": a.type.value,
            "instrument_id": a.instrument, "quantity": q8(a.quantity), "unit_price": q8(a.unit_price), "amount": q8(a.amount),
            "fee": q8(a.fee), "tax": q8(a.tax), "currency": (a.currency or "").upper() or "EUR", "fx_rate": q12(a.fx_rate),
            "flow": a.flow.value, "pair_id": a.pair_id, "split_ratio": q8(a.split_ratio), "subtype": a.subtype,
            "note": a.note, "source": a.source, "fingerprint": a.fingerprint, "supersedes": a.supersedes,
            "voided_at": utcnow() if a.voided else None, "created_by": created_by, "created_at": created_at or utcnow()}


def row_activity(r: Mapping[str, Any]) -> Activity:
    return Activity(id=r["id"], account_id=r["account_id"], day=r["day"], type=ActivityType(r["type"]), seq=int(r["seq"]),
                    instrument=r.get("instrument_id"), quantity=_d(r["quantity"]), unit_price=_d(r["unit_price"]),
                    amount=_d(r["amount"]), fee=_d(r["fee"]), tax=_d(r["tax"]), currency=str(r["currency"]).strip(),
                    fx_rate=_d(r.get("fx_rate")), flow=Flow(r["flow"]), pair_id=r.get("pair_id"),
                    split_ratio=_d(r.get("split_ratio")), subtype=r.get("subtype"), note=r.get("note") or "",
                    source=r.get("source") or "", fingerprint=r["fingerprint"], supersedes=r.get("supersedes"),
                    voided=r.get("voided_at") is not None)


def instrument_row(i: Instrument) -> Dict[str, Any]:
    return {"id": i.id, "person": i.person, "kind": i.kind, "name": i.name, "currency": i.currency.upper(), "isin": i.isin.upper(),
            "ticker": i.ticker, "exchange_mic": i.exchange_mic.upper(), "figi": i.figi,
            "listing": i.listing or listing_key(i), "provider_symbols": json.dumps(dict(i.provider_symbols), sort_keys=True),
            "asset_class": i.asset_class, "quote_mode": i.quote_mode, "country": i.country, "quote_scale": i.quote_scale,
            "class_source": i.class_source}


def row_instrument(r: Mapping[str, Any]) -> Instrument:
    ps = r.get("provider_symbols") or {}
    return Instrument(id=r["id"], person=r["person"], currency=str(r["currency"]).strip(), kind=r["kind"], name=r["name"],
                      isin=r["isin"], ticker=r["ticker"], exchange_mic=r["exchange_mic"], figi=r["figi"], listing=r["listing"],
                      provider_symbols=json.loads(ps) if isinstance(ps, str) else dict(ps), asset_class=r["asset_class"],
                      quote_mode=r["quote_mode"], country=r["country"],
                      quote_scale=_d(r.get("quote_scale")) or Decimal(1), class_source=r.get("class_source") or "")


def lot_row(account_id: str, l: Lot) -> Dict[str, Any]:
    return {"account_id": account_id, "id": l.id, "instrument_id": l.instrument, "opened_on": l.opened_on,
            "quantity_open": q8(l.quantity_open), "quantity_initial": q8(l.quantity_initial), "unit_cost": q12(l.unit_cost),
            "cost_total": q12(l.cost_total), "cost_total_base": q12(l.cost_total_base), "fee_capitalised": q12(l.fee_capitalised),
            "side": l.side.value, "origin_activity_id": l.origin_activity_id, "currency": l.currency, "fx_open": q12(l.fx_open)}


def row_lot(r: Mapping[str, Any]) -> Lot:
    return Lot(id=r["id"], account_id=r["account_id"], instrument=r["instrument_id"], opened_on=r["opened_on"],
               quantity_open=_d(r["quantity_open"]), quantity_initial=_d(r["quantity_initial"]), unit_cost=_d(r["unit_cost"]),
               cost_total=_d(r["cost_total"]), cost_total_base=_d(r["cost_total_base"]), fee_capitalised=_d(r["fee_capitalised"]),
               side=Side(r["side"]), origin_activity_id=r["origin_activity_id"], currency=r["currency"],
               fx_open=_d(r["fx_open"]))


def disposal_row(d: Disposal) -> Dict[str, Any]:
    return {"account_id": d.account_id, "id": d.id, "lot_id": d.lot_id, "activity_id": d.activity_id, "instrument_id": d.instrument,
            "day": d.day, "kind": d.kind.value, "quantity": q8(d.quantity), "cost_relieved": q12(d.cost_relieved),
            "cost_relieved_base": q12(d.cost_relieved_base), "proceeds": q12(d.proceeds), "proceeds_base": q12(d.proceeds_base),
            "realised": q12(d.realised), "realised_base": q12(d.realised_base), "realised_alt": q12(d.realised_alt),
            "realised_alt_base": q12(d.realised_alt_base), "currency": d.currency, "opened_on": d.opened_on, "side": d.side.value}


def row_disposal(r: Mapping[str, Any]) -> Disposal:
    return Disposal(id=r["id"], lot_id=r["lot_id"], activity_id=r["activity_id"], account_id=r["account_id"],
                    instrument=r["instrument_id"], day=r["day"], kind=DisposalKind(r["kind"]), quantity=_d(r["quantity"]),
                    cost_relieved=_d(r["cost_relieved"]), cost_relieved_base=_d(r["cost_relieved_base"]),
                    proceeds=_d(r["proceeds"]), proceeds_base=_d(r["proceeds_base"]), realised=_d(r["realised"]),
                    realised_base=_d(r["realised_base"]), realised_alt=_d(r["realised_alt"]),
                    realised_alt_base=_d(r["realised_alt_base"]), currency=r["currency"], opened_on=r["opened_on"],
                    side=Side(r["side"]))


def position_row(p: PositionDay) -> Dict[str, Any]:
    return {"account_id": p.account_id, "day": p.day, "instrument_id": p.instrument, "quantity": q8(p.quantity),
            "cost_total": q12(p.cost_total), "cost_total_base": q12(p.cost_total_base), "currency": p.currency,
            "value": q12(p.value), "value_base": q12(p.value_base), "value_status": p.value_status.value,
            "price": q8(p.price), "price_as_of": p.price_as_of, "flags": ",".join(p.flags)}


def row_position(r: Mapping[str, Any]) -> PositionDay:
    return PositionDay(account_id=r["account_id"], instrument=r["instrument_id"], day=r["day"], quantity=_d(r["quantity"]),
                       cost_total=_d(r["cost_total"]), cost_total_base=_d(r["cost_total_base"]), currency=r["currency"],
                       value=_d(r["value"]), value_base=_d(r["value_base"]), value_status=ValueStatus(r["value_status"]),
                       price=_d(r["price"]), price_as_of=r["price_as_of"],
                       flags=tuple(f for f in (r["flags"] or "").split(",") if f))


def snapshot_row(s: SnapshotDay) -> Dict[str, Any]:
    return {"account_id": s.account_id, "day": s.day,
            "cash": json.dumps({k: str(q12(v)) for k, v in sorted(s.cash.items())}), "cash_value": q12(s.cash_value),
            "positions_value": q12(s.positions_value), "total_value": q12(s.total_value),
            "net_contribution": q12(s.net_contribution), "flow": q12(s.flow), "status": s.status.value,
            "excluded": s.excluded, "flags": ",".join(s.flags)}


def row_snapshot(r: Mapping[str, Any]) -> SnapshotDay:
    cash = r["cash"]
    cash = json.loads(cash) if isinstance(cash, str) else dict(cash or {})
    return SnapshotDay(account_id=r["account_id"], day=r["day"], cash={k: Decimal(str(v)) for k, v in cash.items()},
                       cash_value=_d(r["cash_value"]), positions_value=_d(r["positions_value"]),
                       total_value=_d(r["total_value"]), net_contribution=_d(r["net_contribution"]), flow=_d(r["flow"]),
                       status=ValueStatus(r["status"]), excluded=int(r["excluded"]),
                       flags=tuple(f for f in (r["flags"] or "").split(",") if f))


def price_row(p: StoredPrice) -> Dict[str, Any]:
    pt = p.point
    return {"person": p.person if pt.kind == PriceKind.MANUAL else "", "listing": pt.listing, "day": pt.day,
            "close": q8(pt.close), "currency": pt.currency, "adjusted": bool(pt.adjusted), "source": pt.source or "unknown",
            "kind": pt.kind.value if hasattr(pt.kind, "value") else str(pt.kind), "suspect": bool(p.suspect),
            "fetched_at": p.fetched_at}


def row_price(r: Mapping[str, Any]) -> StoredPrice:
    return StoredPrice(PricePoint(r["listing"], r["day"], _d(r["close"]), r["currency"], bool(r["adjusted"]), r["source"],
                                  PriceKind(r["kind"])), r["fetched_at"], bool(r["suspect"]), r["person"])


def _refuse_second_successor(old_id: str, rows: Iterable[Activity]) -> None:
    """A row already replaced by a live row cannot be replaced again: two live successors would be counted twice."""
    if any(r.supersedes == old_id and not r.voided for r in rows):
        raise PortfolioError("this activity was already corrected: correct the newer row instead")


def merge_coverage(rows: Iterable[CoverageRow]) -> List[Tuple[date, date, str]]:
    """Coverage intervals (inclusive) merged where they touch or overlap; `no_data` and `ok` both count as «asked»."""
    spans = sorted((r.from_day, r.to_day) for r in rows)
    out: List[List[date]] = []
    for a, b in spans:
        if out and (a - out[-1][1]).days <= 1:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b, "") for a, b in out]


# ── the interface ────────────────────────────────────────────────────────────

class PortfolioStore(abc.ABC):
    """Everything takes the person; a person never sees another's rows."""

    @abc.abstractmethod
    async def ensure_schema(self) -> None: ...

    # accounts
    @abc.abstractmethod
    async def save_account(self, a: PortfolioAccount) -> None:
        """Create or update the settings row. Refuses an account that is not the person's own investment account."""

    @abc.abstractmethod
    async def account(self, person: str, account_id: str) -> Optional[PortfolioAccount]: ...

    @abc.abstractmethod
    async def accounts(self, person: str) -> List[PortfolioAccount]: ...

    @abc.abstractmethod
    async def mark_dirty(self, person: str, account_id: str, from_day: Optional[date]) -> None:
        """Move the recompute watermark earlier (never later); None means the whole account."""

    @abc.abstractmethod
    async def clear_dirty(self, person: str, account_id: str) -> None: ...

    # instruments
    @abc.abstractmethod
    async def save_instrument(self, i: Instrument) -> None: ...

    @abc.abstractmethod
    async def instrument(self, person: str, instrument_id: str) -> Optional[Instrument]: ...

    @abc.abstractmethod
    async def instruments(self, person: str) -> List[Instrument]: ...

    @abc.abstractmethod
    async def add_alias(self, person: str, instrument_id: str, scheme: str, value: str, exchange_mic: str = "") -> None:
        """Idempotent; refuses an identifier that already names ANOTHER instrument of the person."""

    @abc.abstractmethod
    async def find_alias(self, person: str, scheme: str, value: str, exchange_mic: str = "") -> Optional[str]: ...

    @abc.abstractmethod
    async def aliases(self, person: str, instrument_id: str) -> List[Tuple[str, str, str]]: ...

    @abc.abstractmethod
    async def save_unresolved(self, person: str, scheme: str, value: str, exchange_mic: str, candidates: Sequence[Mapping[str, Any]]) -> None: ...

    @abc.abstractmethod
    async def unresolved(self, person: str) -> List[Dict[str, Any]]: ...

    @abc.abstractmethod
    async def clear_unresolved(self, person: str, scheme: str, value: str, exchange_mic: str = "") -> None: ...

    # activities
    @abc.abstractmethod
    async def add_activities(self, person: str, account_id: str, rows: Sequence[Activity], created_by: str = "") -> Tuple[int, int]:
        """Insert the activities not there yet (unique per account and fingerprint). Returns (inserted, already_there).
        Refuses an account that is not the person's. Marks the account dirty from the earliest inserted day."""

    @abc.abstractmethod
    async def activities(self, person: str, account_ids: Optional[Sequence[str]] = None, until: Optional[date] = None
                         ) -> List[Activity]:
        """All rows (superseded and voided included: `lots.effective` drops them), ordered by account, day, seq, id."""

    @abc.abstractmethod
    async def activity(self, person: str, activity_id: str) -> Optional[Activity]: ...

    @abc.abstractmethod
    async def supersede(self, person: str, old_id: str, new: Activity, created_by: str = "") -> None:
        """Insert `new` (with `supersedes = old_id`) in the same account as the old row."""

    @abc.abstractmethod
    async def void(self, person: str, activity_id: str) -> None: ...

    async def unvoid(self, person: str, activity_id: str) -> None:
        """Undo a void (docs/dev/eri-finance-app-writes.md: the app's undo of a delete). Not abstract: a store that cannot says so, nothing else breaks."""
        raise PortfolioError("this store cannot restore a voided activity")

    # splits
    @abc.abstractmethod
    async def add_split(self, person: str, s: SplitEvent) -> None: ...

    @abc.abstractmethod
    async def split_events(self, person: str, instruments: Optional[Sequence[str]] = None) -> List[SplitEvent]: ...

    # prices and FX
    @abc.abstractmethod
    async def put_prices(self, rows: Sequence[StoredPrice]) -> int:
        """Upsert by (person, listing, day, source). A manual quote of a person never replaces a provider row and vice versa."""

    @abc.abstractmethod
    async def prices(self, listing: str, start: date, end: date, person: str = "") -> List[StoredPrice]:
        """Provider and derived rows plus the PERSON's manual quotes, oldest first (a manual quote of somebody else never)."""

    @abc.abstractmethod
    async def last_price_before(self, listing: str, day: date, person: str = "") -> Optional[StoredPrice]: ...

    @abc.abstractmethod
    async def put_fx(self, rows: Sequence[StoredFx]) -> int: ...

    @abc.abstractmethod
    async def fx(self, base: str, quote: str, start: date, end: date, person: str = "") -> List[StoredFx]: ...

    @abc.abstractmethod
    async def add_coverage(self, row: CoverageRow) -> None: ...

    @abc.abstractmethod
    async def coverage(self, key: str) -> List[CoverageRow]: ...

    async def move_listing(self, person: str, instrument_id: str, new: Instrument) -> Dict[str, int]:
        """Change the venue of the person's instrument as ONE unit: the instrument row (`new` carries the new exchange_mic and listing),
        its shared and own price rows, its coverage rows and its ticker alias move from the old listing key to the new one, or nothing
        does. Refuses a target key that another instrument already holds or that already has prices or coverage. Returns the counts
        moved: {prices, coverage, aliases}. Reversible by calling it again with the old venue. Not abstract (like `unvoid`): a store that
        cannot says so."""
        raise PortfolioError("this store cannot change an instrument's venue")

    # settings
    @abc.abstractmethod
    async def market_settings(self) -> MarketSettings: ...

    @abc.abstractmethod
    async def save_market_settings(self, s: MarketSettings) -> None: ...

    # derived
    @abc.abstractmethod
    async def replace_derived(self, person: str, account_id: str, d: DerivedAccount, from_day: Optional[date] = None) -> None:
        """Replace the account's lots and disposals entirely, and its positions and snapshots from `from_day` (None: all)."""

    @abc.abstractmethod
    async def lots(self, person: str, account_id: str, open_only: bool = True) -> List[Lot]: ...

    @abc.abstractmethod
    async def disposals(self, person: str, account_id: str) -> List[Disposal]: ...

    @abc.abstractmethod
    async def positions(self, person: str, account_id: str, start: Optional[date] = None, end: Optional[date] = None
                        ) -> List[PositionDay]: ...

    @abc.abstractmethod
    async def snapshots(self, person: str, account_id: str, start: Optional[date] = None, end: Optional[date] = None
                        ) -> List[SnapshotDay]: ...

    @abc.abstractmethod
    async def drop_derived(self, person: str, account_id: str) -> None: ...

    # manual lot matching of a sale (docs/dev/eri-finance-settings.md 3.2.1): INPUT facts, not derived rows
    @abc.abstractmethod
    async def lot_matches(self, person: str, account_id: Optional[str] = None, states: Optional[Sequence[str]] = None) -> List[LotMatch]: ...

    @abc.abstractmethod
    async def match_lot(self, person: str, m: LotMatch, sale_units: Decimal, lot_units: Decimal) -> LotMatch:
        """Insert (or revive the row of the same sale/lot pair as) a CONFIRMED match, checking both caps in the same transaction under advisory
        locks on the sale and on the lot, then move the account's recompute watermark to the sale's day. Raises `OverMatched`."""

    @abc.abstractmethod
    async def undo_match(self, person: str, match_id: int) -> Optional[LotMatch]:
        """Set a match to `undone` (the row stays: it is the audit of what the person once decided) and dirty the account from its sale's day.
        None when the match is not this person's."""


# ── memory ───────────────────────────────────────────────────────────────────

class MemoryPortfolioStore(PortfolioStore):
    """`native` (a `MemoryStore`) is optional: when given, an account must be one of the person's investment accounts there."""

    def __init__(self, native: Any = None) -> None:
        self._native = native
        self._accounts: Dict[str, PortfolioAccount] = {}
        self._inst: Dict[str, Instrument] = {}
        self._alias: Dict[Tuple[str, str, str, str], str] = {}
        self._unres: Dict[Tuple[str, str, str, str], List[Dict[str, Any]]] = {}
        self._act: Dict[str, Dict[str, Any]] = {}                # id -> row
        self._fp: Dict[Tuple[str, str], str] = {}                # (account, fingerprint) -> id
        self._splits: Dict[Tuple[str, str, date], SplitEvent] = {}
        self._price: Dict[Tuple[str, str, date, str], StoredPrice] = {}
        self._fx: Dict[Tuple[str, str, str, date, str], StoredFx] = {}
        self._cov: Dict[Tuple[str, date, date], CoverageRow] = {}
        self._settings = MarketSettings()
        self._lots: Dict[str, List[Lot]] = {}
        self._disp: Dict[str, List[Disposal]] = {}
        self._pos: Dict[str, Dict[Tuple[date, str], PositionDay]] = {}
        self._snap: Dict[str, Dict[date, SnapshotDay]] = {}
        self._match: Dict[str, Dict[int, LotMatch]] = {}
        self._match_n = 0
        self.schema_ensured = 0

    async def ensure_schema(self) -> None:
        self.schema_ensured += 1

    # accounts
    async def _own_investment(self, person: str, account_id: str) -> bool:
        if self._native is None:
            return True
        return any(a.id == account_id and a.person == person and a.kind == "investment" for a in await self._native.accounts(person))

    async def save_account(self, a: PortfolioAccount) -> None:
        cur = self._accounts.get(a.account_id)
        if cur is not None and cur.person != a.person:
            raise PortfolioError("unknown account")
        if cur is None and not await self._own_investment(a.person, a.account_id):
            raise PortfolioError("unknown account")
        self._accounts[a.account_id] = replace(a, dirty_from=a.dirty_from if a.dirty_from is not None else (cur.dirty_from if cur else None))

    async def account(self, person: str, account_id: str) -> Optional[PortfolioAccount]:
        a = self._accounts.get(account_id)
        return a if a and a.person == person else None

    async def accounts(self, person: str) -> List[PortfolioAccount]:
        return sorted((a for a in self._accounts.values() if a.person == person), key=lambda a: a.account_id)

    async def mark_dirty(self, person: str, account_id: str, from_day: Optional[date]) -> None:
        a = await self.account(person, account_id)
        if a is None:
            raise PortfolioError("unknown account")
        day = from_day if from_day is not None else date.min
        self._accounts[account_id] = replace(a, dirty_from=day if a.dirty_from is None else min(a.dirty_from, day))

    async def clear_dirty(self, person: str, account_id: str) -> None:
        a = await self.account(person, account_id)
        if a is not None:
            self._accounts[account_id] = replace(a, dirty_from=None)

    # instruments
    async def save_instrument(self, i: Instrument) -> None:
        cur = self._inst.get(i.id)
        if cur is not None and cur.person != i.person:
            raise PortfolioError("unknown instrument")
        self._inst[i.id] = row_instrument(instrument_row(i))

    async def instrument(self, person: str, instrument_id: str) -> Optional[Instrument]:
        i = self._inst.get(instrument_id)
        return i if i and i.person == person else None

    async def instruments(self, person: str) -> List[Instrument]:
        return sorted((i for i in self._inst.values() if i.person == person), key=lambda i: i.id)

    async def add_alias(self, person: str, instrument_id: str, scheme: str, value: str, exchange_mic: str = "") -> None:
        if await self.instrument(person, instrument_id) is None:
            raise PortfolioError("unknown instrument")
        k = (person, scheme, value, exchange_mic.upper())
        if self._alias.get(k, instrument_id) != instrument_id:
            raise PortfolioError("this identifier already names another instrument")
        self._alias[k] = instrument_id

    async def find_alias(self, person: str, scheme: str, value: str, exchange_mic: str = "") -> Optional[str]:
        return self._alias.get((person, scheme, value, exchange_mic.upper()))

    async def aliases(self, person: str, instrument_id: str) -> List[Tuple[str, str, str]]:
        return sorted((s, v, m) for (p, s, v, m), i in self._alias.items() if p == person and i == instrument_id)

    async def save_unresolved(self, person, scheme, value, exchange_mic, candidates) -> None:
        self._unres[(person, scheme, value, exchange_mic.upper())] = [dict(c) for c in candidates]

    async def unresolved(self, person: str) -> List[Dict[str, Any]]:
        return [{"scheme": s, "value": v, "exchange_mic": m, "candidates": copy.deepcopy(c)}
                for (p, s, v, m), c in sorted(self._unres.items()) if p == person]

    async def clear_unresolved(self, person: str, scheme: str, value: str, exchange_mic: str = "") -> None:
        self._unres.pop((person, scheme, value, exchange_mic.upper()), None)

    # activities
    async def add_activities(self, person, account_id, rows, created_by="") -> Tuple[int, int]:
        if await self.account(person, account_id) is None:
            raise PortfolioError("unknown account")
        new, first = 0, None
        for a in rows:
            if not a.fingerprint:
                raise PortfolioError("an activity without fingerprint")
            if a.account_id != account_id:
                raise PortfolioError("an activity for another account")
            if (account_id, a.fingerprint) in self._fp:
                continue
            if a.id in self._act:
                raise PortfolioError("duplicate activity id")
            r = activity_row(a, person, created_by)
            self._act[a.id] = r
            self._fp[(account_id, a.fingerprint)] = a.id
            new += 1
            first = a.day if first is None else min(first, a.day)
        if first is not None:
            await self.mark_dirty(person, account_id, first)
        return new, len(rows) - new

    async def activities(self, person, account_ids=None, until=None) -> List[Activity]:
        rows = [r for r in self._act.values() if r["person"] == person and (account_ids is None or r["account_id"] in account_ids)
                and (until is None or r["day"] <= until)]
        rows.sort(key=lambda r: (r["account_id"], r["day"], r["seq"], r["id"]))
        return [row_activity(r) for r in rows]

    async def activity(self, person: str, activity_id: str) -> Optional[Activity]:
        r = self._act.get(activity_id)
        return row_activity(r) if r and r["person"] == person else None

    async def supersede(self, person: str, old_id: str, new: Activity, created_by: str = "") -> None:
        old = await self.activity(person, old_id)
        if old is None:
            raise PortfolioError("unknown activity")
        if new.account_id != old.account_id:
            raise PortfolioError("a correction stays in the account of the row it replaces")
        _refuse_second_successor(old_id, await self.activities(person, [old.account_id]))
        n, _ = await self.add_activities(person, old.account_id, [replace(new, supersedes=old_id)], created_by)
        if n != 1:
            raise PortfolioError("the corrected activity is already present")
        await self.mark_dirty(person, old.account_id, min(old.day, new.day))

    async def void(self, person: str, activity_id: str) -> None:
        r = self._act.get(activity_id)
        if r is None or r["person"] != person:
            raise PortfolioError("unknown activity")
        if r["voided_at"] is None:
            r["voided_at"] = utcnow()
        await self.mark_dirty(person, r["account_id"], r["day"])

    async def unvoid(self, person: str, activity_id: str) -> None:
        r = self._act.get(activity_id)
        if r is None or r["person"] != person:
            raise PortfolioError("unknown activity")
        r["voided_at"] = None
        await self.mark_dirty(person, r["account_id"], r["day"])

    # splits
    async def add_split(self, person: str, s: SplitEvent) -> None:
        self._splits[(person, s.instrument, s.day)] = replace(s, ratio=q8(s.ratio))

    async def split_events(self, person: str, instruments=None) -> List[SplitEvent]:
        return sorted((s for (p, i, _), s in self._splits.items() if p == person and (instruments is None or i in instruments)),
                      key=lambda s: (s.instrument, s.day))

    # prices
    async def put_prices(self, rows: Sequence[StoredPrice]) -> int:
        n = 0
        for p in rows:
            r = price_row(p)
            if not r["person"] and p.point.kind == PriceKind.MANUAL:
                raise PortfolioError("a manual quote needs its owner")
            self._price[(r["person"], r["listing"], r["day"], r["source"])] = row_price(r)
            n += 1
        return n

    async def prices(self, listing: str, start: date, end: date, person: str = "") -> List[StoredPrice]:
        out = [p for (pe, l, d, _), p in self._price.items() if l == listing and start <= d <= end and pe in ("", person)]
        return sorted(out, key=lambda p: (p.point.day, 0 if p.point.kind == PriceKind.MANUAL else 1, p.point.source))

    async def last_price_before(self, listing: str, day: date, person: str = "") -> Optional[StoredPrice]:
        rows = [p for (pe, l, d, _), p in self._price.items() if l == listing and d < day and pe in ("", person)]
        return max(rows, key=lambda p: (p.point.day, 1 if p.point.kind == PriceKind.MANUAL else 0), default=None)

    async def put_fx(self, rows: Sequence[StoredFx]) -> int:
        for f in rows:
            p = f.point
            self._fx[(f.person, p.base, p.quote, p.day, p.source or "unknown")] = replace(
                f, point=replace(p, rate=q12(p.rate), source=p.source or "unknown"))
        return len(rows)

    async def fx(self, base: str, quote: str, start: date, end: date, person: str = "") -> List[StoredFx]:
        out = [f for (pe, b, q, d, _), f in self._fx.items() if (b, q) == (base, quote) and start <= d <= end and pe in ("", person)]
        return sorted(out, key=lambda f: (f.point.day, f.point.source))

    async def add_coverage(self, row: CoverageRow) -> None:
        self._cov[(row.key, row.from_day, row.to_day)] = replace(row, checked_at=row.checked_at or utcnow())

    async def coverage(self, key: str) -> List[CoverageRow]:
        return sorted((c for (k, _, _), c in self._cov.items() if k == key), key=lambda c: (c.from_day, c.to_day))

    async def move_listing(self, person: str, instrument_id: str, new: Instrument) -> Dict[str, int]:
        old = await self.instrument(person, instrument_id)
        if old is None or new.id != instrument_id or new.person != person:
            raise PortfolioError("unknown instrument")
        if old.listing == new.listing:
            return {"prices": 0, "coverage": 0, "aliases": 0}
        if any(i.id != instrument_id and i.listing in (old.listing, new.listing) for i in self._inst.values()):
            raise PortfolioError("another instrument holds one of the two listings")
        if any(l == new.listing and pe in ("", person) for (pe, l, _, _) in self._price) or any(c.key == new.listing for c in self._cov.values()):
            raise PortfolioError("the target listing already has prices or coverage")
        prices = [k for k in self._price if k[1] == old.listing and k[0] in ("", person)]
        for k in prices:
            p = self._price.pop(k)
            self._price[(k[0], new.listing, k[2], k[3])] = replace(p, point=replace(p.point, listing=new.listing))
        cov = [k for k, c in self._cov.items() if c.key == old.listing]
        for k in cov:
            c = self._cov.pop(k)
            self._cov[(new.listing, k[1], k[2])] = replace(c, key=new.listing)
        aliases = 0
        for k in [k for k, v in self._alias.items() if k[0] == person and v == instrument_id and k[1] == "ticker" and k[3] == old.exchange_mic.upper()]:
            self._alias.pop(k)
            nk = (k[0], k[1], k[2], new.exchange_mic.upper())
            if nk not in self._alias:
                self._alias[nk] = instrument_id
                aliases += 1
        self._inst[instrument_id] = row_instrument(instrument_row(new))
        return {"prices": len(prices), "coverage": len(cov), "aliases": aliases}

    # settings
    async def market_settings(self) -> MarketSettings:
        return MarketSettings.from_rows(self._settings.to_rows())

    async def save_market_settings(self, s: MarketSettings) -> None:
        self._settings = MarketSettings.from_rows(s.to_rows())

    # derived
    async def replace_derived(self, person, account_id, d, from_day=None) -> None:
        if await self.account(person, account_id) is None:
            raise PortfolioError("unknown account")
        self._lots[account_id] = [row_lot(lot_row(account_id, l)) for l in d.lots]
        self._disp[account_id] = [row_disposal(disposal_row(x)) for x in d.disposals]
        pos = self._pos.setdefault(account_id, {})
        snap = self._snap.setdefault(account_id, {})
        for k in [k for k in pos if from_day is None or k[0] >= from_day]:
            del pos[k]
        for k in [k for k in snap if from_day is None or k >= from_day]:
            del snap[k]
        for p in d.positions:
            if from_day is None or p.day >= from_day:
                pos[(p.day, p.instrument)] = row_position(position_row(p))
        for s in d.snapshots:
            if from_day is None or s.day >= from_day:
                snap[s.day] = row_snapshot(snapshot_row(s))

    async def lots(self, person, account_id, open_only=True) -> List[Lot]:
        if await self.account(person, account_id) is None:
            return []
        return [l for l in self._lots.get(account_id, []) if not open_only or l.quantity_open != 0]

    async def disposals(self, person, account_id) -> List[Disposal]:
        return list(self._disp.get(account_id, [])) if await self.account(person, account_id) else []

    async def positions(self, person, account_id, start=None, end=None) -> List[PositionDay]:
        if await self.account(person, account_id) is None:
            return []
        return [p for k, p in sorted(self._pos.get(account_id, {}).items()) if (start is None or k[0] >= start) and (end is None or k[0] <= end)]

    async def snapshots(self, person, account_id, start=None, end=None) -> List[SnapshotDay]:
        if await self.account(person, account_id) is None:
            return []
        return [s for d, s in sorted(self._snap.get(account_id, {}).items()) if (start is None or d >= start) and (end is None or d <= end)]

    async def drop_derived(self, person: str, account_id: str) -> None:
        if await self.account(person, account_id) is None:
            raise PortfolioError("unknown account")
        for m in (self._lots, self._disp, self._pos, self._snap):
            m.pop(account_id, None)
        await self.mark_dirty(person, account_id, None)

    async def lot_matches(self, person, account_id=None, states=None) -> List[LotMatch]:
        return [m for _, m in sorted(self._match.get(person, {}).items())
                if (account_id is None or m.account_id == account_id) and (states is None or m.state in states)]

    async def match_lot(self, person, m, sale_units, lot_units) -> LotMatch:
        if await self.account(person, m.account_id) is None:
            raise PortfolioError("unknown account")
        rows = self._match.setdefault(person, {})
        same = next((x for x in rows.values() if x.pair == m.pair), None)
        check_caps([x for x in rows.values() if x.live and x is not same], m, sale_units, lot_units)
        self._match_n += 1 if same is None else 0
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        new = replace(m, id=same.id if same else self._match_n, person=person, state="confirmed", decided_by="person",
                      created_at=same.created_at if same else now, decided_at=now)
        rows[new.id] = new
        await self.mark_dirty(person, m.account_id, m.sale_day)
        return new

    async def undo_match(self, person, match_id) -> Optional[LotMatch]:
        m = self._match.get(person, {}).get(match_id)
        if m is None:
            return None
        if m.live:
            m = replace(m, state="undone", decided_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
            self._match[person][m.id] = m
            await self.mark_dirty(person, m.account_id, m.sale_day)
        return m


# ── Postgres ─────────────────────────────────────────────────────────────────

SQL_SAVE_ACCOUNT = (
    "INSERT INTO finance.portfolio_account (account_id, person, base_currency, cost_basis_method, tracking, cash_managed, "
    "tax_wrapper, opened_on) SELECT %(account_id)s, %(person)s, %(base_currency)s, %(cost_basis_method)s, %(tracking)s, "
    "%(cash_managed)s, %(tax_wrapper)s, %(opened_on)s WHERE EXISTS (SELECT 1 FROM finance.account WHERE id = %(account_id)s "
    "AND person = %(person)s AND kind = 'investment') ON CONFLICT (account_id) DO UPDATE SET "
    "base_currency = EXCLUDED.base_currency, cost_basis_method = EXCLUDED.cost_basis_method, tracking = EXCLUDED.tracking, "
    "cash_managed = EXCLUDED.cash_managed, tax_wrapper = EXCLUDED.tax_wrapper, opened_on = EXCLUDED.opened_on, "
    "updated_at = now() WHERE finance.portfolio_account.person = %(person)s RETURNING account_id")
SQL_ACCOUNT = ("SELECT account_id, person, base_currency, cost_basis_method, tracking, cash_managed, tax_wrapper, opened_on, "
               "dirty_from FROM finance.portfolio_account WHERE person = %(person)s AND (%(account_id)s::text IS NULL "
               "OR account_id = %(account_id)s) ORDER BY account_id")
SQL_MARK_DIRTY = ("UPDATE finance.portfolio_account SET dirty_from = least(coalesce(dirty_from, %(day)s), %(day)s) "
                  "WHERE account_id = %(account_id)s AND person = %(person)s RETURNING account_id")
SQL_CLEAR_DIRTY = ("UPDATE finance.portfolio_account SET dirty_from = NULL WHERE account_id = %(account_id)s "
                   "AND person = %(person)s")
SQL_SAVE_INSTRUMENT = (
    "INSERT INTO finance.instrument (id, person, kind, name, currency, isin, ticker, exchange_mic, figi, listing, "
    "provider_symbols, asset_class, quote_mode, country, quote_scale, class_source) VALUES (%(id)s, %(person)s, %(kind)s, %(name)s, %(currency)s, "
    "%(isin)s, %(ticker)s, %(exchange_mic)s, %(figi)s, %(listing)s, %(provider_symbols)s::jsonb, %(asset_class)s, "
    "%(quote_mode)s, %(country)s, %(quote_scale)s, %(class_source)s) ON CONFLICT (id) DO UPDATE SET kind = EXCLUDED.kind, name = EXCLUDED.name, "
    "currency = EXCLUDED.currency, isin = EXCLUDED.isin, ticker = EXCLUDED.ticker, exchange_mic = EXCLUDED.exchange_mic, "
    "figi = EXCLUDED.figi, listing = EXCLUDED.listing, provider_symbols = EXCLUDED.provider_symbols, "
    "asset_class = EXCLUDED.asset_class, quote_mode = EXCLUDED.quote_mode, country = EXCLUDED.country, "
    "quote_scale = EXCLUDED.quote_scale, class_source = EXCLUDED.class_source WHERE finance.instrument.person = %(person)s RETURNING id")
SQL_INSTRUMENTS = ("SELECT id, person, kind, name, currency, isin, ticker, exchange_mic, figi, listing, provider_symbols, "
                   "asset_class, quote_mode, country, quote_scale, class_source FROM finance.instrument WHERE person = %(person)s "
                   "AND (%(id)s::text IS NULL OR id = %(id)s) ORDER BY id")
SQL_ADD_ALIAS = ("INSERT INTO finance.instrument_alias (person, instrument_id, scheme, value, exchange_mic) "
                 "SELECT %(person)s, %(instrument_id)s, %(scheme)s, %(value)s, %(exchange_mic)s WHERE EXISTS "
                 "(SELECT 1 FROM finance.instrument WHERE id = %(instrument_id)s AND person = %(person)s) "
                 "ON CONFLICT (person, scheme, value, exchange_mic) DO NOTHING")
SQL_FIND_ALIAS = ("SELECT instrument_id FROM finance.instrument_alias WHERE person = %(person)s AND scheme = %(scheme)s "
                  "AND value = %(value)s AND exchange_mic = %(exchange_mic)s")
SQL_ALIASES = ("SELECT scheme, value, exchange_mic FROM finance.instrument_alias WHERE person = %(person)s "
               "AND instrument_id = %(instrument_id)s ORDER BY scheme, value, exchange_mic")
SQL_SAVE_UNRESOLVED = (
    "INSERT INTO finance.instrument_unresolved (person, scheme, value, exchange_mic, candidates) VALUES (%(person)s, "
    "%(scheme)s, %(value)s, %(exchange_mic)s, %(candidates)s::jsonb) ON CONFLICT (person, scheme, value, exchange_mic) "
    "DO UPDATE SET candidates = EXCLUDED.candidates")
SQL_UNRESOLVED = ("SELECT scheme, value, exchange_mic, candidates FROM finance.instrument_unresolved WHERE person = %(person)s "
                  "ORDER BY scheme, value, exchange_mic")
SQL_CLEAR_UNRESOLVED = ("DELETE FROM finance.instrument_unresolved WHERE person = %(person)s AND scheme = %(scheme)s "
                        "AND value = %(value)s AND exchange_mic = %(exchange_mic)s")
_ACT_COLS = ("id, person, account_id, day, seq, type, instrument_id, quantity, unit_price, amount, fee, tax, currency, fx_rate, "
             "flow, pair_id, split_ratio, subtype, note, source, fingerprint, supersedes, voided_at, created_by, created_at")
SQL_ADD_ACTIVITY = (
    "INSERT INTO finance.activity (" + _ACT_COLS + ") SELECT %(id)s, %(person)s, %(account_id)s, %(day)s, %(seq)s, %(type)s, "
    "%(instrument_id)s, %(quantity)s, %(unit_price)s, %(amount)s, %(fee)s, %(tax)s, %(currency)s, %(fx_rate)s, %(flow)s, "
    "%(pair_id)s, %(split_ratio)s, %(subtype)s, %(note)s, %(source)s, %(fingerprint)s, %(supersedes)s, %(voided_at)s, "
    "%(created_by)s, %(created_at)s WHERE EXISTS (SELECT 1 FROM finance.portfolio_account WHERE account_id = %(account_id)s "
    "AND person = %(person)s) ON CONFLICT (account_id, fingerprint) DO NOTHING")
SQL_ACTIVITIES = (
    "SELECT " + _ACT_COLS + " FROM finance.activity WHERE person = %(person)s AND (%(accounts)s::text[] IS NULL OR "
    "account_id = ANY(%(accounts)s)) AND (%(until)s::date IS NULL OR day <= %(until)s) "
    "ORDER BY account_id, day, seq, id")
SQL_ACTIVITY = "SELECT " + _ACT_COLS + " FROM finance.activity WHERE person = %(person)s AND id = %(id)s"
SQL_VOID = ("UPDATE finance.activity SET voided_at = coalesce(voided_at, now()) WHERE person = %(person)s AND id = %(id)s "
            "RETURNING account_id, day")
SQL_UNVOID = ("UPDATE finance.activity SET voided_at = NULL WHERE person = %(person)s AND id = %(id)s AND voided_at IS NOT NULL "
              "RETURNING account_id, day")
SQL_ADD_SPLIT = ("INSERT INTO finance.split_event (person, instrument_id, day, ratio, source) VALUES (%(person)s, "
                 "%(instrument_id)s, %(day)s, %(ratio)s, %(source)s) ON CONFLICT (person, instrument_id, day) "
                 "DO UPDATE SET ratio = EXCLUDED.ratio, source = EXCLUDED.source")
SQL_SPLITS = ("SELECT instrument_id, day, ratio, source FROM finance.split_event WHERE person = %(person)s AND "
              "(%(instruments)s::text[] IS NULL OR instrument_id = ANY(%(instruments)s)) ORDER BY instrument_id, day")
SQL_PUT_PRICE = (
    "INSERT INTO finance.price (person, listing, day, close, currency, adjusted, source, kind, suspect, fetched_at) VALUES "
    "(%(person)s, %(listing)s, %(day)s, %(close)s, %(currency)s, %(adjusted)s, %(source)s, %(kind)s, %(suspect)s, "
    "%(fetched_at)s) ON CONFLICT (person, listing, day, source) DO UPDATE SET close = EXCLUDED.close, "
    "currency = EXCLUDED.currency, adjusted = EXCLUDED.adjusted, kind = EXCLUDED.kind, suspect = EXCLUDED.suspect, "
    "fetched_at = EXCLUDED.fetched_at")
SQL_PRICES = ("SELECT person, listing, day, close, currency, adjusted, source, kind, suspect, fetched_at FROM finance.price "
              "WHERE listing = %(listing)s AND day >= %(start)s AND day <= %(end)s AND person IN ('', %(person)s) "
              "ORDER BY day, (kind = 'manual') DESC, source")
SQL_PRICE_BEFORE = ("SELECT person, listing, day, close, currency, adjusted, source, kind, suspect, fetched_at FROM finance.price "
                    "WHERE listing = %(listing)s AND day < %(day)s AND person IN ('', %(person)s) "
                    "ORDER BY day DESC, (kind = 'manual') DESC LIMIT 1")
SQL_PUT_FX = ("INSERT INTO finance.fx_rate (person, base, quote, day, rate, source, fetched_at) VALUES (%(person)s, %(base)s, "
              "%(quote)s, %(day)s, %(rate)s, %(source)s, %(fetched_at)s) ON CONFLICT (person, base, quote, day, source) "
              "DO UPDATE SET rate = EXCLUDED.rate, fetched_at = EXCLUDED.fetched_at")
SQL_FX = ("SELECT person, base, quote, day, rate, source, fetched_at FROM finance.fx_rate WHERE base = %(base)s AND "
          "quote = %(quote)s AND day >= %(start)s AND day <= %(end)s AND person IN ('', %(person)s) ORDER BY day, source")
SQL_ADD_COVERAGE = ("INSERT INTO finance.price_coverage (key, from_day, to_day, source, status, checked_at) VALUES (%(key)s, "
                    "%(from_day)s, %(to_day)s, %(source)s, %(status)s, %(checked_at)s) ON CONFLICT (key, from_day, to_day) "
                    "DO UPDATE SET source = EXCLUDED.source, status = EXCLUDED.status, checked_at = EXCLUDED.checked_at")
SQL_COVERAGE = ("SELECT key, from_day, to_day, source, status, checked_at FROM finance.price_coverage WHERE key = %(key)s "
                "ORDER BY from_day, to_day")
SQL_LISTING_HOLDERS = "SELECT id FROM finance.instrument WHERE listing = %(listing)s AND id <> %(id)s"
SQL_PRICE_ANY = "SELECT day FROM finance.price WHERE listing = %(listing)s AND person IN ('', %(person)s) LIMIT 1"
SQL_COVERAGE_ANY = "SELECT from_day FROM finance.price_coverage WHERE key = %(key)s LIMIT 1"
SQL_MOVE_PRICES = "UPDATE finance.price SET listing = %(new)s WHERE listing = %(old)s AND person IN ('', %(person)s) RETURNING day"
SQL_MOVE_COVERAGE = "UPDATE finance.price_coverage SET key = %(new)s WHERE key = %(old)s RETURNING from_day"
SQL_MOVE_ALIAS = ("UPDATE finance.instrument_alias SET exchange_mic = %(new_mic)s WHERE person = %(person)s AND instrument_id = %(id)s "
                  "AND scheme = 'ticker' AND exchange_mic = %(old_mic)s AND NOT EXISTS (SELECT 1 FROM finance.instrument_alias a "
                  "WHERE a.person = %(person)s AND a.scheme = 'ticker' AND a.value = finance.instrument_alias.value "
                  "AND a.exchange_mic = %(new_mic)s) RETURNING value")
SQL_DROP_ALIAS = ("DELETE FROM finance.instrument_alias WHERE person = %(person)s AND instrument_id = %(id)s "
                  "AND scheme = 'ticker' AND exchange_mic = %(old_mic)s")
SQL_SETTINGS = "SELECT scope, key, value FROM finance.market_setting ORDER BY scope, key"
SQL_CLEAR_SETTINGS = "DELETE FROM finance.market_setting"
SQL_PUT_SETTING = ("INSERT INTO finance.market_setting (scope, key, value) VALUES (%(scope)s, %(key)s, %(value)s) "
                   "ON CONFLICT (scope, key) DO UPDATE SET value = EXCLUDED.value")
SQL_DEL_LOTS = "DELETE FROM finance.lot WHERE account_id = %(account_id)s"
SQL_DEL_DISPOSALS = "DELETE FROM finance.disposal WHERE account_id = %(account_id)s"
SQL_DEL_POSITIONS = ("DELETE FROM finance.position_day WHERE account_id = %(account_id)s AND "
                     "(%(from_day)s::date IS NULL OR day >= %(from_day)s)")
SQL_DEL_SNAPSHOTS = ("DELETE FROM finance.snapshot_day WHERE account_id = %(account_id)s AND "
                     "(%(from_day)s::date IS NULL OR day >= %(from_day)s)")
_LOT_COLS = ("account_id, id, instrument_id, opened_on, quantity_open, quantity_initial, unit_cost, cost_total, "
             "cost_total_base, fee_capitalised, side, origin_activity_id, currency, fx_open")
SQL_PUT_LOT = ("INSERT INTO finance.lot (" + _LOT_COLS + ") VALUES (%(account_id)s, %(id)s, %(instrument_id)s, %(opened_on)s, "
               "%(quantity_open)s, %(quantity_initial)s, %(unit_cost)s, %(cost_total)s, %(cost_total_base)s, "
               "%(fee_capitalised)s, %(side)s, %(origin_activity_id)s, %(currency)s, %(fx_open)s)")
SQL_LOTS = ("SELECT " + _LOT_COLS + " FROM finance.lot WHERE account_id = %(account_id)s AND "
            "(NOT %(open_only)s OR quantity_open <> 0) ORDER BY opened_on, id")
_DISP_COLS = ("account_id, id, lot_id, activity_id, instrument_id, day, kind, quantity, cost_relieved, cost_relieved_base, "
              "proceeds, proceeds_base, realised, realised_base, realised_alt, realised_alt_base, currency, opened_on, side")
SQL_PUT_DISPOSAL = ("INSERT INTO finance.disposal (" + _DISP_COLS + ") VALUES (%(account_id)s, %(id)s, %(lot_id)s, "
                    "%(activity_id)s, %(instrument_id)s, %(day)s, %(kind)s, %(quantity)s, %(cost_relieved)s, "
                    "%(cost_relieved_base)s, %(proceeds)s, %(proceeds_base)s, %(realised)s, %(realised_base)s, "
                    "%(realised_alt)s, %(realised_alt_base)s, %(currency)s, %(opened_on)s, %(side)s)")
SQL_DISPOSALS = "SELECT " + _DISP_COLS + " FROM finance.disposal WHERE account_id = %(account_id)s ORDER BY day, id"
_POS_COLS = ("account_id, day, instrument_id, quantity, cost_total, cost_total_base, currency, value, value_base, "
             "value_status, price, price_as_of, flags")
SQL_PUT_POSITION = ("INSERT INTO finance.position_day (" + _POS_COLS + ") VALUES (%(account_id)s, %(day)s, %(instrument_id)s, "
                    "%(quantity)s, %(cost_total)s, %(cost_total_base)s, %(currency)s, %(value)s, %(value_base)s, "
                    "%(value_status)s, %(price)s, %(price_as_of)s, %(flags)s)")
SQL_POSITIONS = ("SELECT " + _POS_COLS + " FROM finance.position_day WHERE account_id = %(account_id)s AND "
                 "(%(start)s::date IS NULL OR day >= %(start)s) AND (%(end)s::date IS NULL OR day <= %(end)s) "
                 "ORDER BY day, instrument_id")
_SNAP_COLS = ("account_id, day, cash, cash_value, positions_value, total_value, net_contribution, flow, status, excluded, flags")
SQL_PUT_SNAPSHOT = ("INSERT INTO finance.snapshot_day (" + _SNAP_COLS + ") VALUES (%(account_id)s, %(day)s, %(cash)s::jsonb, "
                    "%(cash_value)s, %(positions_value)s, %(total_value)s, %(net_contribution)s, %(flow)s, %(status)s, "
                    "%(excluded)s, %(flags)s)")
SQL_SNAPSHOTS = ("SELECT " + _SNAP_COLS + " FROM finance.snapshot_day WHERE account_id = %(account_id)s AND "
                 "(%(start)s::date IS NULL OR day >= %(start)s) AND (%(end)s::date IS NULL OR day <= %(end)s) ORDER BY day")
SQL_ROLE_CHECK = ("SELECT r.rolsuper FROM pg_roles r WHERE r.rolname = current_user")
# the market ledger (sync connection): one statement per atomic decision
SQL_LEDGER_LOCK = "SELECT pg_advisory_xact_lock(hashtext('finance.market_call'))"
SQL_LEDGER_MONTH = ("SELECT coalesce(sum(n), 0) AS n FROM finance.market_call WHERE provider = %(p)s AND "
                    "day >= date_trunc('month', %(day)s::date)::date AND day < (date_trunc('month', %(day)s::date) + interval '1 month')::date")
SQL_LEDGER_RESERVE = (
    "INSERT INTO finance.market_call (provider, day, n) SELECT %(p)s, %(day)s::date, 1 WHERE "
    "coalesce((SELECT n FROM finance.market_call WHERE provider = %(p)s AND day = %(day)s::date), 0) < %(cap)s AND "
    "(%(monthly)s::int IS NULL OR (SELECT coalesce(sum(n), 0) FROM finance.market_call WHERE provider = %(p)s AND "
    "day >= date_trunc('month', %(day)s::date)::date AND day < (date_trunc('month', %(day)s::date) + interval '1 month')::date) "
    "< %(monthly)s) ON CONFLICT (provider, day) DO UPDATE SET n = finance.market_call.n + 1 RETURNING n")
SQL_LEDGER_ADJUST = ("INSERT INTO finance.market_call (provider, day, n) VALUES (%(p)s, %(day)s, greatest(0, %(delta)s)) "
                     "ON CONFLICT (provider, day) DO UPDATE SET n = greatest(0, finance.market_call.n + %(delta)s)")
SQL_LEDGER_NOTE = ("INSERT INTO finance.market_call_status (provider, day, status, n) VALUES (%(p)s, %(day)s, %(status)s, 1) "
                   "ON CONFLICT (provider, day, status) DO UPDATE SET n = finance.market_call_status.n + 1")
SQL_LEDGER_BLOCKED = "SELECT extract(epoch FROM until) AS until FROM finance.market_block WHERE provider = %(p)s"
SQL_LEDGER_BLOCK = ("INSERT INTO finance.market_block (provider, until, reason) VALUES (%(p)s, to_timestamp(%(until)s), %(reason)s) "
                    "ON CONFLICT (provider) DO UPDATE SET until = EXCLUDED.until, reason = EXCLUDED.reason")
SQL_LEDGER_CLEAR = "DELETE FROM finance.market_block WHERE provider = %(p)s"
SQL_LEDGER_COUNT = "SELECT coalesce(sum(n), 0) AS n FROM finance.market_call WHERE provider = %(p)s AND day = %(day)s"

_MATCH_COLS = ("id, person, account_id, sell_root, lot_root, lot_opened_on, units, sale_day, state, decided_by, "
               "created_at::text AS created_at, decided_at::text AS decided_at")
SQL_MATCH_LOCK = "SELECT pg_advisory_xact_lock(hashtextextended(%(key)s, 0)) /* finance.sale_lot_match */"
SQL_MATCH_LIST = ("SELECT " + _MATCH_COLS + " FROM finance.sale_lot_match WHERE person = %(person)s AND (%(account_id)s::text IS NULL "
                  "OR account_id = %(account_id)s) AND (%(states)s::text[] IS NULL OR state = ANY(%(states)s)) ORDER BY id")
# the two caps are part of the statement: under the advisory locks taken just before it, two matches cannot both pass; no row back = refused
SQL_MATCH_PUT = (
    "INSERT INTO finance.sale_lot_match (person, account_id, sell_root, lot_root, lot_opened_on, units, sale_day, state, decided_by) "
    "SELECT %(person)s, %(account_id)s, %(sell_root)s, %(lot_root)s, %(lot_opened_on)s, %(units)s, %(sale_day)s, 'confirmed', 'person' "
    "WHERE EXISTS (SELECT 1 FROM finance.portfolio_account WHERE account_id = %(account_id)s AND person = %(person)s) "
    "AND (SELECT coalesce(sum(units), 0) FROM finance.sale_lot_match WHERE person = %(person)s AND sell_root = %(sell_root)s "
    "AND state = 'confirmed' AND NOT (lot_root = %(lot_root)s AND lot_opened_on = %(lot_opened_on)s)) + %(units)s <= %(sale_units)s "
    "AND (SELECT coalesce(sum(units), 0) FROM finance.sale_lot_match WHERE person = %(person)s AND lot_root = %(lot_root)s "
    "AND lot_opened_on = %(lot_opened_on)s AND state = 'confirmed' AND sell_root <> %(sell_root)s) + %(units)s <= %(lot_units)s "
    "ON CONFLICT (person, sell_root, lot_root, lot_opened_on) DO UPDATE SET units = EXCLUDED.units, sale_day = EXCLUDED.sale_day, "
    "account_id = EXCLUDED.account_id, state = 'confirmed', decided_by = 'person', decided_at = now() RETURNING " + _MATCH_COLS)
SQL_MATCH_UNDO = ("UPDATE finance.sale_lot_match SET state = 'undone', decided_at = now() WHERE person = %(person)s AND id = %(id)s "
                  "RETURNING " + _MATCH_COLS)

STATEMENTS = (SQL_MATCH_LOCK, SQL_MATCH_LIST, SQL_MATCH_PUT, SQL_MATCH_UNDO, SQL_SAVE_ACCOUNT, SQL_ACCOUNT, SQL_MARK_DIRTY, SQL_CLEAR_DIRTY, SQL_SAVE_INSTRUMENT, SQL_INSTRUMENTS,
              SQL_ADD_ALIAS, SQL_FIND_ALIAS, SQL_ALIASES, SQL_SAVE_UNRESOLVED, SQL_UNRESOLVED, SQL_CLEAR_UNRESOLVED,
              SQL_ADD_ACTIVITY, SQL_ACTIVITIES, SQL_ACTIVITY, SQL_VOID, SQL_UNVOID, SQL_ADD_SPLIT, SQL_SPLITS, SQL_PUT_PRICE, SQL_PRICES,
              SQL_PRICE_BEFORE, SQL_PUT_FX, SQL_FX, SQL_ADD_COVERAGE, SQL_COVERAGE, SQL_LISTING_HOLDERS, SQL_PRICE_ANY, SQL_COVERAGE_ANY,
              SQL_MOVE_PRICES, SQL_MOVE_COVERAGE, SQL_MOVE_ALIAS, SQL_DROP_ALIAS, SQL_SETTINGS, SQL_CLEAR_SETTINGS,
              SQL_PUT_SETTING, SQL_DEL_LOTS, SQL_DEL_DISPOSALS, SQL_DEL_POSITIONS, SQL_DEL_SNAPSHOTS, SQL_PUT_LOT, SQL_LOTS,
              SQL_PUT_DISPOSAL, SQL_DISPOSALS, SQL_PUT_POSITION, SQL_POSITIONS, SQL_PUT_SNAPSHOT, SQL_SNAPSHOTS, SQL_ROLE_CHECK)
LEDGER_STATEMENTS = (SQL_LEDGER_LOCK, SQL_LEDGER_MONTH, SQL_LEDGER_RESERVE, SQL_LEDGER_ADJUST, SQL_LEDGER_NOTE,
                     SQL_LEDGER_BLOCKED, SQL_LEDGER_BLOCK, SQL_LEDGER_CLEAR, SQL_LEDGER_COUNT)


class PgPortfolioStore(PortfolioStore):
    """Postgres through `PgStore`'s connection (the OWNER role of the `finance` schema). Verified only against a fake driver in
    the tests (this repository's CI has no database): see SPEC 942 slice P3 status."""

    def __init__(self, dsn: str):
        self._pg = PgStore(dsn)
        self._checked = False

    async def _batch(self, steps: Sequence[Tuple[str, Any]]) -> List[Tuple[List[Dict[str, Any]], int]]:
        """Vetted statements in ONE transaction. Each step is (statement, params or list of params); the answer holds, per
        step, the fetched rows (of the last execution) and the summed rowcount."""
        for sql, _ in steps:
            if sql not in STATEMENTS:
                raise PortfolioError("statement not allowed")
        conn = await self._pg._connect()
        try:
            out: List[Tuple[List[Dict[str, Any]], int]] = []
            async with conn.cursor() as cur:
                if not self._checked:
                    await cur.execute(SQL_ROLE_CHECK)
                    row = await cur.fetchone() or {}
                    if row.get("rolsuper"):
                        raise PortfolioError("the native store role is a superuser: refused (sql/finance-native-role.sql)")
                    self._checked = True
                for sql, params in steps:
                    many = params if isinstance(params, list) else [params]
                    rows: List[Dict[str, Any]] = []
                    n = 0
                    for p in many:
                        await cur.execute(sql, p)
                        rc = getattr(cur, "rowcount", 0)
                        n += rc if isinstance(rc, int) and rc > 0 else 0
                        if sql.lstrip().upper().startswith(("SELECT", "WITH")) or " RETURNING " in sql:
                            rows = list(await cur.fetchall())
                    out.append((rows, n))
            await conn.commit()
            return out
        except StoreError:
            await conn.rollback()
            raise
        except Exception as e:  # noqa: BLE001 - never echo the DSN or a row
            await conn.rollback()
            raise PortfolioError(f"portfolio store query failed ({type(e).__name__})") from None
        finally:
            await conn.close()

    async def _q(self, sql: str, params: Any) -> List[Dict[str, Any]]:
        return (await self._batch([(sql, params)]))[0][0]

    async def ensure_schema(self) -> None:
        conn = await self._pg._connect()
        try:
            async with conn.cursor() as cur:
                await cur.execute(SCHEMA_PORTFOLIO_FILE.read_text(encoding="utf-8"))
                await cur.execute(SCHEMA_SCALE_FILE.read_text(encoding="utf-8"))          # additive column of existing installs
                await cur.execute(SCHEMA_CLASS_FILE.read_text(encoding="utf-8"))          # additive column: who chose kind / asset_class
                await cur.execute(SCHEMA_MATCH_FILE.read_text(encoding="utf-8"))          # additive table: the manual lot matches of a sale
            await conn.commit()
        except Exception as e:  # noqa: BLE001
            await conn.rollback()
            raise PortfolioError(f"could not create the portfolio schema ({type(e).__name__})") from None
        finally:
            await conn.close()

    # accounts
    async def save_account(self, a: PortfolioAccount) -> None:
        rows = await self._q(SQL_SAVE_ACCOUNT, {
            "account_id": a.account_id, "person": a.person, "base_currency": a.base_currency.upper(),
            "cost_basis_method": a.cost_basis_method.value, "tracking": a.tracking, "cash_managed": a.cash_managed,
            "tax_wrapper": a.tax_wrapper, "opened_on": a.opened_on})
        if not rows:
            raise PortfolioError("unknown account")

    @staticmethod
    def _acct(r: Mapping[str, Any]) -> PortfolioAccount:
        return PortfolioAccount(r["account_id"], r["person"], str(r["base_currency"]).strip(), CostMethod(r["cost_basis_method"]),
                                r["tracking"], bool(r["cash_managed"]), r["tax_wrapper"], r["opened_on"], r["dirty_from"])

    async def account(self, person: str, account_id: str) -> Optional[PortfolioAccount]:
        rows = await self._q(SQL_ACCOUNT, {"person": person, "account_id": account_id})
        return self._acct(rows[0]) if rows else None

    async def accounts(self, person: str) -> List[PortfolioAccount]:
        return [self._acct(r) for r in await self._q(SQL_ACCOUNT, {"person": person, "account_id": None})]

    async def mark_dirty(self, person: str, account_id: str, from_day: Optional[date]) -> None:
        rows = await self._q(SQL_MARK_DIRTY, {"person": person, "account_id": account_id, "day": from_day or date.min})
        if not rows:
            raise PortfolioError("unknown account")

    async def clear_dirty(self, person: str, account_id: str) -> None:
        await self._q(SQL_CLEAR_DIRTY, {"person": person, "account_id": account_id})

    # instruments
    async def save_instrument(self, i: Instrument) -> None:
        rows = await self._q(SQL_SAVE_INSTRUMENT, instrument_row(i))
        if not rows:
            raise PortfolioError("unknown instrument")

    async def instrument(self, person: str, instrument_id: str) -> Optional[Instrument]:
        rows = await self._q(SQL_INSTRUMENTS, {"person": person, "id": instrument_id})
        return row_instrument(rows[0]) if rows else None

    async def instruments(self, person: str) -> List[Instrument]:
        return [row_instrument(r) for r in await self._q(SQL_INSTRUMENTS, {"person": person, "id": None})]

    async def add_alias(self, person, instrument_id, scheme, value, exchange_mic="") -> None:
        p = {"person": person, "instrument_id": instrument_id, "scheme": scheme, "value": value, "exchange_mic": exchange_mic.upper()}
        if await self.instrument(person, instrument_id) is None:
            raise PortfolioError("unknown instrument")
        cur = await self.find_alias(person, scheme, value, exchange_mic)
        if cur not in (None, instrument_id):
            raise PortfolioError("this identifier already names another instrument")
        await self._q(SQL_ADD_ALIAS, p)

    async def find_alias(self, person, scheme, value, exchange_mic="") -> Optional[str]:
        rows = await self._q(SQL_FIND_ALIAS, {"person": person, "scheme": scheme, "value": value, "exchange_mic": exchange_mic.upper()})
        return rows[0]["instrument_id"] if rows else None

    async def aliases(self, person: str, instrument_id: str) -> List[Tuple[str, str, str]]:
        rows = await self._q(SQL_ALIASES, {"person": person, "instrument_id": instrument_id})
        return [(r["scheme"], r["value"], r["exchange_mic"]) for r in rows]

    async def save_unresolved(self, person, scheme, value, exchange_mic, candidates) -> None:
        await self._q(SQL_SAVE_UNRESOLVED, {"person": person, "scheme": scheme, "value": value, "exchange_mic": exchange_mic.upper(),
                                            "candidates": json.dumps([dict(c) for c in candidates], sort_keys=True)})

    async def unresolved(self, person: str) -> List[Dict[str, Any]]:
        out = []
        for r in await self._q(SQL_UNRESOLVED, {"person": person}):
            c = r["candidates"]
            out.append({"scheme": r["scheme"], "value": r["value"], "exchange_mic": r["exchange_mic"],
                        "candidates": json.loads(c) if isinstance(c, str) else list(c or [])})
        return out

    async def clear_unresolved(self, person: str, scheme: str, value: str, exchange_mic: str = "") -> None:
        await self._q(SQL_CLEAR_UNRESOLVED, {"person": person, "scheme": scheme, "value": value, "exchange_mic": exchange_mic.upper()})

    # activities
    async def add_activities(self, person, account_id, rows, created_by="") -> Tuple[int, int]:
        if not rows:
            return 0, 0
        if await self.account(person, account_id) is None:
            raise PortfolioError("unknown account")
        steps: List[Dict[str, Any]] = []
        for a in rows:
            if not a.fingerprint:
                raise PortfolioError("an activity without fingerprint")
            if a.account_id != account_id:
                raise PortfolioError("an activity for another account")
            steps.append(activity_row(a, person, created_by))
        (_, new), = await self._batch([(SQL_ADD_ACTIVITY, steps)])
        if new:
            await self.mark_dirty(person, account_id, min(a.day for a in rows))
        return new, len(rows) - new

    async def activities(self, person, account_ids=None, until=None) -> List[Activity]:
        rows = await self._q(SQL_ACTIVITIES, {"person": person, "accounts": None if account_ids is None else list(account_ids),
                                              "until": until})
        return [row_activity(r) for r in rows]

    async def activity(self, person: str, activity_id: str) -> Optional[Activity]:
        rows = await self._q(SQL_ACTIVITY, {"person": person, "id": activity_id})
        return row_activity(rows[0]) if rows else None

    async def supersede(self, person: str, old_id: str, new: Activity, created_by: str = "") -> None:
        old = await self.activity(person, old_id)
        if old is None:
            raise PortfolioError("unknown activity")
        if new.account_id != old.account_id:
            raise PortfolioError("a correction stays in the account of the row it replaces")
        _refuse_second_successor(old_id, await self.activities(person, [old.account_id]))
        n, _ = await self.add_activities(person, old.account_id, [replace(new, supersedes=old_id)], created_by)
        if n != 1:
            raise PortfolioError("the corrected activity is already present")
        await self.mark_dirty(person, old.account_id, min(old.day, new.day))

    async def void(self, person: str, activity_id: str) -> None:
        rows = await self._q(SQL_VOID, {"person": person, "id": activity_id})
        if not rows:
            raise PortfolioError("unknown activity")
        await self.mark_dirty(person, rows[0]["account_id"], rows[0]["day"])

    async def unvoid(self, person: str, activity_id: str) -> None:
        rows = await self._q(SQL_UNVOID, {"person": person, "id": activity_id})
        if not rows:                                   # unknown, somebody else's, or not voided: the same answer
            raise PortfolioError("unknown activity")
        await self.mark_dirty(person, rows[0]["account_id"], rows[0]["day"])

    # splits
    async def add_split(self, person: str, s: SplitEvent) -> None:
        await self._q(SQL_ADD_SPLIT, {"person": person, "instrument_id": s.instrument, "day": s.day, "ratio": q8(s.ratio),
                                      "source": s.source})

    async def split_events(self, person: str, instruments=None) -> List[SplitEvent]:
        rows = await self._q(SQL_SPLITS, {"person": person, "instruments": None if instruments is None else list(instruments)})
        return [SplitEvent(r["instrument_id"], r["day"], _d(r["ratio"]), r["source"]) for r in rows]

    # prices
    async def put_prices(self, rows: Sequence[StoredPrice]) -> int:
        if not rows:
            return 0
        recs = []
        for p in rows:
            r = price_row(p)
            if not r["person"] and p.point.kind == PriceKind.MANUAL:
                raise PortfolioError("a manual quote needs its owner")
            recs.append(r)
        await self._batch([(SQL_PUT_PRICE, recs)])
        return len(recs)

    async def prices(self, listing: str, start: date, end: date, person: str = "") -> List[StoredPrice]:
        return [row_price(r) for r in await self._q(SQL_PRICES, {"listing": listing, "start": start, "end": end, "person": person})]

    async def last_price_before(self, listing: str, day: date, person: str = "") -> Optional[StoredPrice]:
        rows = await self._q(SQL_PRICE_BEFORE, {"listing": listing, "day": day, "person": person})
        return row_price(rows[0]) if rows else None

    async def put_fx(self, rows: Sequence[StoredFx]) -> int:
        if not rows:
            return 0
        recs = [{"person": f.person, "base": f.point.base, "quote": f.point.quote, "day": f.point.day, "rate": q12(f.point.rate),
                 "source": f.point.source or "unknown", "fetched_at": f.fetched_at} for f in rows]
        await self._batch([(SQL_PUT_FX, recs)])
        return len(recs)

    async def fx(self, base: str, quote: str, start: date, end: date, person: str = "") -> List[StoredFx]:
        rows = await self._q(SQL_FX, {"base": base, "quote": quote, "start": start, "end": end, "person": person})
        return [StoredFx(FxPoint(r["base"].strip(), r["quote"].strip(), r["day"], _d(r["rate"]), r["source"]), r["fetched_at"], r["person"])
                for r in rows]

    async def add_coverage(self, row: CoverageRow) -> None:
        await self._q(SQL_ADD_COVERAGE, {"key": row.key, "from_day": row.from_day, "to_day": row.to_day, "source": row.source,
                                         "status": row.status, "checked_at": row.checked_at or utcnow()})

    async def coverage(self, key: str) -> List[CoverageRow]:
        return [CoverageRow(r["key"], r["from_day"], r["to_day"], r["source"], r["status"], r["checked_at"])
                for r in await self._q(SQL_COVERAGE, {"key": key})]

    async def move_listing(self, person: str, instrument_id: str, new: Instrument) -> Dict[str, int]:
        old = await self.instrument(person, instrument_id)
        if old is None or new.id != instrument_id or new.person != person:
            raise PortfolioError("unknown instrument")
        if old.listing == new.listing:
            return {"prices": 0, "coverage": 0, "aliases": 0}
        for key in (old.listing, new.listing):
            if await self._q(SQL_LISTING_HOLDERS, {"listing": key, "id": instrument_id}):
                raise PortfolioError("another instrument holds one of the two listings")
        if await self._q(SQL_PRICE_ANY, {"listing": new.listing, "person": person}) or await self._q(SQL_COVERAGE_ANY, {"key": new.listing}):
            raise PortfolioError("the target listing already has prices or coverage")
        om, nm = old.exchange_mic.upper(), new.exchange_mic.upper()
        out = await self._batch([
            (SQL_MOVE_PRICES, {"new": new.listing, "old": old.listing, "person": person}),
            (SQL_MOVE_COVERAGE, {"new": new.listing, "old": old.listing}),
            (SQL_MOVE_ALIAS, {"new_mic": nm, "old_mic": om, "person": person, "id": instrument_id}),
            (SQL_DROP_ALIAS, {"old_mic": om, "person": person, "id": instrument_id}),
            (SQL_SAVE_INSTRUMENT, instrument_row(new))])
        if not out[4][0]:
            raise PortfolioError("unknown instrument")
        return {"prices": len(out[0][0]), "coverage": len(out[1][0]), "aliases": len(out[2][0])}

    async def market_settings(self) -> MarketSettings:
        return MarketSettings.from_rows([(r["scope"], r["key"], r["value"]) for r in await self._q(SQL_SETTINGS, {})])

    async def save_market_settings(self, s: MarketSettings) -> None:
        steps: List[Tuple[str, Any]] = [(SQL_CLEAR_SETTINGS, {})]
        rows = [{"scope": a, "key": b, "value": c} for a, b, c in s.to_rows()]
        if rows:
            steps.append((SQL_PUT_SETTING, rows))
        await self._batch(steps)

    # derived
    async def replace_derived(self, person, account_id, d, from_day=None) -> None:
        if await self.account(person, account_id) is None:
            raise PortfolioError("unknown account")
        steps: List[Tuple[str, Any]] = [(SQL_DEL_LOTS, {"account_id": account_id}), (SQL_DEL_DISPOSALS, {"account_id": account_id}),
                                        (SQL_DEL_POSITIONS, {"account_id": account_id, "from_day": from_day}),
                                        (SQL_DEL_SNAPSHOTS, {"account_id": account_id, "from_day": from_day})]
        for sql, rows in ((SQL_PUT_LOT, [lot_row(account_id, l) for l in d.lots]),
                          (SQL_PUT_DISPOSAL, [disposal_row(x) for x in d.disposals]),
                          (SQL_PUT_POSITION, [position_row(p) for p in d.positions if from_day is None or p.day >= from_day]),
                          (SQL_PUT_SNAPSHOT, [snapshot_row(s) for s in d.snapshots if from_day is None or s.day >= from_day])):
            if rows:
                steps.append((sql, rows))
        await self._batch(steps)

    async def lots(self, person, account_id, open_only=True) -> List[Lot]:
        if await self.account(person, account_id) is None:
            return []
        return [row_lot(r) for r in await self._q(SQL_LOTS, {"account_id": account_id, "open_only": open_only})]

    async def disposals(self, person, account_id) -> List[Disposal]:
        if await self.account(person, account_id) is None:
            return []
        return [row_disposal(r) for r in await self._q(SQL_DISPOSALS, {"account_id": account_id})]

    async def positions(self, person, account_id, start=None, end=None) -> List[PositionDay]:
        if await self.account(person, account_id) is None:
            return []
        return [row_position(r) for r in await self._q(SQL_POSITIONS, {"account_id": account_id, "start": start, "end": end})]

    async def snapshots(self, person, account_id, start=None, end=None) -> List[SnapshotDay]:
        if await self.account(person, account_id) is None:
            return []
        return [row_snapshot(r) for r in await self._q(SQL_SNAPSHOTS, {"account_id": account_id, "start": start, "end": end})]

    async def drop_derived(self, person: str, account_id: str) -> None:
        if await self.account(person, account_id) is None:
            raise PortfolioError("unknown account")
        await self._batch([(SQL_DEL_LOTS, {"account_id": account_id}), (SQL_DEL_DISPOSALS, {"account_id": account_id}),
                           (SQL_DEL_POSITIONS, {"account_id": account_id, "from_day": None}),
                           (SQL_DEL_SNAPSHOTS, {"account_id": account_id, "from_day": None})])
        await self.mark_dirty(person, account_id, None)

    @staticmethod
    def _match_row(r: Mapping[str, Any]) -> LotMatch:
        return LotMatch(int(r["id"]), r["person"], r["account_id"], r["sell_root"], r["lot_root"], r["lot_opened_on"], _d(r["units"]),
                        r["sale_day"], r["state"], r["decided_by"], r["created_at"], r["decided_at"])

    async def lot_matches(self, person, account_id=None, states=None) -> List[LotMatch]:
        rows = await self._q(SQL_MATCH_LIST, {"person": person, "account_id": account_id, "states": list(states) if states else None})
        return [self._match_row(r) for r in rows]

    async def match_lot(self, person, m, sale_units, lot_units) -> LotMatch:
        """One transaction: lock the sale and the lot (always in the same order), then one statement that checks both caps and writes."""
        keys = sorted((f"match-sale|{person}|{m.sell_root}", f"match-lot|{person}|{m.lot_root}|{m.lot_opened_on.isoformat()}"))
        params = {"person": person, "account_id": m.account_id, "sell_root": m.sell_root, "lot_root": m.lot_root, "lot_opened_on": m.lot_opened_on,
                  "units": m.units, "sale_day": m.sale_day, "sale_units": sale_units, "lot_units": lot_units}
        out = await self._batch([(SQL_MATCH_LOCK, {"key": keys[0]}), (SQL_MATCH_LOCK, {"key": keys[1]}), (SQL_MATCH_PUT, params)])
        rows = out[-1][0]
        if not rows:
            if await self.account(person, m.account_id) is None:
                raise PortfolioError("unknown account")
            raise OverMatched("a match would relieve more units than the sale has or than the purchase opened with")
        await self.mark_dirty(person, m.account_id, m.sale_day)
        return self._match_row(rows[0])

    async def undo_match(self, person, match_id) -> Optional[LotMatch]:
        rows = await self._q(SQL_MATCH_UNDO, {"person": person, "id": match_id})
        if not rows:
            return None
        m = self._match_row(rows[0])
        await self.mark_dirty(person, m.account_id, m.sale_day)
        return m


# ── the market ledger over Postgres (sync, fail closed) ──────────────────────

class PgMarketLedger:
    """`MarketLedger` (market/budget.py) on `finance.market_call` & co. Synchronous, because the registry calls its ledger
    inline. ANY database problem is `LedgerUnavailable`, so the registry makes no call. `connect` is injectable (tests)."""

    def __init__(self, dsn: str, connect: Optional[Callable[[], Any]] = None):
        self.dsn = dsn
        self._connect_fn = connect

    def _connect(self):
        if self._connect_fn is not None:
            return self._connect_fn()
        if not self.dsn:
            raise LedgerUnavailable("market ledger: no database configured")
        try:
            import psycopg
            from psycopg.rows import dict_row
            return psycopg.connect(self.dsn, options=CONN_OPTIONS, connect_timeout=8, row_factory=dict_row)
        except Exception as e:  # noqa: BLE001 - never echo the DSN
            raise LedgerUnavailable(f"market ledger cannot be opened ({type(e).__name__})") from None

    def _run(self, steps: Sequence[Tuple[str, Dict[str, Any]]]) -> List[List[Dict[str, Any]]]:
        for sql, _ in steps:
            if sql not in LEDGER_STATEMENTS:
                raise LedgerUnavailable("statement not allowed")
        try:
            conn = self._connect()
        except LedgerUnavailable:
            raise
        except Exception as e:  # noqa: BLE001
            raise LedgerUnavailable(f"market ledger cannot be opened ({type(e).__name__})") from None
        try:
            out: List[List[Dict[str, Any]]] = []
            with conn.cursor() as cur:
                for sql, params in steps:
                    cur.execute(sql, params)
                    out.append(list(cur.fetchall()) if sql.lstrip().upper().startswith("SELECT") or " RETURNING " in sql else [])
            conn.commit()
            return out
        except Exception as e:  # noqa: BLE001 - never echo a row
            try:
                conn.rollback()
            except Exception:  # noqa: BLE001
                pass
            raise LedgerUnavailable(f"market ledger unavailable ({type(e).__name__})") from None
        finally:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass

    def count(self, provider: str, day: str) -> int:
        rows = self._run([(SQL_LEDGER_COUNT, {"p": provider, "day": day})])[0]
        return int(rows[0]["n"]) if rows else 0

    def month_count(self, provider: str, month: str) -> int:
        rows = self._run([(SQL_LEDGER_MONTH, {"p": provider, "day": month + "-01"})])[0]
        return int(rows[0]["n"]) if rows else 0

    def reserve(self, provider: str, day: str, cap: int, monthly: Optional[int] = None) -> bool:
        """+1 on (provider, day) if the day (and the month, when capped) still has room. Atomic: the lock, the month check and
        the guarded upsert run in ONE transaction, so two workers can never both take the last slot."""
        if cap <= 0:
            return False
        p = {"p": provider, "day": day, "cap": cap, "monthly": monthly}
        return bool(self._run([(SQL_LEDGER_LOCK, {}), (SQL_LEDGER_RESERVE, p)])[1])

    def adjust(self, provider: str, day: str, delta: int) -> None:
        self._run([(SQL_LEDGER_ADJUST, {"p": provider, "day": day, "delta": int(delta)})])

    def note(self, provider: str, day: str, status: str) -> None:
        self._run([(SQL_LEDGER_NOTE, {"p": provider, "day": day, "status": status[:40]})])

    def blocked_until(self, provider: str) -> Optional[float]:
        rows = self._run([(SQL_LEDGER_BLOCKED, {"p": provider})])[0]
        return float(rows[0]["until"]) if rows else None

    def block(self, provider: str, until: float, reason: str) -> None:
        self._run([(SQL_LEDGER_BLOCK, {"p": provider, "until": float(until), "reason": reason[:40]})])

    def clear_block(self, provider: str) -> None:
        self._run([(SQL_LEDGER_CLEAR, {"p": provider})])

    def ensure_schema(self) -> None:
        try:
            conn = self._connect()
            with conn.cursor() as cur:
                cur.execute(SCHEMA_PORTFOLIO_FILE.read_text(encoding="utf-8"))
            conn.commit()
            conn.close()
        except LedgerUnavailable:
            raise
        except Exception as e:  # noqa: BLE001
            raise LedgerUnavailable(f"market ledger schema failed ({type(e).__name__})") from None


__all__ = ["Instrument", "PortfolioAccount", "StoredPrice", "StoredFx", "CoverageRow", "SplitEvent", "DerivedAccount",
           "PortfolioStore", "MemoryPortfolioStore", "PgPortfolioStore", "PgMarketLedger", "PortfolioError", "listing_key",
           "portfolio_enabled", "merge_coverage", "SCHEMA_PORTFOLIO_FILE", "ROLLBACK_PORTFOLIO_FILE", "STATEMENTS",
           "LEDGER_STATEMENTS"]
