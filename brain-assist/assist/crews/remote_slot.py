# SPDX-License-Identifier: AGPL-3.0-only
"""A crew's remote slot (SPEC §854.4): ONE prompt to a person's own `eri` machine, in the slot's consent mode.

The only module outside `code/cli_remote.py` allowed to import it (tests/test_cli_remote.py names it): it takes the
single narrow door `crew_drive`. No model reaches this; the runner does, after the machine's owner allowed crews on
that machine (web login) and the slot opted in."""
from __future__ import annotations

import os
from typing import Any, Dict

from ..code import cli_remote


def timeout_s() -> float:
    try:
        return max(30.0, min(7200.0, float(os.getenv("CREWS_REMOTE_TIMEOUT_S", "900"))))
    except ValueError:
        return 900.0


def require_driver(p: Any) -> None:
    """Who may create, change, confirm or start a crew with a remote or automatic member (SPEC §854.4)."""
    cli_remote.crew_driver(p)


async def run(p: Any, slot: Dict[str, Any], text: str, level: str = "classic", ref: str = "") -> str:
    """`level`: the slot's effective autonomy (its override, else the crew's default); the crew's one-time confirmation
    covers `auto_confirmed` (checked by `runner.preflight`)."""
    return await cli_remote.crew_drive(p, str(slot["machine"]), text, mode=level,
                                       auto_confirmed=level in ("semi_auto", "full_auto"), timeout_s=timeout_s(), ref=ref)


def preflight(p: Any, slot: Dict[str, Any]) -> None:
    """Refuse before any step when the machine is not allowed, armed, online and live for this person."""
    cli_remote.crew_machine(p, str(slot.get("machine") or ""))
