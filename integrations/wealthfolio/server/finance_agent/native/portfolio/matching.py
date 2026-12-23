# SPDX-License-Identifier: MPL-2.0
"""Manual matching of a sale to the purchase lots it relieves (docs/dev/eri-finance-settings.md 3.2.1). The rules, PURE (no I/O, no clock).

By default a SELL relieves lots by the account's cost-basis method (FIFO unless the account says otherwise, 942.4). A person may confirm that
N units of a sale come from one named purchase. That is a `LotMatch`: an INPUT of the replay (`EngineConfig.lot_matches`), never a derived
row, because lots and disposals are rebuilt from scratch and their ids are not stable. A match names the sale and the purchase by the first
row of their correction chain, plus the day the lot opened.

- **Partial.** The units matched to one sale may be fewer than the sale: the named lots are relieved first, the method relieves the rest.
- **Two caps**, the same shape as the allocation of an outflow (3.2): the matched units of one sale never exceed the sale, and the units
  matched on one lot, over all the sales, never exceed the units the lot opened with.
- **The engine decides what really happened.** `outcome` replays the ledger with and without a match and reports what each sale relieved
  and what it realised; a match the replay cannot apply (a lot not open that day, a lot already used up) shows as an issue.
- Realised gain is `proceeds - cost relieved` per piece, in the position's currency, exactly as the engine computes it. Nothing here knows
  a tax rule of any country: no holding period, no netting, no allowance."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .lots import EngineConfig, Issue, MATCH_UNUSABLE, effective, replay, root_map
from ..store import StoreError
from .types import Activity, ActivityType, DisposalKind, ZERO

STATES = ("confirmed", "undone")


class OverMatched(StoreError):
    """A match would relieve more units than the sale has, or than the lot opened with: refused, nothing written."""


@dataclass(frozen=True)
class LotMatch:
    """`units` of the sale `sell_root` taken from the lot that the purchase `lot_root` opened on `lot_opened_on` (units on the sale day)."""
    id: int
    person: str
    account_id: str
    sell_root: str
    lot_root: str
    lot_opened_on: date
    units: Decimal
    sale_day: date
    state: str = "confirmed"
    decided_by: str = "person"
    created_at: str = ""
    decided_at: str = ""

    @property
    def live(self) -> bool:
        return self.state == "confirmed"

    @property
    def pair(self) -> Tuple[str, str, date]:
        return (self.sell_root, self.lot_root, self.lot_opened_on)


def check_caps(live: Sequence[LotMatch], m: LotMatch, sale_units: Decimal, lot_units: Decimal) -> None:
    """The two invariants, shared by both stores. `live` excludes the row being (re)written."""
    on_sale = sum((x.units for x in live if x.sell_root == m.sell_root), ZERO)
    on_lot = sum((x.units for x in live if x.lot_root == m.lot_root and x.lot_opened_on == m.lot_opened_on), ZERO)
    if on_sale + m.units > sale_units:
        raise OverMatched("that sale has fewer units left to match than this: the matches of a sale never exceed its quantity")
    if on_lot + m.units > lot_units:
        raise OverMatched("that purchase has fewer units left to relieve than this: the matches on a purchase never exceed what it opened with")


def engine_matches(rows: Iterable[LotMatch]) -> Dict[str, Tuple[Tuple[str, Decimal, date], ...]]:
    """What `EngineConfig.lot_matches` wants: the live matches by sale, in a fixed order (the lot's opening day, then its purchase id)."""
    by: Dict[str, List[Tuple[str, Decimal, date]]] = {}
    for m in rows:
        if m.live:
            by.setdefault(m.sell_root, []).append((m.lot_root, m.units, m.lot_opened_on))
    return {k: tuple(sorted(v, key=lambda t: (t[2], t[0]))) for k, v in by.items()}


@dataclass(frozen=True)
class Piece:
    """One lot relieved by one sale: what the replay did."""
    lot_root: str
    opened_on: date
    units: Decimal
    cost: Decimal
    proceeds: Decimal
    realised: Decimal
    manual: bool                    # the person matched this lot (False: the method chose it)


@dataclass(frozen=True)
class Outcome:
    sell_id: str                    # the effective activity the replay applied
    day: date
    quantity: Decimal
    currency: str
    method: str
    pieces: Tuple[Piece, ...]
    issues: Tuple[str, ...] = ()    # engine issue codes raised by THIS sale

    @property
    def realised(self) -> Decimal:
        return sum((p.realised for p in self.pieces), ZERO)

    @property
    def cost(self) -> Decimal:
        return sum((p.cost for p in self.pieces), ZERO)

    @property
    def proceeds(self) -> Decimal:
        return sum((p.proceeds for p in self.pieces), ZERO)


def outcomes(acts: Sequence[Activity], cfg: EngineConfig, matches: Iterable[LotMatch]) -> Dict[str, Outcome]:
    """One replay of `acts` with `matches` as the person's facts: what every effective SELL relieved and realised, by the sale's root id. `cfg`
    carries the account's method, base currency and FX; its own matches are replaced by `matches`."""
    rows = list(acts)
    roots = root_map(rows)
    live = [m for m in matches if m.live]
    res = replay(rows, replace(cfg, lot_matches=engine_matches(live), roots=roots))
    manual: Dict[str, set] = {}
    for m in live:
        manual.setdefault(m.sell_root, set()).add((m.lot_root, m.lot_opened_on))
    lots = {l.id: l for l in res.all_lots}
    by_sale: Dict[str, List[Piece]] = {}
    for d in res.disposals:
        if d.kind != DisposalKind.SALE:
            continue
        lot = lots[d.lot_id]
        root = roots.get(lot.origin_activity_id, lot.origin_activity_id)
        opened = d.opened_on or lot.opened_on
        sale_root = roots.get(d.activity_id, d.activity_id)
        by_sale.setdefault(sale_root, []).append(
            Piece(root, opened, d.quantity, d.cost_relieved, d.proceeds, d.realised, (root, opened) in manual.get(sale_root, ())))
    out: Dict[str, Outcome] = {}
    for a in effective(rows):
        if a.type != ActivityType.SELL:
            continue
        sale_root = roots.get(a.id, a.id)
        issues = tuple(sorted({i.code for i in res.issues if i.activity_id == a.id}))
        out[sale_root] = Outcome(a.id, a.day, a.quantity, a.currency, cfg.method(a.account_id).value, tuple(by_sale.get(sale_root, ())), issues)
    return out


def outcome(acts: Sequence[Activity], cfg: EngineConfig, sell_root: str, matches: Iterable[LotMatch]) -> Optional[Outcome]:
    """What the sale `sell_root` relieved and realised; None when it is not an effective SELL (removed, or never was one)."""
    return outcomes(acts, cfg, matches).get(sell_root)


def realised_total(acts: Sequence[Activity], cfg: EngineConfig, matches: Iterable[LotMatch], instrument: str) -> Decimal:
    """The realised gain of every sale of `instrument` in the account, in the position's currency: what a match may move between sales."""
    sells = {a.id for a in effective(list(acts)) if a.type == ActivityType.SELL and a.instrument == instrument}
    out = outcomes(acts, cfg, matches)
    return sum((o.realised for o in out.values() if o.sell_id in sells), ZERO)


def open_lots_on(acts: Sequence[Activity], cfg: EngineConfig, day: date, instrument: str, account_id: str, matches: Iterable[LotMatch],
                 exclude_sell: str = "") -> List[Tuple[str, date, Decimal, Decimal]]:
    """(purchase root, day opened, units open, units opened with) of the lots of `instrument` open just BEFORE the sales of `day`, with the matches of every sale
    EXCEPT `exclude_sell` applied: what is left for that sale to name. Used by the screens to list the candidates."""
    rows = [a for a in acts if a.day <= day]
    roots = root_map(rows)
    live = [m for m in matches if m.live and m.sell_root != exclude_sell and m.sale_day <= day]
    res = replay([a for a in rows if not (a.type == ActivityType.SELL and a.day == day and roots.get(a.id, a.id) == exclude_sell)],
                 replace(cfg, lot_matches=engine_matches(live), roots=roots))
    return [(roots.get(l.origin_activity_id, l.origin_activity_id), l.opened_on, l.quantity_open, l.quantity_initial)
            for l in res.open_lots(account_id) if l.instrument == instrument and l.side.value == "long"]


__all__ = ["LotMatch", "OverMatched", "Outcome", "Piece", "check_caps", "engine_matches", "outcome", "outcomes", "realised_total", "open_lots_on", "STATES",
           "MATCH_UNUSABLE", "Issue"]
