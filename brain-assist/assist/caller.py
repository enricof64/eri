# SPDX-License-Identifier: AGPL-3.0-only
"""Who is acting, and with whose credentials (SPEC §31.3).

Second Brain does not decide what a person may do in an external service (Home
Assistant, Jellyfin, Radarr...): the service does, because every call made for
a person carries THAT person's own account (Impostazioni → Moduli collegati).
This module answers the two questions every such tool asks:

- `acting_user(principal, channel)`: whose account. In a private chat it is
  the profile's user; in a SHARED conversation (finding 14) the person writing
  (`principal.speaker`), never the group; in the couple's WhatsApp group the
  sender (`channel.sender_user`, set by brain-assist from the verified WhatsApp
  identity) when they are a person of the registry, else the group itself (a
  shared account may have its own connector, configured by the admin).
- `primary_user()`: the install's primary user, the only one for whom the
  global/environment credentials are a fallback (same rule as mem0-api's
  per-user connectors).
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from . import brain


def _humans(reg: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    return {u: d for u, d in (reg.get("users") or {}).items()
            if (d or {}).get("kind", "human") == "human"}


def acting_user(principal: Any, channel: Optional[Dict[str, Any]] = None,
                reg: Optional[Dict[str, Any]] = None) -> str:
    """The person whose connector credentials a tool call uses ('' = nobody)."""
    if principal is None:
        return ""
    if getattr(principal, "space", None) is not None:
        # SPEC §54.5: in a work space the SPACE's connectors, never the
        # person's (design §2.7: personal credentials reach a work tool only
        # once the person binds them to the space, a later PR)
        return (principal.user_id or "").strip().lower()
    ch = channel or {}
    if ch.get("role") == "couple_group":
        u = str(ch.get("sender_user") or "").strip().lower()
        users = _humans(reg if reg is not None else brain._REG)
        if u and (u in users or not users):
            return u
        return (principal.user_id or "").strip().lower()
    return (getattr(principal, "speaker", "") or principal.user_id or "").strip().lower()


async def primary_user() -> str:
    """authz (SPEC §39.5): the registry's primary user, else the bootstrap
    (BRAIN_DEFAULT_USER), else the first mail owner."""
    from . import authz
    p = authz.primary_user(await brain.registry())
    if p:
        return p
    owners = authz.owners("MAIL_OWNERS")
    return owners[0] if owners else ""
