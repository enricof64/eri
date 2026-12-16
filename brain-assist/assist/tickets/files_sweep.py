# SPDX-License-Identifier: MPL-2.0
"""Sweep of ticket attachment files nobody references any more (SPEC §64).

The bytes of an attachment live on brain-assist's disk (§61.2), its metadata
in eri-brain-api. Deleting a ticket in eri-brain-api (or a space's whole project, or a
rollback of 0008) removes the rows but cannot reach the files. This worker,
every `TICKET_FILES_SWEEP_S` (default 6 h; `TICKET_FILES_SWEEP=0` turns it
off), lists the files under `TICKET_FILES_DIR`, asks eri-brain-api which ids still
exist (`POST /v1/internal/tickets/attachments/known`, service credential, ids
only) and removes the others.

Fail-safe by construction:

* a file is removed only when eri-brain-api ANSWERED and did not list its id — any
  error (spaces off, eri-brain-api down, the table missing) removes nothing;
* only names the upload writes (`ta_<ulid>`, `ta_<ulid>.part`) inside a space
  folder (`ws_<ulid>`) are ever considered; symlinks are skipped;
* a grace period (`TICKET_FILES_GRACE_S`, default 1 h, on the file's mtime):
  an upload writes the file before registering it, and a `.part` left by a
  crash is cleaned only once it is that old;
* empty space folders are removed too.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from typing import Dict, List, Optional

from .. import brain, spaces, workers
from ..errors import ApiError

log = logging.getLogger("brain-assist.tickets.sweep")

_SPACE_RE = re.compile(r"ws_[0-9A-HJKMNP-TV-Z]{26}")
_FILE_RE = re.compile(r"(ta_[0-9A-HJKMNP-TV-Z]{26})(\.part)?")
BATCH = 500


def _num(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


def enabled() -> bool:
    return spaces.enabled() and os.getenv("TICKET_FILES_SWEEP", "1").strip().lower() not in (
        "0", "false", "no", "off")


def _candidates(root: str, grace_s: float, now: float) -> Dict[str, List[str]]:
    """{attachment id: [paths]} of the files old enough to be judged."""
    out: Dict[str, List[str]] = {}
    if not os.path.isdir(root):
        return out
    for sd in sorted(os.listdir(root)):
        d = os.path.join(root, sd)
        if not _SPACE_RE.fullmatch(sd) or os.path.islink(d) or not os.path.isdir(d):
            continue
        for f in sorted(os.listdir(d)):
            m = _FILE_RE.fullmatch(f)
            p = os.path.join(d, f)
            if not m or os.path.islink(p) or not os.path.isfile(p):
                continue
            try:
                if now - os.path.getmtime(p) < grace_s:
                    continue
            except OSError:
                continue
            out.setdefault(m.group(1), []).append(p)
    return out


async def _known(ids: List[str]) -> Optional[set]:
    """The ids eri-brain-api still knows; None = no answer (remove nothing)."""
    known: set = set()
    for i in range(0, len(ids), BATCH):
        try:
            d = await brain._req("POST", brain._m("/v1/internal/tickets/attachments/known"),
                                 json={"ids": ids[i:i + BATCH]}, timeout=15)
        except ApiError as e:
            log.info("ticket files sweep: skipped (%s)", e.code)
            return None
        if not isinstance(d, dict) or not isinstance(d.get("known"), list):
            return None
        known.update(str(x) for x in d["known"])
    return known


async def sweep(now: Optional[float] = None) -> Dict[str, int]:
    """One pass: `{checked, removed, kept}`; nothing removed on any doubt."""
    from ..work_hub import files_dir
    root = files_dir()
    t = time.time() if now is None else now
    cands = _candidates(root, max(0.0, _num("TICKET_FILES_GRACE_S", 3600)), t)
    stats = {"checked": len(cands), "removed": 0, "kept": 0}
    if not cands:
        return stats
    known = await _known(sorted(cands))
    if known is None:
        stats["kept"] = len(cands)
        return stats
    for aid, paths in cands.items():
        if aid in known:
            # a registered file is kept; a leftover `.part` of it is not
            for p in paths:
                if p.endswith(".part"):
                    _remove(p, stats)
            stats["kept"] += 1
            continue
        for p in paths:
            _remove(p, stats)
    for sd in os.listdir(root):
        d = os.path.join(root, sd)
        if _SPACE_RE.fullmatch(sd) and os.path.isdir(d) and not os.path.islink(d) and not os.listdir(d):
            try:
                os.rmdir(d)
            except OSError:
                pass
    if stats["removed"]:
        log.info("ticket files sweep: %d files removed", stats["removed"])
    return stats


def _remove(path: str, stats: Dict[str, int]) -> None:
    try:
        os.unlink(path)
        stats["removed"] += 1
    except OSError:
        pass


_LOOP: Optional[asyncio.Task] = None


async def _loop() -> None:
    every = max(300.0, _num("TICKET_FILES_SWEEP_S", 6 * 3600))
    await asyncio.sleep(min(every, 600.0))          # not at start-up: the deploy has enough to do
    while True:
        workers.beat("ticket_files_sweep")
        try:
            await sweep()
        except Exception:  # noqa: BLE001 — the loop must not die
            log.exception("ticket files sweep failed")
        await asyncio.sleep(every)


def start_worker() -> None:
    global _LOOP
    if not enabled() or (_LOOP is not None and not _LOOP.done()):
        return
    try:
        every = max(300.0, _num("TICKET_FILES_SWEEP_S", 6 * 3600))
        _LOOP = workers.supervise("ticket_files_sweep", _loop, stale_after=every + 1800, critical=False)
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
