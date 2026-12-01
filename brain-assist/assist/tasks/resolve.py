# SPDX-License-Identifier: AGPL-3.0-only
"""Which task store a person uses, from THEIR connectors (no names in code).

Order (first match wins):

1. connector `tasks` of the person (`packages/brain_core/connectors/tasks.py`):
   - `backend = vikunja` → their own Vikunja (`vikunja_url` + `vikunja_token`);
     without a token → not configured;
   - `backend = caldav` or empty → CalDAV with the `tasks` connector's
     url/user/password, else the person's `caldav` connector, else their
     `nextcloud` connector (same per-person credentials as the calendar);
2. none of these → not configured (`reason: not_linked`).

The install's single legacy Vikunja account (mem0-api's `VIKUNJA_TOKEN`,
`TASKS_LEGACY_VIKUNJA`) is no longer a task store here: removed on
2026-10-13, after the migration of ADR 0001.

A shared account (e.g. `family`) has no tasks unless it has its own connector:
a fallback folder inside somebody else's Nextcloud is never used here.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

from .. import docstores
from ..dates import tz as home_tz
from .backend import TaskBackend
from .caldav import CalDavBackend
from .vikunja import DirectVikunja, VikunjaBackend


@dataclass
class Resolved:
    backend: Optional[TaskBackend]
    kind: str                       # caldav | vikunja | ""
    reason: Optional[str] = None    # not_linked | ... when backend is None
    default_list: str = ""          # list NAME preferred for new tasks (connector field)


async def _conf(service: str, user_id: str) -> Dict[str, Any]:
    d = await docstores._connection(service)
    cfg = (d.get("users") or {}).get(user_id) or {}
    return cfg if isinstance(cfg, dict) else {}


def _caldav_creds(*cfgs: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    """First config with url+user+password; `tasks` uses url/user/password too."""
    for c in cfgs:
        url, user, pwd = (str(c.get(k) or "").strip() for k in ("url", "user", "password"))
        if url and user and pwd:
            return url.rstrip("/"), user, pwd
    return None


_CACHE: Dict[str, Tuple[float, Resolved]] = {}
TTL_S = 60.0


def reset_cache() -> None:
    _CACHE.clear()


async def resolve(user_id: str) -> Resolved:
    hit = _CACHE.get(user_id)
    if hit and hit[0] > time.time():
        return hit[1]
    r = await _resolve(user_id)
    _CACHE[user_id] = (time.time() + TTL_S, r)
    return r


async def _resolve(user_id: str) -> Resolved:
    tz = home_tz()
    tasks_cfg = await _conf("tasks", user_id)
    choice = str(tasks_cfg.get("backend") or "").strip().lower()
    default_list = str(tasks_cfg.get("default_list") or "").strip()

    if choice == "vikunja":
        url = str(tasks_cfg.get("vikunja_url") or os.getenv("VIKUNJA_URL") or "").strip()
        token = str(tasks_cfg.get("vikunja_token") or "").strip()
        if url and token:
            return Resolved(VikunjaBackend(DirectVikunja(url, token), tz), "vikunja", None, default_list)
        return Resolved(None, "", "not_linked")

    creds = _caldav_creds(tasks_cfg, await _conf("caldav", user_id), await _conf("nextcloud", user_id))
    if creds:
        return Resolved(await CalDavBackend(*creds, tz=tz).discover(), "caldav", None, default_list)
    return Resolved(None, "", "not_linked")
