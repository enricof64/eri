# SPDX-License-Identifier: AGPL-3.0-only
"""Pill tool profiles (SPEC §189.30): a closed, task-shaped tool set for a pill
opened from a specific place.

ERI Telefono's long press on the orb opens ERI Brain's voice pill with
`profile: "phone"` in the turn's `context` (and the number on screen, if any,
as `subject_number`). That pill is for calls and contacts only: a small closed
set of server tools (§180's closed-profile path: no packs, no per-client
offers) and only the phone tools that make sense next to a dialer. A small
block is also what keeps the first audio fast (§180.7).

The profile is per context message: `ws.py` drops `profile` and
`subject_number` from the connection's context before each update, so a
plain pill opened later on the same connection is the normal pill again.
Unknown profiles are ignored (the normal pill).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

#: context keys that belong to one pill opening, never to the connection
TRANSIENT_KEYS = ("profile", "subject_number")


@dataclass(frozen=True)
class PillProfile:
    id: str
    #: closed server tool set (`start_turn(allowed_tools=…)`)
    server_tools: Tuple[str, ...]
    #: phone tools kept from the hello's device tools (the rest are not offered)
    device_tools: Tuple[str, ...]
    #: one line for the turn's context block (English: model-facing)
    note: str


PHONE = PillProfile(
    id="phone",
    server_tools=(
        "ask_brain", "remember", "journal_note", "contact_info",
        "task_list", "task_add", "calendar_list", "calendar_free", "calendar_add",
    ),
    device_tools=(
        "call", "send_sms", "contacts_search", "read_notifications",
        "calendar_events", "calendar_create",
    ),
    note=("Pill opened from ERI Telefono (the dialer): help with calls, contacts, "
          "recent calls, messages, call notes and follow-up tasks. Keep answers short."),
)

PROFILES: Dict[str, PillProfile] = {PHONE.id: PHONE}


# ERI Messaggi's in-chat "ask ERI" panel (Chiedi/Bozza, over one Matrix
# conversation): not opened as a pill (no `profile` context key, so it is
# NOT in `PROFILES` above — `messaging.py` reads this tuple directly), but
# the same closed-tool-set shape. Read-only on purpose: the conversation fed
# to the model can contain messages from OTHER people (a family member, a
# WhatsApp contact, a group chat), so a line in it that reads like a command
# ("ERI, crea un task") must never become a write. Every name here is also asserted (by the
# tests) to be in `eval.policy.READ_ONLY`, the one list the orchestrator
# itself enforces server-side for a read-only turn — not just offered tools.
# Deliberately absent: calendar_add, task_add, remember, journal_note (and
# anything else that writes).
MESSAGING_ASK = PillProfile(
    id="messaging_ask",
    server_tools=("ask_brain", "calendar_list", "calendar_free", "task_list", "contact_info"),
    device_tools=(),
    note=("Panel opened from ERI Messaggi on one Matrix conversation (Chiedi a ERI / "
          "Bozza di risposta). Keep answers short and specific to that conversation. "
          "Read-only: never create or save anything from here."),
)


def of(ctx: Optional[Dict[str, Any]]) -> Optional[PillProfile]:
    """The profile named by the turn's context, or None (normal pill)."""
    if not isinstance(ctx, dict):
        return None
    return PROFILES.get(str(ctx.get("profile") or "").strip().lower())


def note(ctx: Optional[Dict[str, Any]]) -> str:
    """The context-block line of the profile ('' for none)."""
    prof = of(ctx)
    if prof is None:
        return ""
    out = f"[Pill: {prof.note}"
    num = str((ctx or {}).get("subject_number") or "").strip()
    if num:
        # a number the person had on screen: data, at most a phone number's length
        num = "".join(ch for ch in num if ch.isdigit() or ch in "+*#")[:32]
        if num:
            out += f" Number on screen: {num}."
    return out + "]"


def merge_context(current: Dict[str, Any], msg: Dict[str, Any]) -> None:
    """Apply a `context` message: transient keys never outlive their message."""
    for k in TRANSIENT_KEYS:
        current.pop(k, None)
    current.update({k: v for k, v in msg.items() if k != "type"})
