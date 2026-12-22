# SPDX-License-Identifier: MPL-2.0
"""The assets in the NATIVE net worth (SPEC 922.1 `basis`): the caller's share of each held asset, valued by its latest accepted valuation,
in the base currency only (an asset in another currency is named under `excludes`, never silently converted). Behind
`FINANCE_ASSETS_ENABLED`; the adapter calls this only when the route handed it a source, so with the flag off the net worth is unchanged."""
from __future__ import annotations

from datetime import date
from typing import Any, Awaitable, Callable, List, Optional, Tuple

from .calc import my_share
from .model import AssetRec, Valuation
from .store import AssetStore


class AssetsNetWorth:
    def __init__(self, get_store: Callable[[], Awaitable[Optional[AssetStore]]], currency: str, entities: Any = None):
        self._get, self.currency = get_store, currency
        self._ent = entities                       # SPEC 926: `view.entities_routes.EntitiesNetWorth`, or None (flag off: nothing below changes)

    async def load(self, person: str, today: Optional[date] = None) -> Tuple[List[Tuple[AssetRec, List[Valuation], float]], List[str]]:
        """`([(asset, accepted valuations, share%)], notes)`; never raises: a store that is down leaves the net worth as it was, with a note."""
        try:
            s = await self._get()
            if s is None:
                return [], []
            out = []
            recs = await s.assets(person)
            held, extra, notes = set(), {}, []
            if self._ent is not None:              # SPEC 926: what an entity holds is counted through the stake; a historical-cost stake has its basis as value
                try:
                    held, extra = await self._ent.adjust(person, recs, today)
                except Exception:                  # noqa: BLE001
                    notes = ["entities are unavailable right now: what an entity holds may be counted twice"]
            for a in recs:
                share = next((o.share_percent for o in a.owners if o.person == person), 0.0)
                if a.status == "held" and share > 0 and a.id not in held:
                    out.append((a, [v for v in await s.valuations(person, a.id) if v.accepted] + extra.get(a.id, []), share))
            return out, notes
        except Exception:                                  # noqa: BLE001
            return [], ["assets are unavailable right now: the net worth does not include them"]

    @staticmethod
    def value_on(vals: List[Valuation], share: float, day: date) -> Optional[float]:
        got = [v for v in vals if v.on_date <= day]
        return my_share(max(got, key=lambda v: (v.on_date, v.id)).amount, share) if got else None

    async def entity_excludes(self, person: str, today: Optional[date] = None) -> List[str]:
        """What the entities layer leaves out of the total, for `basis.excludes` (empty with the flag off)."""
        if self._ent is None:
            return []
        try:
            s = await self._get()
            if s is None:
                return []
            held = await self._ent.adjust(person, await s.assets(person), today)
            names = [a.name + " (held by an entity: counted through the stake)" for a in await s.assets(person) if a.id in held[0]]
            return names + (["accounts held by an entity (counted through the stake)"] if await self._ent.held_accounts(person) else [])
        except Exception:                          # noqa: BLE001
            return []

    async def held_accounts(self, person: str) -> set:
        if self._ent is None:
            return set()
        try:
            return await self._ent.held_accounts(person)
        except Exception:                          # noqa: BLE001
            return set()
