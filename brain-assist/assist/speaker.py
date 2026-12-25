# SPDX-License-Identifier: MPL-2.0
"""The assistant's name where it SPEAKS (notifications, approval cards, auto-replies, signatures).

Rule: when the assistant says or does something, the text carries the name of the assistant of the PERSON
the message is for (or of the owner, for an outward-facing mail/WhatsApp reply). The product, the modules
(ERI Brain, ERI Note, ERI Finance...) and the platform keep the fixed name «ERI».

`speaker_name(person)` is the one door. It asks `config.assistant_name(person)` (user > instance > «ERI») and
falls back to the instance value while the per-person resolver is not there, so callers never need to care.
The name is untrusted text: insert it with `.replace`/an f-string once, never into a template that is
formatted again.
"""
from __future__ import annotations

from typing import Optional


def speaker_name(person: Optional[str] = None) -> str:
    from . import config
    try:
        name = config.assistant_name(person) if person else config.assistant_name()
    except TypeError:                      # the instance-only version of the resolver
        name = config.assistant_name()
    except Exception:  # noqa: BLE001 — a notification must never fail because of a name
        name = ""
    return (name or "ERI").strip() or "ERI"


def fill(text: str, person: Optional[str] = None, *, name: Optional[str] = None) -> str:
    """Replace the `{name}` placeholder of a catalogue text with the speaker's name (single pass)."""
    return text.replace("{name}", name if name is not None else speaker_name(person))
