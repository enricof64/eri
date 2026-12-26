# SPDX-License-Identifier: MPL-2.0
"""The optional backfill worker (SPEC §941.4.4, §941.11 decision 1): `python -m assist.mailclient.worker`.

The same image as brain-assist, run as a second process so a multi-hour backfill never shares the chat process. The job
table in each mailbox's `meta.db` is the whole contract: the worker takes a lease on a due job (a `queued` one, or a
`running` one whose lease expired), runs it, and goes back to sleep. A job the person paused is never taken. With the
worker, set `MAIL_WORKER=external` in the chat process so it does not run jobs itself.

At most `MAIL_SYNC_MAX_JOBS` (default 2) jobs run at once per installation. The compose file has it as the opt-in service
`mail-worker` (profile `mail-worker`, docs/operate/mail-client.md «The mail worker»): its healthcheck reads a heartbeat file that
a task of its own touches every `HEARTBEAT_S` seconds, so a backfill that holds the sweep for hours still reads as alive while a
stuck event loop does not.
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys
from typing import Any, Awaitable, Callable, Iterable, List, Optional

from .. import mailboxes
from . import jobs, manage, store as S
from . import service as V

log = logging.getLogger("brain-assist.mailclient.worker")


HEARTBEAT_S = 30.0


def heartbeat_path() -> str:
    return os.getenv("MAIL_WORKER_HEARTBEAT") or "/tmp/mail-worker.heartbeat"


def beat(path: Optional[str] = None) -> None:
    """Touch the heartbeat file (the compose healthcheck reads its age). Never raises: a read-only /tmp is not worth a crash."""
    p = path or heartbeat_path()
    try:
        with open(p, "a"):
            os.utime(p, None)
    except OSError:
        pass


async def beat_loop(every: float = HEARTBEAT_S, path: Optional[str] = None) -> None:
    while True:
        beat(path)
        await asyncio.sleep(every)


async def serve() -> None:
    """The container's entry: the heartbeat runs beside everything else. With the mail client switched off the worker has no
    work, but it stays up and healthy (a restart loop would only hide the real reason in the logs)."""
    from .. import mailclient
    pulse = asyncio.ensure_future(beat_loop())
    try:
        if not mailclient.enabled():
            log.warning("MAIL_CLIENT_ENABLED is off: the worker idles")
            await asyncio.Event().wait()
        else:
            await main()
    finally:
        pulse.cancel()
        await asyncio.gather(pulse, return_exceptions=True)


def max_jobs() -> int:
    try:
        return max(1, min(8, int(os.getenv("MAIL_SYNC_MAX_JOBS") or 2)))
    except ValueError:
        return 2


async def run_pass(users: Iterable[str]) -> List[str]:
    """One sweep: find due jobs of these people's mailboxes and run up to `max_jobs()` of them. Returns the job ids run."""
    todo = []
    resync = []
    att_todo = []                                          # mailboxes whose person switched attachment text on
    for u in users:
        for box in await V.boxes_of(u):
            if not box.supported or V.mode_of(box)[0] not in ("index", "full"):
                continue
            if (box.user, box.id) not in V._STORES and not await asyncio.to_thread(S.exists, box.user, box.id):
                continue                                   # nobody has opened this mailbox: a sweep must not create its store
            st = await asyncio.to_thread(V.store_for, box)
            if st.att_enabled():
                att_todo.append(box)
            jid = await asyncio.to_thread(jobs.due, st)
            if jid:
                todo.append((box, jid))
            if await asyncio.to_thread(V.sync_retry_due, st):
                resync.append(box)                         # a throttle or an outage left it in `error`: try again
    ran: List[str] = []

    async def jobs_pass() -> None:
        for i in range(0, len(todo), max_jobs()):
            chunk = todo[i:i + max_jobs()]
            await asyncio.gather(*(manage.run_job(b, j) for b, j in chunk), return_exceptions=True)
            ran.extend(j for _b, j in chunk)

    # A backfill job can run for hours: a mailbox left in `error` is synced alongside it, not queued behind it. Sync is
    # idempotent (upserts, a cursor that only moves forward), so a worker process and the chat process syncing the same
    # mailbox at once only waste a call; inside one process the per-mailbox lock already serialises them.
    from . import atext_run
    await asyncio.gather(jobs_pass(), *(V.sync(b, force=True) for b in resync), *(atext_run.run_pass(b) for b in att_todo),
                         return_exceptions=True)
    return ran


async def main(sleep_s: float = 30.0, users: Optional[Callable[[], Iterable[str]]] = None,
               stop: Optional[Callable[[], bool]] = None) -> None:
    from .. import mailclient
    if not mailclient.enabled():
        log.warning("MAIL_CLIENT_ENABLED is off: the worker has nothing to do")
        return
    from . import watch
    watcher = None
    if watch.enabled():                                    # real time: IDLE or polling per mailbox, off unless MAIL_WATCH_ENABLED
        watcher = asyncio.ensure_future(watch.run(users or mailboxes.known_users, stop=lambda: bool(stop and stop())))
    try:
        while not (stop and stop()):
            try:
                await run_pass(list((users or mailboxes.known_users)()))
                await asyncio.to_thread(manage.sweep_all_exports)
            except Exception as e:  # noqa: BLE001 - the loop outlives any one failure
                log.warning("mail worker sweep failed (%s)", type(e).__name__)
            await asyncio.sleep(sleep_s)
    finally:
        if watcher is not None:
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        sys.exit(0)
