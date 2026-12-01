# SPDX-License-Identifier: AGPL-3.0-only
"""A project's artifacts for ERI Code (SPEC §145).

ERI Chat designs (plans, specs as artifacts of a chat filed in a project), ERI
Code executes: the artifacts of the chats of a project are listed and read BY
the project, so a coding session needs no download and re-upload.

    GET  /v1/code/projects/{project_id}/artifacts             the project's artifacts, newest first
    GET  /v1/code/projects/{project_id}/artifacts/{id}        ?version=&offset=&limit= one version's text
    GET  /v1/code/projects/{project_id}/checkout              how ERI Code opens the project ({mode, path}…)
    POST /v1/code/internal/artifacts                          code-runner only: the same, as a session

Who sees what is the chat's rule, never a new one: the person must reach the
project (mem0-api, as the person: the space of the project, §128; a project-
scoped member only their projects), and an artifact is listed only when the
person may see its conversation (`history.sees`: in a work space a `private`
chat is its author's, a `project` chat the project's; a personal chat its
owner's). Anything else is 404, never 403.

A session reads as the person who drives it NOW (`service.acting`: membership
asked again); the project is the session's (`project_id` in a work space, the
personal-space project whose codebase its folder holds otherwise). An artifact
sent to the session with «Manda a ERI Code» (`code_sessions.artifacts`) is also
readable by it, as long as the person may still see it.
"""
from __future__ import annotations

import hmac
import json
import logging
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Body, Depends, Query, Request

from .. import brain
from ..auth import Principal, require_principal
from ..errors import ApiError
from . import service as svc

log = logging.getLogger("brain-assist.code.artifacts")

router = APIRouter(prefix="/v1/code")

READ_CHARS = 12000          # a read without `limit` (same page as the chat's artifact tool, §113)
MAX_CHARS = 40000           # the most one read returns
MAX_LIST = 200


def _not_found() -> ApiError:
    return ApiError(404, "artifact.not_found", "artifact not found")


def _project_gone() -> ApiError:
    return ApiError(404, "code.project_not_found", "no such project")


# ── reach: the project, as the person ───────────────────────────────────────

async def reach(p: Principal, project_id: str) -> Tuple[Principal, Any, Optional[Dict[str, Any]]]:
    """(the principal in the project's space, its history reach, the project's
    chat folder or None) — 404 `code.project_not_found` when the person does
    not reach the project."""
    from .. import project_spaces, spaces
    from ..history import service as history
    pid = (project_id or "").strip()
    if not pid or not spaces.enabled():
        raise _project_gone()
    pw = await project_spaces.narrow_for_project(p, pid, required=True)
    acc = await history.access(pw)
    if acc.projects is not None and pid not in acc.projects:
        raise _project_gone()
    sid = acc.space_id or f"{spaces.PERSONAL_PREFIX}{acc.viewer}"
    try:
        rows = await brain.space_projects(sid, acc.viewer)
    except ApiError as e:
        if e.status_code in (403, 404):
            raise _project_gone()
        raise
    if not any((x or {}).get("id") == pid for x in rows):
        raise _project_gone()
    folder = history.store().project_for_brain(acc.user_id, pid)
    if folder is not None and not history.folder_visible(folder, acc):
        folder = None
    return pw, acc, folder


