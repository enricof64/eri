# SPDX-License-Identifier: AGPL-3.0-only
"""Local forks of a project (SPEC §86): worktrees and clones grouped under their
main project, with their state and a safe cleanup.

code-runner owns the filesystem: it finds the forks, proves which ones are
merged and removes them (`/forks/scan`, `/forks/cleanup`). brain-assist adds
the one thing the runner cannot see — the pull requests on the forge, read
with the CALLER's connection (personal: the owner's own; work space: the
space's, §54.7) — and decides who may ask:

    GET  /v1/code/forks?project=<folder>          the forks of a main project (picker)
    POST /v1/code/forks/cleanup {project, paths?}  remove the merged, clean ones
    GET  /v1/code/forks/graph?project=&include=&limit=&days=   the fork graph, laid out (SPEC §87)
    GET  /v1/code/forks/commit?project=&sha=       one commit: message, author, date, files

Personal space: the owner (`require_code`). Work space: the folder must hold
one of the space's projects (§55); reading needs the code permission there,
cleaning also a space owner/admin. The Lavoro project page has its own
routes in `work_hub.py`, built on the same functions.

PRs are read with GETs only, through `forge_view._get` (ETag, rate-limit
pause, no redirects, the token never logged), state=all, at most
`PR_PAGES` pages, cached per (connection, repo) like the «Codice» view.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from ..auth import Principal, require_principal
from ..errors import ApiError
from . import forge_view, forges, work
from . import service as svc

log = logging.getLogger("brain-assist.code.forks")

router = APIRouter()

PR_PAGES = 3
_PR_CACHE: Dict[Tuple[str, str], Tuple[float, Dict[str, Dict[str, Any]]]] = {}


def reset_cache() -> None:
    _PR_CACHE.clear()


def _pr_row(d: Dict[str, Any], gh: bool) -> Dict[str, Any]:
    head = d.get("head") or {}
    merged = bool(d.get("merged_at")) if gh else bool(d.get("merged"))
    state = "merged" if merged else ("open" if d.get("state") == "open" else "closed")
    return {"number": int(d.get("number") or 0), "url": str(d.get("html_url") or "")[:500], "state": state,
            "merged": merged, "head_sha": str(head.get("sha") or "")[:64],
            "title": str(d.get("title") or "")[:300]}


async def pulls_by_branch(conn: Dict[str, Any], owner: str, repo: str) -> Dict[str, Dict[str, Any]]:
    """{head branch: PR} for the PRs of `owner/repo` opened from the repo itself
    (not from someone's fork). Several PRs on a branch: the open one, else the
    newest merged, else the newest. Never raises: {} when the forge says no."""
    key = (conn["id"], f"{owner}/{repo}")
    hit = _PR_CACHE.get(key)
    if hit and hit[0] > time.time():
        return hit[1]
    try:
        await forges.ready(conn)
        token = forges.token_of(conn)
    except ApiError:
        return {}
    gh = conn["provider"] == "github"
    base = f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}/pulls"
    full = f"{owner}/{repo}".lower()
    rows: List[Dict[str, Any]] = []
    for page in range(1, PR_PAGES + 1):
        params = {"state": "all", "page": page, ("per_page" if gh else "limit"): 100 if gh else 50}
        if gh:
            params.update(sort="updated", direction="desc")
        try:
            body = await forge_view._get(conn, token, base, params)
        except (forge_view._Limited, ApiError):
            break
        batch = [x for x in (body or []) if isinstance(x, dict)]
        for x in batch:
            hrepo = ((x.get("head") or {}).get("repo") or {}).get("full_name") or ""
            if hrepo and hrepo.lower() != full:
                continue
            ref = (x.get("head") or {}).get("ref")
            if ref:
                rows.append({**_pr_row(x, gh), "_ref": ref})
        if len(batch) < (100 if gh else 50):
            break
    best: Dict[str, Dict[str, Any]] = {}
    rank = {"open": 0, "merged": 1, "closed": 2}
    for r in sorted(rows, key=lambda r: (rank[r["state"]], -r["number"])):
        best.setdefault(r.pop("_ref"), r)
    _PR_CACHE[key] = (time.time() + forge_view.ttl_s(), best)
    return best


async def _prs_for(row: Dict[str, Any], conns: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The PR hints of a main project's folder, through the first connection
    that serves its origin. `*` = the project being scanned (the runner keys
    them by its own remote key otherwise)."""
    ts = forges.targets("", (row.get("remotes") or [])[:1], conns)
    if not ts:
        return {}
    t_ = ts[0]
    conn = next((c for c in conns if c["id"] == t_["connection_id"]), None)
    if conn is None:
        return {}
    prs = await pulls_by_branch(conn, t_["owner"], t_["repo"])
    return {"*": prs} if prs else {}


async def _local_rows() -> List[Dict[str, Any]]:
    d = await svc.runner("GET", "/projects", params={"details": "true", "include_worktrees": "false"})
    return (d or {}).get("results") or []


def _public(out: Dict[str, Any]) -> Dict[str, Any]:
    """The runner's answer for the clients: one project, absolute host paths
    left out (they say nothing to a phone and name the server's layout)."""
    proj = (out.get("projects") or [None])[0]
    if proj is None:
        return {"project": None, "forks": [], "counts": {}, "autoclean": out.get("autoclean")}
    rows = []
    for r in proj.get("forks") or []:
        r = dict(r)
        if str(r.get("main") or "").startswith("/"):
            r["main"] = None
        if str(r.get("path") or "").startswith("/"):
            r["path"] = r.get("name")
        rows.append(r)
    return {"project": proj.get("path"), "default_branch": proj.get("default_branch"),
            "forks": rows, "counts": proj.get("counts") or {}, "autoclean": out.get("autoclean"),
            "stale_days": out.get("stale_days")}


async def scan_row(row: Dict[str, Any], conns: List[Dict[str, Any]], fresh: bool = False) -> Dict[str, Any]:
    body = {"project": row["path"], "prs": await _prs_for(row, conns), "fresh": fresh}
    return _public(await svc.runner("POST", "/forks/scan", body, timeout=120))


async def cleanup_row(row: Dict[str, Any], conns: List[Dict[str, Any]], paths: List[str], who: str
                      ) -> Dict[str, Any]:
    body = {"project": row["path"], "paths": paths, "prs": await _prs_for(row, conns), "who": who}
    res = await svc.runner("POST", "/forks/cleanup", body, timeout=600)
    log.info("forks cleanup by %s on %s: %d removed, %d skipped, %d errors", who, row["path"],
             len(res.get("removed") or []), len(res.get("skipped") or []), len(res.get("errors") or []))
    return res


def _who(p: Principal) -> str:
    """The PERSON (in a work space `user_id` is the space's scope)."""
    if getattr(p, "space", None) is None:
        return p.user_id
    from .. import spaces
    return spaces.person(p)


async def _row_for(p: Principal, project: str) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """(the main project's folder row, the connections to read its PRs with)."""
    project = (project or "").strip().strip("/")
    sp = getattr(p, "space", None)
    if sp is not None:
        projects_ = await work.projects(p)
        for row in await _local_rows():
            if str(row.get("path") or "").strip("/") != project:
                continue
            pr = work.project_for_row(row, projects_)
            if pr is None:
                break
            return {**row, "project_id": pr["id"]}, forges.space_rows(sp.id)
        raise ApiError(404, "code.project_not_found", "no such project folder here")
    row = next((r for r in await _local_rows() if str(r.get("path") or "").strip("/") == project), None)
    if row is None or not row.get("git"):
        raise ApiError(404, "code.project_not_found", "no such project folder")
    return row, forges.rows(p.user_id)


@router.get("/v1/code/forks")
async def list_forks(project: str = Query(..., min_length=1, max_length=300), fresh: bool = False,
                     p: Principal = Depends(require_principal)):
    svc.require_code(p)
    row, conns = await _row_for(p, project)
    return await scan_row(row, conns, fresh)


class CleanupIn(BaseModel):
    project: str = Field(min_length=1, max_length=300)
    # empty = every merged, clean fork of the project («Pulisci i fork uniti»)
    paths: List[str] = Field(default_factory=list, max_length=500)


@router.post("/v1/code/forks/cleanup")
async def cleanup_forks(req: CleanupIn, p: Principal = Depends(require_principal)):
    svc.require_code(p)
    sp = getattr(p, "space", None)
    if sp is not None and not sp.manager:
        raise ApiError(403, "code.forks_forbidden", "cleaning a project's forks is for the space's owners and admins")
    row, conns = await _row_for(p, req.project)
    if sp is not None and not sp.code_in(row.get("project_id")):
        raise ApiError(403, "code.space_forbidden", "ERI Code in this project needs the code permission")
    return await cleanup_row(row, conns, req.paths, _who(p))


# ── the fork graph (SPEC §87) ───────────────────────────────────────────────

STATES = ("active", "merged", "abandoned")


def parse_include(include: str) -> List[str]:
    """`active,merged` -> the states to draw (unknown words dropped; none = the default)."""
    got = [x for x in (include or "").split(",") if x in STATES]
    return list(dict.fromkeys(got)) or ["active", "abandoned"]


def _public_graph(d: Dict[str, Any]) -> Dict[str, Any]:
    for f in d.get("forks") or []:
        if str(f.get("path") or "").startswith("/"):
            f["path"] = f.get("name")
    for r in d.get("rows") or []:
        for lb in r.get("labels") or []:
            if str(lb.get("fork") or "").startswith("/"):
                lb["fork"] = None
        if str(r.get("sha") or "").startswith("wip:/"):
            r["sha"] = "wip:" + r["sha"].rsplit("/", 1)[-1]
    return d


async def graph_row(row: Dict[str, Any], conns: List[Dict[str, Any]], include: List[str], limit: int,
                    days: Optional[float]) -> Dict[str, Any]:
    body: Dict[str, Any] = {"project": row["path"], "include": include, "limit": limit,
                            "prs": await _prs_for(row, conns)}
    if days:
        body["days"] = days
    return _public_graph(await svc.runner("POST", "/forks/graph", body, timeout=180))


async def commit_row(row: Dict[str, Any], sha: str) -> Dict[str, Any]:
    return await svc.runner("POST", "/forks/commit", {"project": row["path"], "sha": sha}, timeout=60)


@router.get("/v1/code/forks/graph")
async def fork_graph(project: str = Query(..., min_length=1, max_length=300), include: str = "",
                     limit: int = Query(300, ge=10, le=2000), days: Optional[float] = Query(None, gt=0, le=3650),
                     p: Principal = Depends(require_principal)):
    svc.require_code(p)
    row, conns = await _row_for(p, project)
    return await graph_row(row, conns, parse_include(include), limit, days)


@router.get("/v1/code/forks/commit")
async def fork_commit(project: str = Query(..., min_length=1, max_length=300),
                      sha: str = Query(..., pattern=r"^[0-9a-fA-F]{7,40}$"),
                      p: Principal = Depends(require_principal)):
    svc.require_code(p)
    row, _ = await _row_for(p, project)
    return await commit_row(row, sha)


# ── the Lavoro project page (work_hub.py's routes) ──────────────────────────

async def project_row(p: Principal, project: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The local folder holding a work project's primary (its main project), or None."""
    d = work.describe(project)
    if not d["primary"] and not d["code_paths"]:
        return None
    hits = [r for r in await _local_rows() if r.get("git") and work.matches(r, d)]
    hits.sort(key=lambda r: -(r.get("forks") or 0))
    return hits[0] if hits else None


async def for_project(p: Principal, pid: str, project: Dict[str, Any], fresh: bool = False) -> Dict[str, Any]:
    if not p.space.code_in(pid):
        raise ApiError(403, "code.space_forbidden", "ERI Code in this project needs the code permission")
    row = await project_row(p, project)
    if row is None:
        return {"available": False, "reason": "no_local_repo", "forks": [], "counts": {},
                "can_clean": False}
    out = await scan_row(row, forges.space_rows(p.space.id), fresh)
    return {"available": True, **out, "can_clean": bool(p.space.manager)}


async def graph_project(p: Principal, pid: str, project: Dict[str, Any], include: List[str], limit: int,
                        days: Optional[float]) -> Dict[str, Any]:
    if not p.space.code_in(pid):
        raise ApiError(403, "code.space_forbidden", "ERI Code in this project needs the code permission")
    row = await project_row(p, project)
    if row is None:
        return {"available": False, "reason": "no_local_repo", "rows": [], "forks": [], "lanes": 0}
    out = await graph_row(row, forges.space_rows(p.space.id), include, limit, days)
    return {"available": True, **out, "can_clean": bool(p.space.manager)}


async def commit_project(p: Principal, pid: str, project: Dict[str, Any], sha: str) -> Dict[str, Any]:
    if not p.space.code_in(pid):
        raise ApiError(403, "code.space_forbidden", "ERI Code in this project needs the code permission")
    row = await project_row(p, project)
    if row is None:
        raise ApiError(404, "code.project_not_found", "this project has no local repository")
    return await commit_row(row, sha)


async def clean_project(p: Principal, pid: str, project: Dict[str, Any], paths: List[str]) -> Dict[str, Any]:
    if not p.space.code_in(pid):
        raise ApiError(403, "code.space_forbidden", "ERI Code in this project needs the code permission")
    if not p.space.manager:
        raise ApiError(403, "code.forks_forbidden", "cleaning a project's forks is for the space's owners and admins")
    row = await project_row(p, project)
    if row is None:
        raise ApiError(404, "code.project_not_found", "this project has no local repository")
    return await cleanup_row(row, forges.space_rows(p.space.id), paths, _who(p))
