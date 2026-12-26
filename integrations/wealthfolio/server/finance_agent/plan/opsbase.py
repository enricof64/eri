# SPDX-License-Identifier: MPL-2.0
"""What every approved write of the plan layer looks like (SPEC 943.11), shared by all slices.

An agent write is a card: brain-assist calls `prepare` (this service validates, reads the CURRENT revision of what the write touches and
returns a safe one-paragraph preview, e.g. the dry-run count of a rule or the old and new target of a limit), freezes the arguments
plus that `rev` on the card, and after the person approves calls `execute` with exactly those arguments. `execute` re-reads the
revision and raises `StaleRequest` when it moved (a transaction already linked, a rule changed): refused, never applied blind.
Every op is IDEMPOTENT: applying the same frozen arguments twice changes nothing the second time. Direct edits from the person's own
screens use the same `execute` (with the current `rev` from `prepare`), are audited, and are undoable by the domain's own undo."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, Optional


class StaleRequest(Exception):
    """The data changed between the request and the approval: the card is refused, nothing is written."""


class OpError(ValueError):
    """A safe sentence for the person (never a value they did not type, never a stack)."""


@dataclass(frozen=True)
class Prepared:
    rev: str                       # opaque, compared by equality at execute time
    preview: str                   # what changes and what it does to the numbers; no id, no raw descriptor


class Ctx:
    """Stores of one request by name. `get` is async because a store may be built lazily (and its schema ensured)."""

    def __init__(self, stores: Optional[Dict[str, Any]] = None, request: Any = None, actor: str = "person",
                 tx_loader: Optional[Callable[..., Awaitable[Any]]] = None,
                 accounts_loader: Optional[Callable[..., Awaitable[Any]]] = None):
        self._stores = dict(stores or {})
        self.request = request
        self.actor = actor                      # 'person' (own screen) | 'agent_card'
        self.accounts_loader = accounts_loader  # tests inject `async (person) -> Dict[str, PlanAccount]`
        self.tx_loader = tx_loader              # tests inject `async (person, days) -> List[cashflow.Tx]`

    async def txs(self, person: str, days: int = 400, pairs: bool = True, force_pairs: bool = False) -> Any:
        """The person's bank-feed rows (`cashflow.Tx`, after the transfer filter when that flag is on) of the last `days` days, through the
        same path the screens use. For the dry-run counts of `prepare`."""
        if self.tx_loader is not None:
            return await self.tx_loader(person, days)
        from datetime import timedelta
        from ..identity import Caller
        from ..view import routes as R
        A = R._A()
        t = A.oggi()
        rows, _stats, _conti = await A._load_txs(self.request, Caller(user=person), t - timedelta(days=days), t, pairs=pairs, **({"force_pairs": True} if force_pairs else {}))
        return rows

    async def get(self, name: str) -> Any:
        if name in self._stores:
            return self._stores[name]
        from . import registry
        from . import runtime
        s = await runtime.store(self.request, name, registry.FACTORIES[name])
        self._stores[name] = s
        return s


@dataclass(frozen=True)
class Op:
    name: str
    validate: Callable[[Dict[str, Any]], Dict[str, Any]]                       # raises OpError; returns the cleaned args
    prepare: Callable[[Ctx, str, Dict[str, Any]], Awaitable[Prepared]]
    execute: Callable[[Ctx, str, Dict[str, Any]], Awaitable[str]]              # returns a plain done-sentence


async def _accounts(self: Ctx, person: str) -> Any:
    """`{account id: PlanAccount}` of the person's scope (names, kind, mask, card/liquidity flags)."""
    if self.accounts_loader is not None:
        return await self.accounts_loader(person)
    from . import loaders
    return await loaders.accounts_of(self.request, person)


Ctx.accounts = _accounts
