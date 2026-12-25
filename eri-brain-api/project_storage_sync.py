# SPDX-License-Identifier: MPL-2.0
"""Project members -> ERI Files grants, the part that talks to Files and to the project tables (SPEC 1001 P1, P2).

The rules are `brain_core.scopes.project_reconcile`; this module only supplies the HTTP port and the membership hook.

Flag `PROJECT_STORAGE_REFS` (off) and two settings: `PROJECT_STORAGE_FILES_URL` (the Files server's internal address) and
`PROJECT_STORAGE_FILES_TOKEN` (the service credential of the installation; never logged, never put in an error). With any of them
missing the hook does nothing at all. The hook NEVER raises into a membership route: the membership change is the authority and has
already been committed; a failure here is logged by code and repaired by the next reconcile (the nightly pass calls `run_all`).
"""
from __future__ import annotations

import logging
import os
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

import httpx

from brain_core.scopes.project_reconcile import FilesGone, Report, STORAGE_KINDS, reconcile, roster

log = logging.getLogger("eri-brain-api.project-storage")
_TRUE = ("1", "true", "yes", "on")


def enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    e = os.environ if env is None else env
    return (str(e.get("PROJECT_STORAGE_REFS", "")).strip().lower() in _TRUE
            and bool(str(e.get("PROJECT_STORAGE_FILES_URL", "")).strip())
            and bool(str(e.get("PROJECT_STORAGE_FILES_TOKEN", "")).strip()))


class HttpGrantPort:
    """The service routes of the Files server (SPEC 1001 F2) with the installation's owner credential."""

    def __init__(self, base: str, token: str, transport: Optional[httpx.BaseTransport] = None, timeout: float = 5.0):
        self.base = base.rstrip("/")
        self._c = httpx.Client(timeout=timeout, transport=transport, follow_redirects=False,
                               headers={"Authorization": f"Bearer {token}"})
        self._owners: Dict[str, Optional[str]] = {}

    def close(self) -> None:
        self._c.close()

    def _req(self, method: str, path: str, **kw: Any) -> httpx.Response:
        try:
            r = self._c.request(method, self.base + path, **kw)
        except httpx.HTTPError:
            raise FilesGone("files_unreachable") from None
        if r.status_code in (401, 403):
            raise FilesGone("files_forbidden")
        if r.status_code >= 500 or r.status_code == 429:
            raise FilesGone("files_error")
        return r

    def owner_of(self, space: str) -> Optional[str]:
        if space not in self._owners:
            r = self._req("GET", "/v1/files/spaces")
            self._owners = {s.get("name"): s.get("scope") for s in (r.json().get("spaces") or [])} if r.status_code == 200 else {}
        return self._owners.get(space)

    def grants_on(self, space: str, item: str) -> Optional[List[Dict[str, Any]]]:
        r = self._req("GET", f"/v1/files/{space}/items/{item}/members")
        if r.status_code == 404:
            return None
        if r.status_code != 200:
            raise FilesGone("files_error")
        return list(r.json().get("members") or [])

    def put(self, space: str, item: str, scope: str, role: str, by: str) -> str:
        r = self._req("PUT", f"/v1/files/{space}/items/{item}/service-members/{scope}", json={"role": role, "granted_by": by})
        if r.status_code == 200:
            return "written"
        if r.status_code == 409:
            return "held"
        if r.status_code == 404:
            return "gone"
        raise FilesGone("files_refused")

    def remove(self, space: str, item: str, scope: str, by: str) -> str:
        r = self._req("DELETE", f"/v1/files/{space}/items/{item}/service-members/{scope}", params={"granted_by": by})
        if r.status_code == 204:
            return "removed"
        if r.status_code == 409:
            return "held"
        if r.status_code == 404:
            return "absent"
        raise FilesGone("files_refused")

    def tagged(self, space: str, by: str) -> List[Tuple[str, str]]:
        r = self._req("GET", f"/v1/files/{space}/service-members", params={"granted_by": by})
        if r.status_code == 404:
            return []
        if r.status_code != 200:
            raise FilesGone("files_error")
        return [(g["item"], g["member"]) for g in (r.json().get("grants") or [])]


def default_scope_of(user_id: str) -> Optional[str]:
    """A person's Files scope is their user id; a user id that is not a valid Files member name (or the reserved `all`) has none yet."""
    u = str(user_id or "").strip().lower()
    ok = bool(u) and len(u) <= 128 and u != "all" and all(c.islower() or c.isdigit() or c in "-_.:+" for c in u)
    return u if ok else None


