# SPDX-License-Identifier: MPL-2.0
"""Sharing a wiki (SPEC 1001.5, slice W3): a wiki is a folder of the Files wiki space, so sharing it is a Files folder grant.

* a wiki **with no project** is shared (or not) one by one: a person or the `family` scope gets `read` or `write`;
* a wiki **linked to a project** is shared with the project's people: the grants on its folder are written by `reconcile`
  from the project's member list (the pure planner of `brain_core.scopes.project_storage`, `granted_by = 'project:<id>'`)
  and are read-only here: «Managed by the project. Change it in the project.»;
* a Files grant does not by itself open the wiki in the wiki UI, so `SharedWikis` tells the service which Files-backed wikis
  a person was granted (the recipient's own `GET /v1/files/shared`, short-lived cache). Revocation is read per request.

Only the owner of the space manages sharing. Nothing here knows a person's name: members are Files scopes.
"""
from __future__ import annotations

import re
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from fastapi import Body, Depends

from .files_vault import FilesClient
from .service import WikiError
from .stores import record_of, with_record
from .vault import VaultError

ROLES = ("read", "write")
MEMBER_RE = re.compile(r"^[a-z][a-z0-9_-]{1,30}$")
PROJECT_PREFIX = "project:"


class FilesGrants:
    """The folder-member routes of ERI Files (docs/dev/eri-files-folder-sharing.md) for ONE wiki space of one scope."""

    def __init__(self, client: FilesClient):
        self.c = client

    def folder_uid(self, base_dir: str, slug: str) -> Optional[str]:
        return self.c.folder_uid(f"{base_dir}/{slug}" if base_dir else slug)

    def members(self, uid: str) -> Dict[str, Any]:
        r = self.c._req("GET", f"/items/{uid}/members")
        if r.status_code == 404:
            return {"members": [], "inherited": []}
        if r.status_code >= 400:
            raise VaultError(502, "wiki.store_error", f"Files answered {r.status_code}")
        return r.json()

    def put(self, uid: str, member: str, role: str, granted_by: Optional[str] = None) -> bool:
        """A manual grant uses the person route; a project-derived one (`granted_by` set) uses the Files SERVICE route, which tags
        the row and never replaces a manual one. Returns False when the row belongs to somebody else (409 `held_by_other`)."""
        if granted_by:
            r = self.c._req("PUT", f"/items/{uid}/service-members/{member}", json={"role": role, "granted_by": granted_by})
            if r.status_code == 409:
                return False
        else:
            r = self.c._req("PUT", f"/items/{uid}/members/{member}", json={"role": role})
        if r.status_code >= 400:
            raise VaultError(r.status_code if r.status_code in (403, 404, 422) else 502, "wiki.share_refused",
                             f"Files answered {r.status_code}")
        return True

    def delete(self, uid: str, member: str, granted_by: Optional[str] = None) -> bool:
        if granted_by:
            r = self.c._req("DELETE", f"/items/{uid}/service-members/{member}", params={"granted_by": granted_by})
            if r.status_code == 409:
                return False
        else:
            r = self.c._req("DELETE", f"/items/{uid}/members/{member}")
        if r.status_code >= 400 and r.status_code != 404:
            raise VaultError(502, "wiki.share_refused", f"Files answered {r.status_code}")
        return True


def _norm(m: Mapping[str, Any]) -> Dict[str, Any]:
    gb = str(m.get("granted_by") or "")
    return {"member": str(m.get("member") or ""), "role": str(m.get("role") or ""),
            "via": "project" if gb.startswith(PROJECT_PREFIX) else "direct", "granted_by": gb}


