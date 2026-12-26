# SPDX-License-Identifier: MPL-2.0
"""ONE shared daily ceiling on unattended outbound mail (audit 26/12, M3).

Every unattended path (secretary reply, profile reply, owner-intake reply, the fixed abuse-report reply) keeps its own counters; together
they were bounded only by their sum. This module is the common limit: each path asks `allow()` before it sends and calls `record()`
after. The ceiling is `MAIL_BOT_MAX_PER_DAY` (default 60; `0` = no ceiling) over a rolling 24 h. A hit is an audit event
(`bot_cap.hit`, at most one row an hour) and the mail is simply left for the next run: nothing is dropped. State is a small JSON list of
timestamps (no addresses, no content), written atomically; an unreadable file counts as empty (the per-path limits still apply).
"""
from __future__ import annotations

import json
import logging
import os
import time
from typing import List, Optional

log = logging.getLogger("brain-assist.mail-bot-cap")
KEEP_S = 86400
_LAST_AUDIT = {"at": 0.0}


def limit() -> int:
    try:
        return max(0, int(os.getenv("MAIL_BOT_MAX_PER_DAY", "60")))
    except ValueError:
        return 60


def _path() -> str:
    return os.getenv("MAIL_BOT_CAP_STATE", "/data/mail_bot_cap.json")


def _load() -> List[float]:
    try:
        with open(_path(), encoding="utf-8") as f:
            d = json.load(f)
        return [float(t) for t in (d.get("sent") or [])] if isinstance(d, dict) else []
    except (OSError, ValueError, TypeError):
        return []


def used(now: Optional[float] = None) -> int:
    now = time.time() if now is None else now
    return len([t for t in _load() if now - t < KEEP_S])


def allow(path: str, now: Optional[float] = None, pending: int = 0) -> bool:
    """True when one more unattended send fits under the ceiling. `pending` = sends a dry run would have made. A refusal is audited."""
    cap = limit()
    now = time.time() if now is None else now
    if cap == 0 or used(now) + pending < cap:
        return True
    if now - _LAST_AUDIT["at"] >= 3600:
        _LAST_AUDIT["at"] = now
        log.warning("mail bot daily cap reached (%s): %s is deferred", cap, path)
        try:
            from . import mail_profiles
            mail_profiles.audit("mail-bot", "bot_cap.hit", path=path, cap=cap, used=used(now))
        except Exception:  # noqa: BLE001 - the refusal never depends on the audit
            pass
    return False


def record(path: str, now: Optional[float] = None) -> None:
    now = time.time() if now is None else now
    keep = [t for t in _load() if now - t < KEEP_S] + [now]
    p = _path()
    tmp = f"{p}.{os.getpid()}.tmp"
    try:
        os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"sent": keep[-5000:]}, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    except OSError:
        log.warning("mail bot cap state not writable")
