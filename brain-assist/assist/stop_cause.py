# SPDX-License-Identifier: MPL-2.0
"""Why a background job stopped (additive: a field on the job's `meta`, shown as `stop_cause` by the job views).

One of: `person` (stopped or rejected by a person), `budget` (a token or step cap), `timeout` (the job's time or a member's),
`gate_timeout` (nobody answered a human gate), `kill_switch` (the emergency stop of unattended agents), `error` (anything else).
A finished job has none. The cause is a word from this list, never text taken from a model or a tool; `detail` is our own
message, cut short."""
from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional

PERSON, BUDGET, TIMEOUT, GATE_TIMEOUT, KILL_SWITCH, ERROR = "person", "budget", "timeout", "gate_timeout", "kill_switch", "error"
CAUSES = (PERSON, BUDGET, TIMEOUT, GATE_TIMEOUT, KILL_SWITCH, ERROR)

_BY_CODE = {"crews.budget_exceeded": BUDGET, "crews.budget_unaffordable": BUDGET, "crews.kill_switch": KILL_SWITCH,
            "crews.gate_timeout": GATE_TIMEOUT, "crews.member_timeout": TIMEOUT, "crews.gate_rejected": PERSON}


def of(exc: BaseException) -> str:
    """The cause behind an exception that ended a job."""
    code = getattr(exc, "code", None)
    if isinstance(code, str) and code in _BY_CODE:
        return _BY_CODE[code]
    if isinstance(exc, asyncio.TimeoutError):
        return TIMEOUT
    if isinstance(exc, asyncio.CancelledError):
        return PERSON
    return ERROR


def note(meta: Dict[str, Any], cause: Optional[str], detail: str = "") -> Dict[str, Any]:
    """`meta` with the cause written in (unchanged when there is none)."""
    if cause in CAUSES:
        meta = {**meta, "stop_cause": cause}
        if detail:
            meta["stop_detail"] = " ".join(str(detail).split())[:200]
    return meta
