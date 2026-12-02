# SPDX-License-Identifier: AGPL-3.0-only
"""Builder profiles (SPEC §814.4): the same engine, configured for a place.

* `architect`: Studio of the web dashboard and the desktop app. Creates and configures agents and registers tool
  servers. Implemented (`assist/architect.py`, `assist/tools/architect.py`).
* `setup`: ERI Brain settings. Will configure the server and connect services (Nextcloud, mail, Home Assistant) by
  chat with the same change sets, cards, vault and undo. INTERFACE ONLY: nothing is registered and `require("setup")`
  answers 501 until the profile is built.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Tuple

from ..errors import ApiError
from . import gate


@dataclass(frozen=True)
class Profile:
    name: str
    flag: str                           # the environment flag that switches it on
    ops: Tuple[str, ...]                # the typed operations its change sets may contain
    tool_names: Tuple[str, ...]         # tools an agent holding them IS this profile (never grantable to others)
    implemented: bool = True

    def enabled(self) -> bool:
        return self.implemented and gate.flag(self.flag)


ARCHITECT = Profile(
    "architect", "ARCHITECT_ENABLED",
    ("agent_create", "agent_update", "agent_copy", "agent_restore_original", "mcp_register"),
    ("agent_blueprint", "agent_draft", "agent_create", "agent_update", "agent_copy", "mcp_register",
     "mcp_from_openapi", "agent_test"))

SETUP = Profile("setup", "BUILDER_SETUP_ENABLED", (), (), implemented=False)

PROFILES = {p.name: p for p in (ARCHITECT, SETUP)}
ALL_TOOL_NAMES = frozenset(n for p in PROFILES.values() for n in p.tool_names)


def get(name: str) -> Profile:
    return PROFILES[name]


def require(name: str) -> Profile:
    p = PROFILES.get(name)
    if p is None or not p.implemented:
        raise ApiError(501, "builder.profile_unavailable", f"the «{name}» builder profile is not available yet")
    return p


def profile_of_tools(tools) -> str:
    """The profile an agent belongs to by the tools it holds ('' = none)."""
    held = {str(t) for t in (tools or [])}
    for p in PROFILES.values():
        if p.tool_names and held & set(p.tool_names):
            return p.name
    return ""
