# SPDX-License-Identifier: MPL-2.0
"""The 30-day trash (SPEC §74): retention and the daily purge.

Deleting a ticket, a ticket comment or a chat moves it to the trash; it is
deleted for good `TRASH_RETENTION_DAYS` (default 30) days later. ERI Note's
notes use Nextcloud's own trash bin (`notes.py`), see SPEC §74.5.

The worker `trash_purge` runs once a day (`TRASH_PURGE_S`, default 24 h; the
first pass 15 minutes after start; `TRASH_PURGE=0` turns it off) and:

1. deletes the chats trashed before the cutoff (history store, local SQLite),
   then the artifacts no conversation holds any more (SPEC §18 sweep);
2. asks eri-brain-api to purge the tickets and comments (`POST
   /v1/internal/trash/purge`, service credential; spaces on only);
3. runs the ticket files sweep (SPEC §64) right away, so the files of the
   purged tickets go now instead of at its next 6-hourly pass.

Each step fails alone and is retried at the next pass; nothing is deleted on
a doubt (the files sweep removes a file only when eri-brain-api answered).
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any, Dict, Optional

from . import workers
from . import instance as _inst

log = logging.getLogger("brain-assist.trash")

DEFAULT_DAYS = 30


def retention_days() -> int:
    """`TRASH_RETENTION_DAYS`: 1–3650, default 30 (garbage = the default)."""
    try:
        v = int(str(_inst.getenv("TRASH_RETENTION_DAYS", "") or "").strip())
    except ValueError:
        return DEFAULT_DAYS
    return v if 1 <= v <= 3650 else DEFAULT_DAYS


def purge_after(deleted_at: Optional[float]) -> Optional[float]:
    """When the daily purge may delete it (epoch seconds)."""
    if not deleted_at:
        return None
    return float(deleted_at) + retention_days() * 86400.0


def enabled() -> bool:
    return os.getenv("TRASH_PURGE", "1").strip().lower() not in ("0", "false", "no", "off")


def purge_chats(now: Optional[float] = None) -> int:
    from .history import service as history
    from .artifacts.routes import sweep as artifacts_sweep
    t = time.time() if now is None else now
    gone = history.store().purge_trash(t - retention_days() * 86400.0)
    if gone:
        try:
            artifacts_sweep()
        except Exception:  # noqa: BLE001
            log.exception("trash: artifact sweep failed")
        log.info("trash: %d chats deleted for good", len(gone))
    return len(gone)


async def purge_tickets() -> Optional[Dict[str, Any]]:
    """eri-brain-api's half; None when spaces are off or eri-brain-api did not answer."""
    from . import brain, spaces
    from .errors import ApiError
    if not spaces.enabled():
        return None
    try:
        d = await brain._req("POST", brain._m("/v1/internal/trash/purge"),
                             json={"days": retention_days()}, timeout=60)
    except ApiError as e:
        log.info("trash: tickets purge skipped (%s)", e.code)
        return None
    return d if isinstance(d, dict) else None


async def purge_once(now: Optional[float] = None) -> Dict[str, Any]:
    out: Dict[str, Any] = {"chats": 0, "tickets": None, "files": None}
    try:
        out["chats"] = purge_chats(now)
    except Exception:  # noqa: BLE001
        log.exception("trash: chats purge failed")
    try:
        from . import attachment_files
        from .history import service as _svc
        out["attachment_files"] = attachment_files.sweep(_svc.store().attachment_ids())
    except Exception:  # noqa: BLE001
        log.exception("trash: attachment files sweep failed")
    out["tickets"] = await purge_tickets()
    if out["tickets"] and (out["tickets"].get("tickets") or out["tickets"].get("comments")):
        from .tickets import files_sweep
        if files_sweep.enabled():
            try:
                out["files"] = await files_sweep.sweep()
            except Exception:  # noqa: BLE001
                log.exception("trash: ticket files sweep failed")
    return out


_LOOP: Optional[asyncio.Task] = None


def _every() -> float:
    try:
        return max(3600.0, float(os.getenv("TRASH_PURGE_S", "86400")))
    except ValueError:
        return 86400.0


async def _loop() -> None:
    await asyncio.sleep(900.0)                     # not at start-up
    while True:
        workers.beat("trash_purge")
        try:
            await purge_once()
        except Exception:  # noqa: BLE001 — the loop must not die
            log.exception("trash purge failed")
        await asyncio.sleep(_every())


def start_worker() -> None:
    global _LOOP
    if not enabled() or (_LOOP is not None and not _LOOP.done()):
        return
    try:
        _LOOP = workers.supervise("trash_purge", _loop, stale_after=_every() + 3600, critical=False)
    except RuntimeError:
        return


async def stop_worker() -> None:
    global _LOOP
    if _LOOP is not None:
        _LOOP.cancel()
        try:
            await _LOOP
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
        _LOOP = None
