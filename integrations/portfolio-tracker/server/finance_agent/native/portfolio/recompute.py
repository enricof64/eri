# SPDX-License-Identifier: MPL-2.0
"""The repeatable recompute of lots, positions and snapshots through the pure engine (SPEC 942.5 «Recompute triggers», slice P3).

`recompute_account` reads the account's ledger (every row; `lots.effective` drops voided and superseded ones), the books of
prices and FX (`pricesync.load_book`: unadjusted, manual quotes first), replays the ledger through P1 and writes the derived
rows. It is a pure function of (activities, prices, FX, settings, as-of day): dropping every derived table and running it again
gives the same rows (a test compares them), and running it twice changes nothing.

Lots and disposals are replaced as a whole (they come from one replay anyway). Positions and snapshots are replaced from the
account's `dirty_from` watermark (all of them when it is unset or `full=True`): a new activity dirties the account from its day,
a new price only its values from that day, a method change the whole account (see `entry`). The watermark is cleared when the
write succeeds. The report names counts and engine issues (oversold, missing rates), never an instrument or an amount.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List, Optional

from .lots import EngineConfig, replay, root_map
from .matching import engine_matches
from .pricesync import Book, load_book
from .store import DerivedAccount, PortfolioError, PortfolioStore
from .valuation import DEFAULT_STALE_DAYS, daily_series, value_positions


def stale_days(env: Optional[Dict[str, str]] = None) -> int:
    e = os.environ if env is None else env
    raw = (e.get("FINANCE_PORTFOLIO_STALE_DAYS") or "").strip()
    try:
        v = int(raw)
    except ValueError:
        return DEFAULT_STALE_DAYS
    return v if v >= 0 else DEFAULT_STALE_DAYS


@dataclass
class RecomputeReport:
    account_id: str
    from_day: Optional[date] = None
    days: int = 0
    lots: int = 0
    disposals: int = 0
    positions: int = 0
    issues: Dict[str, int] = field(default_factory=dict)       # engine issue code -> count (e.g. finance.portfolio_oversold)
    no_price: int = 0                                            # instruments with no price at all (valued `missing`)
    suspect: int = 0                                             # kept, flagged prices

    @property
    def clean(self) -> bool:
        return not self.issues and not self.no_price


async def recompute_account(store: PortfolioStore, person: str, account_id: str, today: Optional[date] = None, *, full: bool = False,
                            book: Optional[Book] = None, stale: Optional[int] = None) -> RecomputeReport:
    acct = await store.account(person, account_id)
    if acct is None:
        raise PortfolioError("unknown account")
    acts = await store.activities(person, [account_id])
    rep = RecomputeReport(account_id)
    if not acts:
        await store.replace_derived(person, account_id, DerivedAccount(), None)
        await store.clear_dirty(person, account_id)
        return rep
    insts = [i for i in await store.instruments(person) if i.id in {a.instrument for a in acts if a.instrument}]
    ccys = {a.currency for a in acts if a.currency} | {i.currency for i in insts}
    first = min(a.day for a in acts)
    book = book or await load_book(store, person, insts, first, today, ccys, acct.base_currency)
    matches = engine_matches(await store.lot_matches(person, account_id, ("confirmed",)))     # what the person matched by hand (3.2.1): an input
    cfg = EngineConfig(base_currency=acct.base_currency.upper(), cost_method=acct.cost_basis_method, fx=book.fx, prices=book.prices,
                       lot_matches=matches, roots=root_map(acts) if matches else {})
    result = replay(acts, cfg)
    last = result.last_day(account_id) or first
    end = today if today and today > last and _open(result, account_id, last) else last
    sd = stale if stale is not None else stale_days()
    from_day = None if (full or acct.dirty_from is None) else max(acct.dirty_from, first)
    snaps = daily_series(result, account_id, book.prices, book.fx, start=from_day, end=end, stale_days=sd)
    poss = []
    for s in snaps:
        poss.extend(value_positions(result, account_id, s.day, book.prices, book.fx, sd))
    await store.replace_derived(person, account_id, DerivedAccount(result.all_lots, result.disposals, poss, snaps), from_day)
    await store.clear_dirty(person, account_id)
    rep.from_day, rep.days, rep.lots, rep.disposals, rep.positions = from_day, len(snaps), len(result.all_lots), len(result.disposals), len(poss)
    for i in result.issues:
        rep.issues[i.code] = rep.issues.get(i.code, 0) + 1
    rep.no_price = len(book.no_price)
    rep.suspect = len(book.suspect)
    return rep


def _open(result, account_id: str, day: date) -> bool:
    """Anything still held (or cash) at the last activity day: then the valuation continues to today."""
    st = result.state_at(account_id, day)
    return bool(st and (any(p.quantity for p in st.positions.values()) or any(st.cash.values())))


async def recompute_person(store: PortfolioStore, person: str, today: Optional[date] = None, *, full: bool = False,
                           only_dirty: bool = True) -> List[RecomputeReport]:
    """Every investment account of the person (by default only the dirty ones). One worker per person is the caller's rule."""
    out = []
    for a in await store.accounts(person):
        if only_dirty and not full and a.dirty_from is None:
            continue
        out.append(await recompute_account(store, person, a.account_id, today, full=full))
    return out


async def derived_digest(store: PortfolioStore, person: str, account_id: str) -> str:
    """A stable text of everything derived for the account: what the byte-identical rebuild test compares."""
    parts: List[str] = []
    for l in await store.lots(person, account_id, open_only=False):
        parts.append(repr(l))
    for d in await store.disposals(person, account_id):
        parts.append(repr(d))
    for p in await store.positions(person, account_id):
        parts.append(repr(p))
    for s in await store.snapshots(person, account_id):
        parts.append(repr(s))
    import hashlib
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


__all__ = ["recompute_account", "recompute_person", "derived_digest", "RecomputeReport", "stale_days"]
