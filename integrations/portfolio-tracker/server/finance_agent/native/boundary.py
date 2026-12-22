# SPDX-License-Identifier: MPL-2.0
"""The hard boundary of the history import (SPEC §934): history is strictly BEFORE the date, the native feed is FROM it.

One date, no per-source merge: a movement is on exactly one side. There is no default and no environment variable: the
operator passes the date on the command line of every run, so a stale setting can never move it silently.
"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from datetime import date
from typing import Dict, Optional


class BoundaryError(ValueError):
    pass


@dataclass(frozen=True)
class Boundary:
    day: date

    @classmethod
    def parse(cls, text: Optional[str], today: Optional[date] = None) -> "Boundary":
        if not text:
            raise BoundaryError("--boundary YYYY-MM-DD is required (history is imported strictly before it)")
        try:
            d = date.fromisoformat(text.strip())
        except ValueError:
            raise BoundaryError("--boundary must be a date like 2026-07-01") from None
        if today is not None and d > today:
            raise BoundaryError("the boundary is in the future: nothing could be native from that day")
        return cls(d)

    def is_history(self, d: date) -> bool:
        """True = the legacy side (`d < boundary`). The complement is native: no day is on both sides."""
        return d < self.day

    def is_native(self, d: date) -> bool:
        return d >= self.day


# ── the recorded boundary of each account ──────────────────────────────────
# `boundary_for(native_account_id)` is SYNCHRONOUS on purpose (the native -> wrapper feed calls it per account): it reads a
# small host file, `FINANCE_HISTORY_BOUNDARIES_FILE`, JSON `{"<native account id>": "YYYY-MM-DD"}` (ids and dates only, no
# movement). The history commit writes it (`set_boundary`); an unset variable, a missing file or an unknown account is
# None, which every consumer must read as "no history was imported: do nothing" (fail closed).

ENV_FILE = "FINANCE_HISTORY_BOUNDARIES_FILE"


def _path(env: Optional[Dict[str, str]] = None) -> str:
    return ((os.environ if env is None else env).get(ENV_FILE) or "").strip()


def _load(path: str) -> Dict[str, str]:
    try:
        with open(path, encoding="utf-8") as fh:
            d = json.load(fh)
        return {str(k): str(v) for k, v in d.items()} if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def boundary_for(native_account_id: str, env: Optional[Dict[str, str]] = None) -> Optional[date]:
    path = _path(env)
    raw = _load(path).get(native_account_id) if path else None
    try:
        return date.fromisoformat(raw) if raw else None
    except ValueError:
        return None


def set_boundary(native_account_id: str, day: date, env: Optional[Dict[str, str]] = None) -> None:
    """Record the boundary of an account (atomic write, mode 0600). Refuses to change an already recorded, different date:
    moving it would put rows on both sides; the operator edits the file by hand after a purge."""
    path = _path(env)
    if not path:
        raise BoundaryError(f"{ENV_FILE} is not set: the boundary cannot be recorded for the native -> wrapper feed")
    cur = _load(path)
    old = cur.get(native_account_id)
    if old and old != day.isoformat():
        raise BoundaryError("a different boundary is already recorded for this account")
    cur[native_account_id] = day.isoformat()
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", prefix=".boundaries-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(cur, fh, indent=1, sort_keys=True)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
