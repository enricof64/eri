# SPDX-License-Identifier: AGPL-3.0-only
"""How the native store plugs into the existing service (SPEC §904), without a second code path.

* `CompositeSource`: the bank-feed reads (`transactions`, `freshness`) go to the native store for native
  account ids and to the host's `raw_transactions` source for the others, so every view (cashflow, categories, Sankey,
  recurring, budget, attention) and the de-duplication and transfer pairing of `cashflow.py` work unchanged.
* `scopes_extra`: the native accounts as `scopes.Conto` (who may see which), merged into `scopes.load()`.
* `mode_for`: which adapter answers a person: Wealthfolio (wrapper) or ERI's store (native).
"""
from __future__ import annotations

import os
from datetime import date
from typing import Any, Dict, List, Optional, Sequence

from ..scopes import Conto
from . import enabled
from .store import NativeStore, StoreError


def native_users(env: Optional[Dict[str, str]] = None) -> set:
    env = os.environ if env is None else env
    return {u.strip().lower() for u in (env.get("FINANCE_NATIVE_USERS") or "").split(",") if u.strip()}


def mode_for(user: str, wealthfolio_linked: bool, env: Optional[Dict[str, str]] = None) -> str:
    """`native` when the flag is on and the person is listed in FINANCE_NATIVE_USERS (`*` = everybody) or has no
    Wealthfolio to read; `wrapper` otherwise. With the flag off it is always the wrapper."""
    env = os.environ if env is None else env
    if (env.get("FINANCE_NATIVE_ENABLED") or "").strip().lower() not in ("1", "true", "yes", "on"):
        return "wrapper"
    users = native_users(env)
    if "*" in users or (user or "").strip().lower() in users or not wealthfolio_linked:
        return "native"
    return "wrapper"


class CompositeSource:
    """Same interface as `PgSource` / `MemorySource`: transactions(accounts, dal, al) and freshness(accounts)."""

    def __init__(self, primary: Any, native: NativeStore):
        self.primary, self.native = primary, native

    async def _split(self, accounts: Sequence[str]):
        try:
            ids = {a.id for a in await self.native.accounts()}
        except StoreError:                      # a store that is down must not take the host's own feed down with it
            ids = set()
        return [a for a in accounts if a in ids], [a for a in accounts if a not in ids]

    async def transactions(self, accounts: Sequence[str], dal: date, al: date) -> List[Dict[str, Any]]:
        nat, other = await self._split(accounts)
        out: List[Dict[str, Any]] = []
        if nat:
            out += await self.native.transactions(nat, dal, al)
        if other:
            out += await self.primary.transactions(other, dal, al)
        return sorted(out, key=lambda r: (r["date"], r["transaction_id"]))

    async def freshness(self, accounts: Sequence[str]) -> List[Dict[str, Any]]:
        nat, other = await self._split(accounts)
        out: List[Dict[str, Any]] = []
        if nat:
            out += await self.native.freshness(nat)
        if other:
            out += await self.primary.freshness(other)
        return out


async def scopes_extra(store: NativeStore) -> Dict[str, Conto]:
    out: Dict[str, Conto] = {}
    for a in await store.accounts():
        if not a.active or a.kind not in ("bank", "savings", "cash"):        # only what has bank movements
            continue
        titolari = tuple(sorted({t.lower() for t in (a.titolari or (a.person,))}))
        out[a.id] = Conto(id=a.id, nome=a.name, tipo=a.tipo, titolari=titolari)
    return out


async def bind_scopes(request: Any) -> None:
    """App-level dependency: the native accounts of this request join `scopes.load()`; a store that is down is
    remembered so the cash-flow routes answer 503 (not 403 «no account enabled») to people who live there."""
    from .. import scopes
    st = get_store(request)
    if st is None:
        scopes.bind({})
        return
    try:
        scopes.bind(await scopes_extra(st))
    except StoreError:
        scopes.bind({}, store_down=True)


def store_from_env(env: Optional[Dict[str, str]] = None) -> NativeStore:
    from .store import PgStore, dsn_from_env
    return PgStore(dsn_from_env(env))


def get_store(request: Any) -> Optional[NativeStore]:
    """The native store of this process, or None when the native mode is off. Tests put one on `app.state.native_store`."""
    if not enabled():
        return None
    st = getattr(request.app.state, "native_store", None)
    if st is None:
        st = store_from_env()
        request.app.state.native_store = st
    return st
