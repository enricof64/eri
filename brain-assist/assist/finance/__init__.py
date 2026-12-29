# SPDX-License-Identifier: MPL-2.0
"""The ERI Finance area of brain-assist: the read view, the approved writes, the agent tools, the data-source switch.

This is the PUBLIC API of the area; the rest of `assist` imports from here and from nothing deeper
(`tests/test_import_cycles.py::test_area_boundaries` fails on `from .finance import view` outside the package):

- `enabled()`: is the Finance view switched on in this process.
- `orders()`: the module `order_native` that turns an order read from an e-mail into one approval card (mail intake, ERI Mail).
- `intake_hint(principal, subject)`: how many of the person's own assets a mail subject names (mail intake).
- `view_data(principal, view)`: one read view of the person's own Finance, for the share producer (a rendered report).
- `bank_connections(principal)`: the person's bank feeds with their consent state (the card «Needs you»).
- `internal_router()`: the signed internal routes of the ask layer (a person's net worth and accounts), mounted by main.py.
- `register_setup_tools()`: the two read-only tools of the Settings chat (SPEC §937).
- `ROUTERS` / `REGISTERS`: what `assist.modules` loads when the module mounts (relative to `assist`).

This `__init__` imports nothing at module level on purpose: Finance is conditional (`assist/modules.py`), so a process
that does not mount it must not load its 1.9k lines just because someone asked `enabled()`.

What the area itself may import, besides the kernel (errors, auth, http, tool_core, authz, secret_card, spaces...):
`approvals` (cards and executors), `mcp_client` (the per-person connector) and `attachment_bridge` (the statement upload).
Those three edges are declared in `FINANCE_MAY_IMPORT` of the boundary test and may only shrink.
"""
from __future__ import annotations

from typing import Any, Dict, List, Tuple

__all__ = ["enabled", "orders", "view_target", "intake_hint", "view_data", "bank_connections", "internal_router", "register_setup_tools", "ROUTERS", "REGISTERS"]

#: submodules of `assist` whose `router` main.py includes, in registration order (see `assist.modules.TABLE`)
ROUTERS: Tuple[str, ...] = ("finance.source", "finance.writes", "finance.screen_writes", "finance.portfolio_switch", "finance.view")
#: submodules imported only for the tools they register
REGISTERS: Tuple[str, ...] = ("finance.agent_tools", "finance.plan_tools", "finance.asset_tools",
                              "finance.portfolio_tools", "finance.entity_tools", "finance.cashflow_tools")


def enabled() -> bool:
    from . import view
    return view.enabled()


def internal_router() -> Any:
    """The `/v1/internal/finance` router (service-to-service, behind `require_internal`), loaded on first use."""
    from . import internal
    return internal.router


def orders() -> Any:
    """The orders-by-mail module (`order_native`: validate, prepare, propose, state_of), loaded on first use. Mail intake and ERI Mail call it
    through here (`finance.orders().validate(...)`), never by importing the submodule."""
    from . import order_native as m
    return m


async def view_target(user_id: str) -> Tuple[str, Dict[str, str]]:
    """(base URL of the finance read contract, the signed headers) for ONE person: what a background job needs to read
    `/app/view/v1/*` as that person (the weekly brief). Raises `ApiError` when no finance service is registered."""
    from . import view
    base, headers = await view.target_for(user_id)
    return base + view.UPSTREAM, headers


async def intake_hint(principal: Any, subject: str) -> int:
    """SPEC 922.7: how many of THEIR OWN assets the subject names (the service answers a count, never which)."""
    from . import view
    r: Dict[str, Any] = await view._call(principal, "assets/intake-hint", {}, "POST", {"subject": subject[:200]})
    return min(9, max(0, int(r.get("matches") or 0)))


async def view_data(principal: Any, name: str) -> Dict[str, Any]:
    """One read view (`net_worth`, `allocation`...) as the person's own identity and connector, never anybody else's."""
    from . import view
    return await view._call(principal, name, {})


async def bank_connections(principal: Any) -> List[Dict[str, Any]]:
    """The person's bank feeds as the Connections page reads them (`native/connections`): consent state, never account data."""
    from . import view
    d: Dict[str, Any] = await view._call(principal, "native/connections", {})
    return [c for c in d.get("connections") or [] if isinstance(c, dict)]


def register_setup_tools() -> None:
    """Register `setup_finance_status` and `setup_finance_guide` (SPEC §937; offered by `secret_card.setup_tools()`)."""
    from ..tool_core import ServerTool, register
    from . import setup_tools as t
    register(ServerTool(name=t.STATUS_NAME, description=t.STATUS_DESCRIPTION, parameters=t.STATUS_PARAMETERS,
                        handler=t._status, source="finance_setup", timeout_s=30, idempotency="natural"))
    register(ServerTool(name=t.GUIDE_NAME, description=t.GUIDE_DESCRIPTION, parameters=t.GUIDE_PARAMETERS,
                        handler=t._guide, source="finance_setup", timeout_s=5, idempotency="natural"))
