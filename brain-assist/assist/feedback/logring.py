# SPDX-License-Identifier: AGPL-3.0-only
"""The last brain-assist warnings, in memory, for the «Non va» trace (SPEC §152).

A logging handler keeps the last `RING` WARNING-or-worse records of the
brain-assist loggers (message cut to 300 characters). The trace takes only
the lines that name the turn (its turn id, conversation id or job ids), in the
turn's time window: never lines about another person's turns. Nothing is
written to disk; a restart empties it.
"""
from __future__ import annotations

import collections
import logging
import threading
from typing import Deque, Iterable, List, Tuple

RING = 2000
LINE_CHARS = 300
MAX_LINES = 20
_PREFIXES = ("brain-assist", "brain_assist", "assist")

_BUF: Deque[Tuple[float, str, str, str]] = collections.deque(maxlen=RING)
_LOCK = threading.Lock()
_INSTALLED: List["_Handler"] = []


class _Handler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        if not record.name.startswith(_PREFIXES):
            return
        try:
            msg = record.getMessage()
        except Exception:  # noqa: BLE001 — a bad format string is not our problem here
            msg = str(record.msg)
        with _LOCK:
            _BUF.append((record.created, record.levelname, record.name, msg[:LINE_CHARS]))


def install() -> None:
    """Once per process, on the root logger (records of every module reach it)."""
    if _INSTALLED:
        return
    h = _Handler(level=logging.WARNING)
    logging.getLogger().addHandler(h)
    _INSTALLED.append(h)


def reset() -> None:
    """Tests only."""
    with _LOCK:
        _BUF.clear()


def matching(needles: Iterable[str], since: float, until: float) -> List[str]:
    """Lines in [since, until] that contain one of `needles` (ids, never text)."""
    keys = [n for n in needles if n and len(n) >= 6]
    if not keys:
        return []
    with _LOCK:
        rows = list(_BUF)
    out = []
    for t, level, name, msg in rows:
        if since <= t <= until and any(k in msg for k in keys):
            out.append(f"{level} {name}: {msg}")
    return out[-MAX_LINES:]
