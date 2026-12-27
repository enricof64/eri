# SPDX-License-Identifier: MPL-2.0
"""Which task store a person uses, from THEIR connectors (no names in code).

Order (first match wins):

1. connector `tasks` of the person (`packages/brain_core/connectors/tasks.py`):
   `backend` names a registered store (`registry.py`, each adapter declares
   its own `STORE`): the store's builder reads the person's connectors (e.g.
   vikunja: `vikunja_url` + `vikunja_token`, without a token → not configured,
   never a fallback; caldav: `tasks`, else `caldav`, else `nextcloud`
   connector); an empty or unknown `backend` uses the default store (caldav);
2. the builder returns nothing → not configured (`reason: not_linked`).

The install's single legacy Vikunja account (eri-brain-api's `VIKUNJA_TOKEN`,
`TASKS_LEGACY_VIKUNJA`) is no longer a task store here: removed on
2026-10-13, after the migration of ADR 0001.

0. `TASKS_BACKEND=pim` (operator, default unset) comes before all of this: every person, a shared scope included, resolves
   to their own task lists in eri-pim (`pimstore.py`), signed by the Brain, whatever connectors they hold. `kind` stays
   `caldav` (the public value of `backend`: the store speaks CalDAV and the apps read capabilities, not a name).

A shared account (e.g. `family`) has no tasks unless it has its own connector:
a fallback folder inside somebody else's Nextcloud is never used here.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

from .. import docstores
from ..dates import tz as home_tz
from . import pimstore, registry
from .backend import TaskBackend
from .caldav import _caldav_creds  # noqa: F401 — migrate.py

log = logging.getLogger("brain-assist.tasks")


@dataclass
class Resolved:
    backend: Optional[TaskBackend]
    kind: str                       # a registered store slug | ""
    reason: Optional[str] = None    # not_linked | ... when backend is None
    default_list: str = ""          # list NAME preferred for new tasks (connector field)


async def _conf(service: str, user_id: str) -> Dict[str, Any]:
    d = await docstores._connection(service)
    cfg = (d.get("users") or {}).get(user_id) or {}
    return cfg if isinstance(cfg, dict) else {}


_CACHE: Dict[str, Tuple[float, Resolved]] = {}
TTL_S = 60.0


def reset_cache() -> None:
    _CACHE.clear()


async def resolve(user_id: str) -> Resolved:
    key = ("pim:" if pimstore.enabled() else "") + user_id      # flipping TASKS_BACKEND never serves the other store's answer
    hit = _CACHE.get(key)
    if hit and hit[0] > time.time():
        return hit[1]
    r = await _resolve(user_id)
    _CACHE[key] = (time.time() + TTL_S, r)
    return r


async def _resolve(user_id: str) -> Resolved:
    tz = home_tz()
    if pimstore.enabled():
        # TASKS_BACKEND=pim: ERI's own task lists for EVERYONE, no connector needed; a stored external `tasks`
        # connector is left alone (and ignored) while the flag is on. Not a person's name: nothing to build.
        b = pimstore.build(user_id, tz)
        return Resolved(b, "caldav", None) if b is not None else Resolved(None, "", "not_linked")
    tasks_cfg = await _conf("tasks", user_id)
    choice = str(tasks_cfg.get("backend") or "").strip().lower()
    default_list = str(tasks_cfg.get("default_list") or "").strip()

    spec = registry.get(choice)
    if spec is None:
        if choice:
            log.warning("unknown task store %r for %s: using %s", choice, user_id, registry.default().slug)
        spec = registry.default()

    async def conf(service: str) -> Dict[str, Any]:
        return await _conf(service, user_id)

    backend = await spec.build(registry.BuildCtx(user_id, tz, tasks_cfg, conf))
    if backend is None:
        return Resolved(None, "", "not_linked")
    return Resolved(backend, spec.slug, None, default_list)
