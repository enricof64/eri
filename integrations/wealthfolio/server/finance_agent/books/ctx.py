# SPDX-License-Identifier: MPL-2.0
"""The context of one books op: the stores of the request by name, plus the native and portfolio stores the ops edit."""
from __future__ import annotations

from typing import Any

from ..plan.opsbase import Ctx
from . import registry


class BooksCtx(Ctx):
    """`Ctx` (plan) whose `get` also knows the books stores and the native/portfolio stores (tests inject them by name)."""

    engine: Any = None                  # tests inject a `FallbackEngine`; otherwise `engine.select()` from the environment
    llm: Any = None                     # tests inject the model callable; otherwise `llm.configured()` from the environment
    llm_local: bool = False
    rules_flag: Any = None              # tests inject True/False; otherwise the plan's own answer for this person
    llm_flag: Any = None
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

    async def rules_on(self, person: str) -> bool:
        """Whether the plan's categorisation (rules, the person's own categories, suggestions) is applied to this person's screens: only then a
        category set or a rule's match changes what they see."""
        if self.rules_flag is not None:
            return bool(self.rules_flag)
        if self.request is None:
            return False
        from ..plan import runtime
        return await runtime.is_on(self.request, person, "RULES")

    def model_allowed(self) -> bool:
        """The operator's own switch for model suggestions (`FINANCE_PLAN_LLM`, documented in finance-plan.md) must be on as well."""
        if self.llm_flag is not None:
            return bool(self.llm_flag)
        from ..plan import flags
        return flags.feature("LLM")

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
