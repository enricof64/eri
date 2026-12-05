# SPDX-License-Identifier: AGPL-3.0-only
"""Client SSE streams attached to a session (and the ones that declared view=1, SPEC §26.3)."""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List

from .session_close import _BG

log = logging.getLogger("brain-assist.code")


ATTACHED: Dict[str, int] = {}          # session id -> client SSE streams open


VIEWERS: Dict[str, List[Any]] = {}   # session id -> principals of the open SSE streams that declared view=1 (SPEC §26.3)


def attached(sid: str) -> bool:
    return ATTACHED.get(sid, 0) > 0


def viewers_of(sid: str) -> List[Any]:
    """Principals following session `sid` on screen (SSE with view=1)."""
    return list(VIEWERS.get(sid) or ())


def add_viewer(sid: str, p: Any) -> None:
    VIEWERS.setdefault(sid, []).append(p)


def drop_viewer(sid: str, p: Any) -> None:
    """A viewing stream closed: after a short grace (a reconnect is not
    leaving), the session's approvals shown only on that screen go to
    the phone as a push (SPEC §26.3)."""
    lst = VIEWERS.get(sid)
    if lst is not None:
        for i, q in enumerate(lst):
            if q is p:
                del lst[i]
                break
        if not lst:
            VIEWERS.pop(sid, None)
    from .. import approvals, turns
    grace = turns.notify_grace_seconds()

    async def later() -> None:
        if grace > 0:
            await asyncio.sleep(grace)
        try:
            await approvals.code_viewer_gone(sid)
        except Exception:  # noqa: BLE001
            log.exception("code: deferred approval push for %s", sid)
    try:
        t_ = asyncio.get_running_loop().create_task(later())
        _BG.add(t_)
        t_.add_done_callback(_BG.discard)
    except RuntimeError:
        pass
