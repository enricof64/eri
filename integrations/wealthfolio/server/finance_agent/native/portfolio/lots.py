# SPDX-License-Identifier: MPL-2.0
"""Activities -> lots, positions, cash, realised P&L, income, fees (SPEC 942.3.3, 942.4). PURE: no I/O, no clock.

One `Ledger` replays the effective activities of any number of accounts in a total, deterministic order and keeps, per
account: cash by currency, open and closed lots, a moving-average pool kept ALONGSIDE the lots (second realised figure,
942.16 decision 1), disposals, income, fee/tax records, external flow events and a state after every active day.

Rules written once (each has a test):
- Order within a day (fixed, 942.3.3): transfers in, deposits (and credits, adjustments, conversions), buys, splits,
  sells, dividends and interest, transfers out, withdrawals, standalone fees and taxes; then `seq`, then `id`.
  Internal transfer pairs are the one deliberate deviation: both legs run at the transfer-out slot, the out leg first,
  so the lots exist when the in leg needs to receive them.
- A BUY costs `amount` (fee included; fee is capitalised); a SELL yields `amount` (net of fee and tax). Never twice.
- A split multiplies the quantity of every lot opened BEFORE the split day and divides its unit cost; total cost is
  unchanged. A buy dated on the split day itself is read as already in post-split units (see the open question in the
  PR: 942.3.3 orders buys before splits, 942.4 says splits apply to "lots that exist before that day's other
  activities"; this reading satisfies both and is what a broker statement means).
- `average`: one pool per position and side, re-averaged lazily (merged before every relief and at the end of a day, so a
  same-day buy stays out of a same-day split). The other methods pick lots: fifo oldest, lifo newest, hifo highest unit
  cost (ties: oldest). The method decides only WHICH lots are relieved, never units, cash or prices.
- Realised P&L in base converts proceeds at the disposal-day rate and cost at the acquisition rate (942.4).
- A transfer out realises nothing; an internal pair carries lots with cost and acquisition date; an external transfer
  in opens a lot at the declared cost, else at the quote of the day, else at cost 0 and an issue.
- A sale beyond the held quantity is refused (`finance.portfolio_oversold`, no effect at all) unless `subtype="short"`.
Money is Decimal (28 significant digits): partial reliefs split by proportion and the last piece takes the remainder, so
cost relieved plus cost remaining equals cost before to far below a cent (laws tested to 1e-15).
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from . import valuation as _val
from .types import (ADJ_CASH, ADJ_CLOSE_LOT, ADJ_OPEN_LOT, ADJ_REDUCE_COST, CREDIT_BONUS, DUST, ONE, SHORT, ZERO,
                    Activity, ActivityType, CostMethod, Disposal, DisposalKind, Flow, FxSource, Lot, PriceSource, Side)

T = ActivityType
Q8 = Decimal("1e-8")

# fixed order inside a day (942.3.3)
_RANK = {T.TRANSFER_IN: 0, T.DEPOSIT: 1, T.CREDIT: 1, T.ADJUSTMENT: 1, T.CONVERSION: 1, T.BUY: 2, T.SPLIT: 3, T.SELL: 4,
         T.DIVIDEND: 5, T.INTEREST: 5, T.TRANSFER_OUT: 6, T.WITHDRAWAL: 7, T.FEE: 8, T.TAX: 8}

OVERSOLD = "finance.portfolio_oversold"
BAD_ACTIVITY = "finance.portfolio_bad_activity"
BAD_SUBTYPE = "finance.portfolio_subtype"
CURRENCY_MIXED = "finance.portfolio_currency_mixed"
PAIR_MISSING = "finance.portfolio_pair_missing"
PAIR_MISMATCH = "finance.portfolio_pair_mismatch"
NO_QUOTE = "finance.portfolio_transfer_no_quote"
FX_MISSING = "finance.portfolio_fx_missing"
DUST_COST = "finance.portfolio_dust_cost"
PAIR_UNPAIRED = "finance.portfolio_pair_unpaired"
MATCH_UNUSABLE = "finance.portfolio_match_unusable"


def sort_key(a: Activity) -> Tuple:
    internal = a.flow == Flow.INTERNAL and a.pair_id is not None and a.type in (T.TRANSFER_IN, T.TRANSFER_OUT) \
        and a.instrument is not None
    if internal:
        return (a.day, _RANK[T.TRANSFER_OUT], 0 if a.type == T.TRANSFER_OUT else 1, a.seq, a.id)
    return (a.day, _RANK[a.type], 0, a.seq, a.id)


def root_map(acts: Iterable[Activity]) -> Dict[str, str]:
    """Id of every row -> the first row of its correction chain (the id the person first knew). Reads ALL rows, voided and superseded ones too."""
    rows = list(acts)
    by_id = {a.id: a for a in rows}
    out: Dict[str, str] = {}
    for a in rows:
        cur, seen = a.id, set()
        while cur in by_id and by_id[cur].supersedes and by_id[cur].supersedes in by_id and cur not in seen:
            seen.add(cur)
            cur = by_id[cur].supersedes
        out[a.id] = cur
    return out


def effective(acts: Iterable[Activity]) -> List[Activity]:
    """Drop voided rows and rows replaced by a `supersedes` pointer (942.3.3). Order-preserving."""
    rows = list(acts)
    replaced = {a.supersedes for a in rows if a.supersedes and not a.voided}
    return [a for a in rows if not a.voided and a.id not in replaced]


@dataclass(frozen=True)
class EngineConfig:
    base_currency: str = "EUR"
    cost_method: CostMethod = CostMethod.FIFO
    account_methods: Mapping[str, CostMethod] = field(default_factory=dict)
    fx: Optional[FxSource] = None
    prices: Optional[PriceSource] = None    # only for an external transfer in without a declared cost
    # Manual lot matching of a SELL (docs/dev/eri-finance-settings.md 3.2.1): {root id of the sell: ((root id of the buy, units, day the lot opened), ...)}.
    # Facts the person confirmed, read by the replay; EMPTY by default, and then every output is byte-identical to a replay without the feature.
    lot_matches: Mapping[str, Tuple[Tuple[str, Decimal, date], ...]] = field(default_factory=dict)
    roots: Mapping[str, str] = field(default_factory=dict)   # activity id -> first row of its correction chain (filled by `replay`)

    def method(self, account_id: str) -> CostMethod:
        return self.account_methods.get(account_id, self.cost_method)


@dataclass(frozen=True)
class Issue:
    code: str
    activity_id: str
    account_id: str
    day: date
    detail: str = ""


@dataclass(frozen=True)
class IncomeRecord:
    activity_id: str
    account_id: str
    day: date
    instrument: Optional[str]
    kind: str                       # dividend | interest | credit
    net: Decimal
    tax: Decimal
    gross: Decimal                  # net + withholding
    currency: str
    net_base: Optional[Decimal]
    tax_base: Optional[Decimal]
    gross_base: Optional[Decimal]


@dataclass(frozen=True)
class CostRecord:
    activity_id: str
    account_id: str
    day: date
    kind: str                       # fee | tax
    amount: Decimal
    currency: str
    amount_base: Optional[Decimal]
    inline: bool
    instrument: Optional[str] = None


@dataclass(frozen=True)
class FlowEvent:
    """An EXTERNAL flow (942.6): deposit, withdrawal, external transfer, bonus credit, cash/lot adjustment.
    `amount` is signed (+ in), local currency; for an in-kind flow it is the cost hint and `quantity` is signed."""
    activity_id: str
    account_id: str
    day: date
    kind: str                       # cash | in_kind
    currency: str
    amount: Decimal
    fx_rate: Optional[Decimal] = None
    instrument: Optional[str] = None
    quantity: Decimal = ZERO


@dataclass(frozen=True)
class ConversionLeg:
    pair_id: str
    account_id: str
    day: date
    currency: str
    amount: Decimal                 # signed
    fx_rate: Optional[Decimal] = None


@dataclass(frozen=True)
class PosState:
    instrument: str
    currency: str
    quantity: Decimal               # signed: negative for a short
    cost_total: Decimal
    cost_total_base: Optional[Decimal]
    lots: int


@dataclass(frozen=True)
class DayState:
    day: date
    positions: Mapping[str, PosState]
    cash: Mapping[str, Decimal]


def _opt_add(a: Optional[Decimal], b: Optional[Decimal]) -> Optional[Decimal]:
    return None if a is None or b is None else a + b


def _opt_sub(a: Optional[Decimal], b: Optional[Decimal]) -> Optional[Decimal]:
    return None if a is None or b is None else a - b


def _opt_mul(a: Optional[Decimal], b: Optional[Decimal]) -> Optional[Decimal]:
    return None if a is None or b is None else a * b


def _split_pieces(total: Decimal, weights: Sequence[Decimal]) -> List[Decimal]:
    """`total` shared by proportion; the last piece takes the remainder so the pieces add up EXACTLY."""
    whole = sum(weights, ZERO)
    out: List[Decimal] = []
    given = ZERO
    for i, w in enumerate(weights):
        if i == len(weights) - 1:
            out.append(total - given)
        else:
            p = total * w / whole if whole else ZERO
            out.append(p)
            given += p
    return out


class _Lot:
    __slots__ = ("id", "instrument", "opened_on", "q", "q0", "cost", "base", "fee", "side", "origin", "currency",
                 "fx_open", "order")

    def __init__(self, id, instrument, opened_on, q, cost, base, fee, side, origin, currency, fx_open, order):
        self.id, self.instrument, self.opened_on = id, instrument, opened_on
        self.q = self.q0 = q
        self.cost, self.base, self.fee, self.side = cost, base, fee, side
        self.origin, self.currency, self.fx_open, self.order = origin, currency, fx_open, order

    def unit(self) -> Decimal:
        return self.cost / self.q if self.q else ZERO

    def freeze(self, account_id: str) -> Lot:
        return Lot(self.id, account_id, self.instrument, self.opened_on, self.q, self.q0, self.unit(), self.cost,
                   self.base, self.fee, self.side, self.origin, self.currency, self.fx_open)


class _Pos:
    def __init__(self, instrument: str, currency: str):
        self.instrument, self.currency = instrument, currency
        self.lots: List[_Lot] = []          # open lots, both sides, chronological (opened_on, order)
        self.closed: List[_Lot] = []
        self.alt_q = ZERO                   # moving-average pool of the LONG side (second realised figure)
        self.alt_cost = ZERO
        self.alt_base: Optional[Decimal] = ZERO

    def qty(self, side: Side) -> Decimal:
        return sum((l.q for l in self.lots if l.side == side), ZERO)


class _Acct:
    def __init__(self, account_id: str):
        self.id = account_id
        self.cash: Dict[str, Decimal] = {}
        self.pos: Dict[str, _Pos] = {}
        self.states: List[DayState] = []
        self.state_days: List[date] = []
        self.pos_state: Dict[str, PosState] = {}
        self.dirty: set = set()
        self.touched = False


@dataclass
class _Carried:
    instrument: str
    currency: str
    pieces: List[_Lot] = field(default_factory=list)       # detached lots, cost and date preserved
    alt_q: Decimal = ZERO
    alt_cost: Decimal = ZERO
    alt_base: Optional[Decimal] = ZERO
    activity_id: str = ""
    account_id: str = ""
    day: Optional[date] = None


class Ledger:
    """Stateful replay. `apply` takes activities in non-decreasing `sort_key`; `replay` does it for a whole list."""

    def __init__(self, config: Optional[EngineConfig] = None):
        self.cfg = config or EngineConfig()
        self.accounts: Dict[str, _Acct] = {}
        self.disposals: List[Disposal] = []
        self.income: List[IncomeRecord] = []
        self.costs: List[CostRecord] = []
        self.flows: List[FlowEvent] = []
        self.conversions: List[ConversionLeg] = []
        self.issues: List[Issue] = []
        self._pending: Dict[str, _Carried] = {}
        self._last_key: Optional[Tuple] = None
        self._day: Optional[date] = None
        self._order = 0
        self._ids = 0

    # ── driving ─────────────────────────────────────────────────────────────

    def apply(self, a: Activity) -> None:
        key = sort_key(a)
        if self._last_key is not None and key < self._last_key:
            raise ValueError("activities must be applied in sort_key order (use apply_batch or replay)")
        if self._day is not None and a.day != self._day:
            self._close_day()
        self._day = a.day
        self._last_key = key
        self._dispatch(a)

    def apply_batch(self, acts: Iterable[Activity]) -> None:
        for a in sorted(effective(acts), key=sort_key):
            self.apply(a)

    def result(self) -> "LedgerResult":
        if self._day is not None:
            self._close_day()
        issues = list(self.issues)
        for pid, c in sorted(self._pending.items()):
            issues.append(Issue(PAIR_UNPAIRED, c.activity_id, c.account_id, c.day or date.min, f"pair {pid}"))
        lots: List[Tuple[str, _Lot]] = []
        for acct in self.accounts.values():
            for pos in acct.pos.values():
                if self.cfg.method(acct.id) == CostMethod.AVERAGE:
                    self._normalise(pos)
                lots.extend((acct.id, l) for l in pos.lots + pos.closed)
        lots.sort(key=lambda t: (t[0], t[1].instrument, t[1].opened_on, t[1].order))
        return LedgerResult(self.cfg, tuple(l.freeze(a) for a, l in lots), tuple(self.disposals), tuple(self.income),
                            tuple(self.costs), tuple(self.flows), tuple(self.conversions), tuple(issues),
                            {k: (tuple(v.state_days), tuple(v.states), dict(v.cash)) for k, v in self.accounts.items()})

    # ── helpers ─────────────────────────────────────────────────────────────

    @property
    def base(self) -> str:
        return self.cfg.base_currency

    def _acct(self, a: Activity) -> _Acct:
        ac = self.accounts.get(a.account_id)
        if ac is None:
            ac = self.accounts[a.account_id] = _Acct(a.account_id)
        ac.touched = True
        return ac

    def _issue(self, code: str, a: Activity, detail: str = "") -> None:
        self.issues.append(Issue(code, a.id, a.account_id, a.day, detail))

    def _rate(self, currency: str, given: Optional[Decimal], day: date) -> Optional[Decimal]:
        """Base units per one unit of `currency` on `day`."""
        if not currency or currency == self.base:
            return ONE
        if given is not None:
            return given
        if self.cfg.fx is None:
            return None
        r = _val.fx_rate(self.cfg.fx, currency, self.base, day)
        return None if r is None else r.rate

    def _id(self, prefix: str) -> str:
        self._ids += 1
        return f"{prefix}{self._ids}"

    def _pos(self, ac: _Acct, a: Activity, currency: str) -> Optional[_Pos]:
        pos = ac.pos.get(a.instrument)
        if pos is None:
            pos = ac.pos[a.instrument] = _Pos(a.instrument, currency)
        elif pos.currency != currency and pos.lots:
            self._issue(CURRENCY_MIXED, a, f"{pos.currency} vs {currency}")
            return None
        elif not pos.lots:
            pos.currency = currency
        return pos

    def _cash(self, ac: _Acct, ccy: str, delta: Decimal) -> None:
        ac.cash[ccy] = ac.cash.get(ccy, ZERO) + delta

    def _new_lot(self, pos: _Pos, a: Activity, day: date, q: Decimal, cost: Decimal, base: Optional[Decimal],
                 fee: Decimal, side: Side, fx_open: Optional[Decimal]) -> _Lot:
        self._order += 1
        lot = _Lot(self._id("lot-"), pos.instrument, day, q, cost, base, fee, side, a.id, pos.currency, fx_open,
                   self._order)
        lots = pos.lots
        lots.append(lot)
        if len(lots) > 1 and (lots[-2].opened_on, lots[-2].order) > (lot.opened_on, lot.order):
            lots.sort(key=lambda l: (l.opened_on, l.order))
        if side == Side.LONG:
            pos.alt_q += q
            pos.alt_cost += cost
            pos.alt_base = _opt_add(pos.alt_base, base)
        return lot

    def _record_cost(self, a: Activity, kind: str, amount: Decimal, ccy: str, rate: Optional[Decimal], inline: bool) -> None:
        if amount:
            self.costs.append(CostRecord(a.id, a.account_id, a.day, kind, amount, ccy, _opt_mul(amount, rate), inline,
                                         a.instrument))

    def _flow_cash(self, a: Activity, ccy: str, signed: Decimal, rate: Optional[Decimal]) -> None:
        self.flows.append(FlowEvent(a.id, a.account_id, a.day, "cash", ccy, signed, rate))

    # ── lot relief ──────────────────────────────────────────────────────────

    def _normalise(self, pos: _Pos) -> None:
        """Average method only: merge each side of a position into one pool lot."""
        for side in (Side.LONG, Side.SHORT):
            same = [l for l in pos.lots if l.side == side]
            if len(same) < 2:
                continue
            head = same[0]
            for l in same[1:]:
                head.q += l.q
                head.q0 += l.q0
                head.cost += l.cost
                head.base = _opt_add(head.base, l.base)
                head.fee += l.fee
                head.fx_open = None
                head.opened_on = min(head.opened_on, l.opened_on)
                head.order = min(head.order, l.order)
                pos.lots.remove(l)
                l.q = ZERO
                l.cost = ZERO
                l.base = ZERO if l.base is not None else None
                pos.closed.append(l)
        pos.lots.sort(key=lambda l: (l.opened_on, l.order))

    def _pick(self, pos: _Pos, side: Side, method: CostMethod) -> List[_Lot]:
        lots = [l for l in pos.lots if l.side == side]
        if method == CostMethod.LIFO:
            return lots[::-1]
        if method == CostMethod.HIFO:
            return sorted(lots, key=lambda l: (-l.unit(), l.opened_on, l.order))
        return lots

    def _cut(self, lot: _Lot, need: Decimal) -> Tuple[_Lot, Decimal, Decimal, Optional[Decimal]]:
        """Take up to `need` units out of ONE lot; returns (lot, units, cost, cost_base). The caller retires an emptied lot."""
        take = min(lot.q, need)
        if lot.q - take < DUST:
            take = lot.q
        if take == lot.q:
            cost, base = lot.cost, lot.base
            lot.q = ZERO
            lot.cost = ZERO
            lot.base = ZERO if base is not None else None
        else:
            cost = lot.cost * take / lot.q
            base = None if lot.base is None else lot.base * take / lot.q
            lot.q -= take
            lot.cost -= cost
            lot.base = _opt_sub(lot.base, base)
        return lot, take, cost, base

    def _matched(self, pos: _Pos, side: Side, a: Activity, qty: Decimal) -> List[Tuple[_Lot, Decimal, Decimal, Optional[Decimal]]]:
        """The lots the person matched to this SELL, relieved first (3.2.1 of the settings design). A match that cannot be used (the lot is not open
        that day, is used up, holds fewer units, or the sale is smaller) is reported as an issue and the method relieves those units instead: the
        sale is never refused because of it."""
        want = self.cfg.lot_matches.get(self.cfg.roots.get(a.id, a.id))
        if not want:
            return []
        if self.cfg.method(a.account_id) == CostMethod.AVERAGE:
            self._issue(MATCH_UNUSABLE, a, "the account uses the average method: matches are not applied")
            return []
        roots = self.cfg.roots
        pieces: List[Tuple[_Lot, Decimal, Decimal, Optional[Decimal]]] = []
        left = qty
        for lot_root, units, opened in want:
            ask = min(units, left)
            if ask < units - DUST:
                self._issue(MATCH_UNUSABLE, a, "the matched units exceed the sale")
            got = ZERO
            for lot in [l for l in pos.lots if l.side == side and l.opened_on == opened and roots.get(l.origin, l.origin) == lot_root]:
                if ask - got <= DUST:
                    break
                piece = self._cut(lot, ask - got)
                pieces.append(piece)
                got += piece[1]
            if got < ask - DUST:
                self._issue(MATCH_UNUSABLE, a, "a matched lot holds fewer units than matched on that day")
            left -= got
        return pieces

    def _relieve(self, ac: _Acct, pos: _Pos, qty: Decimal, side: Side, sell: Optional[Activity] = None
                 ) -> List[Tuple[_Lot, Decimal, Decimal, Optional[Decimal]]]:
        """Take `qty` units out of the lots by the account's method; returns (lot, units, cost, cost_base) pieces. A SELL with confirmed matches
        relieves those lots first (`sell` is given only by `_sell`; transfers and adjustments never read matches)."""
        method = self.cfg.method(ac.id)
        if method == CostMethod.AVERAGE:
            self._normalise(pos)
        pieces: List[Tuple[_Lot, Decimal, Decimal, Optional[Decimal]]] = []
        need = qty
        if sell is not None and self.cfg.lot_matches:
            pieces = self._matched(pos, side, sell, qty)
            need = qty - sum((p[1] for p in pieces), ZERO)
        for lot in self._pick(pos, side, method):
            if need <= DUST:
                break
            if lot.q <= 0:
                continue
            piece = self._cut(lot, need)
            pieces.append(piece)
            need -= piece[1]
        for lot, _, _, _ in pieces:
            if lot.q == 0 and lot in pos.lots:
                pos.lots.remove(lot)
                pos.closed.append(lot)
        return pieces

    def _alt_relieve(self, pos: _Pos, qty: Decimal) -> Tuple[Decimal, Optional[Decimal]]:
        """Moving-average cost of `qty` long units (local, base); shrinks the pool."""
        if pos.alt_q <= 0:
            return ZERO, ZERO
        if qty >= pos.alt_q - DUST:
            cost, base = pos.alt_cost, pos.alt_base
            pos.alt_q, pos.alt_cost, pos.alt_base = ZERO, ZERO, ZERO
            return cost, base
        cost = pos.alt_cost * qty / pos.alt_q
        base = None if pos.alt_base is None else pos.alt_base * qty / pos.alt_q
        pos.alt_cost -= cost
        pos.alt_base = _opt_sub(pos.alt_base, base)
        pos.alt_q -= qty
        return cost, base

    # ── day boundary ────────────────────────────────────────────────────────

    def _close_day(self) -> None:
        day = self._day
        for ac in self.accounts.values():
            if not ac.touched:
                continue
            ac.touched = False
            for pos in ac.pos.values():
                if self.cfg.method(ac.id) == CostMethod.AVERAGE:
                    self._normalise(pos)
                ac.pos_state[pos.instrument] = self._pos_state(pos)
            ac.states.append(DayState(day, dict(ac.pos_state), dict(ac.cash)))
            ac.state_days.append(day)

    @staticmethod
    def _pos_state(pos: _Pos) -> PosState:
        lg = [l for l in pos.lots if l.side == Side.LONG]
        sh = [l for l in pos.lots if l.side == Side.SHORT]
        q = sum((l.q for l in lg), ZERO) - sum((l.q for l in sh), ZERO)
        cost = sum((l.cost for l in lg), ZERO) - sum((l.cost for l in sh), ZERO)
        base: Optional[Decimal] = ZERO
        for l in lg:
            base = _opt_add(base, l.base)
        for l in sh:
            base = _opt_sub(base, l.base)
        return PosState(pos.instrument, pos.currency, q, cost, base, len(pos.lots))

    # ── dispatch ────────────────────────────────────────────────────────────

    def _dispatch(self, a: Activity) -> None:
        ac = self._acct(a)
        ccy = a.currency or self.base
        t = a.type
        if t in (T.BUY, T.SELL, T.SPLIT) and not a.instrument:
            return self._issue(BAD_ACTIVITY, a, "instrument required")
        if t in (T.BUY, T.SELL) and a.quantity <= 0:
            return self._issue(BAD_ACTIVITY, a, "quantity must be positive")
        if t == T.BUY:
            self._buy(ac, a, ccy)
        elif t == T.SELL:
            self._sell(ac, a, ccy)
        elif t == T.SPLIT:
            self._split(ac, a)
        elif t in (T.DEPOSIT, T.WITHDRAWAL):
            sign = ONE if t == T.DEPOSIT else -ONE
            self._cash(ac, ccy, sign * a.amount)
            self._flow_cash(a, ccy, sign * a.amount, self._rate(ccy, a.fx_rate, a.day))
        elif t in (T.DIVIDEND, T.INTEREST):
            self._income(ac, a, ccy, "dividend" if t == T.DIVIDEND else "interest")
        elif t == T.CREDIT:
            if a.subtype == CREDIT_BONUS:
                self._cash(ac, ccy, a.amount)
                self._flow_cash(a, ccy, a.amount, self._rate(ccy, a.fx_rate, a.day))
            else:
                self._income(ac, a, ccy, "credit")
        elif t in (T.FEE, T.TAX):
            amt = a.amount or (a.fee if t == T.FEE else a.tax)
            self._cash(ac, ccy, -amt)
            self._record_cost(a, "fee" if t == T.FEE else "tax", amt, ccy, self._rate(ccy, a.fx_rate, a.day), False)
        elif t == T.CONVERSION:
            self._cash(ac, ccy, a.amount)
            self.conversions.append(ConversionLeg(a.pair_id or a.id, a.account_id, a.day, ccy, a.amount,
                                                  self._rate(ccy, a.fx_rate, a.day)))
        elif t in (T.TRANSFER_IN, T.TRANSFER_OUT):
            if a.instrument:
                self._transfer_securities(ac, a, ccy)
            else:
                sign = ONE if t == T.TRANSFER_IN else -ONE
                self._cash(ac, ccy, sign * a.amount)
                if a.flow == Flow.EXTERNAL:
                    self._flow_cash(a, ccy, sign * a.amount, self._rate(ccy, a.fx_rate, a.day))
        elif t == T.ADJUSTMENT:
            self._adjustment(ac, a, ccy)

    # ── trades ──────────────────────────────────────────────────────────────

    def _buy(self, ac: _Acct, a: Activity, ccy: str) -> None:
        pos = self._pos(ac, a, ccy)
        if pos is None:
            return
        q = a.quantity
        cost = a.amount if a.amount else q * a.unit_price + a.fee
        rate = self._rate(ccy, a.fx_rate, a.day)
        self._cash(ac, ccy, -cost)
        self._record_cost(a, "fee", a.fee, ccy, rate, True)
        self._record_cost(a, "tax", a.tax, ccy, rate, True)
        short_q = pos.qty(Side.SHORT)
        cover = min(q, short_q)
        if cover > DUST:
            pay_total = cost if cover >= q - DUST else cost * cover / q
            pieces = self._relieve(ac, pos, cover, Side.SHORT)
            pays = _split_pieces(pay_total, [p[1] for p in pieces])
            for (lot, units, credit, credit_base), pay in zip(pieces, pays):
                pay_base = _opt_mul(pay, rate)
                realised = credit - pay
                self.disposals.append(Disposal(
                    self._id("dsp-"), lot.id, a.id, ac.id, pos.instrument, a.day, DisposalKind.COVER, units, pay,
                    pay_base, credit, credit_base, realised, _opt_sub(credit_base, pay_base), realised,
                    _opt_sub(credit_base, pay_base), ccy, lot.opened_on, Side.SHORT))
            cost -= pay_total
        rest = q - cover
        if rest > DUST:
            fee = a.fee * rest / q if cover > DUST else a.fee
            self._new_lot(pos, a, a.day, rest, cost, _opt_mul(cost, rate), fee, Side.LONG, rate)

    def _sell(self, ac: _Acct, a: Activity, ccy: str) -> None:
        pos = ac.pos.get(a.instrument)
        held = pos.qty(Side.LONG) if pos else ZERO
        q = a.quantity
        short = a.subtype == SHORT
        if q > held + DUST and not short:
            return self._issue(OVERSOLD, a, f"held {held} sold {q}")
        pos = self._pos(ac, a, ccy)
        if pos is None:
            return
        proceeds = a.amount if a.amount else q * a.unit_price - a.fee - a.tax
        rate = self._rate(ccy, a.fx_rate, a.day)
        self._cash(ac, ccy, proceeds)
        self._record_cost(a, "fee", a.fee, ccy, rate, True)
        self._record_cost(a, "tax", a.tax, ccy, rate, True)
        sell_q = min(q, held)
        long_proceeds = proceeds if sell_q >= q - DUST else proceeds * sell_q / q
        if sell_q > DUST:
            alt_total, alt_total_base = self._alt_relieve(pos, sell_q)
            pieces = self._relieve(ac, pos, sell_q, Side.LONG, a)
            units = [p[1] for p in pieces]
            props = _split_pieces(long_proceeds, units)
            alts = _split_pieces(alt_total, units)
            alts_base = _split_pieces(alt_total_base, units) if alt_total_base is not None else [None] * len(units)
            for (lot, u, cost, cost_base), pr, alt, alt_b in zip(pieces, props, alts, alts_base):
                pr_base = _opt_mul(pr, rate)
                self.disposals.append(Disposal(
                    self._id("dsp-"), lot.id, a.id, ac.id, pos.instrument, a.day, DisposalKind.SALE, u, cost,
                    cost_base, pr, pr_base, pr - cost, _opt_sub(pr_base, cost_base), pr - alt,
                    _opt_sub(pr_base, alt_b), ccy, lot.opened_on, Side.LONG))
        rest = q - sell_q
        if rest > DUST:
            credit = proceeds - long_proceeds
            self._new_lot(pos, a, a.day, rest, credit, _opt_mul(credit, rate), ZERO, Side.SHORT, rate)

    def _split(self, ac: _Acct, a: Activity) -> None:
        pos = ac.pos.get(a.instrument)
        ratio = a.split_ratio
        if ratio is None or ratio <= 0:
            return self._issue(BAD_ACTIVITY, a, "split_ratio must be positive")
        if pos is None:
            return
        prior_long = ZERO
        for lot in list(pos.lots):
            if lot.opened_on >= a.day:
                continue
            if lot.side == Side.LONG:
                prior_long += lot.q
            lot.q = (lot.q * ratio).quantize(Q8, rounding=ROUND_HALF_EVEN)
            lot.q0 = lot.q0 * ratio
            if lot.q == 0:
                self._issue(DUST_COST, a, "a lot became dust")
                pos.lots.remove(lot)
                pos.closed.append(lot)
        if prior_long:
            pos.alt_q += (prior_long * ratio).quantize(Q8, rounding=ROUND_HALF_EVEN) - prior_long

    # ── income, transfers, adjustments ──────────────────────────────────────

    def _income(self, ac: _Acct, a: Activity, ccy: str, kind: str) -> None:
        rate = self._rate(ccy, a.fx_rate, a.day)
        self._cash(ac, ccy, a.amount)         # withholding is reported in the income record, not as a fee (942.6)
        self.income.append(IncomeRecord(a.id, a.account_id, a.day, a.instrument, kind, a.amount, a.tax, a.amount + a.tax,
                                        ccy, _opt_mul(a.amount, rate), _opt_mul(a.tax, rate),
                                        _opt_mul(a.amount + a.tax, rate)))

    def _declared_cost(self, a: Activity, ccy: str) -> Optional[Decimal]:
        if a.amount > 0:
            return a.amount
        if a.unit_price > 0:
            return a.quantity * a.unit_price
        return None

    def _quote_cost(self, ac: _Acct, a: Activity, ccy: str) -> Tuple[Optional[Decimal], str]:
        if self.cfg.prices is not None:
            p = self.cfg.prices.on(a.instrument, a.day) or self.cfg.prices.last_before(a.instrument, a.day)
            if p is not None:
                return a.quantity * p.close, p.currency
        return None, ccy

    def _open_in_kind(self, ac: _Acct, a: Activity, ccy: str, flow_event: bool) -> None:
        if a.quantity <= 0:
            return self._issue(BAD_ACTIVITY, a, "quantity must be positive")
        cost = self._declared_cost(a, ccy)
        if cost is None:
            cost, ccy = self._quote_cost(ac, a, ccy)
            if cost is None:
                self._issue(NO_QUOTE, a, "no declared cost and no quote: opened at cost 0")
                cost = ZERO
        pos = self._pos(ac, a, ccy)
        if pos is None:
            return
        rate = self._rate(ccy, a.fx_rate if ccy == (a.currency or self.base) else None, a.day)
        self._new_lot(pos, a, a.day, a.quantity, cost, _opt_mul(cost, rate), a.fee, Side.LONG, rate)
        if flow_event:
            self.flows.append(FlowEvent(a.id, a.account_id, a.day, "in_kind", ccy, cost, rate, a.instrument, a.quantity))

    def _close_in_kind(self, ac: _Acct, a: Activity, ccy: str, flow_event: bool) -> None:
        pos = ac.pos.get(a.instrument)
        held = pos.qty(Side.LONG) if pos else ZERO
        if pos is None or a.quantity <= 0 or a.quantity > held + DUST:
            return self._issue(OVERSOLD, a, f"held {held} out {a.quantity}")
        self._alt_relieve(pos, a.quantity)
        pieces = self._relieve(ac, pos, a.quantity, Side.LONG)
        total = ZERO
        for lot, u, cost, base in pieces:
            total += cost
            self.disposals.append(Disposal(self._id("dsp-"), lot.id, a.id, ac.id, pos.instrument, a.day,
                                           DisposalKind.TRANSFER, u, cost, base, cost, base, ZERO,
                                           ZERO if base is not None else None, ZERO, ZERO if base is not None else None,
                                           pos.currency, lot.opened_on, Side.LONG))
        if flow_event:
            rate = self._rate(pos.currency, None, a.day)
            self.flows.append(FlowEvent(a.id, a.account_id, a.day, "in_kind", pos.currency, -total, rate,
                                        a.instrument, -a.quantity))

    def _transfer_securities(self, ac: _Acct, a: Activity, ccy: str) -> None:
        internal = a.flow == Flow.INTERNAL
        if a.type == T.TRANSFER_IN:
            if not internal:
                return self._open_in_kind(ac, a, ccy, True)
            carried = self._pending.pop(a.pair_id, None) if a.pair_id else None
            if carried is None:
                self._issue(PAIR_MISSING, a, "internal transfer in without its out leg: opened at the transfer price")
                return self._open_in_kind(ac, a, ccy, False)
            pos = self._pos(ac, a, carried.currency)
            if pos is None:
                return
            got = ZERO
            for lot in carried.pieces:
                self._order += 1
                new = _Lot(self._id("lot-"), pos.instrument, lot.opened_on, lot.q, lot.cost, lot.base, lot.fee, Side.LONG,
                           a.id, lot.currency, lot.fx_open, self._order)
                pos.lots.append(new)
                got += lot.q
            pos.lots.sort(key=lambda l: (l.opened_on, l.order))
            pos.alt_q += carried.alt_q
            pos.alt_cost += carried.alt_cost
            pos.alt_base = _opt_add(pos.alt_base, carried.alt_base)
            if abs(a.quantity - got) > DUST:
                self._issue(PAIR_MISMATCH, a, f"in {a.quantity} carried {got}")
            return
        # TRANSFER_OUT
        if not internal:
            return self._close_in_kind(ac, a, ccy, True)
        pos = ac.pos.get(a.instrument)
        held = pos.qty(Side.LONG) if pos else ZERO
        if pos is None or a.quantity <= 0 or a.quantity > held + DUST or not a.pair_id:
            return self._issue(OVERSOLD if a.pair_id else PAIR_MISSING, a, f"held {held} out {a.quantity}")
        alt_cost, alt_base = self._alt_relieve(pos, a.quantity)
        pieces = self._relieve(ac, pos, a.quantity, Side.LONG)
        carried = _Carried(a.instrument, pos.currency, alt_q=a.quantity, alt_cost=alt_cost, alt_base=alt_base,
                           activity_id=a.id, account_id=a.account_id, day=a.day)
        for lot, u, cost, base in pieces:
            self.disposals.append(Disposal(self._id("dsp-"), lot.id, a.id, ac.id, pos.instrument, a.day,
                                           DisposalKind.CARRIED, u, cost, base, cost, base, ZERO,
                                           ZERO if base is not None else None, ZERO, ZERO if base is not None else None,
                                           pos.currency, lot.opened_on, Side.LONG))
            carried.pieces.append(_Lot(lot.id, lot.instrument, lot.opened_on, u, cost, base, lot.fee * u / lot.q0
                                       if lot.q0 else ZERO, Side.LONG, lot.origin, lot.currency, lot.fx_open, lot.order))
        self._pending[a.pair_id] = carried

    def _adjustment(self, ac: _Acct, a: Activity, ccy: str) -> None:
        st = a.subtype
        if st == ADJ_CASH:
            self._cash(ac, ccy, a.amount)
            self._flow_cash(a, ccy, a.amount, self._rate(ccy, a.fx_rate, a.day))
        elif st == ADJ_OPEN_LOT and a.instrument:
            self._open_in_kind(ac, a, ccy, True)
        elif st == ADJ_CLOSE_LOT and a.instrument:
            self._close_in_kind(ac, a, ccy, True)
        elif st == ADJ_REDUCE_COST and a.instrument:
            pos = ac.pos.get(a.instrument)
            total = sum((l.cost for l in pos.lots if l.side == Side.LONG), ZERO) if pos else ZERO
            if pos is None or a.amount <= 0 or a.amount > total:
                return self._issue(BAD_ACTIVITY, a, "cost reduction out of range")
            f = (total - a.amount) / total
            for l in pos.lots:
                if l.side == Side.LONG:
                    l.cost *= f
                    l.base = None if l.base is None else l.base * f
            pos.alt_cost *= f
            pos.alt_base = None if pos.alt_base is None else pos.alt_base * f
        else:
            self._issue(BAD_SUBTYPE, a, str(st))


@dataclass(frozen=True)
class RealisedTotals:
    realised_base: Decimal           # by the account's method
    realised_alt_base: Decimal       # by moving average (second figure)
    realised_local: Dict[str, Decimal]
    unconverted: int                 # disposals left out of the base figures (no FX rate)


@dataclass(frozen=True)
class LedgerResult:
    config: EngineConfig
    all_lots: Tuple[Lot, ...]
    disposals: Tuple[Disposal, ...]
    income: Tuple[IncomeRecord, ...]
    costs: Tuple[CostRecord, ...]
    flows: Tuple[FlowEvent, ...]
    conversions: Tuple[ConversionLeg, ...]
    issues: Tuple[Issue, ...]
    _states: Mapping[str, Tuple]

    @property
    def accounts(self) -> List[str]:
        return sorted(self._states)

    def open_lots(self, account_id: Optional[str] = None) -> List[Lot]:
        return [l for l in self.all_lots if l.quantity_open > 0 and (account_id is None or l.account_id == account_id)]

    def first_day(self, account_id: str) -> Optional[date]:
        days = self._states.get(account_id, ((),))[0]
        return days[0] if days else None

    def last_day(self, account_id: str) -> Optional[date]:
        days = self._states.get(account_id, ((),))[0]
        return days[-1] if days else None

    def state_at(self, account_id: str, day: date) -> Optional[DayState]:
        """State at the END of `day` (the last active day on or before it); None before the first activity."""
        entry = self._states.get(account_id)
        if not entry:
            return None
        days, states, _ = entry
        i = bisect_right(days, day)
        return states[i - 1] if i else None

    def realised(self, account_id: Optional[str] = None, since: Optional[date] = None, until: Optional[date] = None
                 ) -> RealisedTotals:
        """Realised P&L of SALE and COVER disposals dated since <= day <= until, base currency, plus the moving-average figure."""
        base = alt = ZERO
        local: Dict[str, Decimal] = {}
        skipped = 0
        for d in self.disposals:
            if d.kind not in (DisposalKind.SALE, DisposalKind.COVER):
                continue
            if (account_id and d.account_id != account_id) or (since and d.day < since) or (until and d.day > until):
                continue
            local[d.currency] = local.get(d.currency, ZERO) + d.realised
            if d.realised_base is None or d.realised_alt_base is None:
                skipped += 1
                continue
            base += d.realised_base
            alt += d.realised_alt_base
        return RealisedTotals(base, alt, local, skipped)

    def income_total(self, account_id: Optional[str] = None, since: Optional[date] = None, until: Optional[date] = None
                     ) -> Dict[str, Decimal]:
        """Gross income and withholding in base, by kind and `tax`; records without a rate are counted in `unconverted`."""
        out: Dict[str, Decimal] = {"dividend": ZERO, "interest": ZERO, "credit": ZERO, "tax": ZERO, "unconverted": ZERO}
        for r in self.income:
            if (account_id and r.account_id != account_id) or (since and r.day < since) or (until and r.day > until):
                continue
            if r.gross_base is None:
                out["unconverted"] += 1
                continue
            out[r.kind] += r.gross_base
            out["tax"] += r.tax_base or ZERO
        return out

    def fees_total(self, account_id: Optional[str] = None, since: Optional[date] = None, until: Optional[date] = None
                   ) -> Dict[str, Decimal]:
        """Fees and taxes in base (standalone FEE/TAX rows plus inline ones): the `fees` figure of Returns."""
        out = {"fee": ZERO, "tax": ZERO, "unconverted": ZERO}
        for c in self.costs:
            if (account_id and c.account_id != account_id) or (since and c.day < since) or (until and c.day > until):
                continue
            if c.amount_base is None:
                out["unconverted"] += 1
                continue
            out[c.kind] += c.amount_base
        return out

    def conversion_gains(self) -> Dict[str, Optional[Decimal]]:
        """Per pair_id: value received minus value given up, both at the day's rate in base (942.3.3). None without rates."""
        out: Dict[str, Optional[Decimal]] = {}
        for leg in self.conversions:
            v = _opt_mul(leg.amount, leg.fx_rate)
            cur = out.get(leg.pair_id, ZERO)
            out[leg.pair_id] = None if v is None or cur is None else cur + v
        return out


def replay(activities: Iterable[Activity], config: Optional[EngineConfig] = None, until: Optional[date] = None
           ) -> LedgerResult:
    """From scratch: effective activities (no voided or superseded rows), sorted, applied. `until` replays facts up to
    that day only (no look-ahead: a result depends only on facts up to its day)."""
    rows = list(activities)
    if config is not None and config.lot_matches and not config.roots:
        config = replace(config, roots=root_map(rows))
    led = Ledger(config)
    for a in sorted(effective(rows), key=sort_key):
        if until is not None and a.day > until:
            break
        led.apply(a)
    return led.result()
