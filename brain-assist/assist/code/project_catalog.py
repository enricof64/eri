# SPDX-License-Identifier: AGPL-3.0-only
"""One project list, everywhere; projects from a repo; local folders linked to a
project (SPEC §95, ticket #30).

A local folder is not a project: it belongs to a project when a `code_path`
link names it or one of its remotes IS the project's primary (`work.matches`,
§55.2). Forks and worktrees stay inside their project (the runner groups them,
§86). What matches no project of any space is an «unlinked folder».

    GET  /v1/code/catalog/all                       {projects: [{…, space, folders}], unlinked, spaces}
    POST /v1/code/projects/from-repo                {space_id, url, name?, code_path?}: a project whose
                                                     primary is that repo, its mirrors and journal slug
    GET  /v1/code/projects/{id}/folders?space_id=   local folders holding the project's primary
    POST /v1/code/projects/{id}/folders             {space_id, path}: link a top-level folder (`code_path`)
    GET  /v1/code/connections/usage                 which work spaces use each saved connection

The ERI Code owner only (`require_owner`: the server's folders are theirs),
from the personal space (`409 code.personal_only` with a work space header).
Projects are read and written in mem0-api AS the person (internal routes), so
membership and capabilities decide there. Folders are only read through the
runner's listing; a path is a single top-level name of that listing, never a
path outside the projects root.
"""
from __future__ import annotations

import asyncio
import re
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from .. import brain
from ..auth import Principal, require_principal
from ..errors import ApiError
from . import forges, repo_inventory, work
from . import service as svc

router = APIRouter(prefix="/v1/code")

FOLDER_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
_FOLDER_KEYS = ("path", "git", "kind", "branch", "dirty", "forks", "last_commit")


def _guard(p: Principal) -> str:
    svc.personal_only(p)
    svc.require_owner(p)
    return p.user_id


def _folder(row: Dict[str, Any]) -> Dict[str, Any]:
    return {k: row[k] for k in _FOLDER_KEYS if k in row}


def _same_remote(row: Dict[str, Any], d: Dict[str, Any]) -> bool:
    prim = d.get("primary")
    return bool(prim) and any(repo_inventory.repo_key(str(r.get("url") or "")) == prim["key"]
                              for r in row.get("remotes") or [])


async def _spaces(uid: str) -> List[Dict[str, Any]]:
    out = []
    for s in await brain.person_spaces(uid):
        kind = s.get("kind") or ("personal" if str(s.get("id", "")).startswith("personal:") else "work")
        out.append({"id": s["id"], "name": s.get("name") or "", "kind": kind})
    if not any(s["kind"] == "personal" for s in out):
        out.insert(0, {"id": f"personal:{uid}", "name": "", "kind": "personal"})
    return out


async def _described(space_id: str, uid: str) -> List[Dict[str, Any]]:
    try:
        rows = await brain.space_projects(space_id, uid)
    except ApiError as e:
        if e.status_code in (403, 404):
            return []
        raise
    out = []
    for pr in rows:
        if pr.get("status") == "archived":
            continue
        d = work.describe(pr)
        if d["primary"] or d["code_paths"]:
            out.append(d)
    return out


async def _project(space_id: str, project_id: str, uid: str) -> Dict[str, Any]:
    try:
        rows = await brain.space_projects(space_id, uid)
    except ApiError as e:
        if e.status_code in (403, 404):
            raise ApiError(404, "code.project_not_found", "no such project")
        raise
    pr = next((x for x in rows if x.get("id") == project_id), None)
    if pr is None:
        raise ApiError(404, "code.project_not_found", "no such project")
    return work.describe(pr)


async def _listing(all_folders: bool) -> List[Dict[str, Any]]:
    params = {"details": "true", "include_worktrees": "true" if all_folders else "false"}
    if all_folders:
        params["group_forks"] = "false"
    return list(((await svc.runner("GET", "/projects", params=params)) or {}).get("results") or [])


# ── one project list ────────────────────────────────────────────────────────

@router.get("/catalog/all")
async def catalog_all(p: Principal = Depends(require_principal)):
    """Every project of the person's spaces with its local folders (forks and
    worktrees counted inside), and the folders of no project."""
    uid = _guard(p)
    spaces_ = await _spaces(uid)
    per_space, rows = await asyncio.gather(
        asyncio.gather(*[_described(s["id"], uid) for s in spaces_]), _listing(False))
    projects: List[Tuple[Dict[str, Any], Dict[str, Any]]] = [
        (s, d) for s, ds in zip(spaces_, per_space) for d in ds]
    folders: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    unlinked = []
    for row in rows:
        hits = [(s, d) for s, d in projects if work.matches(row, d)]
        for s, d in hits:
            folders.setdefault((s["id"], d["id"]), []).append(_folder(row))
        if not hits:
            rem = (row.get("remotes") or [{}])[0].get("url")
            unlinked.append({**_folder(row),
                             "remote": repo_inventory.strip_credentials(rem) if rem else None})
    out = [{**work.public(d), "space": s, "code_paths": d["code_paths"],
            "folders": folders.get((s["id"], d["id"]), [])} for s, d in projects]
    out.sort(key=lambda x: (x["name"].lower(), x["space"]["name"].lower()))
    return {"projects": out, "unlinked": unlinked, "spaces": spaces_}


# ── a project from a repository ─────────────────────────────────────────────

class FromRepoIn(BaseModel):
    space_id: str = Field(min_length=1, max_length=80)
    url: str = Field(min_length=1, max_length=500)
    name: Optional[str] = Field(None, max_length=120)
    code_path: Optional[str] = Field(None, max_length=100)


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9._-]+", "-", (name or "").lower()).strip("-.")[:64] or "repo"


