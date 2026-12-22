# SPDX-License-Identifier: MPL-2.0
"""A backfill survives a restart of the chat process (ERI Mail M0).

With `MAIL_WORKER` unset (inline) a backfill ran only as a task started by the person's click: a deploy, a crash or an
out-of-memory kill during a multi-hour copy left the job `running` with an expired lease and NOTHING took it again until
somebody pressed Resume. This module starts the same sweep the external worker runs (`worker.main`: a due job is a
`queued` or `throttled` one, or a `running` one whose lease expired; a job the person paused is never taken) as a
background task of the chat process. It starts nothing the person did not start: a job that exists was created by a
click, and a paused one stays paused. With `MAIL_WORKER=external` the separate worker does this and the loop is not started.
"""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Optional

from . import enabled, manage, worker

log = logging.getLogger("brain-assist.mailclient.resume")
_TASK: Optional["asyncio.Task[None]"] = None
_STOP = False


def sweep_seconds() -> float:
    try:
        return max(5.0, min(3600.0, float(os.getenv("MAIL_RESUME_SWEEP_S") or 120)))
    except ValueError:
        return 120.0


def start() -> bool:
    """Start the sweep (once). True when it is running after the call."""
    global _TASK, _STOP
    if not enabled() or not manage.inline_worker():
        return False
    if _TASK is not None and not _TASK.done():
        return True
    _STOP = False
    _TASK = asyncio.get_running_loop().create_task(worker.main(sleep_s=sweep_seconds(), stop=lambda: _STOP))
    return True


async def stop() -> None:
    global _TASK, _STOP
    _STOP = True
    t, _TASK = _TASK, None
    if t is not None and not t.done():
        t.cancel()
        try:
            await t
        except (asyncio.CancelledError, Exception):  # noqa: BLE001 - shutting down
            pass