class WikiShare:
    """`grants_for(space, record) -> FilesGrants` talks to Files as the owner scope. `project_members(project_id)` returns
    `{scope: project role}` (the member table, or a personal project's list). `can_manage(act, space)` defaults to «the owner
    of a personal space»."""

    def __init__(self, service, grants_for: Callable[[str, Dict[str, Any]], FilesGrants],
                 project_members: Optional[Callable[[str], Mapping[str, str]]] = None,
                 can_manage: Optional[Callable[[Any, str], bool]] = None):
        self.svc, self.grants_for, self.project_members = service, grants_for, project_members
        self.can_manage = can_manage or (lambda act, space: space == f"personal:{getattr(act, 'user_id', '')}")

    # -- helpers ---------------------------------------------------------------
    def _open(self, act, space: str, slug: str, *, manage: bool) -> Tuple[Dict[str, Any], Dict[str, Any], Optional[FilesGrants], Optional[str]]:
        w = self.svc._wiki(act, space, slug)                           # 404 for a wiki the caller cannot see
        rec = record_of(w)
        if manage and not self.can_manage(act, space):
            raise WikiError(403, "wiki.share_not_owner", "only the owner of this wiki changes who can see it")
        if rec is None:
            if manage:
                raise WikiError(409, "wiki.not_in_files", "this wiki is not in ERI Files yet: move it first")
            return w, {}, None, None
        g = self.grants_for(space, rec)
        uid = g.folder_uid(rec.get("dir") or "", slug)
        if uid and rec.get("item_uid") != uid:                       # a wiki moved before the id was recorded: record it now
            rec = {**rec, "item_uid": uid}
            self.svc.index.put_wiki(with_record(w, rec))
        return w, rec, g, uid

    @staticmethod
    def _sentence(w: Dict[str, Any], people: List[Dict[str, Any]], store: bool) -> Dict[str, Any]:
        if not store:
            return {"key": "wiki.share.vault", "params": {}}
        if w.get("project_id"):
            return {"key": "wiki.share.project", "params": {"count": len(people)}}
        names = sorted({p["member"] for p in people})
        if not names:
            return {"key": "wiki.share.only_you", "params": {}}
        return {"key": "wiki.share.people", "params": {"names": names, "count": len(names)}}

    # -- the sheet --------------------------------------------------------------
    def view(self, act, space: str, slug: str) -> Dict[str, Any]:
        w, rec, g, uid = self._open(act, space, slug, manage=False)
        manage = bool(rec) and self.can_manage(act, space)
        people: List[Dict[str, Any]] = []
        if g is not None and uid:
            data = g.members(uid)
            people = [_norm(m) for m in data.get("members") or []]
            for m in data.get("inherited") or []:
                frm = m.get("from")
                people.append({"member": str(m.get("member") or ""), "role": str(m.get("role") or ""),
                               "via": "space" if frm == "space" else "folder", "granted_by": "",
                               "from": (frm or {}).get("name") if isinstance(frm, dict) else ""})
        managed = bool(w.get("project_id"))
        return {"space": space, "slug": slug, "store": "files" if rec else "vault", "project_id": w.get("project_id"),
                "can_manage": manage, "managed_by_project": managed and bool(rec),
                "shareable": bool(rec) and not managed, "people": people,
                "sentence": self._sentence(w, people, bool(rec)),
                "pages": len(self.svc.index.list_pages(space, slug))}

    def _check(self, member: str, role: Optional[str], owner_scope: str) -> None:
        if not MEMBER_RE.match(member or "") or member == owner_scope:
            raise WikiError(422, "wiki.bad_member", "choose a person or a group other than yourself")
        if role is not None and role not in ROLES:
            raise WikiError(422, "wiki.bad_role", "role: read or write")

    def _editable(self, w: Dict[str, Any]) -> None:
        if w.get("project_id"):
            raise WikiError(409, "wiki.share_managed", "this wiki is shared by its project: change it in the project")

    def preview(self, act, space: str, slug: str, action: str, member: str, role: Optional[str] = None) -> Dict[str, Any]:
        """What the change will do, in a sentence the sheet shows BEFORE it is applied (nothing is written)."""
        w, rec, _g, _uid = self._open(act, space, slug, manage=True)
        self._editable(w)
        self._check(member, role if action == "add" else None, getattr(act, "user_id", ""))
        n = len(self.svc.index.list_pages(space, slug))
        if action == "add":
            return {"key": "wiki.share.preview_add", "params": {"member": member, "role": role or "read", "pages": n}}
        if action == "remove":
            return {"key": "wiki.share.preview_remove", "params": {"member": member, "pages": n}}
        raise WikiError(422, "wiki.bad_action", "action: add or remove")

    def grant(self, act, space: str, slug: str, member: str, role: str) -> Dict[str, Any]:
        w, rec, g, uid = self._open(act, space, slug, manage=True)
        self._editable(w)
        self._check(member, role, getattr(act, "user_id", ""))
        if not uid:
            raise WikiError(404, "wiki.not_found", "the wiki folder is missing in Files")
        g.put(uid, member, role)
        return self.view(act, space, slug)

    def revoke(self, act, space: str, slug: str, member: str) -> Dict[str, Any]:
        w, rec, g, uid = self._open(act, space, slug, manage=True)
        self._editable(w)
        self._check(member, None, getattr(act, "user_id", ""))
        if uid:
            direct = {m.get("member"): str(m.get("granted_by") or "") for m in g.members(uid).get("members") or []}
            if str(direct.get(member, "")).startswith(PROJECT_PREFIX):
                raise WikiError(409, "wiki.share_managed", "this person comes from the project: change it in the project")
            g.delete(uid, member)
        return self.view(act, space, slug)

    # -- project wikis ------------------------------------------------------------
    def reconcile(self, act, space: str, slug: str) -> Dict[str, Any]:
        """Bring the grants of a project wiki in line with the project's people (idempotent, never touches a manual grant)."""
        from brain_core.scopes import project_storage as ps
        w, rec, g, uid = self._open(act, space, slug, manage=True)
        pid = w.get("project_id")
        if not pid:
            raise WikiError(409, "wiki.no_project", "this wiki has no project: share it one by one")
        if self.project_members is None or not uid:
            raise WikiError(409, "wiki.project_unavailable", "the project's people are not available here")
        owner = getattr(act, "user_id", "")
        existing = g.members(uid).get("members") or []
        pl = ps.plan(pid, dict(self.project_members(pid)), existing, owner_scopes=[owner])
        gb = ps.granted_by(pid)
        for scope, role in [*pl.add, *pl.change]:
            g.put(uid, scope, role, granted_by=gb)
        for scope in pl.remove:
            g.delete(uid, scope, granted_by=gb)
        return {"added": [s for s, _ in pl.add], "changed": [s for s, _ in pl.change], "removed": list(pl.remove),
                "conflicts": [{"member": s, "manual": m, "wanted": r} for s, m, r in pl.conflicts]}


