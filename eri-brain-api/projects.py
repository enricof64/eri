# SPDX-License-Identifier: MPL-2.0
"""First-class projects in spaces — eri-brain-api (spaces design §2.3–§2.4, Phase 1 PR 4, SPEC §51).

A project is a container in ONE space: name, slug (unique in the space), an
optional ticket key, description, instructions, status, optional color (#rrggbb),
and 0..n optional attachments (``brain_project_links``: repos, local folder, graph,
chat folder, journal slug, SiYuan doc, Nextcloud folder, calendar, agent scope,
tracker). A project with no attachment at all is a valid project.

Routes (errors carry ``X-Error-Code``; a non-member gets 404):

  GET    /v1/spaces/{id}/projects                       projects the caller may read
  POST   /v1/spaces/{id}/projects                       create (projects.write)
  GET    /v1/spaces/{id}/projects/{pid}                 one project, with its links
  PATCH  /v1/spaces/{id}/projects/{pid}                 name, slug, key, description, color, …
  DELETE /v1/spaces/{id}/projects/{pid}                 projects.delete
  GET    /v1/spaces/{id}/projects/{pid}/links           attachments (links.read)
  POST   /v1/spaces/{id}/projects/{pid}/links           add/replace one (links.write)
  DELETE /v1/spaces/{id}/projects/{pid}/links?kind=&ref= remove one

Internal routes (for brain-assist, authenticated with service credential):

  PATCH  /v1/internal/spaces/{id}/projects/{pid}        as a person (projects.write)

The personal space works whatever SPACES_ENABLED says (it is the person's
own); work spaces need the flag, like every other space route.

**Dual write with the legacy registry** (``projects``, global slug, read by
old images and by the coding journal tools): a project of the PRIMARY
user's personal space is mirrored into ``projects`` (``legacy_slug``), and
``/v1/projects/*`` mirrors into ``brain_projects`` (``legacy_mirror_*``
below). Both directions keep the legacy table complete, so a rollback to an
older image loses nothing. The legacy table is dropped no earlier than
Phase 3.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Callable, Dict, List, Mapping, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from brain_core.auth.actor import Actor
from brain_core.scopes import spaces as sp
from brain_core.scopes import ticket_sync as _ts

import spaces as _sp_api

_COLOR_RE = re.compile(r"#[0-9a-fA-F]{6}")


def _err(status: int, code: str, msg: str) -> HTTPException:
    return HTTPException(status, msg, headers={"X-Error-Code": code})


class LinkBody(BaseModel):
    kind: str
    ref: str = Field(min_length=1, max_length=500)
    meta: Dict[str, Any] = Field(default_factory=dict)
    role: Optional[str] = None
    mirror_of: Optional[str] = None


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    slug: Optional[str] = Field(default=None, max_length=64)
    key: Optional[str] = Field(default=None, max_length=10)
    description: Optional[str] = Field(default=None, max_length=4000)
    instructions: str = Field(default="", max_length=8000)
    color: Optional[str] = None
    links: List[LinkBody] = Field(default_factory=list, max_length=50)
    #: design 2026-12-05-business-projects: the faces of the project (code, launch, ...);
    #: their templates are applied once, right after the project is created
    faces: List[str] = Field(default_factory=list, max_length=8)


class ProjectPatch(BaseModel):
    name: Optional[str] = Field(default=None, max_length=120)
    slug: Optional[str] = Field(default=None, max_length=64)
    key: Optional[str] = Field(default=None, max_length=10)
    description: Optional[str] = Field(default=None, max_length=4000)
    instructions: Optional[str] = Field(default=None, max_length=8000)
    color: Optional[str] = None
    status: Optional[str] = None


def storage_refs_on() -> bool:
    """SPEC 1001: `PROJECT_STORAGE_REFS=1` lets a project link its ERI Files / Notes / Wiki storage. Off by default."""
    return str(os.getenv("PROJECT_STORAGE_REFS", "")).strip().lower() in ("1", "true", "yes", "on")


def _link(body: Mapping[str, Any]) -> Dict[str, Any]:
    if str(body.get("kind") or "").strip().lower() in sp.STORAGE_REF_KINDS and not storage_refs_on():
        raise _err(422, "project.storage_refs_off", "linking Files, notes or wiki storage is not enabled on this server")
    try:
        k, r, role, mo = sp.validate_link(body.get("kind"), body.get("ref"), body.get("role"),
                                          body.get("mirror_of"))
    except sp.SpaceError as e:
        raise _err(422, e.code, str(e))
    meta = body.get("meta") or {}
    if not isinstance(meta, dict) or len(json.dumps(meta)) > 2000:
        raise _err(422, "project.bad_link", "meta: a small JSON object")
    if any("token" in str(k_).lower() or "secret" in str(k_).lower() or "password" in str(k_).lower()
           for k_ in meta):
        raise _err(422, "project.bad_link", "meta must not carry secrets")
    return {"kind": k, "ref": r, "meta": meta, "role": role, "mirror_of": mo}


def _slugify(name: str) -> str:
    import re
    return re.sub(r"[^a-z0-9]+", "-", (name or "").strip().lower()).strip("-")[:64]


def make_router(*, get_store: Callable[[], Any], any_actor, get_registry: Callable[[], Mapping[str, Any]],
                spaces_router, refresh: Callable[[], None] = lambda: None,
                require_service=None,
                ticket_count: Optional[Callable[[str], int]] = None,
                doc_count: Optional[Callable[[str], int]] = None,
                get_faces: Optional[Callable[[], Any]] = None,
                new_doc_id: Optional[Callable[[], str]] = None,
                new_goal_id: Optional[Callable[[], str]] = None,
                goals_on: Callable[[], bool] = lambda: True,
                storage_changed: Optional[Callable[..., Any]] = None,
                storage_sync: Optional[Callable[..., Any]] = None) -> APIRouter:
    """`spaces_router` is spaces.make_router()'s router: its `load_space`
    (membership + flag, 404 for non-members) and `space_audit` are reused.
    `ticket_count(project_id)` (SPEC §58): a project with tickets is not
    deleted (archive it, or delete its tickets first).
    `get_faces()` (design 2026-12-05-business-projects): the faces store, or None while
    migration 0029 is not applied; the project view then carries ``faces`` and the face
    capabilities, and ``faces`` on create applies their templates.
    `storage_changed(space_id, project_id)` (SPEC 1001/1012): a storage link was set or removed, so re-derive the Files grants (best effort,
    never raises). `storage_sync(space_id, project_id, actor, dry_run)`: the counts route used by the Projects-space migration."""
    router = APIRouter()
    load = spaces_router.load_space
    audit = spaces_router.space_audit

    def primary() -> str:
        return ((get_registry() or {}).get("primary") or "").strip().lower()

    def mirrors_legacy(s: Mapping[str, Any]) -> bool:
        """The primary user's personal space is where the legacy registry lives."""
        return s["kind"] == sp.SPACE_PERSONAL and s["scope_id"] == primary()

    def ensure(ms, cap: str, pid: Optional[str] = None):
        try:
            return sp.ensure(ms, cap, pid)
        except sp.SpaceError as e:
            raise _err(e.status, e.code, str(e))

    def readable(ms, p: Mapping[str, Any]) -> bool:
        return sp.can(ms, sp.C_PROJECTS_READ, p["id"])

    def get_or_404(s, ms, pid: str) -> Dict[str, Any]:
        p = get_store().get_project(s["id"], str(pid))
        if not p or not readable(ms, p):
            raise _err(404, "project.not_found", "project not found")
        return p

    def faces_store():
        import project_faces as _pf
        return get_faces() if (get_faces is not None and _pf.FACES["on"]) else None

    def view(p: Mapping[str, Any], ms, links: Optional[List[Dict[str, Any]]] = None,
             faces_by: Optional[Mapping[str, List[str]]] = None) -> Dict[str, Any]:
        out = {k: p.get(k) for k in ("id", "space_id", "slug", "key", "name", "description",
                                     "status", "legacy_slug", "created_by", "created_at",
                                     "updated_at")}
        out["instructions"] = p.get("instructions") or ""
        out["color"] = p.get("color")
        if links is not None and sp.can(ms, sp.C_LINKS_READ, p["id"]):
            out["links"] = links
            # What the UI and the tools derive from the attachments (§2.4).
            out["has_repo"] = any(lk["kind"] in ("repo", "code_path") for lk in links)
            fs = faces_by.get(p["id"], []) if faces_by is not None else None
            if fs is None and faces_store() is not None:
                fs = faces_store().faces(p["id"])
            if fs is None:
                out["capabilities"] = sp.project_capabilities(links)
            else:
                from project_faces import effective_faces
                eff = effective_faces(fs, links)
                out["faces"] = list(fs)
                out["capabilities"] = sp.project_capabilities(links, eff)
        return out

    def legacy_fields(s: Mapping[str, Any], p: Mapping[str, Any], links: List[Dict[str, Any]],
                      changed: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
        # SPEC §57: a project moved out of the primary user's personal space
        # keeps its `legacy_slug` (the way back) but no longer writes the
        # personal legacy registry: work edits stay in the work space.
        if not p.get("legacy_slug") or not mirrors_legacy(s):
            return None
        out: Dict[str, Any] = {"slug": p["legacy_slug"], **sp.legacy_fields_from_links(links)}
        for k in ("name", "description", "status"):
            if k in changed:
                out[k] = changed[k]
        return out

    @router.get("/v1/spaces/{space_id}/projects")
    def list_projects(space_id: str, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        rows = [p for p in get_store().list_projects(s["id"]) if readable(ms, p)]
        fst = faces_store()
        by = fst.faces_many([p["id"] for p in rows]) if fst is not None else None
        return {"space_id": s["id"],
                "projects": [view(p, ms, get_store().links(p["id"]), by) for p in rows]}

    @router.post("/v1/spaces/{space_id}/projects", status_code=201)
    def create_project(space_id: str, req: ProjectCreate, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        ensure(ms, sp.C_PROJECTS_WRITE)
        name = " ".join(req.name.split())
        if not name:
            raise _err(422, "project.bad_name", "name cannot be empty")
        slug = (req.slug or _slugify(name)).strip().lower()
        if not sp.valid_project_slug(slug):
            raise _err(422, "project.bad_slug", "slug: lowercase [a-z0-9._-], 1-64 chars")
        key = (req.key or "").strip().upper() or None
        if key is not None and not sp.valid_project_key(key):
            raise _err(422, "project.bad_key", "key: 2-10 uppercase letters/digits, e.g. ACME")
        color = None
        if req.color:
            if not _sp_api.PROJECT_COLOR["on"]:
                raise _err(503, "project.color_unavailable", "project colors are not available yet")
            if not _COLOR_RE.fullmatch(req.color):
                raise _err(422, "project.bad_color", "color: #rrggbb")
            color = req.color.lower()
        st = get_store()
        if st.project_slug_taken(s["id"], slug):
            raise _err(409, "project.slug_taken", f"slug '{slug}' is already used in this space")
        if key and st.project_key_taken(s["id"], key):
            raise _err(409, "project.key_taken", f"key '{key}' is already used in this space")
        faces: List[str] = []
        if req.faces:
            from brain_core.scopes import project_templates as _pt
            try:
                faces = list(_pt.normalize_faces(req.faces))
            except _pt.FaceError as e:
                raise _err(422, e.code, str(e))
            if faces_store() is None or new_doc_id is None or new_goal_id is None:
                raise _err(503, "project.faces_unavailable", "project faces are not available yet")
        links = [_link(lk.model_dump()) for lk in req.links]
        legacy = None
        if mirrors_legacy(s):
            if st.legacy_row(slug):
                raise _err(409, "project.slug_taken",
                           f"slug '{slug}' exists in the legacy registry: link it instead")
            legacy = {"slug": slug, "name": name, "description": req.description,
                      **sp.legacy_fields_from_links(links)}
            if not any(lk["kind"] == "journal_slug" for lk in links):
                links.append({"kind": "journal_slug", "ref": slug, "meta": {}, "role": None,
                              "mirror_of": None})
        row = {"id": sp.new_project_id(), "space_id": s["id"], "slug": slug, "key": key,
               "name": name, "description": req.description, "instructions": req.instructions,
               "status": "active", "legacy_slug": slug if legacy else None,
               "created_by": act.user_id}
        st.create_project(row, links, legacy)
        if color:
            st.update_project(row["id"], {"color": color})
        if faces:
            import project_faces as _pf
            _pf.set_faces(faces_store(), row, act.user_id, faces,
                          can_goals=sp.can(ms, sp.C_TICKETS_WRITE, row["id"]),
                          new_doc_id=new_doc_id, new_goal_id=new_goal_id, goals_on=goals_on())
        refresh()
        audit(s["id"], act, "project.create", row["id"], slug=slug, **({"faces": faces} if faces else {}))
        return view(st.get_project(s["id"], row["id"]) or row, ms, st.links(row["id"]))

    @router.get("/v1/spaces/{space_id}/projects/{project_id}")
    def get_project(space_id: str, project_id: str, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        p = get_or_404(s, ms, project_id)
        return view(p, ms, get_store().links(p["id"]))

    @router.patch("/v1/spaces/{space_id}/projects/{project_id}")
    def patch_project(space_id: str, project_id: str, req: ProjectPatch, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        p = get_or_404(s, ms, project_id)
        ensure(ms, sp.C_PROJECTS_WRITE, p["id"])
        fields: Dict[str, Any] = {}
        d = {k: v for k, v in req.model_dump().items() if v is not None}
        if "name" in d:
            fields["name"] = " ".join(d["name"].split())
            if not fields["name"]:
                raise _err(422, "project.bad_name", "name cannot be empty")
        if "slug" in d and d["slug"].strip().lower() != p["slug"]:
            slug = d["slug"].strip().lower()
            if p.get("legacy_slug"):
                # The legacy registry and the coding journal key on it.
                raise _err(422, "project.slug_locked", "this project's slug is shared with the "
                                                       "coding journal: it cannot be renamed yet")
            if not sp.valid_project_slug(slug):
                raise _err(422, "project.bad_slug", "slug: lowercase [a-z0-9._-], 1-64 chars")
            if get_store().project_slug_taken(s["id"], slug, p["id"]):
                raise _err(409, "project.slug_taken", f"slug '{slug}' is already used")
            fields["slug"] = slug
        if "key" in d:
            key = d["key"].strip().upper()
            if not sp.valid_project_key(key):
                raise _err(422, "project.bad_key", "key: 2-10 uppercase letters/digits")
            if get_store().project_key_taken(s["id"], key, p["id"]):
                raise _err(409, "project.key_taken", f"key '{key}' is already used")
            fields["key"] = key
        for k in ("description", "instructions"):
            if k in d:
                fields[k] = d[k]
        # SPEC §98.10: "" clears the colour, a value sets it, absent/null leaves it
        color_val = req.color if "color" in req.model_fields_set else None
        if color_val is not None:
            if not _sp_api.PROJECT_COLOR["on"]:
                raise _err(503, "project.color_unavailable", "project colors are not available yet")
            if color_val == "":
                # Explicit empty string clears the color
                fields["color"] = None
            elif color_val:
                # Non-empty color must be validated
                if not _COLOR_RE.fullmatch(color_val):
                    raise _err(422, "project.bad_color", "color: #rrggbb")
                fields["color"] = color_val.lower()
        if "status" in d:
            if d["status"] not in sp.PROJECT_STATUSES:
                raise _err(422, "project.bad_status", "status: active, paused or archived")
            if d["status"] == "archived":
                ensure(ms, sp.C_PROJECTS_DELETE, p["id"])
            fields["status"] = d["status"]
        legacy = legacy_fields(s, p, get_store().links(p["id"]), fields)
        get_store().update_project(p["id"], fields, legacy)
        refresh()
        audit(s["id"], act, "project.update", p["id"], fields=sorted(fields))
        return view(get_store().get_project(s["id"], p["id"]) or p, ms, get_store().links(p["id"]))

    @router.delete("/v1/spaces/{space_id}/projects/{project_id}")
    def delete_project(space_id: str, project_id: str, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        p = get_or_404(s, ms, project_id)
        ensure(ms, sp.C_PROJECTS_DELETE, p["id"])
        if ticket_count is not None and ticket_count(p["id"]):
            raise _err(409, "project.has_tickets", "the project has tickets: archive it, or "
                                                   "delete its tickets first")
        if doc_count is not None and doc_count(p["id"]):
            # SPEC §61: the same rule for its decisions and documents
            raise _err(409, "project.has_docs", "the project has decisions or documents: "
                                                "archive it, or delete them first")
        get_store().delete_project(p["id"], p.get("legacy_slug") if mirrors_legacy(s) else None)
        refresh()
        audit(s["id"], act, "project.delete", p["id"], slug=p["slug"])
        return {"status": "deleted", "id": p["id"]}

    def _storage_changed(space_id: str, project_id: str, kind: str, removed_ref: str = "") -> None:
        if storage_changed is not None and kind in ("files_ref", "notes_ref", "wiki_ref"):
            try:
                gone = (removed_ref.partition(":")[0],) if removed_ref else ()
                storage_changed(space_id, project_id, gone) if gone else storage_changed(space_id, project_id)
            except Exception:     # noqa: BLE001 - the link is committed; the next member change or sync repairs the grants
                pass

    @router.get("/v1/spaces/{space_id}/projects/{project_id}/links")
    def list_links(space_id: str, project_id: str, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        p = get_or_404(s, ms, project_id)
        ensure(ms, sp.C_LINKS_READ, p["id"])
        return {"project_id": p["id"], "links": get_store().links(p["id"])}

    @router.post("/v1/spaces/{space_id}/projects/{project_id}/links", status_code=201)
    def set_link(space_id: str, project_id: str, req: LinkBody, act=Depends(any_actor)):
        s, ms = load(space_id, act)
        p = get_or_404(s, ms, project_id)
        ensure(ms, sp.C_LINKS_WRITE, p["id"])
        lk = _link(req.model_dump())
        after = [x for x in get_store().links(p["id"])
                 if (x["kind"], x["ref"]) != (lk["kind"], lk["ref"])] + [lk]
        if lk["kind"] in sp.STORAGE_REF_SINGLE and sum(1 for x in after if x["kind"] == lk["kind"]) > 1:
            raise _err(409, "project.storage_ref_exists",
                       f"this project already has a {lk['kind']}: remove it first")
        # SPEC §68: issues are synced from the PRIMARY repo, never a mirror
        if lk["kind"] == "tracker" and _ts.tracker_problem(lk["ref"], after):
            raise _err(422, "project.tracker_on_mirror",
                       "this repository is linked as a mirror: track the primary one")
        get_store().set_link(p["id"], lk, legacy_fields(s, p, after, {}))
        refresh()
        _storage_changed(s["id"], p["id"], lk["kind"])
        audit(s["id"], act, "project.link.set", p["id"], kind=lk["kind"])
        return {"project_id": p["id"], "links": get_store().links(p["id"])}

    @router.delete("/v1/spaces/{space_id}/projects/{project_id}/links")
    def remove_link(space_id: str, project_id: str, kind: str = Query(...), ref: str = Query(...),
                    act=Depends(any_actor)):
        s, ms = load(space_id, act)
        p = get_or_404(s, ms, project_id)
        ensure(ms, sp.C_LINKS_WRITE, p["id"])
        after = [x for x in get_store().links(p["id"]) if (x["kind"], x["ref"]) != (kind, ref)]
        if not get_store().remove_link(p["id"], kind, ref, legacy_fields(s, p, after, {})):
            raise _err(404, "project.link_not_found", "link not found")
        refresh()
        _storage_changed(s["id"], p["id"], kind, ref)
        audit(s["id"], act, "project.link.remove", p["id"], kind=kind)
        return {"project_id": p["id"], "links": get_store().links(p["id"])}

    # ── for brain-assist (SPEC §52): the same routes, AS a person ──────────────
    # The service credential vouches for `as_user` (brain-assist authenticated
    # them); every rule above — membership, capabilities, legacy dual write —
    # is then applied to that person, exactly as if they had called.
    if require_service is not None:
        def as_person(as_user: str) -> Actor:
            uid = (as_user or "").strip().lower()
            d = ((get_registry() or {}).get("users") or {}).get(uid) or {}
            if not d.get("active") or (d.get("kind") or "human") != "human":
                raise _err(422, "project.bad_person", "as_user must be an active person")
            return Actor(user_id=uid, is_admin=False, via="service-as-user", scopes=[uid])

        @router.get("/v1/internal/spaces/{space_id}/projects")
        def internal_list_projects(space_id: str, as_user: str = Query(...),
                                   _svc=Depends(require_service)):
            return list_projects(space_id, act=as_person(as_user))

        @router.post("/v1/internal/spaces/{space_id}/projects", status_code=201)
        def internal_create_project(space_id: str, req: ProjectCreate, as_user: str = Query(...),
                                    _svc=Depends(require_service)):
            return create_project(space_id, req, act=as_person(as_user))

        @router.patch("/v1/internal/spaces/{space_id}/projects/{project_id}")
        def internal_patch_project(space_id: str, project_id: str, req: ProjectPatch,
                                   as_user: str = Query(...), _svc=Depends(require_service)):
            return patch_project(space_id, project_id, req, act=as_person(as_user))

        @router.post("/v1/internal/spaces/{space_id}/projects/{project_id}/links", status_code=201)
        def internal_set_link(space_id: str, project_id: str, req: LinkBody,
                              as_user: str = Query(...), _svc=Depends(require_service)):
            return set_link(space_id, project_id, req, act=as_person(as_user))

        @router.post("/v1/internal/spaces/{space_id}/projects/{project_id}/storage-sync")
        def internal_storage_sync(space_id: str, project_id: str, as_user: str = Query(...), dry_run: bool = Query(True),
                                  _svc=Depends(require_service)):
            """Counts of the Files grants the project's members get (or would get). Needs the right to write the project's links."""
            act = as_person(as_user)
            s, ms = load(space_id, act)
            p = get_or_404(s, ms, project_id)
            ensure(ms, sp.C_LINKS_WRITE, p["id"])
            if storage_sync is None:
                return {"enabled": False, "eligible": 0, "added": 0, "changed": 0, "removed": 0, "pending": 0, "conflicts": 0}
            return storage_sync(s["id"], p["id"], act.user_id, dry_run)

    return router


# ── /v1/projects/* (legacy) → brain_projects: the other half of the dual write ─

def _has_projects_tables(cur) -> bool:
    cur.execute("SELECT to_regclass('public.brain_projects') IS NOT NULL")
    r = cur.fetchone()
    return bool(r and r[0])


def _personal_space_of(cur, primary: str) -> Optional[str]:
    sid = sp.personal_space_id(primary)
    cur.execute("SELECT 1 FROM brain_spaces WHERE id=%s", (sid,))
    return sid if cur.fetchone() else None


def _mirror(cur, fn, log=print) -> None:
    """Run `fn` inside a SAVEPOINT: a failure of the new tables never fails
    the legacy write (old behaviour first), it is logged and the backfill
    script reconciles."""
    cur.execute("SAVEPOINT brain_projects_mirror")
    try:
        fn()
        cur.execute("RELEASE SAVEPOINT brain_projects_mirror")
    except Exception as e:  # noqa: BLE001
        cur.execute("ROLLBACK TO SAVEPOINT brain_projects_mirror")
        log(f"projects dual write skipped: {type(e).__name__}")


def legacy_mirror_create(cur, primary: str, legacy: Mapping[str, Any], log=print) -> None:
    def run():
        if not _has_projects_tables(cur):
            return
        sid = _personal_space_of(cur, primary)
        if not sid:
            return
        cur.execute("SELECT 1 FROM brain_projects WHERE space_id=%s AND (legacy_slug=%s OR slug=%s)",
                    (sid, legacy["slug"], legacy["slug"]))
        if cur.fetchone():
            return
        row = {"id": sp.new_project_id(), "space_id": sid, "slug": legacy["slug"],
               "name": legacy["name"], "description": legacy.get("description"),
               "status": sp.legacy_status(legacy.get("status")), "legacy_slug": legacy["slug"],
               "created_by": "api:/v1/projects"}
        links = sp.legacy_project_links(legacy["slug"], github_url=legacy.get("github_url"),
                                        forgejo_url=legacy.get("forgejo_url"))
        _sp_api._insert_project(cur, row, links)
    _mirror(cur, run, log)


def legacy_mirror_update(cur, primary: str, slug: str, updates: Mapping[str, Any],
                         log=print) -> None:
    def run():
        if not _has_projects_tables(cur):
            return
        sid = _personal_space_of(cur, primary)
        if not sid:
            return
        cur.execute("SELECT id FROM brain_projects WHERE space_id=%s AND legacy_slug=%s", (sid, slug))
        r = cur.fetchone()
        if not r:
            return
        pid = r[0]
        sets = {k: updates[k] for k in ("name", "description") if k in updates}
        if "status" in updates:
            sets["status"] = sp.legacy_status(updates["status"])
        if sets:
            cur.execute(f"UPDATE brain_projects SET {', '.join(f'{k}=%s' for k in sets)}, "
                        "updated_at=now() WHERE id=%s", (*sets.values(), pid))
        for field, provider in (("github_url", "github"), ("forgejo_url", "forgejo")):
            if field not in updates:
                continue
            # The legacy column is one URL per provider: replace that link.
            cur.execute("DELETE FROM brain_project_links WHERE project_id=%s AND kind='repo' "
                        "AND meta->>'provider' = %s", (pid, provider))
            for lk in sp.legacy_project_links(slug, **{field: updates[field]}):
                if lk["kind"] == "repo":
                    cur.execute("INSERT INTO brain_project_links (project_id, kind, ref, meta) "
                                "VALUES (%s,'repo',%s,%s) ON CONFLICT DO NOTHING",
                                (pid, lk["ref"], json.dumps(lk["meta"])))
    _mirror(cur, run, log)


def legacy_mirror_delete(cur, primary: str, slug: str, log=print) -> None:
    def run():
        if not _has_projects_tables(cur):
            return
        sid = _personal_space_of(cur, primary)
        if sid:
            cur.execute("DELETE FROM brain_projects WHERE space_id=%s AND legacy_slug=%s", (sid, slug))
    _mirror(cur, run, log)
