# SPDX-License-Identifier: MPL-2.0
"""The context of one books op: the stores of the request by name, plus the native and portfolio stores the ops edit."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Tuple

from ..plan.opsbase import Ctx
from . import registry


@dataclass(frozen=True)
class Joint:
    """A joint account the person holds: the Brain holders (the operator's scope file, SPEC 917) and whether another holder is NOT on this server."""
    holders: Tuple[str, ...]
    external: bool = False

    @property
    def n(self) -> int:
        return len(self.holders) + (1 if self.external else 0)


class BooksCtx(Ctx):
    """`Ctx` (plan) whose `get` also knows the books stores and the native/portfolio stores (tests inject them by name)."""

    engine: Any = None                  # tests inject a `FallbackEngine`; otherwise `engine.select()` from the environment
    llm: Any = None                     # tests inject the model callable; otherwise `llm.configured()` from the environment
    llm_local: bool = False
    today: Any = None                   # tests inject a date; otherwise the service's own «today»
    joint_loader: Any = None            # tests inject `async (person) -> {account id: number of holders}`
    rules_flag: Any = None              # tests inject True/False; otherwise the plan's own answer for this person
    llm_flag: Any = None
    transfers_flag: Any = None          # tests inject True/False; otherwise the plan's own answer for this person
    learn_flag: Any = None              # tests inject True/False; otherwise FINANCE_BOOKS_LEARN
    learn_auto_flag: Any = None         # tests inject True/False; otherwise FINANCE_BOOKS_LEARN_AUTO
    learn_auto_threshold: Any = None    # tests inject a number; otherwise FINANCE_BOOKS_LEARN_AUTO_MIN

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

    def learn_on(self) -> bool:
        """Whether a run also suggests from the person's own earlier categories (no model)."""
        from . import flags
        return bool(self.learn_flag) if self.learn_flag is not None else flags.learn()

    def learn_auto_on(self) -> bool:
        """Whether a very confident suggestion is applied without asking (reviewable and undoable)."""
        from . import flags
        if not self.learn_on():
            return False
        return bool(self.learn_auto_flag) if self.learn_auto_flag is not None else flags.learn_auto()

    def learn_threshold(self) -> float:
        from . import flags
        return float(self.learn_auto_threshold) if self.learn_auto_threshold is not None else flags.learn_auto_min()

    def model_allowed(self) -> bool:
        """The operator's own switch for model suggestions (`FINANCE_PLAN_LLM`, documented in finance-plan.md) must be on as well."""
        if self.llm_flag is not None:
            return bool(self.llm_flag)
        from ..plan import flags
        return flags.feature("LLM")

    async def joint(self, person: str) -> Any:
        """{account id: Joint} of the joint accounts THE PERSON HOLDS (the operator's scope file and the native store, SPEC 917). A joint account
        with a single Brain holder has an EXTERNAL counterpart."""
        if self.joint_loader is not None:
            return await self.joint_loader(person)
        from ..identity import Caller
        from ..view import routes as R
        try:
            _sc, mine = R._A()._conti(Caller(user=person))
        except Exception:  # noqa: BLE001 - no account in scope (or the store is down): no joint account to attribute
            return {}
        return {c.id: Joint(tuple(sorted(t.lower() for t in c.titolari)), len(c.titolari) < 2) for c in mine if c.cointestato}

    def attribution_in_budgets(self) -> bool:
        from . import flags
        return flags.attribution()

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
