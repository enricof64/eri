# SPDX-License-Identifier: AGPL-3.0-only
"""The tracker sync loop (SPEC §68): one in-process task, a pass every
``TICKETS_SYNC_POLL_S`` seconds (default 120, at least 60), off unless
``TICKETS_SYNC_ENABLED=1``. An import asks for an early pass (:func:`kick`)."""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

from ... import workers
from . import engine

log = logging.getLogger("brain-assist.tickets.sync")

_LOOP: Optional[asyncio.Task] = None
_KICK: Optional[asyncio.Event] = None


def kick() -> None:
    if _KICK is not None:
        _KICK.set()


async def _loop() -> None:
    global _KICK
    _KICK = asyncio.Event()
    await asyncio.sleep(30.0)                      # not at start-up: the deploy has enough to do
    while True:
        workers.beat("tickets_sync")
        try:
            await engine.run_all()
        except Exception:  # noqa: BLE001 — the loop must not die (mem0-api down, say)
            log.warning("tickets sync: pass failed")
        try:
            await asyncio.wait_for(_KICK.wait(), timeout=engine.poll_seconds())
        except asyncio.TimeoutError:
            pass
        _KICK.clear()


def start_worker() -> None:
    global _LOOP
    if not engine.enabled() or (_LOOP is not None and not _LOOP.done()):
        return
    try:
        _LOOP = workers.supervise("tickets_sync", _loop, stale_after=engine.poll_seconds() * 3 + 1800,
                                  critical=False)
    except RuntimeError:
        return


async def stop_worker() -> None:
    global _LOOP, _KICK
    if _LOOP is not None:
        _LOOP.cancel()
        try:
            await _LOOP
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
        _LOOP = None
    _KICK = None
