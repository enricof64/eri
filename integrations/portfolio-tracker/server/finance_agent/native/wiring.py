# SPDX-License-Identifier: MPL-2.0
"""How the native store plugs into the existing service (SPEC §904), without a second code path.

* `CompositeSource`: the bank-feed reads (`transactions`, `freshness`) go to the native store for native
  account ids and to the host's `raw_transactions` source for the others, so every view (cashflow, categories, Sankey,
  recurring, budget, attention) and the de-duplication and transfer pairing of `cashflow.py` work unchanged.
* `scopes_extra`: the native accounts as `scopes.Conto` (who may see which), merged into `scopes.load()`.
* `mode_for`: which adapter answers a person: Wealthfolio (wrapper) or ERI's store (native).
"""
from __future__ import annotations

import os
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Sequence

from ..scopes import Conto
from . import enabled
from .store import NativeStore, StoreError


def native_users(env: Optional[Dict[str, str]] = None) -> set:
    env = os.environ if env is None else env
    return {u.strip().lower() for u in (env.get("FINANCE_NATIVE_USERS") or "").split(",") if u.strip()}


def mode_for(user: str, wealthfolio_linked: bool, env: Optional[Dict[str, str]] = None) -> str:
    """`native` when the flag is on and the person is listed in FINANCE_NATIVE_USERS (`*` = everybody) or has no
    Wealthfolio to read; `wrapper` otherwise. With the flag off it is always the wrapper. A stored choice of the person
    (SPEC §937, `person_setting`, read from a per-request cache: no I/O here) beats that bootstrap rule."""
    env = os.environ if env is None else env
    if (env.get("FINANCE_NATIVE_ENABLED") or "").strip().lower() not in ("1", "true", "yes", "on"):
        return "wrapper"
    from . import person_setting
    chosen = person_setting.peek(user)
    if chosen:
        return chosen
    users = native_users(env)
    if "*" in users or (user or "").strip().lower() in users or not wealthfolio_linked:
        return "native"
    return "wrapper"


class CompositeSource:
    """Same interface as `PgSource` / `MemorySource`: transactions(accounts, dal, al) and freshness(accounts).

    Native-to-wrapper feed (SPEC §935, `FINANCE_LEGACY_FEED`): a WRAPPER account id that has an alias to a native account is
    served in two parts split at that account's hard history boundary: the host's rows (n8n's table) BEFORE it, the native
    rows ON OR AFTER it, relabelled with the wrapper id so scopes and views key as before. A date split, not a union, so a
    movement is never counted twice, also while the old workflow still runs. Without a boundary, without an alias source or
    with the store down, the host's feed answers the whole range (stale at worst, never absent)."""

    def __init__(self, primary: Any, native: NativeStore, aliases: Any = None, boundary_for: Any = None):
        self.primary, self.native = primary, native
        self._aliases, self._boundary = aliases, boundary_for

    async def _active(self, accounts: Sequence[str]) -> Dict[str, tuple]:
        """{wrapper id: (native id, boundary)} for the requested accounts that are really aliased. Fails closed (empty)."""
        from . import legacy_feed
        if not legacy_feed.enabled():
            return {}
        try:
            src = self._aliases
            if src is None:
                from .feedstore import alias_source_from_env
                src = alias_source_from_env()
            amap = await src.aliases()
            known = {a.id for a in await self.native.accounts()}
        except (StoreError, OSError):
            return {}
        bound = self._boundary or legacy_feed.default_boundary
        out: Dict[str, tuple] = {}
        for w in accounts:
            n = amap.get(w)
            b = bound(n) if n else None
            if n and n in known and b is not None:
                out[w] = (n, b)
        return out

    async def _split(self, accounts: Sequence[str]):
        try:
            ids = {a.id for a in await self.native.accounts()}
        except StoreError:                      # a store that is down must not take the host's own feed down with it
            ids = set()
        return [a for a in accounts if a in ids], [a for a in accounts if a not in ids]

    async def transactions(self, accounts: Sequence[str], dal: date, al: date) -> List[Dict[str, Any]]:
        ali = await self._active(accounts)
        nat, other = await self._split([a for a in accounts if a not in ali])
        out: List[Dict[str, Any]] = []
        if nat:
            out += await self.native.transactions(nat, dal, al)
        if other:
            out += await self.primary.transactions(other, dal, al)
        for w, (n, b) in ali.items():
            if dal < b:
                out += await self.primary.transactions([w], dal, min(al, b - timedelta(days=1)))
            if al >= b:
                try:
                    rows = [dict(r, wealthfolio_account_id=w) for r in await self.native.transactions([n], max(dal, b), al)]
                except StoreError:
                    rows = await self.primary.transactions([w], max(dal, b), al)
                out += rows
        return sorted(out, key=lambda r: (r["date"], r["transaction_id"]))

    async def freshness(self, accounts: Sequence[str]) -> List[Dict[str, Any]]:
        ali = await self._active(accounts)
        nat, other = await self._split([a for a in accounts if a not in ali])
        out: List[Dict[str, Any]] = []
        if nat:
            out += await self.native.freshness(nat)
        if other:
            out += await self.primary.freshness(other)
        for w, (n, _b) in ali.items():
            out += await self.primary.freshness([w])
            try:
                out += [dict(r, wealthfolio_account_id=w) for r in await self.native.freshness([n])]
            except StoreError:
                pass
        return out


async def scopes_extra(store: NativeStore) -> Dict[str, Conto]:
    out: Dict[str, Conto] = {}
    for a in await store.accounts():
        if not a.active or a.kind not in ("bank", "savings", "cash"):        # only what has bank movements
            continue
        titolari = tuple(sorted({t.lower() for t in (a.titolari or (a.person,))}))
        out[a.id] = Conto(id=a.id, nome=a.name, tipo=a.tipo, titolari=titolari)
    return out


async def _alias_map(request: Any) -> Dict[str, str]:
    """{wrapper account id: native account id} from the alias table. Fails closed: no map means nothing is dropped from the scope."""
    from .. import scopes
    if not scopes._load_file().conti:
        return {}                                   # no file accounts, nothing to drop: no lookup
    try:
        src = getattr(request.app.state, "alias_source", None)
        if src is None:
            from .feedstore import alias_source_from_env
            src = alias_source_from_env()
        return dict(await src.aliases())
    except (StoreError, OSError, ValueError):
        return {}


async def bind_scopes(request: Any) -> None:
    """App-level dependency: the native accounts of this request join `scopes.load()`; a store that is down is
    remembered so the cash-flow routes answer 503 (not 403 «no account enabled») to people who live there."""
    from .. import scopes
    st = get_store(request)
    if st is None:
        scopes.bind({})
        return
    try:
        extra = await scopes_extra(st)
    except StoreError:
        scopes.bind({}, store_down=True)
        return
    scopes.bind(extra, aliased=await _alias_map(request))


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


async def bind_source_choice(request: Any) -> None:
    """App-level dependency (SPEC §937): load the stored per-person source into the 10 s cache that `mode_for` reads. Does nothing
    with the native mode off; a store that is down keeps the last rows (or the bootstrap rule), it never fails the request."""
    if not enabled():
        return
    from . import person_setting
    await person_setting.warm(setting_store(request))


def setting_store(request: Any):
    """The setting store of this process. Tests put one on `app.state.setting_store`."""
    from . import person_setting
    st = getattr(request.app.state, "setting_store", None)
    if st is None:
        st = person_setting.setting_store_from_env()
        request.app.state.setting_store = st
    return st
