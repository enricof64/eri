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
- WHAT a person wants on their first open is the `notes` connector (`backend`: auto | internal | nextcloud,
  SPEC §989). It only decides the first record; afterwards it can only point at the migration
  (`migration_to` in the status), never move anything: a setting that flipped the store would be the
  empty-list wipe all over again;
- a shared account (a group, an agent) has no notes, as before;
- a WORK SPACE (SPEC §989, amends «a work space has none» above): the space's own scope owns the notes of
  its projects. Like a person, a space's store is WRITTEN once and never re-derived (`space_store`): a space
  with its own Nextcloud account keeps them there, in Nextcloud's Notes app, as before (reason `work_space`,
  managed in Nextcloud); a space without one gets ERI's own store under the space's scope, so the project's
  note folders work with no Nextcloud at all. Nobody else's notes are reachable from a space, a member may
  write only where the space lets them (`read_only` otherwise) and a project-scoped member gets none (the
  store is space-wide, not filtered by project).
  A client must ASK for the space's notes (`X-Brain-Notes-Scope: space`, `SPACE_NOTES`): the apps send
  `X-Brain-Space` on almost every request while a work space is open, and a notes client that was answered
  with a space's (empty) list would drop its personal notes, because a note missing from the list is a
  deleted note. Without the header a space principal gets the 503 it always got.
"""
from __future__ import annotations

import contextvars
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

from . import brain, docstores, http, notes_providers
from fastapi import Depends, Request

from .auth import Principal, require_principal
from .docstores import NextcloudConf
from .errors import ApiError

SPACE_NOTES_HEADER = "X-Brain-Notes-Scope"
#: set for the request by `require_notes_principal` when the client asked for the SPACE's notes
SPACE_NOTES: contextvars.ContextVar[bool] = contextvars.ContextVar("space_notes", default=False)

CHOICE_TTL_S = 30.0
STALE_OK_S = 600.0                  # how long a past good answer may stand in while eri-brain-api blinks
_CHOICE: Dict[str, Tuple[float, Dict[str, Any], float]] = {}     # (fresh until, answer, answered at)

REASONS = {
    "shared_account": "notes are personal: this profile has no Nextcloud account of its own",
    "work_space": "notes are personal: a work space has none here (its notes, if any, are managed apart)",
    "space_project_scope": "a project-scoped member has no space-wide notes",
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
    read_only: bool = False               # a work-space member who may read but not write
    space: bool = False
    desired: Optional[str] = None         # what the `notes` connector asks for (None = auto)
    migration_to: Optional[str] = None    # the recorded store differs from the asked one: the migration moves it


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


async def require_notes_principal(request: Request, p: Principal = Depends(require_principal)) -> Principal:
    """`require_principal` for the notes routes, plus: did this client ask for a work space's notes?"""
    SPACE_NOTES.set(request.headers.get(SPACE_NOTES_HEADER, "").strip().lower() == "space")
    return p


async def space_store(scope_id: str) -> Tuple[str, Optional[NextcloudConf]]:
    """Where a work space's notes are: `("nextcloud", conf)` or `("internal", None)`. Written on first use and
    honoured afterwards (SPEC §246.3, for spaces too): a space whose Nextcloud is unlinked later does not flip onto
    an empty store, one that links Nextcloud later keeps its notes. An unreadable registry or record is a 503."""
    conf = await docstores.nextcloud_conf_strict(scope_id)
    own = conf if conf is not None and not conf.root else None
    ch = await choice(scope_id)
    if ch is None:                                         # eri-brain-api without the notes routes
        raise ApiError(503, "notes.unavailable", "the notes store is not available yet")
    backend = ch.get("backend")
    if backend is None:
        backend = (await record(scope_id, "nextcloud" if own is not None else "internal")).get("backend")
    if backend == "nextcloud":
        return "nextcloud", own
    return "internal", None


async def desired(user_id: str) -> Optional[str]:
    """The provider the person asked for in the `notes` connector (a stored slug), None = auto.
    A lookup that fails reads as «auto»: it only matters before the first record, and `auto` is
    what every install did until now."""
    try:
        cfg = ((await docstores._connection("notes")).get("users") or {}).get(user_id) or {}
    except Exception:  # noqa: BLE001
        return None
    slug = notes_providers.canonical(cfg.get("backend")) if isinstance(cfg, dict) else None
    p = notes_providers.get(slug)
    return p.slug if p is not None and p.available else None


def _pointer(recorded: str, want: Optional[str], conf: Any) -> Optional[str]:
    """`migration_to` for the status: what they asked for, when it is not where the notes are and could be reached."""
    if want is None or want == recorded:
        return None
    return want if (want in ("internal", "files") or conf is not None) else None


async def resolve(p: Principal) -> Backend:
    uid = p.user_id
    sp = getattr(p, "space", None)
    if sp is not None:                                     # a work-space request (`p.user_id` is the space's scope)
        if not SPACE_NOTES.get():
            return Backend(None, None, "work_space")       # the client did not ask for the space's notes
        if sp.selected:
            return Backend(None, None, "space_project_scope")
        kind, _conf = await space_store(sp.scope_id)
        if kind == "nextcloud":
            return Backend(None, None, "work_space")       # its Nextcloud Notes, as before
        return Backend("internal", None, None, read_only=uid not in (p.writable or ()), space=True)
    conf = await docstores.nextcloud_conf_strict(uid)
    if conf is not None and conf.root:
        return Backend(None, None, "shared_account")      # a folder inside somebody else's account
    ch = await choice(uid)
    want = await desired(uid)
    if ch is None:                                         # eri-brain-api without the notes routes
        if conf is not None:
            return Backend("nextcloud", conf)
        raise ApiError(503, "notes.unavailable", "the notes store is not available yet")
    if not ch.get("personal", True):
        return Backend(None, None, "shared_account")
    backend = ch.get("backend")
    if backend is None:
        if want == "nextcloud" and conf is None:
            return Backend(None, None, "nextcloud_unlinked", desired=want)     # asked for it, not linked: record nothing
        # `files` is never recorded on first use (only `assist.notes_migrate --to files` writes it): a person who asked for it
        # in the connector starts on what they would have had, and `migration_to` points at the move
        backend = want if want in ("internal", "nextcloud") else ("nextcloud" if conf is not None else "internal")
        try:
            backend = (await record(uid, backend)).get("backend") or backend
            _remember(uid, {**ch, "backend": backend})
        except ApiError:
            if conf is None:
                raise                                      # the record is what keeps a person on `internal`
            # a connector holder is on Nextcloud with or without a record: serve it, record next time
    elif backend == "internal" and conf is not None and not ch.get("count") and want != "internal":
        # opened ERI Note before linking Nextcloud and never wrote anything: follow the connector
        try:
            now = (await record(uid, "nextcloud", if_empty=True)).get("backend") or backend
            _remember(uid, {**ch, "backend": now})
            backend = now
        except ApiError:
            pass
    if backend == "files":
        return Backend("files", None, None, desired=want, migration_to=_pointer("files", want, conf))
    if backend == "nextcloud":
        if conf is None:
            return Backend(None, None, "nextcloud_unlinked")
        return Backend("nextcloud", conf, desired=want, migration_to=_pointer("nextcloud", want, conf))
    return Backend("internal", None, None, migration_available=conf is not None, desired=want,
                   migration_to=_pointer("internal", want, conf))


def unavailable(b: Backend) -> ApiError:
    return ApiError(503, "notes.not_configured", REASONS.get(b.reason or "", "notes are not available"))
