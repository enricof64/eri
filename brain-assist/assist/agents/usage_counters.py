# SPDX-License-Identifier: MPL-2.0
"""Read-only: the name and the month counters of agents, for the Usage page (SPEC §1007). Lives here because only
`agents/` may read the caps' counters (tests/test_agent_caps.py)."""
from __future__ import annotations

import logging
import time
from typing import Any, Dict, Iterable

from . import caps, service

log = logging.getLogger("brain-assist.agents.usage")


def labels(agent_ids: Iterable[str]) -> Dict[str, Dict[str, Any]]:
    """`{agent_id: {name, month_tokens, runs_today}}` for the ids that still exist; never raises."""
    out: Dict[str, Dict[str, Any]] = {}
    try:
        st, now = service.store(), time.time()
        for k in agent_ids:
            a = st.get(k)
            if a is None:
                continue
            u = caps.usage_of(a.get("meta"), now)
            out[k] = {"name": a.get("name") or k, "month_tokens": u["month_tokens"], "runs_today": u["runs_today"]}
    except Exception:  # noqa: BLE001 - the counters are a nicety, the table does not need them
        log.warning("usage: agent names not read", exc_info=True)
    return out
