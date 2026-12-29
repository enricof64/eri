# SPDX-License-Identifier: MPL-2.0
"""The production `PortfolioSource`: one person's facts read from the native portfolio tables (SPEC 942, slice P3/P4 glue).

`load` reads what is already stored (accounts, the whole ledger, instruments, unadjusted prices and FX through `pricesync.load_book`,
the manual lot matches the person confirmed) and hands it to the pure engine through `PortfolioData`; positions, lots, valuation,
performance and allocation are then derived by `readmodel.PortfolioView` exactly as `recompute` derives the stored rows, so the two
never disagree. It never calls a provider and never writes.

Who it answers for is NOT decided here: wire it with `switch.install`, which wraps it in the per-person gate (a person on the wrapper
gets `None` and the wrapper path stays untouched). A person with no investment account, or with accounts but no activity, gets `None`
(honest absence); a store failure raises (the adapter turns it into a warning, never into zeros).

One base currency per person: the one of the person's first account (accounts are sorted by id). The cost-basis method is per account.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, Mapping, Optional

from . import taxonomy
from .classify import ClassRecord
from .lots import EngineConfig, root_map
from .matching import engine_matches
from .pricesync import load_book
from .recompute import stale_days
from .source import InstrumentInfo, PortfolioData
from . import switch as _switch
from ..store import dsn_from_env
from .store import PgPortfolioStore, PortfolioStore, portfolio_enabled


class StorePortfolioSource:
    def __init__(self, store: PortfolioStore):
        self.store = store
        self._ready = False

    async def load(self, person: str, today: date) -> Optional[PortfolioData]:
        if not self._ready:                        # idempotent; a restart may precede every route that ensures it
            await self.store.ensure_schema()
            self._ready = True
        accounts = await self.store.accounts(person)
        if not accounts:
            return None
        ids = [a.account_id for a in accounts]
        acts = await self.store.activities(person, ids)
        if not acts:
            return None
        used = {a.instrument for a in acts if a.instrument}
        insts = [i for i in await self.store.instruments(person) if i.id in used]
        ccys = {a.currency for a in acts if a.currency} | {i.currency for i in insts}
        base = accounts[0].base_currency.upper()
        first = min(a.day for a in acts)
        book = await load_book(self.store, person, insts, first, today, ccys, base)
        matches = engine_matches(await self.store.lot_matches(person, None, ("confirmed",)))
        cfg = EngineConfig(base_currency=base, cost_method=accounts[0].cost_basis_method,
                           account_methods={a.account_id: a.cost_basis_method for a in accounts},
                           fx=book.fx, prices=book.prices, lot_matches=matches, roots=root_map(acts) if matches else {})
        info: Dict[str, InstrumentInfo] = {i.id: InstrumentInfo(symbol=i.ticker or i.isin or i.id, name=i.name) for i in insts}
        classes = [ClassRecord(instrument=i.id, source="manual" if i.class_source == "manual" else "instrument", name=i.name,
                               **dict(zip(("kind", "asset_class"), taxonomy.resolve(i.kind, i.asset_class, i.class_source, i.name,
                                                                                  i.isin or i.ticker))), currency=i.currency)
                   for i in insts]
        return PortfolioData(activities=acts, config=cfg, prices=book.prices, instruments=info, classifications=classes,
                             stale_days=stale_days())


def install_from_env(app: Any, env: Optional[Mapping[str, str]] = None) -> bool:
    """The deployment wiring (called once from `app.py`): with `FINANCE_PORTFOLIO_ENABLED` (and `FINANCE_NATIVE_ENABLED`) on, the native
    portfolio store, this source and its per-person switch go on `app.state`; with either flag off nothing is installed and the read
    adapter behaves exactly as without a portfolio. Builds objects only: no connection is opened until the first request. A store
    already on `app.state` (tests) is kept."""
    if not portfolio_enabled(env):
        return False
    ps = getattr(app.state, "portfolio_store", None)
    if ps is None:
        ps = PgPortfolioStore(dsn_from_env(dict(env) if env is not None else None))
        app.state.portfolio_store = ps
    return _switch.install(app, StorePortfolioSource(ps), env=env) is not None


__all__ = ["StorePortfolioSource", "install_from_env"]
