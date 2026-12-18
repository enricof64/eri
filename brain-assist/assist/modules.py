# SPDX-License-Identifier: MPL-2.0
"""The module table of brain-assist: which optional modules this process has, and what mounts behind them.

One place answers «is finance on?» for `main.py` (does the router mount, does the tool module load), for the
`GET /v1/internal/capabilities` route that eri-brain-api merges into `GET /v1/capabilities`, and for the tests.
The decision rule is `brain_core.modules` (SPEC «Modular core»): an add-on manifest, `ERI_MODULES`, then the flags
below; a module with no flag and no entry is on, as before the table existed.

Mounting is decided once, at import: a flag changed at run time needs a restart, as it always did for the routers
that are included at start-up. The handlers keep their own `enabled()` check (404 `finance.view_disabled`), so a
process that did mount a module still answers 404 when its flag is switched off.
"""
from __future__ import annotations

import importlib
import os
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

from brain_core import addons as _addons
from brain_core import modules as _modules

from . import instance as _inst

flag = _modules.flag


@dataclass(frozen=True)
class Module:
    name: str
    #: environment switch that turns it on when `ERI_MODULES` does not say (None = no switch: on by default)
    switch: Optional[str] = None
    #: submodules of `assist` whose `router` main.py includes, in registration order
    routers: Tuple[str, ...] = ()
    #: submodules imported only for what they register (tools); loaded with the routers
    registers: Tuple[str, ...] = ()


#: Only finance is conditional today: 1.9k lines of routers and tools, off by default. The other optional
#: areas (mail, crews, needs_you) already answer 404 behind their own switch and are listed for capabilities only.
TABLE: Dict[str, Module] = {
    "finance": Module("finance", "FINANCE_VIEW_ENABLED",
                      routers=("finance_source", "finance_writes", "finance_portfolio_switch", "finance_view"),
                      registers=("finance_agent_tools", "finance_plan_tools", "finance_asset_tools", "finance_portfolio_tools", "finance_entity_tools")),
    "mail": Module("mail", "MAIL_CLIENT_ENABLED"),
    "crews": Module("crews", "CREWS"),
    "needs_you": Module("needs_you", "NEEDS_YOU_ENABLED"),
}


def switch_signals(env: Optional[Dict[str, str]] = None) -> Dict[str, Optional[bool]]:
    e = os.environ if env is None else env
    out: Dict[str, Optional[bool]] = {}
    for m in TABLE.values():
        if m.switch:
            # the live process asks through the instance shim: a module toggle saved in the dashboard stands in for an
            # unset switch (SPEC 0841); a mapping a test passes is read as it is
            out[m.name] = flag(_inst.getenv(m.switch, None, env))
    return out


def mounted(name: str, env: Optional[Dict[str, str]] = None) -> bool:
    """Does `name` mount in this process?"""
    return _modules.enabled(name, switch_signals(env), env=env if env is not None else os.environ)


def crews_flag() -> bool:
    """CREWS has its own reader; ask it (it knows its accepted spellings) and fall back to the plain flag."""
    try:
        from . import crews
        return bool(crews.enabled())
    except Exception:  # noqa: BLE001
        return flag(os.environ.get("CREWS"))


def signals() -> Dict[str, Optional[bool]]:
    """What this process can say about its optional modules (True/False, never a guess)."""
    sig = switch_signals()
    sig["crews"] = crews_flag()
    try:
        from .mcp_client import store
        slugs = {str(s.get("slug") or "") for s in store.all_enabled()}
    except Exception:  # noqa: BLE001 - an unreadable registry says nothing
        slugs = set()
    if "health" in slugs:
        sig["health"] = True
    if "finance" in slugs:
        sig["finance"] = True
    return sig


def addon_results() -> list:
    return _addons.fetch_all()


def report() -> Dict[str, Any]:
    results = addon_results()
    caps = _addons.capabilities_of(results)
    sig = signals()
    return {"signals": sig, "addon_capabilities": caps,
            "modules": _modules.resolve(sig, addon_capabilities=caps),
            "addons": [dict(r["manifest"].public(), ok=True) if r["ok"] else {"id": r["id"], "ok": False, "error": r["error"]}
                       for r in results]}


def load(name: str) -> list:
    """Import the routers of `name` (in table order) and the tool modules it registers; returns the routers.
    Empty when the module does not mount."""
    m = TABLE[name]
    if not mounted(name):
        return []
    for sub in m.registers:
        importlib.import_module(f"{__package__}.{sub}")
    return [importlib.import_module(f"{__package__}.{sub}").router for sub in m.routers]
