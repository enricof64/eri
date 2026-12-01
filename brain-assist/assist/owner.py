# SPDX-License-Identifier: AGPL-3.0-only
"""Who the installation's owner is, without names in the source.

Before, a dozen defaults hard-wired the author's id and name
(`OPS_OWNERS`, `MAIL_OWNERS`, `BIRTHDAY_USERS`, the push routes, the texts «chiedo
l'approvazione a …»). Now they all go through here:

  user_id: primary user of the registry (cache of brain.registry(), if already
           read) > `BRAIN_DEFAULT_USER` (cold start only / registry
           without a primary) > "owner" — see assist/authz.py (SPEC §39.5):
           the registry is the source of truth, the environment only the bootstrap
  name:    `BRAIN_OWNER_NAME` > that user's display_name in the registry >
           "il proprietario"

The functions are synchronous and do no I/O: they read only the registry cache.
Before the registry has been read (cold start) the environment or the neutral
fallback applies; an installation that wants deterministic behavior
sets `BRAIN_DEFAULT_USER` (and `BRAIN_OWNER_NAME`).
"""
from __future__ import annotations

import os
from typing import List

FALLBACK_USER = "owner"
FALLBACK_NAME = "il proprietario"


def _reg() -> dict:
    try:
        from . import brain
        return brain._REG
    except Exception:  # noqa: BLE001 - never block on the cache
        return {}


def user_id() -> str:
    from . import authz
    return authz.primary_user(_reg()) or FALLBACK_USER


def name() -> str:
    env = (os.getenv("BRAIN_OWNER_NAME") or "").strip()
    if env:
        return env
    u = (_reg().get("users") or {}).get(user_id()) or {}
    return str(u.get("display_name") or "").strip() or FALLBACK_NAME


def static_name() -> str:
    """For texts fixed at import time (tool descriptions, labels):
    only the environment, because the registry has not yet been read at that point
    and the prompt prefix must stay stable from one turn to the next."""
    return (os.getenv("BRAIN_OWNER_NAME") or "").strip() or FALLBACK_NAME


def with_prep(prep: str, who: str) -> str:
    """«a»/«di» + name, with the right article for the neutral fallback:
    «a Anna», but «al proprietario» / «del proprietario»."""
    if who == FALLBACK_NAME:
        return {"a": "al proprietario", "di": "del proprietario"}.get(prep, f"{prep} {who}")
    return f"{prep} {who}"


def users_from_env(var: str) -> List[str]:
    """CSV of user_ids from `var`; empty or missing -> [user_id()]
    (authz.owners: a single rule for all the per-function lists)."""
    from . import authz
    return list(authz.owners(var))
