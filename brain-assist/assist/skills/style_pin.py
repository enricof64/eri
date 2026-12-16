# SPDX-License-Identifier: MPL-2.0
"""SPEC §831: pin the response style of the people who had it on by default.

«Response style: Focus» (the built-in `adhd-focus` skill) used to start ON for every person. It is opt-in now.
A store that existed before (see `skills.style_pin_pending`) keeps the old effective value until this job has
written an explicit choice for every active person the registry knows; then the flag turns `done` and the new
default (off) applies to anybody who joins later. The registry lives in eri-brain-api, so the job retries until it
answers; a restart simply runs it again (the pin is idempotent). `STYLE_PIN_WORKER=0` turns it off (tests)."""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Optional

from .. import brain, workers
from . import pin_style, style_pin_pending

log = logging.getLogger("brain-assist")
_LOOP: Optional[asyncio.Task] = None


def enabled() -> bool:
    return (os.getenv("STYLE_PIN_WORKER") or "1").strip().lower() not in ("0", "false", "off", "no")


async def people() -> list:
    """The active people (kind `human`) of the registry; [] when eri-brain-api cannot be asked."""
    reg = await brain.registry()
    return sorted(uid for uid, u in (reg.get("users") or {}).items()
                  if u.get("kind") == "human" and u.get("active", True))


async def run_once() -> Optional[int]:
    """None = nothing to do or eri-brain-api not reachable yet (try again); else how many people were pinned."""
    if not style_pin_pending():
        return None
    users = await people()
    if not users:
        return None
    n = await asyncio.to_thread(pin_style, users)
    log.info("response style: %d people kept on their previous default (SPEC 831)", n)
    return n


async def _loop() -> None:
    while True:
        workers.beat("style_pin")
        delay = 3600.0
        try:
            if style_pin_pending():
                delay = 15.0 if await run_once() is None else 3600.0
        except Exception:  # noqa: BLE001 — the loop must not die; the pin is retried
            log.exception("response style pin failed")
            delay = 60.0
        await asyncio.sleep(delay)


def start_worker() -> None:
    global _LOOP
    if not enabled() or (_LOOP is not None and not _LOOP.done()):
        return
    try:
        _LOOP = workers.supervise("style_pin", _loop, stale_after=7200.0, critical=False)
    except RuntimeError:
        return