class SharedWikis:
    """The Files folders a person was granted: from the person's own `GET /v1/files/shared` (`with_me`), cached a few seconds.

    A grant is matched to a wiki by the FOLDER ID (`item`) recorded in the wiki's store record, together with the owner's wiki
    space; never by folder name, so a grant on any same-named folder opens nothing. `with_me(act)` returns Files' `with_me` rows
    `{space, item, name, role, owner}`; `owner_space(scope)` names the wiki space of the owner's wikis. A failure to ask means NO
    access, never stale access."""

    def __init__(self, with_me: Callable[[Any], List[Dict[str, Any]]], owner_space: Callable[[str], str], ttl: float = 5.0,
                 clock: Callable[[], float] = time.monotonic):
        self.with_me, self.owner_space, self.ttl, self.clock = with_me, owner_space, ttl, clock
        self._c: Dict[str, Tuple[float, Dict[Tuple[str, str], str]]] = {}

    def _table(self, act) -> Dict[Tuple[str, str], str]:
        uid = getattr(act, "user_id", "")
        hit = self._c.get(uid)
        if hit and self.clock() - hit[0] < self.ttl:
            return hit[1]
        table: Dict[Tuple[str, str], str] = {}
        try:
            for r in self.with_me(act) or []:
                item, owner = str(r.get("item") or ""), str(r.get("owner") or "")
                role = "write" if r.get("role") in ("write", "admin") else "read" if r.get("role") == "read" else ""
                if role and item and owner:
                    key = (self.owner_space(owner), item)
                    if table.get(key) != "write":
                        table[key] = role
        except Exception:                                           # noqa: BLE001 - fail closed
            table = {}
        if len(self._c) > 2048:
            self._c.clear()
        self._c[uid] = (self.clock(), table)
        return table

    def role(self, act, space: str, item_uid: str) -> Optional[str]:
        return self._table(act).get((space, item_uid)) if item_uid else None

    def granted(self, act) -> List[Tuple[str, str]]:
        """`(wiki space, folder id)` pairs; the service looks the wikis up by the id in their record."""
        return sorted(self._table(act))


def add_routes(router, guarded, B: str, get_share: Callable[[], WikiShare], any_actor) -> None:
    """`/v1/wiki/wikis/{space}/{slug}/share` (the sheet), `.../share/preview`, `.../share/reconcile`."""
    P = B + "/wikis/{space}/{slug}/share"

    @router.get(P)
    @guarded
    def share_view(space: str, slug: str, act=Depends(any_actor)):
        return get_share().view(act, space, slug)

    @router.post(P + "/preview")
    @guarded
    def share_preview(space: str, slug: str, d: Dict[str, Any] = Body(...), act=Depends(any_actor)):
        return get_share().preview(act, space, slug, str(d.get("action") or ""), str(d.get("member") or ""), d.get("role"))

    @router.put(P + "/members/{member}")
    @guarded
    def share_grant(space: str, slug: str, member: str, d: Dict[str, Any] = Body(...), act=Depends(any_actor)):
        return get_share().grant(act, space, slug, member, str(d.get("role") or ""))

    @router.delete(P + "/members/{member}")
    @guarded
    def share_revoke(space: str, slug: str, member: str, act=Depends(any_actor)):
        return get_share().revoke(act, space, slug, member)

    @router.post(P + "/reconcile")
    @guarded
    def share_reconcile(space: str, slug: str, act=Depends(any_actor)):
        return get_share().reconcile(act, space, slug)
