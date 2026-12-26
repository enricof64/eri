# SPDX-License-Identifier: MPL-2.0
"""How the routes of the plan slices find their stores and decide «off» (SPEC 943.12).

Tests and deployments put stores on `app.state.plan_<name>`; otherwise they are built from the native database (lazily, one per process,
the schema ensured once). A route answers 404 unless the master flag, the slice flag AND the caller's own switch are on, so with the
plan off nothing differs from today (a snapshot test pins that)."""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Optional

from fastapi import HTTPException, Request

from ..native.store import StoreError, dsn_from_env
from . import flags
from .settings import MemorySettings, PgSettings, PlanSetting, SettingsStore

log = logging.getLogger("finance-agent.plan")


async def store(request: Request, name: str, factory: Callable[[str], Any]) -> Any:
    """`app.state.plan_<name>`, built with `factory(dsn)` on first use; its schema is ensured once per process."""
    st = request.app.state
    key, ready = f"plan_{name}", f"plan_{name}_ready"
    s = getattr(st, key, None)
    if s is None:
        s = factory(dsn_from_env())
        setattr(st, key, s)
    if not getattr(st, ready, False):
        await s.ensure_schema()
        setattr(st, ready, True)
    return s


async def settings_store(request: Request) -> SettingsStore:
    return await store(request, "settings", PgSettings)


async def person_setting(request: Request, person: str) -> PlanSetting:
    """The person's setting; a store that is down is «off» (never raises)."""
    try:
        return await (await settings_store(request)).get(person)
    except StoreError:
        return PlanSetting(person=person)


async def gate(request: Request, person: str, feature: str) -> PlanSetting:
    """404 unless master + `FINANCE_PLAN_<feature>` + the person's switch are on. Returns the person's setting."""
    if not flags.feature(feature):
        raise HTTPException(404, f"the plan feature is not enabled on this server (FINANCE_PLAN_{feature})")
    s = await person_setting(request, person)
    if not s.enabled:
        raise HTTPException(404, "the plan is not turned on for this person")
    return s


async def is_on(request: Request, person: str, feature: str) -> bool:
    if not flags.feature(feature):
        return False
    return (await person_setting(request, person)).enabled


async def cashflow_on(request: Request, person: str, part: str = "ROLES") -> bool:
    """The cash-flow layer is on for this person AND `FINANCE_PLAN_CASHFLOW_<part>` is on (master, feature, the person's two switches). Never raises."""
    if not flags.cashflow_part(part):
        return False
    s = await person_setting(request, person)
    return bool(s.enabled and s.cashflow_enabled)


CAP_FEATURE = {"transfer_links": "TRANSFERS", "plan_rules": "RULES", "envelopes": "ENVELOPES", "subscriptions": "SUBSCRIPTIONS",
               "affordability": "AFFORD", "daily_spend": "CHARTS", "cashflow": "CASHFLOW"}


async def capabilities(request: Request, person: str) -> Dict[str, bool]:
    """The plan's capability flags for `/status`. EMPTY while the master flag is off, so the status body is byte-identical to today's."""
    if not flags.master():
        return {}
    s = await person_setting(request, person)
    caps = {cap: bool(s.enabled and flags.feature(f)) for cap, f in CAP_FEATURE.items()}
    caps["cashflow"] = bool(caps["cashflow"] and s.cashflow_enabled)      # the person's own cash-flow switch (the route answers 404 without it)
    return caps
