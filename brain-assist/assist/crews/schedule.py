# SPDX-License-Identifier: AGPL-3.0-only
"""A schedule that targets a crew (SPEC §854.5): `agent_id = crew:<crew id>`, the hourly «sveglia» runs the crew."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional

from .. import spaces
from ..errors import ApiError
from . import enabled, model, runner, store

PREFIX = "crew:"
_ID = re.compile(r"^crew:(cr_[0-9a-f]{12})$")


def is_crew(agent_id: Optional[str]) -> bool:
    return str(agent_id or "").startswith(PREFIX)


def find(p: Any, agent_id: str) -> Dict[str, Any]:
    """The caller's crew behind `crew:<id>`, or 422 `schedule.agent_unknown` (never says whether a stranger's exists)."""
    m = _ID.match(str(agent_id or ""))
    c = None
    if m and enabled():
        c = store.get(str(spaces.person(p) or p.user_id), spaces.space_id(p), m.group(1))
    if c is None or c.get("archived"):
        raise ApiError(422, "schedule.agent_unknown", f"agent '{agent_id}' is not available")
    # SPEC §854.16: a confirmation covers a crew for a goal a person typed; a schedule's goal is fixed text run by nobody present
    if model.needs_auto_confirm(c) or model.has_remote(c):
        raise ApiError(422, "schedule.crew_automatic",
                       "A crew with a semi-auto or full-auto member, or one that drives your machine, cannot be scheduled: "
                       "start it by hand, from your own browser or app.")
    # SPEC §854.11: a scheduled run has nobody to answer a human gate, and it must not sit there until the gate times out
    gated = [s["id"] for s in c["slots"] if model.gated(c, s)]
    if gated:
        raise ApiError(422, "schedule.crew_has_gate",
                       "This crew stops for your review after: " + ", ".join(gated) + ". A scheduled run has nobody to answer: "
                       "raise those members above classic and remove their gate, or start the crew by hand.")
    return c


async def run(p: Any, sch: Dict[str, Any], run_id: str) -> str:
    """One scheduled run: the schedule's prompt is the crew's goal; the lead's answer is the run's text."""
    crew = find(p, str(sch.get("agent_id") or ""))
    text, _steps = await runner.run(p, crew, str(sch.get("prompt") or ""), "sch-" + run_id)
    return text
