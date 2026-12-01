# SPDX-License-Identifier: AGPL-3.0-only
"""Read-only file browser of a project's local folder and of an ERI Code
session's workspace (SPEC §147).

    GET /v1/code/projects/{project_id}/files?path=&folder=   one folder of the project's local folder
    GET /v1/code/projects/{project_id}/file?path=&folder=&mode=preview|download
    GET /v1/code/sessions/{sid}/files?path=                  one folder of the session's workspace
    GET /v1/code/sessions/{sid}/file?path=&mode=preview|download

Who may look is exactly who may see the thing:

* a session: `svc.owned` (its owner in the personal space; in a work space the
  members per the session's visibility), as the session itself and its shared
  files (§137); anyone else 404 `code.not_found`, never reaching the runner;
* a project: the person reaches it in mem0-api (`brain.space_projects` AS the
  person, so membership and project scope decide there), in the space derived
  from the project (§128). A project of the personal space shows the server's
  folders, which are the ERI Code owner's: only to that owner. Anyone else 404
  `code.project_not_found`.

The project's local folders are the runner's listing rows that hold its
codebase (`work.matches`: a `code_path` link, or a remote that is its primary).
The runner owns the trees and decides what of them is shown and served (path
confinement, `.git`, secrets listed as locked and never served, special files,
caps): `code-runner/code_runner/browse.py`. Files are streamed through, never
read whole into memory here. `?space=` names the work space of a session for a
plain download link, which cannot send X-Brain-Space (as §137).
"""
from __future__ import annotations

import fnmatch
import re
from typing import Any, Dict, List, Literal, Tuple

from fastapi import APIRouter, Depends, Query

from .. import brain
from ..auth import Principal, require_principal
from ..errors import ApiError
from . import service as svc
from . import work

router = APIRouter(prefix="/v1/code")

_SPACE_ID = re.compile(r"ws_[0-9A-HJKMNP-TV-Z]{26}")
_PROJECT_ID = re.compile(r"[A-Za-z0-9_:-]{1,64}")


def _not_found() -> ApiError:
    return ApiError(404, "code.project_not_found", "no such project")


async def _with_space(p: Principal, space: str) -> Principal:
    if getattr(p, "space", None) is None and _SPACE_ID.fullmatch(space or ""):
        from .. import spaces
        p = await spaces.apply(p, space)
    return p


def _viewer(p: Principal) -> None:
    """The caller's client may read the server's trees: personal space, the ERI
    Code owner from their own clients (as `require_owner`); a work space, the
    person from their own clients (no `code` flag needed to LOOK: seeing the
    project is enough). Service credentials never."""
    c = svc.cfg()
    if not c["url"] or not c["token"]:
        raise ApiError(503, "code.not_configured", "ERI Code is not configured on this server")
    if p.unrestricted:
        raise _not_found()
    if getattr(p, "space", None) is None:
        if p.user_id not in c["owners"]:
            raise _not_found()
        if not svc.client_allowed(p, c):
            raise ApiError(403, "code.client_forbidden", "ERI Code is not enabled for this client (CODE_TOKEN_NAMES)")
        return
    from .. import spaces
    name = (p.token_name or "").strip()
    if not name or not any(fnmatch.fnmatchcase(name, pat) for pat in svc.person_patterns(spaces.person(p), c)):
        raise ApiError(403, "code.client_forbidden", "ERI Code is not enabled for this client (CODE_TOKEN_NAMES)")


async def _project(p: Principal, project_id: str, space: str) -> Tuple[Dict[str, Any], List[str]]:
    """(the project as `work.describe`, its local folders, code_path first)."""
    from .. import project_spaces, spaces
    if not _PROJECT_ID.fullmatch(project_id or ""):
        raise _not_found()
    p = await _with_space(p, space)
    p = await project_spaces.narrow_for_project(p, project_id, required=True)
    _viewer(p)
    sp = getattr(p, "space", None)
    sid, who = (sp.id, spaces.person(p)) if sp is not None else (f"personal:{p.user_id}", p.user_id)
    try:
        rows = await brain.space_projects(sid, who)
    except ApiError as e:
        if e.status_code in (403, 404):
            raise _not_found()
        raise
    pr = next((x for x in rows if (x or {}).get("id") == project_id), None)
    if pr is None:
        raise _not_found()
    d = work.describe(pr)
    local = await svc.runner("GET", "/projects", params={"details": "true", "include_worktrees": "false"})
    found = [str(r.get("path") or "") for r in (local or {}).get("results") or [] if work.matches(r, d)]
    found = [x for x in found if x]
    found.sort(key=lambda x: (x.strip("/") not in d["code_paths"], x))
    return d, found


def _pick(folders: List[str], folder: str) -> str:
    if not folders:
        raise ApiError(404, "code.no_folder", "this project has no local folder on the server")
    if folder:
        if folder not in folders:
            raise _not_found()
        return folder
    return folders[0]


@router.get("/projects/{project_id}/files")
async def project_files(project_id: str, path: str = Query("", max_length=1000),
                        folder: str = Query("", max_length=300), space: str = Query("", max_length=40),
                        p: Principal = Depends(require_principal)):
    """One folder of the project's local folder: `{project, folders, folder,
    path, entries, truncated}`; `folders: []` when it has none on the server."""
    d, folders = await _project(p, project_id, space)
    head = {"project": {"id": d["id"], "name": d["name"], "slug": d["slug"]}, "folders": folders}
    if not folders:
        return {**head, "folder": None, "path": "", "entries": [], "truncated": False}
    chosen = _pick(folders, folder)
    out = await svc.runner("GET", "/browse", params={"folder": chosen, "path": path})
    return {**head, "folder": chosen, **(out or {})}


@router.get("/projects/{project_id}/file")
async def project_file(project_id: str, path: str = Query(..., min_length=1, max_length=1000),
                       folder: str = Query("", max_length=300),
                       mode: Literal["preview", "download"] = "download",
                       space: str = Query("", max_length=40), p: Principal = Depends(require_principal)):
    """One file of the project's local folder, streamed: a preview (text as
    text/plain, safe images inline; 413 over the preview cap, 415 for a binary)
    or a download (`attachment`)."""
    _d, folders = await _project(p, project_id, space)
    chosen = _pick(folders, folder)
    return await svc.runner_stream("/browse/file", params={"folder": chosen, "path": path, "mode": mode})


async def _session(sid: str, space: str, p: Principal) -> None:
    p = await _with_space(p, space)
    svc.require_code(p)
    svc.owned(sid, p)


@router.get("/sessions/{sid}/files")
async def session_files(sid: str, path: str = Query("", max_length=1000),
                        space: str = Query("", max_length=40), p: Principal = Depends(require_principal)):
    """One folder of the session's workspace (`{path, entries, truncated}`)."""
    await _session(sid, space, p)
    return await svc.runner("GET", f"/sessions/{sid}/browse", params={"path": path})


@router.get("/sessions/{sid}/file")
async def session_file(sid: str, path: str = Query(..., min_length=1, max_length=1000),
                       mode: Literal["preview", "download"] = "download",
                       space: str = Query("", max_length=40), p: Principal = Depends(require_principal)):
    """One file of the session's workspace, streamed (preview or download)."""
    await _session(sid, space, p)
    return await svc.runner_stream(f"/sessions/{sid}/browse/file", params={"path": path, "mode": mode})
