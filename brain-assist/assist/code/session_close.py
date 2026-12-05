# SPDX-License-Identifier: AGPL-3.0-only
"""Closing a session: the background tasks it spawns, `closed`, `close_keep`, `drain`."""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict

from .session_store import row, update
from .session_view import session_cost
from .session_history import history_add
import assist.code.runner_client as runner_client

log = logging.getLogger("brain-assist.code")


async def close_keep(sid: str, r: Dict[str, Any], message: str = "") -> Dict[str, Any]:
    """Close a session exactly like `POST /v1/code/sessions/{sid}/finish
    {action:"keep", keep_worktree:true}` — branch and worktree are kept, only
    the session itself ends. Shared by the finish route's own `keep` action
    and a project move's `close_idle` (SPEC §129): closing an `idle`/`error`
    session to unblock a move must never lose work."""
    out = await runner_client.runner("POST", f"/sessions/{sid}/finish",
                       {"action": "keep", "message": message, "keep_worktree": True}, timeout=180)
    update(sid, status="finished")
    history_add(r.get("conversation_id"), "assistant",
               f"[keep] {out.get('branch') or ''} {out.get('commit') or ''}".strip(),
               {"code": {"finished": out}})
    await closed(row(sid) or r, out)
    return out


_BG: set = set()


# tests: write the summary before answering (no background task to wait for)
CLOSE_INLINE = False


async def closed(r: Dict[str, Any], finished: Dict[str, Any]) -> None:
    """A session was closed (keep / discard / pr / publish): the summary goes
    to the history and the coding journal in the background (SPEC §25.14)."""
    from . import memory

    async def go():
        try:
            await memory.on_closed(r, finished, session_cost(r))
        except Exception:  # noqa: BLE001
            log.exception("code: end-of-session summary for %s", r.get("id"))
    if CLOSE_INLINE:
        await go()
        return
    t_ = asyncio.get_running_loop().create_task(go())
    _BG.add(t_)
    t_.add_done_callback(_BG.discard)


async def drain() -> None:
    """Wait for the background summaries (tests, shutdown)."""
    while _BG:
        await asyncio.gather(*list(_BG), return_exceptions=True)
