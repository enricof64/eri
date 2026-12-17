# SPDX-License-Identifier: MPL-2.0
"""The assets in the NATIVE net worth (SPEC 922.1 `basis`): the caller's share of each held asset, valued by its latest accepted valuation,
in the base currency only (an asset in another currency is named under `excludes`, never silently converted). Behind
`FINANCE_ASSETS_ENABLED`; the adapter calls this only when the route handed it a source, so with the flag off the net worth is unchanged."""
from __future__ import annotations

from datetime import date
from typing import Awaitable, Callable, List, Optional, Tuple

from .calc import my_share
from .model import AssetRec, Valuation
from .store import AssetStore


class AssetsNetWorth:
    def __init__(self, get_store: Callable[[], Awaitable[Optional[AssetStore]]], currency: str):
        self._get, self.currency = get_store, currency

    async def load(self, person: str) -> Tuple[List[Tuple[AssetRec, List[Valuation], float]], List[str]]:
        """`([(asset, accepted valuations, share%)], notes)`; never raises: a store that is down leaves the net worth as it was, with a note."""
        try:
            s = await self._get()
            if s is None:
                return [], []
            out = []
            for a in await s.assets(person):
                share = next((o.share_percent for o in a.owners if o.person == person), 0.0)
                if a.status == "held" and share > 0:
                    out.append((a, [v for v in await s.valuations(person, a.id) if v.accepted], share))
            return out, []
        except Exception:                                  # noqa: BLE001
            return [], ["assets are unavailable right now: the net worth does not include them"]

    @staticmethod
    def value_on(vals: List[Valuation], share: float, day: date) -> Optional[float]:
        got = [v for v in vals if v.on_date <= day]
        return my_share(max(got, key=lambda v: (v.on_date, v.id)).amount, share) if got else None
