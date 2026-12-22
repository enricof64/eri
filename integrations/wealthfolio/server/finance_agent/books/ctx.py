# SPDX-License-Identifier: MPL-2.0
"""The context of one books op: the stores of the request by name, plus the native and portfolio stores the ops edit."""
from __future__ import annotations

from typing import Any

from ..plan.opsbase import Ctx
from . import registry


class BooksCtx(Ctx):
    """`Ctx` (plan) whose `get` also knows the books stores and the native/portfolio stores (tests inject them by name)."""

    transfers_flag: Any = None          # tests inject True/False; otherwise the plan's own answer for this person

    async def transfers_on(self, person: str) -> bool:
        """Whether the single transfer filter runs for this person (master + FINANCE_PLAN_TRANSFERS + their switch): only then a transfer link
        changes what counts as spending."""
        if self.transfers_flag is not None:
            return bool(self.transfers_flag)
        if self.request is None:
            return False
        from ..plan import runtime
        return await runtime.is_on(self.request, person, "TRANSFERS")

    async def get(self, name: str) -> Any:
        if name in self._stores:
            return self._stores[name]
        if name == "native":
            from ..native import wiring
            s = wiring.get_store(self.request)
            if s is None:
                from ..plan.opsbase import OpError
                raise OpError("the native store is not enabled on this server")
        elif name == "portfolio":
            from ..view import portfolio_routes
            s, _ = await portfolio_routes._stores(self.request)
        elif name in registry.FACTORIES:
            from ..plan import runtime
            s = await runtime.store(self.request, "books_" + name, registry.FACTORIES[name])
        else:
            return await super().get(name)
        self._stores[name] = s
        return s