@router.post("/projects/from-repo")
async def from_repo(req: FromRepoIn, p: Principal = Depends(require_principal)):
    """A new project of `space_id` whose primary is the repo `url` (as seen with
    the space's connections, the inventory of §52), with its mirrors and its
    journal slug, optionally with a local folder."""
    uid = _guard(p)
    if req.space_id not in {s["id"] for s in await _spaces(uid)}:
        raise ApiError(404, "space.not_found", "space not found")
    path = (req.code_path or "").strip()
    if path:
        if not FOLDER_RX.match(path) or path not in {r.get("path") for r in await _listing(True)}:
            raise ApiError(422, "code.folder_invalid", "not a folder of the projects root")
    conns = None if req.space_id.startswith("personal:") else forges.space_rows(req.space_id)
    gh, fj, _used, _errors, origin = await repo_inventory.collect(uid, conns)
    idx = repo_inventory.build_index(gh, fj)
    key = repo_inventory.repo_key(req.url)
    r = idx.get(key)
    if r is None:
        raise ApiError(404, "code.repo_not_found", "this repository is not visible with the space's connections")
    projects = await brain.space_projects(req.space_id, uid)
    rep = repo_inventory.propose(projects, idx, {})
    if key not in {repo_inventory.repo_key(u["url"]) for u in rep["unattached"]}:
        raise ApiError(409, "code.repo_attached", "this repository already belongs to a project")
    heads: Dict[str, Optional[str]] = {}
    for x in repo_inventory.heads_needed([{"links": [{"kind": "repo", "ref": r["url"]}]}], idx):
        conn = origin.get(x["key"])
        heads[x["key"]] = await repo_inventory._head(conn, x) if conn else None
    cb = repo_inventory._codebase(r, idx, heads)
    slug = _slug(r.get("name") or "")
    links = [{"kind": "repo", "ref": cb["primary"]["url"], "role": "primary", "mirror_of": None,
              "meta": {"provider": cb["primary"]["provider"]}}]
    links += [{"kind": "repo", "ref": m["url"], "role": "mirror", "mirror_of": cb["primary"]["url"],
               "meta": {"provider": m["provider"]}} for m in cb["mirrors"]]
    links.append({"kind": "journal_slug", "ref": slug, "role": None, "mirror_of": None, "meta": {}})
    if path:
        links.append({"kind": "code_path", "ref": path, "role": None, "mirror_of": None, "meta": {}})
    out = await brain.create_space_project(req.space_id, uid, {
        "name": (req.name or "").strip() or r.get("name") or slug, "slug": slug, "links": links})
    return {"project": out, "primary": cb["primary"], "mirrors": cb["mirrors"], "notes": cb["notes"]}


# ── local folders of a project ──────────────────────────────────────────────

@router.get("/projects/{project_id}/folders")
async def project_folders(project_id: str, space_id: str = "", p: Principal = Depends(require_principal)):
    """The folders (clones and worktrees included) whose remote is the
    project's primary, or that are already its `code_path`: read only."""
    uid = _guard(p)
    d = await _project(space_id or f"personal:{uid}", project_id, uid)
    out = []
    for row in await _listing(True):
        linked = row.get("path") in d["code_paths"]
        if linked or _same_remote(row, d):
            out.append({**_folder(row), "linked": linked})
    return {"project_id": project_id, "folders": out, "primary": work.public(d)["primary"]}


class LinkFolderIn(BaseModel):
    space_id: str = Field(min_length=1, max_length=80)
    path: str = Field(min_length=1, max_length=100)


@router.post("/projects/{project_id}/folders")
async def link_folder(project_id: str, req: LinkFolderIn, p: Principal = Depends(require_principal)):
    """Link a top-level folder of the projects root to the project (`code_path`)."""
    uid = _guard(p)
    path = req.path.strip()
    if not FOLDER_RX.match(path):
        raise ApiError(422, "code.folder_invalid", "a folder name of the projects root, without '/'")
    row = next((r for r in await _listing(True) if r.get("path") == path), None)
    if row is None:
        raise ApiError(422, "code.folder_invalid", "not a folder of the projects root")
    d = await _project(req.space_id, project_id, uid)
    res = await brain.set_project_link(req.space_id, project_id, uid,
                                       {"kind": "code_path", "ref": path, "role": None,
                                        "mirror_of": None, "meta": {}})
    return {"project_id": project_id, "path": path, "same_remote": _same_remote(row, d),
            "links": (res or {}).get("links")}


# ── saved connections in use ────────────────────────────────────────────────

@router.get("/connections/usage")
async def connections_usage(p: Principal = Depends(require_principal)):
    """For each of the person's saved connections, the work spaces that link it
    (§54.7): what tells two connections with the same name apart."""
    uid = _guard(p)
    names = {s["id"]: s["name"] for s in await _spaces(uid)}
    mine = forges.rows(uid)
    links: Dict[str, List[str]] = {}
    if mine:
        marks = ",".join("?" * len(mine))
        for r in forges._q(f"SELECT linked_from, space_id FROM code_connections "
                           f"WHERE linked_from IN ({marks}) AND space_id IS NOT NULL",
                           tuple(m["id"] for m in mine)):
            links.setdefault(r["linked_from"], []).append(r["space_id"])
    return {"usage": {m["id"]: {"linked": len(links.get(m["id"], [])),
                                "spaces": [{"id": s, "name": names.get(s, "")}
                                           for s in links.get(m["id"], []) if s in names]}
                      for m in mine}}
