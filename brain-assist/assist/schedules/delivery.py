# SPDX-License-Identifier: AGPL-3.0-only
"""Where the result of a scheduled task goes (SPEC §876, design 2026-12-11 unified schedules, phase 2).

A schedule may carry a `delivery` list: any of `push`, `chat`, `whatsapp`, `mail`.

- No list (NULL, the default): exactly what a schedule did before this existed. The result is posted in the
  schedule's chat and ONE `notify()` of category `job` goes out on the channel the person chose for that
  category (Settings > Notifications).
- An explicit list: the chat post stays (history and audit: it is always made, whatever the list), and the
  notification goes ONLY to the listed channels: `push`, `whatsapp` (the person's own WhatsApp chat, through the
  existing `notify()` path: no new send authority) or both. No channel fallback: a person who asked for push
  only never gets a WhatsApp because the push failed. A list without `push` and `whatsapp` is «chat only».
- `mail` (SPEC §899, phase 6) goes to the recipients the person typed and confirmed, from the assistant's own mailbox; it is
  refused unless `AUTOMATIONS_MAIL_ENABLED` is on and that mailbox is configured.

Everything here is behind `AUTOMATIONS_DELIVERY_ENABLED` (off by default). With the switch off the field is not
stored, not shown and not read: the runner takes the old path.
"""
from __future__ import annotations

import os
from typing import Any, Dict, Iterable, List, Optional, Tuple

CHANNELS = ("push", "chat", "whatsapp", "mail")
SENDABLE = ("push", "chat", "whatsapp", "mail")  # `mail` (SPEC §899) is sent by `deliver_mail`, not by `notify()`
DEFAULT = ["chat", "push"]                      # what an unset list means (push follows the category preference)


def enabled() -> bool:
    return os.getenv("AUTOMATIONS_DELIVERY_ENABLED", "").strip().lower() in ("1", "true", "yes", "on")


def normalize(items: Optional[Iterable[str]]) -> Optional[List[str]]:
    """The list in canonical order, without duplicates; None stays None (= the default)."""
    if items is None:
        return None
    seen = {str(x).strip().lower() for x in items}
    return [c for c in CHANNELS if c in seen]


def stored(sch: Dict[str, Any]) -> Optional[List[str]]:
    """The explicit list of a stored schedule, or None when it has none (or the switch is off)."""
    if not enabled():
        return None
    v = sch.get("delivery")
    if not isinstance(v, list):
        return None
    return [c for c in CHANNELS if c in v and c in SENDABLE]


def effective(sch: Dict[str, Any]) -> List[str]:
    """What the API shows: the explicit list, or the default."""
    v = stored(sch)
    return list(DEFAULT) if v is None else v


def notify_args(sch: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Extra keyword arguments for `notify.notify` and whether to notify at all.

    Returns `{}` for the default (call `notify` exactly as before), `None` for «chat only» (do not notify), or
    `{"channel": ..., "fallback": False}` for an explicit choice."""
    v = stored(sch)
    if v is None:
        return {}
    ch = [c for c in v if c in ("push", "whatsapp")]
    if not ch:
        return None
    return {"channel": "both" if len(ch) == 2 else ch[0], "fallback": False}


def outcome(posted: bool, res: Any, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Per-sink result stored on the run: `ok`, `error`, `skipped`. Channel names and outcomes only, never a
    body or an address. `res` is the `DeliveryResult` of the notification, or None when none was sent."""
    out: Dict[str, str] = {"chat": "ok" if posted else "skipped"}
    for name, r in (getattr(res, "channels", None) or {}).items():
        out[str(name)] = "ok" if (r or {}).get("ok") else "error"
    out.update(extra or {})                       # the mail sink (SPEC §899): `mail`, and `mail_pdf` when no PDF was made
    return out


def check(delivery: Optional[List[str]], *, work_space: bool, mail_available: bool = False) -> Tuple[Optional[str], Optional[str]]:
    """(error code, message) for a list the API refuses, else (None, None)."""
    if delivery is None:
        return None, None
    if "mail" in delivery:
        if work_space:
            return "schedule.delivery_work", "a work-space task never goes to a personal channel such as mail"
        if not mail_available:
            return "schedule.delivery_mail", "mail delivery is not available on this server"
    if work_space and "whatsapp" in delivery:
        return "schedule.delivery_work", "a work-space task never goes to a personal channel such as WhatsApp"
    return None, None
