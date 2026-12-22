# SPDX-License-Identifier: MPL-2.0
"""What the read adapter needs from the portfolio data layer (SPEC 942, slice P4). NARROW ON PURPOSE: one async call.

The native adapter (`native/adapter.py`) never reads a store, a provider or the network. It asks a `PortfolioSource`
for ONE person's facts (`load`) and derives every payload of the `finance-read-v1` contract from them with the pure
engine of slice P1. Slice P3 implements this Protocol over the native store; `InMemoryPortfolioSource` below is the
fake used by the tests (and by anyone who wants to try the adapter without a database).

Rules a source MUST keep (the adapter relies on them and cannot check all of them):

- **Per person.** `load(person, today)` returns only that person's activities; `Activity.account_id` is the id of the
  person's native `StoredAccount` (the adapter additionally drops every activity whose account is not an active account
  of the person, so a faulty source cannot leak another person's rows).
- **Unadjusted prices only.** The engine refuses a split-adjusted close (`adjusted_mix`) because quantities are as
  traded. The data layer (P3) is responsible for supplying UNADJUSTED closes, rebuilt from the split history when a
  provider only returns adjusted ones. A source that cannot do that must leave the price out: the position is then
  reported as `missing` and listed in the warnings, never valued with a wrong close.
- **No look-ahead window needed.** `PriceSource` and `FxSource` are synchronous Protocols (P1); a source that reads a
  database prefetches the window it needs (first activity day to `today`) inside `load`.
- **Honest absence.** Return `None` when the person has no portfolio data. The adapter then behaves exactly as with the
  flag off. Never return an empty `PortfolioData` to mean "none" for another reason (a failure is an exception, which
  the adapter turns into "no portfolio data" plus a warning, never into a zero).
- **No provider call.** `load` reads what is already stored. Prices and classifications are fetched by the sync jobs
  (P2/P3), not while a screen is open.

The flag: `FINANCE_PORTFOLIO_ENABLED` (off by default) AND `FINANCE_NATIVE_ENABLED`. With either off `source_from`
returns None and the native view is byte-identical to the one without a portfolio. The per-person choice is the
source-switch of SPEC 924 (a person on the wrapper never reaches the native adapter) plus `load` returning data only for
people who have it.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, Mapping, Optional, Protocol, Sequence

from .classify import ClassRecord
from .lots import EngineConfig
from .types import Activity, FxSource, PriceSource
from .valuation import DEFAULT_STALE_DAYS

_TRUE = ("1", "true", "yes", "on")


def enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    """`FINANCE_PORTFOLIO_ENABLED` is on AND so is `FINANCE_NATIVE_ENABLED` (read at call time)."""
    env = os.environ if env is None else env
    return all((env.get(k) or "").strip().lower() in _TRUE for k in ("FINANCE_PORTFOLIO_ENABLED", "FINANCE_NATIVE_ENABLED"))


@dataclass(frozen=True)
class InstrumentInfo:
    """How the screens name an instrument. `Activity.instrument` and the price keys are opaque; this maps them to a symbol."""
    symbol: str
    name: str = ""


@dataclass(frozen=True)
class PortfolioData:
    """One person's portfolio facts as of `today`, everything the adapter needs and nothing it could fetch itself.

    `activities` is the whole ledger (superseded and voided rows included: the engine drops them); `config` carries the
    base currency, the cost-basis method per account and the FX source; `prices` are UNADJUSTED closes (see the module
    docstring); `classifications` are the candidate records of every source (`classify.resolve` applies the precedence)."""
    activities: Sequence[Activity]
    config: EngineConfig
    prices: PriceSource
    instruments: Mapping[str, InstrumentInfo] = field(default_factory=dict)
    classifications: Sequence[ClassRecord] = ()
    stale_days: int = DEFAULT_STALE_DAYS

    @property
    def fx(self) -> Optional[FxSource]:
        return self.config.fx


class PortfolioSource(Protocol):
    async def load(self, person: str, today: date) -> Optional[PortfolioData]:
        """The person's portfolio facts, or None when there is none. Raises on a failure (never returns zeros for it)."""


class InMemoryPortfolioSource:
    """A source over a dict of ready `PortfolioData` by person (tests, demos). `calls` counts the loads."""

    def __init__(self, data: Optional[Mapping[str, PortfolioData]] = None):
        self.data: Dict[str, PortfolioData] = dict(data or {})
        self.calls = 0

    async def load(self, person: str, today: date) -> Optional[PortfolioData]:
        self.calls += 1
        return self.data.get(person)


def source_from(request: Any, env: Optional[Mapping[str, str]] = None) -> Optional[PortfolioSource]:
    """The portfolio source of this process, or None when the portfolio is off. P3 puts its source on
    `app.state.portfolio_source`; with nothing there the portfolio stays absent (never a default store)."""
    if not enabled(env):
        return None
    src = getattr(request.app.state, "portfolio_source", None)
    sw = getattr(request.app.state, "portfolio_switch", None)
    if src is not None and sw is not None:         # slice P6: a person reads the native portfolio only when their own switch says so
        from .switch import GatedPortfolioSource
        return GatedPortfolioSource(src, sw)
    return src
