# SPDX-License-Identifier: MPL-2.0
"""Project members -> ERI Files grants, the part that talks to Files and to the project tables (SPEC 1001 P1, P2).

The rules are `brain_core.scopes.project_reconcile`; this module only supplies the HTTP port and the membership hook.

Flag `PROJECT_STORAGE_REFS` (off) and two settings: `PROJECT_STORAGE_FILES_URL` (the Files server's internal address) and
`PROJECT_STORAGE_FILES_TOKEN_FILE` or `PROJECT_STORAGE_FILES_TOKEN` (the service credential; never logged, never put in an error;
the file wins, and an unreadable or empty file means no token). With any of them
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


def _files_token(e: Mapping[str, str]) -> str:
    path = str(e.get("PROJECT_STORAGE_FILES_TOKEN_FILE", "")).strip()
    if path:
        try:
            with open(path, encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return ""
    return str(e.get("PROJECT_STORAGE_FILES_TOKEN", "")).strip()


def enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    e = os.environ if env is None else env
    return (str(e.get("PROJECT_STORAGE_REFS", "")).strip().lower() in _TRUE
            and bool(str(e.get("PROJECT_STORAGE_FILES_URL", "")).strip())
            and bool(_files_token(e)))


class HttpGrantPort:
    """The service routes of the Files server (SPEC 1001 F2) with the Projects-space service credential (scope `projects-service`)."""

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


def reconcile_project(store: Any, space_id: str, project_id: str, port: Any, *,
                      scope_of: Callable[[str], Optional[str]] = default_scope_of, dry_run: bool = False,
                      sweep_spaces: Tuple[str, ...] = ()) -> Report:
    members = roster(store.members(space_id), project_id)
    return reconcile(project_id, members, store.links(project_id), port, scope_of, dry_run=dry_run, sweep_spaces=sweep_spaces)


def _has_storage(store: Any, project_id: str) -> bool:
    return any(lk.get("kind") in STORAGE_KINDS for lk in store.links(project_id))


def make_hook(get_store: Callable[[], Any], env: Optional[Mapping[str, str]] = None,
              port_factory: Optional[Callable[[], Any]] = None) -> Callable[[str, Optional[str]], Optional[List[Report]]]:
    """`hook(space_id, project_id=None)`: reconcile one project, or every project of the space with a storage link (a space member
    changed). Returns the reports, or None when the feature is off. Never raises."""
    def hook(space_id: str, project_id: Optional[str] = None, sweep_spaces: Tuple[str, ...] = ()) -> Optional[List[Report]]:
        e = os.environ if env is None else env
        if not enabled(e):
            return None
        port = None
        try:
            store = get_store()
            pids = [project_id] if project_id else store.project_ids(space_id)
            pids = [p for p in pids if _has_storage(store, p) or (sweep_spaces and project_id)]
            if not pids:
                return []
            port = port_factory() if port_factory else HttpGrantPort(e["PROJECT_STORAGE_FILES_URL"], _files_token(e))
            out = []
            for pid in pids:
                rep = reconcile_project(store, space_id, pid, port, sweep_spaces=tuple(sweep_spaces))
                out.append(rep)
                # counts and codes only: no person, no path, no folder
                log.info("project storage reconciled: changes=%d conflicts=%d pending=%d errors=%d",
                         rep.changes, len(rep.conflicts), len(rep.pending), len(rep.errors))
            return out
        except Exception as exc:    # the membership change is committed; the nightly pass repairs this
            log.warning("project storage reconcile failed: %s", type(exc).__name__)
            return None
        finally:
            if port is not None and hasattr(port, "close"):
                port.close()
    return hook


def sync_counts(store: Any, space_id: str, project_id: str, actor: str, *, dry_run: bool, env: Optional[Mapping[str, str]] = None,
                port_factory: Optional[Callable[[], Any]] = None) -> Dict[str, Any]:
    """One project's grants, reconciled now (or only counted, `dry_run`), for the migration of the Projects space: counts only, never a
    person, a path or a folder. `eligible` is how many members OTHER than `actor` the project's roles would give a grant to (an estimate
    that needs no folder yet); the other numbers are what the reconciler did or, in a dry run, would do. `enabled: false` = flag off."""
    from brain_core.scopes.project_reconcile import roster
    from brain_core.scopes.project_storage import files_role
    e = os.environ if env is None else env
    members = roster(store.members(space_id), project_id)
    out: Dict[str, Any] = {"enabled": enabled(e), "eligible": sum(1 for u, r in members.items() if u != actor and files_role(r)),
                           "added": 0, "changed": 0, "removed": 0, "pending": 0, "conflicts": 0}
    if not out["enabled"] or not _has_storage(store, project_id):
        return out
    port = port_factory() if port_factory else HttpGrantPort(e["PROJECT_STORAGE_FILES_URL"], _files_token(e))
    try:
        rep = reconcile_project(store, space_id, project_id, port, dry_run=dry_run)
    finally:
        if hasattr(port, "close"):
            port.close()
    out.update(added=len(rep.added), changed=len(rep.changed), removed=len(rep.removed), pending=len(rep.pending),
               conflicts=len(rep.conflicts))
    return out
