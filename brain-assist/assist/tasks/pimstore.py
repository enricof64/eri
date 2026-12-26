# SPDX-License-Identifier: MPL-2.0
"""The native task store: a person's task lists in ERI's own PIM (`eri-pim`), reached with the Brain's signed actor.

Switched on by the operator with `TASKS_BACKEND=pim` (default unset: every person keeps the store their `tasks`
connector names, `resolve.py`). While it is on, EVERY person (a family scope too) resolves to their own lists in
eri-pim, with no connector of their own: the Brain proves who it acts for by signing, per request, an actor that names
that person and nothing else (`brain_core.auth.actorsig`, secret `ERI_PIM_ACTOR_SECRET`, the value eri-pim holds).
No password and no device token exists on this path. Any stored external `tasks` connector is ignored, not deleted.

It is the CalDAV client of `caldav.py` talking to eri-pim's DAV listener, so lists, ETags, sync-collection and the
shared-list rules of the store are the ones the phones' task apps use. What eri-pim enforces (not this file): the actor is
accepted only from `ERI_PIM_DAV_ACTOR_ALLOW`, only for task lists, as its own person; a person reaches their own lists and
the shared ones their ACL names; a person who is not provisioned is refused (`pim.person_not_provisioned`).

Env: `TASKS_BACKEND` (`pim` | unset), `TASKS_PIM_DAV_URL` (default `http://eri-pim:8801`), `ERI_PIM_ACTOR_SECRET` or
`ERI_PIM_ACTOR_SECRET_FILE`. The host name must be allowed for outbound calls (`OUTBOUND_ALLOWED_HOSTS` / `MCP_ALLOWED_HOSTS`).
"""
from __future__ import annotations

import os
import re
import time
import uuid
from typing import Any, Dict, Optional
from urllib.parse import quote

import httpx
from zoneinfo import ZoneInfo

from ..errors import ApiError
from .caldav import CalDavBackend

#: What eri-pim requires in `via` for this path (rust/bins/eri-pim/src/dav/mod.rs, `TASKS_VIA`).
VIA = "brain-tasks"
DEFAULT_URL = "http://eri-pim:8801"
_PERSON_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


def enabled() -> bool:
    """Is every person's task store eri-pim? Read at every resolve, so the flag is also the rollback."""
    return os.getenv("TASKS_BACKEND", "").strip().lower() == "pim"


def _secret() -> str:
    v = os.getenv("ERI_PIM_ACTOR_SECRET", "").strip()
    if v:
        return v
    f = os.getenv("ERI_PIM_ACTOR_SECRET_FILE", "").strip()
    if f:
        try:
            with open(f, encoding="utf-8") as fh:
                return fh.read().strip()
        except OSError:
            return ""
    return ""


def actor_for(person: str) -> Dict[str, Any]:
    """The signed actor of one request: this person, only their own scope, nothing that could widen it."""
    return {
        "user_id": person, "is_admin": False, "via": VIA, "email": "", "scopes": [person], "write_scopes": [person],
        "space": None, "deny": [], "bound_space": "", "bound_project": "", "capabilities": None,
        "service": False, "read_only": False, "impersonator": "", "imp_session": "",
    }


class PimTasksBackend(CalDavBackend):
    """`CalDavBackend` on eri-pim, authenticated by the signed actor instead of a password."""

    def __init__(self, base_url: str, person: str, tz: ZoneInfo):
        base = (base_url or DEFAULT_URL).rstrip("/")
        # the DAV root is explicit and the server is eri-pim's own (flavor `generic`: no sharing or activity extensions)
        super().__init__(f"{base}/dav/calendars/{quote(person, safe='')}", person, "", tz, flavor="generic")
        self._auth = None            # type: ignore[assignment]
        self.person = person

    async def discover(self) -> "PimTasksBackend":
        return self                  # the home is known: no RFC 6764 discovery (it would need a password)

    def _sign(self, method: str, url: str) -> Dict[str, str]:
        secret = _secret()
        if not secret:
            raise ApiError(503, "tasks.pim_secret_missing",
                           "TASKS_BACKEND=pim is set but ERI_PIM_ACTOR_SECRET is not")
        import brain_core.auth.actorsig as actorsig     # the file is copied into the image (Dockerfile)
        raw_path = httpx.URL(url).raw_path.split(b"?", 1)[0].decode("ascii")
        return dict(actorsig.headers_for(secret, method, raw_path, uuid.uuid4().hex, _Actor(actor_for(self.person)),
                                         int(time.time())))

    async def _req(self, method: str, url: str, *, body: Optional[str] = None,
                   headers: Optional[Dict[str, str]] = None) -> httpx.Response:
        r = await super()._req(method, url, body=body, headers=headers)
        if r.status_code == 403 and r.headers.get("x-error-code") == "pim.person_not_provisioned":
            raise ApiError(409, "tasks.pim_not_provisioned",
                           "this person has no ERI PIM yet (not provisioned): no task lists to show")
        return r

    @staticmethod
    def _unauthorized() -> ApiError:
        return ApiError(503, "tasks.pim_refused",
                        "eri-pim refused the Brain's signed actor: check ERI_PIM_ACTOR_SECRET, the clocks and "
                        "ERI_PIM_DAV_ACTOR_ALLOW")


class _Actor:
    """Attribute view of the dict, which is what `actorsig.actor_fields` reads."""

    def __init__(self, d: Dict[str, Any]):
        self.__dict__.update(d)


def build(person: str, tz: ZoneInfo) -> Optional[PimTasksBackend]:
    """The backend of `person`, or None for something that is not a person's name (never a path to build from)."""
    if not _PERSON_RE.match(person or ""):
        return None
    return PimTasksBackend(os.getenv("TASKS_PIM_DAV_URL", DEFAULT_URL), person, tz)
