# SPDX-License-Identifier: MPL-2.0
"""Triage switches (SPEC §1002.2). ``TICKETS_TRIAGE=off|draft|auto``: default ``draft`` (replies wait for a person);
a tracker's ``meta.triage`` overrides it for that tracker. Anything else is ignored."""
from __future__ import annotations

import os
from typing import Any, Dict, Mapping, Optional

MODES = ("off", "draft", "auto")
DEFAULT_MODE = "draft"


def global_mode() -> str:
    v = (os.getenv("TICKETS_TRIAGE") or "").strip().lower()
    return v if v in MODES else DEFAULT_MODE


def mode_for(tracker_meta: Optional[Mapping[str, Any]] = None) -> str:
    v = str((tracker_meta or {}).get("triage") or "").strip().lower()
    return v if v in MODES else global_mode()


def tracker_opted_in(tracker_meta: Optional[Mapping[str, Any]]) -> bool:
    """The tracker itself names draft or auto: the only way a tracker set to ``inbound_only`` may carry triage replies
    (every other outbound write stays blocked)."""
    return str((tracker_meta or {}).get("triage") or "").strip().lower() in ("draft", "auto")


def docs_hosts() -> frozenset:
    return frozenset(h.strip().lower() for h in (os.getenv("TICKETS_TRIAGE_DOCS_HOSTS") or "").split(",") if h.strip())


def _int(name: str, default: int) -> int:
    try:
        v = int(os.getenv(name, default))
    except ValueError:
        return default
    return v if v > 0 else default


def run_timeout_s() -> int:
    """Wall-clock cap of one sandbox run."""
    return min(_int("TICKETS_TRIAGE_RUN_TIMEOUT_S", 900), 3600)


def queue_max() -> int:
    return min(_int("TICKETS_TRIAGE_QUEUE_MAX", 50), 500)


def repro_on() -> bool:
    """``TICKETS_TRIAGE_REPRO=on`` enables the reproduction stage; default OFF. Even on, it needs a runner that declares
    the `isolated` profile (ADR 0016): the ordinary ERI Code sandbox must never execute a stranger's issue."""
    return (os.getenv("TICKETS_TRIAGE_REPRO") or "").strip().lower() in ("on", "1", "true", "yes")
