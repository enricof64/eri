# SPDX-License-Identifier: MPL-2.0
"""When a notification goes out: now, in the digest, or not at all twice (SPEC §775).

Three small rules, all defaults the person can replace (`notify.user_section(uid, "digest")`):

- **Dedup.** The same event is delivered once. An explicit `dedupe_key` (any stable string for the
  event) holds for `NOTIFY_DEDUPE_KEY_S` (6 h); an automatic notification (category `job`/`alert`) with the
  same source, title, text and link holds for `NOTIFY_DEDUPE_S` (2 min): a job retried by a cron, a
  sender that fires twice. The second call returns the first one's id and sends nothing.
- **Digest.** What the server says on its own and nobody is waiting for — proactive infrastructure
  notes (`proactive:*`) and script/diun/n8n pushes (`push:*`) of category `job` — is held and summed up in
  at most two pushes a day (`09:30` and `18:30`, in the instance time zone), never between `22:00` and `07:00`.
  Immediate, always: approvals, answers, timers, alarms (category `alert` or priority `warning`/`critical`),
  reminders, check-ins, the briefing, the newsletter. `NOTIFY_DIGEST=0` turns the digest off.
- **Quiet hours** only delay the digest: it waits for the first slot after 07:00. Nothing else is held.
"""
from __future__ import annotations

import hashlib
import os
import time
from typing import Any, Dict, Optional, Tuple

DIGEST_HEADS = ("proactive", "push")
DEFAULT_TIMES = ("09:30", "18:30")
DEFAULT_QUIET = ("22:00", "07:00")
DEFAULT_TZ = os.getenv("TZ") or "UTC"


def _f(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


def digest_enabled() -> bool:
    return os.getenv("NOTIFY_DIGEST", "1").strip().lower() not in ("0", "false", "no", "off")


def is_digestable(category: str, source: str, priority_hint: str = "") -> bool:
    """Automatic, not urgent, not asked for: the digest's content."""
    if category != "job" or priority_hint in ("warning", "critical"):
        return False
    return (source or "").split(":")[0] in DIGEST_HEADS


def dedupe(user_id: str, category: str, source: str, title: str, body: str, link: str,
           explicit: Optional[str]) -> Tuple[Optional[str], float]:
    """(key, window seconds) or (None, 0): no dedup for what a person typed or asked for."""
    if explicit:
        return hashlib.sha1(f"{user_id}|k|{explicit}".encode()).hexdigest()[:40], _f("NOTIFY_DEDUPE_KEY_S", 21600)
    if category in ("job", "alert") and _f("NOTIFY_DEDUPE_S", 120) > 0:
        raw = f"{user_id}|{source}|{title}|{body}|{link}"
        return hashlib.sha1(raw.encode()).hexdigest()[:40], _f("NOTIFY_DEDUPE_S", 120)
    return None, 0.0


def window_start(window: float, now: Optional[float] = None) -> float:
    return (now or time.time()) - window


def settings(prefs: Dict[str, Any]) -> Dict[str, Any]:
    """Effective digest settings: the person's block over the defaults."""
    times = [t for t in (prefs.get("times") or []) if _hhmm(t)][:2] or list(DEFAULT_TIMES)
    quiet = prefs.get("quiet") if isinstance(prefs.get("quiet"), (list, tuple)) and len(prefs.get("quiet")) == 2 \
        and all(_hhmm(x) for x in prefs.get("quiet")) else list(DEFAULT_QUIET)
    return {"enabled": digest_enabled() if prefs.get("enabled") is None else bool(prefs.get("enabled")),
            "times": sorted(times), "quiet": list(quiet), "tz": os.getenv("NOTIFY_TZ", DEFAULT_TZ)}


def _hhmm(t: Any) -> bool:
    try:
        h, m = str(t).split(":")
        return len(h) == 2 and len(m) == 2 and 0 <= int(h) < 24 and 0 <= int(m) < 60
    except ValueError:
        return False


def minutes(t: str) -> int:
    h, m = t.split(":")
    return int(h) * 60 + int(m)


def in_quiet(minute_of_day: int, quiet) -> bool:
    a, b = minutes(quiet[0]), minutes(quiet[1])
    if a == b:
        return False
    return a <= minute_of_day < b if a < b else (minute_of_day >= a or minute_of_day < b)
