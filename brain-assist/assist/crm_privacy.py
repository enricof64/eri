# SPDX-License-Identifier: AGPL-3.0-only
"""Who may read the `sensibile` Monica fact notes (SPEC §190.4).

One decision, in one place. A note tagged `sensibile` (a fact a contact told the
owner in a 1:1 chat) is shown only to the OWNER of that CRM, in the personal
space, in a private context: the app (own, authenticated) or the owner's private
chat. Never in a group chat, a couple/secretary chat, a work space, a shared
chat folder, a shared-scope conversation, or to another user.

Default-deny: everything not listed here keeps calling `brain.contact()` without
`include_sensitive` and mem0-api strips the notes.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

PRIVATE_ROLES = ("owner",)          # WhatsApp: the owner's own chat. `partner` is another person: no.


def sensitive_allowed(principal: Any, channel: Optional[Dict[str, Any]] = None,
                      user_id: Optional[str] = None) -> bool:
    """`user_id`: whose CRM is read (None = the principal's own)."""
    if principal is None:
        return False
    uid = (user_id or getattr(principal, "user_id", "") or "").strip().lower()
    if not uid or uid != (getattr(principal, "user_id", "") or "").strip().lower():
        return False                                # another user's CRM
    if getattr(principal, "space", None) is not None:
        return False                                # work space
    if getattr(principal, "shared_folder", None):
        return False                                # shared chat folder
    if getattr(principal, "speaker", ""):
        return False                                # shared-scope conversation
    if channel:
        if channel.get("channel") == "whatsapp" and channel.get("role") not in PRIVATE_ROLES:
            return False                            # partner, couple group, secretary
        if channel.get("group") or channel.get("is_group"):
            return False
    return True