def _conversations(acc: Any, folder: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """The project's chats the person may see (not in the trash)."""
    from ..history import service as history
    if folder is None:
        return {}
    rows = history.store().execute(
        "SELECT * FROM conversations WHERE project_id=? AND owner=? AND deleted_at IS NULL",
        (folder["id"], acc.user_id))
    return {c["id"]: c for c in rows if history.sees(c, acc)}


def _row(a: Dict[str, Any], conv: Optional[Dict[str, Any]], attached: bool = False) -> Dict[str, Any]:
    out = {"id": a["id"], "title": a["title"], "type": a["type"], "language": a.get("language"),
           "latest_version": int(a["latest_version"]), "created_at": a["created_at"],
           "updated_at": a["updated_at"], "conversation_id": a["conversation_id"],
           "conversation_title": (conv or {}).get("title") or ""}
    if attached:
        out["attached"] = True
    return out


def listing(acc: Any, folder: Optional[Dict[str, Any]],
            extra: Optional[List[Tuple[Dict[str, Any], Optional[Dict[str, Any]]]]] = None) -> List[Dict[str, Any]]:
    from ..artifacts.store import store
    convs = _conversations(acc, folder)
    st = store()
    out: List[Dict[str, Any]] = []
    for cid, conv in convs.items():
        out += [_row(a, conv) for a in st.by_conversation(cid)]
    have = {r["id"] for r in out}
    for a, conv in extra or []:
        if a["id"] not in have:
            out.append(_row(a, conv, attached=True))
            have.add(a["id"])
    out.sort(key=lambda r: float(r["updated_at"] or 0), reverse=True)
    return out[:MAX_LIST]


def clip(text: str, offset: int, limit: Optional[int]) -> Dict[str, Any]:
    """One page of a long text: `offset` in characters, `limit` at most MAX_CHARS."""
    n = len(text)
    off = max(0, min(int(offset or 0), n))
    lim = max(1, min(int(limit or READ_CHARS), MAX_CHARS))
    part = text[off:off + lim]
    end = off + len(part)
    return {"content": part, "offset": off, "length": n, "next_offset": end if end < n else None}


def content_of(a: Dict[str, Any], conv: Optional[Dict[str, Any]], version: Optional[int],
               offset: int, limit: Optional[int]) -> Dict[str, Any]:
    from ..artifacts import spec
    from ..artifacts.store import store
    v = store().version(a["id"], version)
    if v is None:
        raise ApiError(404, "artifact.version_not_found", "version not found")
    out = _row(a, conv)
    out.update({"version": int(v["version"]), "versions": [int(x["version"]) for x in store().versions(a["id"])],
                "version_title": v["title"], "version_type": v["type"], **clip(v.get("content") or "", offset, limit)})
    if spec.is_binary(v["type"]):
        out["binary"] = True        # SPEC §81: the text is the summary of the file
    return out


def find(acc: Any, folder: Optional[Dict[str, Any]], aid: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """The artifact if it belongs to a chat of the project the person sees."""
    from ..artifacts.store import store
    a = store().get(aid)
    if a is None:
        raise _not_found()
    conv = _conversations(acc, folder).get(a["conversation_id"])
    if conv is None:
        raise _not_found()
    return a, conv


# ── the routes (the person's clients) ────────────────────────────────────────

@router.get("/projects/{project_id}/artifacts")
async def project_artifacts(project_id: str, p: Principal = Depends(require_principal)):
    _pw, acc, folder = await reach(p, project_id)
    return {"project_id": project_id, "space_id": acc.space_id, "artifacts": listing(acc, folder)}


@router.get("/projects/{project_id}/artifacts/{aid}")
async def project_artifact(project_id: str, aid: str, version: Optional[int] = Query(None, ge=1),
                           offset: int = Query(0, ge=0), limit: Optional[int] = Query(None, ge=1, le=MAX_CHARS),
                           p: Principal = Depends(require_principal)):
    _pw, acc, folder = await reach(p, project_id)
    a, conv = find(acc, folder, aid)
    return {"project_id": project_id, **content_of(a, conv, version, offset, limit)}


@router.get("/projects/{project_id}/checkout")
async def project_checkout(project_id: str, p: Principal = Depends(require_principal)):
    """How ERI Code opens this project for «Manda a ERI Code»: `{project_id,
    name, space_id (null = personal), mode, path | connection_id + repo_owner +
    repo_name}`, with the rules of `code_task` (SPEC §144): a work project's
    primary checkout (a local folder, else a clone through the space's
    connection); a personal one the owner's folder holding it. 409 with the
    reason when there is none."""
    from ..tools import code_task as ct
    cands = await ct.candidates(p)
    c = next((x for x in cands if x.get("id") == project_id), None)
    if c is None:
        raise _project_gone()
    _pw, how, reason = await ct.checkout(p, c)
    if reason is not None:
        raise ApiError(409, f"code.checkout_{reason}", ct.REASONS.get(reason, reason))
    return {"project_id": project_id, "name": c.get("name") or "", "slug": c.get("slug") or "",
            "space_id": None if c.get("personal") else c.get("space_id"), **(how or {})}


# ── the same for a session (code-runner) ─────────────────────────────────────

def attached(r: Dict[str, Any]) -> List[str]:
    try:
        ids = json.loads(r.get("artifacts") or "[]")
    except ValueError:
        return []
    return [str(x) for x in ids if isinstance(x, str)][:20]


async def _personal_project(r: Dict[str, Any], p: Principal) -> Optional[str]:
    """The personal-space project whose codebase the session's folder holds
    (exactly one), else None."""
    from . import project_catalog, work
    from .. import spaces
    if not spaces.enabled() or not r.get("path") or r.get("mode") == "new":
        return None
    projects_ = await project_catalog._described(f"{spaces.PERSONAL_PREFIX}{p.user_id}", p.user_id)
    if not projects_:
        return None
    listing_ = await svc.runner("GET", "/projects", params={"details": "true", "include_worktrees": "false"})
    row = next((x for x in (listing_ or {}).get("results") or []
                if str(x.get("path") or "").strip("/") == str(r["path"]).strip("/")), None)
    pr = work.project_for_row(row, projects_) if row is not None else None
    return pr["id"] if pr else None


async def _visible_attached(r: Dict[str, Any], p: Principal) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
    """The artifacts sent to the session that the person may still see."""
    from ..artifacts import routes as aroutes
    from ..history import service as history
    out = []
    for aid in attached(r):
        try:
            a = await aroutes.visible(aid, p)
        except ApiError:
            continue
        conv = history.store().get_conversation(a["conversation_id"])
        if conv is not None:
            out.append((a, conv))
    return out


def _runner_only(request: Request) -> None:
    want = svc.cfg().get("token") or ""
    got = request.headers.get("authorization") or ""
    if not want or not hmac.compare_digest(got.encode(), f"Bearer {want}".encode()):
        raise ApiError(401, "code.runner_only", "code-runner's bearer required")


@router.post("/internal/artifacts")
async def session_artifacts(request: Request, body: Dict[str, Any] = Body(default={})):
    """code-runner only (bearer CODE_RUNNER_TOKEN): the `project_artifacts` and
    `read_artifact` tools of a session. `{session_id, op: list | read, id?,
    version?, offset?, limit?}`. No credential ever enters the sandbox: the
    runner asks with the session id, brain-assist answers as its person."""
    _runner_only(request)
    sid = str(body.get("session_id") or "")
    r = svc.row(sid) if sid else None
    if r is None or r.get("status") in ("discarded", "denied", "deleted"):
        raise ApiError(404, "code.no_session", "no ERI Code session with this id")
    try:
        p = await svc.acting(r)
    except ApiError as e:
        if e.code in svc.GONE:
            raise ApiError(403, e.code, e.message)
        raise
    pid = str(r.get("project_id") or "") if r.get("space_id") else (await _personal_project(r, p) or "")
    acc, folder, project = None, None, None
    if pid:
        try:
            _pw, acc, folder = await reach(p, pid)
            project = {"id": pid}
        except ApiError as e:
            if e.code != "code.project_not_found":
                raise
    extra = await _visible_attached(r, p)
    op = str(body.get("op") or "")
    if op == "list":
        return {"project": project, "artifacts": listing(acc, folder, extra) if acc is not None
                else [_row(a, c, attached=True) for a, c in extra]}
    if op != "read":
        raise ApiError(422, "code.artifact_op", "op must be list or read")
    aid = str(body.get("id") or "").strip()
    try:
        version = int(body["version"]) if body.get("version") not in (None, "", 0) else None
        offset = max(0, int(body.get("offset") or 0))
        limit = int(body["limit"]) if body.get("limit") not in (None, "", 0) else None
    except (TypeError, ValueError):
        raise ApiError(422, "code.artifact_args", "version, offset and limit are numbers")
    if version is not None and version < 1:
        raise ApiError(422, "code.artifact_args", "version starts at 1")
    hit = next(((a, c) for a, c in extra if a["id"] == aid), None)
    if hit is None and acc is not None:
        try:
            hit = find(acc, folder, aid)
        except ApiError:
            hit = None
    if hit is None:
        raise _not_found()
    return {"project": project, **content_of(hit[0], hit[1], version, offset, limit)}
