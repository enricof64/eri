# SPDX-License-Identifier: MPL-2.0
"""The real-time watcher of the mail worker (ERI Mail M3): one small task per synced mailbox keeps its Inbox current.

IMAP with IDLE: sync, then wait on the server's IDLE (never longer than 25 minutes), sync again at every answer. Anything else
(no IDLE, JMAP, Gmail): sync, sleep a poll interval, sync again. Gmail polls `history.list` (2 units) every
`MAIL_WATCH_GMAIL_S` (default 45) and spends its unit budget, never more. A failure of the connection or of the sync waits
`adapters.imap.reconnect_delay` (2 s doubling to 5 minutes, jittered) before the next try; a mailbox that is not synced any more
(live mode, deleted, no store) simply loses its task. OFF unless `MAIL_WATCH_ENABLED`; `MAIL_WORKER=external` is not required.
"""
from __future__ import annotations

import asyncio
import logging
import os
import random
import time
from typing import Any, Awaitable, Callable, Dict, Iterable, Optional

from .. import mailboxes
from . import backend as B, service as V, store as S
from .adapters import imap as I

log = logging.getLogger("brain-assist.mailclient.watch")
_TRUE = ("1", "true", "yes", "on")
MIN_GAP_S = 2.0                     # two syncs of one mailbox are never closer than this, whatever the server announces


def enabled() -> bool:
    return (os.getenv("MAIL_WATCH_ENABLED") or "").strip().lower() in _TRUE


def _env_s(name: str, default: float, lo: float, hi: float) -> float:
    try:
        return max(lo, min(hi, float(os.getenv(name) or default)))
    except ValueError:
        return default


def poll_s(box: Any) -> float:
    """The pause between syncs of a mailbox that cannot idle."""
    if box.provider in ("gmail_api", "gmail_imap"):
        return _env_s("MAIL_WATCH_GMAIL_S", 45.0, 30.0, 3600.0)
    return _env_s("MAIL_WATCH_POLL_S", 120.0, 30.0, 3600.0)


async def watch_box(box: Any, *, stop: Callable[[], bool], sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                    rand: Callable[[], float] = random.random, clock: Callable[[], float] = time.monotonic,
                    max_rounds: Optional[int] = None) -> int:
    """Keep one mailbox in step until `stop()`; returns the rounds made (a test bounds it with `max_rounds`)."""
    sync_fails = 0                  # consecutive failed syncs
    idle_fails = 0                  # consecutive broken IDLE connections (they do not reset when the sync in between works)
    rounds = 0
    while not stop() and (max_rounds is None or rounds < max_rounds):
        rounds += 1
        t0 = clock()
        status = await V.sync(box, force=True)
        if status.get("state") == "live":
            return rounds                                      # switched to live: nothing to watch
        failed = status.get("state") == "error"
        sync_fails = sync_fails + 1 if failed else 0
        be = V.backend_for(box)
        idle = False
        if not failed and hasattr(be, "idle_supported"):
            try:
                idle = bool(await be.idle_supported())
            except B.MailError:
                idle = False
        if failed:
            await sleep(I.reconnect_delay(sync_fails, rand))
        elif idle:
            try:
                await be.idle_wait(I.IDLE_MAX_S)
                idle_fails = 0
            except B.MailError:
                idle_fails += 1
                await sleep(I.reconnect_delay(idle_fails, rand))
        else:
            await sleep(poll_s(box))
        spent = clock() - t0
        if spent < MIN_GAP_S:
            await sleep(MIN_GAP_S - spent)
    return rounds


async def run(users: Callable[[], Iterable[str]], *, stop: Callable[[], bool], refresh_s: float = 60.0,
              sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
    """Start and retire one `watch_box` task per eligible mailbox (an existing store, index or full mode)."""
    tasks: Dict[Any, "asyncio.Task[int]"] = {}
    try:
        while not stop():
            wanted: Dict[Any, Any] = {}
            for u in list(users()):
                for box in await V.boxes_of(u):
                    if not box.supported or V.mode_of(box)[0] not in ("index", "full"):
                        continue
                    if (box.user, box.id) in V._STORES or await asyncio.to_thread(S.exists, box.user, box.id):
                        wanted[(box.user, box.id)] = box
            for key in [k for k, t in tasks.items() if k not in wanted or t.done()]:
                t = tasks.pop(key)
                t.cancel()
            for key, box in wanted.items():
                if key not in tasks:
                    tasks[key] = asyncio.ensure_future(watch_box(box, stop=stop))
            await sleep(refresh_s)
    finally:
        for t in tasks.values():
            t.cancel()
        await asyncio.gather(*tasks.values(), return_exceptions=True)