def authority(store: Any, space_id: str, project_id: str, port: Any,
              scope_of: Callable[[str], Optional[str]] = default_scope_of) -> Callable[[str, str], bool]:
    """`authorize(user, files_space)`: may this person hand out that Files space's folders to a project? Yes when the space is theirs
    (its owner scope is their own), or when it is owned by the scope of THIS project's work space and they administer the project.
    Anything else (a space of somebody else, a space nobody can name) is no. The service credential can write anywhere, so this is
    the only thing standing between a project member's link and a grant (SPEC 1001 review H1)."""
    work_scope = (store.get_space(space_id) or {}).get("scope_id")
    roles = roster(store.members(space_id), project_id)

    def authorize(user: str, files_space: str) -> bool:
        owner = port.owner_of(files_space)
        if not owner:
            return False
        if owner == scope_of(user):
            return True
        return bool(work_scope) and owner == work_scope and roles.get(user) == "admin"
    return authorize


def make_link_check(get_store: Callable[[], Any], env: Optional[Mapping[str, str]] = None,
                    port_factory: Optional[Callable[[], Any]] = None) -> Callable[[str, str, str, str], bool]:
    """For the link route: `ok(user, space_id, project_id, ref)`. False when Files cannot be asked (fail closed)."""
    from brain_core.scopes.project_reconcile import parse_ref

    def ok(user: str, space_id: str, project_id: str, ref: str) -> bool:
        e = os.environ if env is None else env
        parsed = parse_ref(ref)
        if parsed is None or not enabled(e):
            return False
        port = None
        try:
            port = port_factory() if port_factory else HttpGrantPort(e["PROJECT_STORAGE_FILES_URL"], e["PROJECT_STORAGE_FILES_TOKEN"])
            return authority(get_store(), space_id, project_id, port)(str(user).lower(), parsed[0])
        except Exception:       # noqa: BLE001
            return False
        finally:
            if port is not None and hasattr(port, "close"):
                port.close()
    return ok


def reconcile_project(store: Any, space_id: str, project_id: str, port: Any, *,
                      scope_of: Callable[[str], Optional[str]] = default_scope_of, dry_run: bool = False,
                      sweep_spaces: Tuple[str, ...] = ()) -> Report:
    members = roster(store.members(space_id), project_id)
    return reconcile(project_id, members, store.links(project_id), port, scope_of,
                     authorize=authority(store, space_id, project_id, port, scope_of), dry_run=dry_run, sweep_spaces=sweep_spaces)


def _has_storage(store: Any, project_id: str) -> bool:
    return any(lk.get("kind") in STORAGE_KINDS for lk in store.links(project_id))


def make_hook(get_store: Callable[[], Any], env: Optional[Mapping[str, str]] = None,
              port_factory: Optional[Callable[[], Any]] = None) -> Callable[[str, Optional[str]], Optional[List[Report]]]:
    """`hook(space_id, project_id=None)`: reconcile one project, or every project of the space with a storage link (a space member
    changed). Returns the reports, or None when the feature is off. Never raises."""
    def hook(space_id: str, project_id: Optional[str] = None) -> Optional[List[Report]]:
        e = os.environ if env is None else env
        if not enabled(e):
            return None
        port = None
        try:
            store = get_store()
            pids = [project_id] if project_id else store.project_ids(space_id)
            pids = [p for p in pids if _has_storage(store, p)]
            if not pids:
                return []
            port = port_factory() if port_factory else HttpGrantPort(e["PROJECT_STORAGE_FILES_URL"], e["PROJECT_STORAGE_FILES_TOKEN"])
            out = []
            for pid in pids:
                rep = reconcile_project(store, space_id, pid, port)
                out.append(rep)
                # counts and codes only: no person, no path, no folder
                log.info("project storage reconciled: changes=%d conflicts=%d pending=%d refused=%d errors=%d",
                         rep.changes, len(rep.conflicts), len(rep.pending), len(rep.refused), len(rep.errors))
            return out
        except Exception as exc:    # the membership change is committed; the nightly pass repairs this
            log.warning("project storage reconcile failed: %s", type(exc).__name__)
            return None
        finally:
            if port is not None and hasattr(port, "close"):
                port.close()
    return hook
