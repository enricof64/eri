# SPDX-License-Identifier: MPL-2.0
"""Which store a person's notes are in (SPEC §243): Nextcloud Notes or ERI's own.

A person who links a Nextcloud connector keeps using it, unchanged (`notes.py`).
One who does not gets the internal store (eri-brain-api, `/v1/internal/notes`).

The choice is WRITTEN, not derived on every request. The contract of `/v1/notes`
says a note that is not in the list was deleted on the server, so a selector
that flipped a person onto an empty store (a connector that disappeared, a
lookup that failed) would make every phone throw its notes away. So:

- first use records the store: Nextcloud when the person has a connector of
  their own, the internal store otherwise (`PUT /choice`, first write wins);
- afterwards the record rules. A person recorded on `nextcloud` whose connector
  is gone gets `configured: false, reason: nextcloud_unlinked`, never an empty
  internal store. A person recorded on `internal` who later links Nextcloud
  stays internal and `migration_available` says so, until `python -m
  assist.notes_migrate` copies the notes over and switches the record;
- an unreadable connector registry or an unreadable record is a 503
  (`notes.unavailable`), never «not linked». The one exception is an eri-brain-api
  that does not have the notes routes yet (404): there is no record to
  contradict, so a person with a Nextcloud connector stays on Nextcloud;
- a shared account (a group, an agent) has no notes, as before.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

from . import brain, docstores, http
from .auth import Principal
from .docstores import NextcloudConf
from .errors import ApiError

CHOICE_TTL_S = 30.0
STALE_OK_S = 600.0                  # how long a past good answer may stand in while eri-brain-api blinks
_CHOICE: Dict[str, Tuple[float, Dict[str, Any], float]] = {}     # (fresh until, answer, answered at)

REASONS = {
    "shared_account": "notes are personal: this profile has no Nextcloud account of its own",
    "work_space": "notes are personal: a work space has none",
    "nextcloud_unlinked": ("this person's notes are in Nextcloud, which is not linked any more: "
                           "link it again, or migrate the notes to ERI's own store"),
}


def reset_cache() -> None:
    _CHOICE.clear()


@dataclass
class Backend:
    kind: Optional[str]                    # "nextcloud" | "internal" | None (not available)
    conf: Optional[NextcloudConf] = None
    reason: Optional[str] = None
    migration_available: bool = False


def _url(path: str) -> str:
    return brain._m(f"/v1/internal/notes{path}")


async def choice(user_id: str, *, fresh: bool = False) -> Optional[Dict[str, Any]]:
    """eri-brain-api's record for the person; None when eri-brain-api has no notes routes (404)."""
    hit = _CHOICE.get(user_id)
    if hit and hit[0] > time.time() and not fresh:
        return hit[1]
    try:
        d = await brain._req("GET", _url("/choice"), params={"user_id": user_id}, timeout=10)
    except ApiError as e:
        if e.status_code == 404:
            return None
        if hit and not fresh and time.time() - hit[2] < STALE_OK_S:
            return hit[1]            # eri-brain-api restarting: the last good record stands for a few minutes
        raise ApiError(503, "notes.unavailable", f"the notes store is unreachable ({e.code})")
    _CHOICE[user_id] = (time.time() + CHOICE_TTL_S, d, time.time())
    return d


def _remember(user_id: str, d: Dict[str, Any]) -> None:
    _CHOICE[user_id] = (time.time() + CHOICE_TTL_S, d, time.time())


async def record(user_id: str, backend: str, *, force: bool = False, if_empty: bool = False) -> Dict[str, Any]:
    try:
        r = await http.client().request("PUT", _url("/choice"), params={"user_id": user_id},
                                        json={"backend": backend, "force": force, "if_empty": if_empty},
                                        headers=brain._h(), timeout=10)
    except Exception as e:  # noqa: BLE001
        raise ApiError(503, "notes.unavailable", f"the notes store is unreachable ({type(e).__name__})")
    _CHOICE.pop(user_id, None)
    if r.status_code != 200:
        raise ApiError(503, "notes.unavailable", f"the notes store did not record the choice (HTTP {r.status_code})")
    return r.json()


async def resolve(p: Principal) -> Backend:
    uid = p.user_id
    if getattr(p, "space", None) is not None:              # a work-space request: notes stay personal
        return Backend(None, None, "work_space")
    conf = await docstores.nextcloud_conf_strict(uid)
    if conf is not None and conf.root:
        return Backend(None, None, "shared_account")      # a folder inside somebody else's account
    ch = await choice(uid)
    if ch is None:                                         # eri-brain-api without the notes routes
        if conf is not None:
            return Backend("nextcloud", conf)
        raise ApiError(503, "notes.unavailable", "the notes store is not available yet")
    if not ch.get("personal", True):
        return Backend(None, None, "shared_account")
    backend = ch.get("backend")
    if backend is None:
        backend = "nextcloud" if conf is not None else "internal"
        try:
            backend = (await record(uid, backend)).get("backend") or backend
            _remember(uid, {**ch, "backend": backend})
        except ApiError:
            if conf is None:
                raise                                      # the record is what keeps a person on `internal`
            # a connector holder is on Nextcloud with or without a record: serve it, record next time
    elif backend == "internal" and conf is not None and not ch.get("count"):
        # opened ERI Note before linking Nextcloud and never wrote anything: follow the connector
        try:
            now = (await record(uid, "nextcloud", if_empty=True)).get("backend") or backend
            _remember(uid, {**ch, "backend": now})
            backend = now
        except ApiError:
            pass
    if backend == "nextcloud":
        if conf is None:
            return Backend(None, None, "nextcloud_unlinked")
        return Backend("nextcloud", conf)
    return Backend("internal", None, None, migration_available=conf is not None)


def unavailable(b: Backend) -> ApiError:
    return ApiError(503, "notes.not_configured", REASONS.get(b.reason or "", "notes are not available"))
