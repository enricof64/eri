# SPDX-License-Identifier: MPL-2.0
"""Shared flags, error helpers and goal validation for the ticket modules."""
from __future__ import annotations

import os
from typing import Any, Mapping, Optional

from fastapi import HTTPException

from brain_core.scopes import tickets as tk


#: SPEC §69: local changes of synced tickets write the tracker outbox in their
#: own transaction — on once eri-brain-api has the 0010 tables (server.py sets it).
OUTBOX = {"on": False}


#: SPEC §74: deletes go to the trash once the 0011 columns exist (server.py
#: sets it at start). Off — a database without 0011 — deletes stay permanent
#: as before, and the trash routes answer 503 `trash.unavailable`.
TRASH = {"on": False}


TRASH_VERSION = "0011_trash"


#: Days a trashed ticket or comment is kept before the daily purge.
TRASH_RETENTION_DEFAULT = 30


#: SPEC §106.1: project goals once 0013 is applied (server.py sets it).
GOALS = {"on": False}


GOALS_VERSION = "0013_ticket_goals"


#: SPEC §778: card order and agent prompt once 0022 is applied (server.py sets it).
BOARD = {"on": False}


BOARD_VERSION = "0022_ticket_board"


#: Quarantine of external tracker text (0043, SECURITY.md «Tracker sync (public repos)»): on once
#: the column exists (mounts.py sets it). Off, nothing is quarantined and the sync's `quarantine`
#: policy behaves as `drop`.
QUARANTINE = {"on": False}


QUARANTINE_VERSION = "0043_ticket_quarantine"


def _saved_trash_days() -> str:
    try:
        import instance_settings
        values, _pins = instance_settings.stored_and_pins()
        v = values.get("trash_retention_days")
        return str(v) if isinstance(v, int) and not isinstance(v, bool) else ""
    except Exception:  # noqa: BLE001 - never decides retention by accident
        return ""


def trash_retention_days(env: Optional[Mapping[str, str]] = None) -> int:
    """`TRASH_RETENTION_DAYS` (default 30, 1–3650; garbage = the default)."""
    raw = str((os.environ if env is None else env).get("TRASH_RETENTION_DAYS") or "").strip()
    if not raw and env is None:
        raw = _saved_trash_days()       # the Retention setting stands in for an unset variable (SPEC 0841)
    try:
        v = int(raw)
    except ValueError:
        return TRASH_RETENTION_DEFAULT
    return v if 1 <= v <= 3650 else TRASH_RETENTION_DEFAULT


def _live(a: str = "t") -> str:
    """The «not in the trash» predicate of a ticket / comment alias."""
    return f" AND {a}.deleted_at IS NULL" if TRASH["on"] else ""


def _visible(a: str = "t") -> str:
    """Quarantine (0043): what an agent-facing read may see. A quarantined row (pending or
    dismissed) is hidden here; only the owner's review routes read it, on purpose."""
    return f" AND {a}.quarantine IS NULL" if QUARANTINE["on"] else ""


def _flag(env: Mapping[str, str], name: str) -> bool:
    return str(env.get(name, "")).strip().lower() in ("1", "true", "yes", "on")


def _err(status: int, code: str, msg: str) -> HTTPException:
    return HTTPException(status, msg, headers={"X-Error-Code": code})


def _from(e: Exception) -> HTTPException:
    return _err(getattr(e, "status", 422), getattr(e, "code", "tickets.invalid"), str(e))


def _iso(v: Any) -> Any:
    return v.isoformat() if hasattr(v, "isoformat") else v


# ── Goal validation helpers (SPEC §106.1) ────────────────────────────────────────

def clean_goal_title(value: str) -> str:
    """Validate and clean a goal title (1–120 chars)."""
    s = str(value or "").strip() if value else ""
    if not (1 <= len(s) <= 120):
        raise tk.TicketError("goals.bad_title", "Goal title must be 1–120 characters")
    return s


def clean_goal_description(value: str) -> str:
    """Validate and clean a goal description (≤4000 bytes)."""
    s = str(value or "").strip() if value else ""
    if len(s.encode("utf-8")) > 4000:
        raise tk.TicketError("goals.bad_description", "Goal description must be ≤4000 bytes")
    return s


def clean_goal_status(value: str) -> str:
    """Validate goal status."""
    s = str(value or "active").strip().lower()
    if s not in ("active", "done", "dropped"):
        raise tk.TicketError("goals.bad_status", "Goal status must be one of: active, done, dropped")
    return s
