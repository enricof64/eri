# SPDX-License-Identifier: AGPL-3.0-only
"""ERI Code in a WORK space: the project catalog (SPEC §55, design §2.4, §9.1
PR 8, owner decision 8).

In the personal space ERI Code is the owner's, exactly as before (SPEC §25).
In a work space it opens by SPACE ROLE (owners and admins, a member with the
`code` flag; a project-scoped member only in the projects where they have
it) and only on a project's **primary** repository:

* the projects come from mem0-api AS the person (`brain.space_projects`), so
  the project rules of §51 decide what they see;
* a project's codebase is its `repo` link with `role: primary` (a single repo
  link not yet classified by the inventory counts as primary; a `mirror` is
  never one), plus its `code_path` folders under `CODE_ROOT`;
* a local folder belongs to a project when a `code_path` link names it, or
  when one of its remotes IS the primary (`repo_key`, the inventory's
  identity: https / ssh / `.git` / credentials do not matter). A folder that
  only has the mirror as a remote does not: the session clones the primary;
* push targets are the remotes that are the primary, through the SPACE's
  forge connections (`forges.space_rows`, a linked one reads its person's
  token at use time, §54.7) — a mirror is never a push target.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

from ..errors import ApiError
from . import forges
from .repo_inventory import repo_key, strip_credentials


def primary_link(links: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The project's primary repo link, or None (no repo, several unclassified
    repos, or mirrors only: the inventory decides first, §52)."""
    repos = [lk for lk in links or [] if lk.get("kind") == "repo"]
    prim = [lk for lk in repos if lk.get("role") == "primary"]
    if len(prim) == 1:
        return prim[0]
    if not prim and len(repos) == 1 and not repos[0].get("role"):
        return repos[0]
    return None


def _provider(url: str, meta: Dict[str, Any]) -> str:
    prov = str((meta or {}).get("provider") or "").lower()
    if prov in forges.PROVIDERS:
        return prov
    host = forges.canon_host(urlsplit(url).hostname or "") if "://" in url else ""
    gh = forges.canon_host(urlsplit(forges.github_web()).hostname or "")
    return "github" if host and host == gh else "forgejo"


def describe(pr: Dict[str, Any]) -> Dict[str, Any]:
    """What ERI Code needs of a project: id, name, slug, the primary repo,
    its local folders and its graph id."""
    links = pr.get("links") or []
    prim = primary_link(links)
    primary = None
    if prim is not None:
        url = strip_credentials(str(prim.get("ref") or ""))
        primary = {"url": url, "key": repo_key(url), "provider": _provider(url, prim.get("meta") or {}),
                   "confirmed": prim.get("role") == "primary"}
        parsed = forges.parse_remote(url)
        if parsed:
            primary.update(owner=parsed[1], repo=parsed[2])
    paths = [str(lk.get("ref") or "").strip().strip("/") for lk in links if lk.get("kind") == "code_path"]
    graph = next((str(lk.get("ref") or "") for lk in links if lk.get("kind") == "graph_repo"), "")
    return {"id": pr.get("id"), "name": pr.get("name") or pr.get("slug") or "", "slug": pr.get("slug") or "",
            "primary": primary, "code_paths": [x for x in paths if x], "graph_repo": graph}


async def projects(p: Any) -> List[Dict[str, Any]]:
    """The projects of `p`'s work space where the person may use ERI Code and
    that have a codebase (a primary repo or a local folder)."""
    from .. import brain, spaces
    sp = p.space
    try:
        rows = await brain.space_projects(sp.id, spaces.person(p))
    except ApiError as e:
        if e.status_code in (403, 404):
            raise ApiError(404, "space.not_found", "space not found")
        raise
    out = []
    for pr in rows:
        if not sp.code_in(pr.get("id")):
            continue
        d = describe(pr)
        if d["primary"] or d["code_paths"]:
            out.append(d)
    return out


def project_of(projects_: List[Dict[str, Any]], project_id: str) -> Dict[str, Any]:
    hit = next((x for x in projects_ if x["id"] == project_id), None)
    if hit is None:
        raise ApiError(404, "code.project_not_found", "no such project with a codebase you can use here")
    return hit


def remote_is_primary(rem: Dict[str, Any], pr: Dict[str, Any]) -> bool:
    prim = pr.get("primary")
    return bool(prim) and repo_key(str(rem.get("url") or "")) == prim["key"]


def matches(row: Dict[str, Any], pr: Dict[str, Any]) -> bool:
    """Does this local folder (a runner `/projects` row) hold the project's codebase?"""
    path = str(row.get("path") or "").strip().strip("/")
    if path and path in pr["code_paths"]:
        return True
    return any(remote_is_primary(rem, pr) for rem in row.get("remotes") or [])


def project_for_row(row: Dict[str, Any], projects_: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    hits = [pr for pr in projects_ if matches(row, pr)]
    return hits[0] if len(hits) == 1 else None


def targets(space_id: str, remotes: List[Dict[str, Any]], pr: Optional[Dict[str, Any]]
            ) -> List[Dict[str, Any]]:
    """Where a work session may push: the remotes that are the project's
    primary, through the space's connections (never a mirror)."""
    if pr is None:
        return []
    mine = [rem for rem in remotes or [] if remote_is_primary(rem, pr)]
    return forges.targets("", mine, forges.space_rows(space_id))


def clone_is_primary(conn: Dict[str, Any], owner: str, repo: str, pr: Dict[str, Any]) -> bool:
    prim = pr.get("primary")
    return bool(prim) and repo_key(f"{forges.web_url(conn)}/{owner}/{repo}") == prim["key"]


def public(pr: Dict[str, Any]) -> Dict[str, Any]:
    prim = pr.get("primary")
    return {"id": pr["id"], "name": pr["name"], "slug": pr["slug"],
            "primary": ({k: prim.get(k) for k in ("url", "provider", "owner", "repo", "confirmed")}
                        if prim else None)}
