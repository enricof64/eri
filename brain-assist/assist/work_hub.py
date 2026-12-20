# SPDX-License-Identifier: MPL-2.0
"""The project hub and ticket attachments (Second Brain Work Phase 2 PR 3, SPEC §61).

Design: ``docs/design/work-phase2.md`` §9. Work spaces only: the request must
be IN the space it names (``X-Brain-Space`` / ``hello.space_id``), otherwise
``404 space.not_found``.

``GET /v1/app/spaces/{sid}/projects/{pid}/hub`` — one call for the project
page. Sections are built in parallel, each from its own source, and each can
fail alone (``errors: {section: code}``, ``partial: true``): a slow source
never blanks the page.

=============  ================================================================
section        source
=============  ================================================================
project        eri-brain-api, the project and its links (repos primary/mirror…)
tickets        eri-brain-api: open tickets of the project by status category,
               assigned to the caller, the most recently updated
decisions      eri-brain-api: the latest decisions (ADR-style)
docs           eri-brain-api: the latest documents
memory         eri-brain-api: the space's memories tagged with the project
activity       eri-brain-api: the project's latest ticket events
chats          brain-assist history: the project's chat folder, as the caller
               sees it (shared and their own private chats)
code           brain-assist ERI Code: the project's sessions — only when the
               caller may use ERI Code there and the project has a codebase
architecture   eri-coding-mcp: the services diagram's summary (stats, source),
               never the diagram
=============  ================================================================

``GET /v1/app/spaces/{sid}/projects/{pid}/architecture?level=services|modules|files&scope=``
— the «Architettura» tab (issue #355): a Mermaid diagram of the project's
repository, made without any LLM by eri-coding-mcp's
``architecture_diagram`` (services from docker-compose, modules from the code
graph). ``…/architecture/render`` is the same diagram as a viewer page (the
artifacts' mermaid renderer, sandboxed, movable and zoomable) for an iframe;
an iframe sends no ``X-Brain-Space``, so that route takes the space from the
path (the person must still be a member). Code permission on the project.

Everything from eri-brain-api is asked AS THE PERSON (internal routes with
``as_user``): their membership, project scope and capabilities decide.

Attachments (bytes here, metadata in eri-brain-api):

  POST   /v1/app/spaces/{sid}/tickets/{ref}/attachments   multipart `file` (+ `comment_id`)
  GET    /v1/app/spaces/{sid}/attachments/{aid}           the file, as a download
                                                           (``?inline=1``: a raster image shown
                                                           in place, SPEC §84)
  DELETE /v1/app/spaces/{sid}/attachments/{aid}           uploader, or owner/admin

The bytes live under ``TICKET_FILES_DIR`` (default: next to the chat history,
``ticket-files/<space>/<attachment id>``), never in Postgres. eri-brain-api decides
who may read or delete (the ticket's rules); brain-assist serves the file only
after it said yes, as a download (``Content-Disposition: attachment``,
``nosniff``); only a PNG/JPEG/GIF/WebP whose own bytes say so may be shown
inline, sandboxed. The type is read from the bytes, not from the client's
label. A symlink in the store (the space's folder or the file) is never
followed: the file is opened with ``O_NOFOLLOW`` and must be a regular file.
"""
from __future__ import annotations

import asyncio
import gzip
import hashlib
import json
import logging
import os
import re
import secrets
import stat
import time
import urllib.parse
from typing import Any, Awaitable, Callable, Dict, Iterator, List, Optional, Tuple

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi import Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from . import attachments as att_mod
from . import spaces
from .auth import Principal, require_principal
from .errors import ApiError
from .tickets import client as tclient

log = logging.getLogger("brain-assist.work_hub")
router = APIRouter(prefix="/v1/app")

_SPACE_RE = re.compile(r"ws_[0-9A-HJKMNP-TV-Z]{26}")
_PROJECT_RE = re.compile(r"pr_[0-9A-HJKMNP-TV-Z]{26}")
_ATT_RE = re.compile(r"ta_[0-9A-HJKMNP-TV-Z]{26}")
_REF_RE = re.compile(r"(tk_[0-9A-HJKMNP-TV-Z]{26}|[A-Za-z][A-Za-z0-9]{1,9}-[0-9]{1,9})")
_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
SECTIONS = ("tickets", "decisions", "docs", "memory", "activity", "chats", "code", "architecture")
SECTION_TIMEOUT_S = 8.0


def max_file_bytes() -> int:
    try:
        return int(float(os.getenv("TICKET_FILE_MAX_BYTES", 20 * 1024 * 1024)))
    except ValueError:
        return 20 * 1024 * 1024


def files_dir() -> str:
    explicit = os.getenv("TICKET_FILES_DIR", "").strip()
    if explicit:
        return explicit
    hist = os.getenv("CHAT_HISTORY_STORE", "/data/history.sqlite")
    if hist.startswith("sqlite:///"):
        hist = hist[len("sqlite:///"):]
    return os.path.join(os.path.dirname(hist) or ".", "ticket-files")


def _ulid() -> str:
    def b32(v: int, n: int) -> str:
        out = []
        for _ in range(n):
            out.append(_CROCKFORD[v & 31])
            v >>= 5
        return "".join(reversed(out))
    return b32(int(time.time() * 1000) & ((1 << 48) - 1), 10) + b32(secrets.randbits(80), 16)


def _in_space(p: Principal, space_id: str) -> str:
    """The person, if the request runs in that work space; 404 otherwise."""
    sp = getattr(p, "space", None)
    if not _SPACE_RE.fullmatch(space_id or "") or sp is None or sp.id != space_id:
        raise ApiError(404, "space.not_found", "space not found")
    return spaces.person(p)


def _file_path(space_id: str, att_id: str) -> str:
    if not _SPACE_RE.fullmatch(space_id) or not _ATT_RE.fullmatch(att_id):
        raise ApiError(404, "tickets.attachment_not_found", "attachment not found")
    return os.path.join(files_dir(), space_id, att_id)


#: SPEC §84: the only types ever shown in place (never SVG, HTML or PDF: those
#: can carry script). The type comes from the file's first bytes at serve time.
INLINE_TYPES = ("image/png", "image/jpeg", "image/gif", "image/webp")
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_CHUNK = 64 * 1024


def _missing() -> ApiError:
    return ApiError(404, "tickets.attachment_missing", "the file is no longer on the server")


def _space_dir(space_id: str, create: bool = False) -> str:
    """The space's folder of the store, refused when it is a symlink or not a
    folder (a link there could point anywhere on the disk)."""
    d = os.path.join(files_dir(), space_id)
    if create:
        os.makedirs(d, mode=0o700, exist_ok=True)
    try:
        st = os.lstat(d)
    except OSError:
        raise _missing() from None
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        log.warning("ticket files: %s is not a plain folder, refused", space_id)
        raise _missing()
    return d


def _open_file(space_id: str, att_id: str) -> Tuple[int, int]:
    """(fd, size) of a stored file: no symlink, a regular file, inside the store."""
    path = _file_path(space_id, att_id)
    d = _space_dir(space_id)
    root = os.path.realpath(files_dir())
    if os.path.dirname(os.path.realpath(path)) != os.path.realpath(d) or \
            not os.path.realpath(d).startswith(root + os.sep):
        raise _missing()
    try:
        fd = os.open(path, os.O_RDONLY | _NOFOLLOW | getattr(os, "O_CLOEXEC", 0))
    except OSError:                              # missing, or a symlink (ELOOP)
        raise _missing() from None
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode):
        os.close(fd)
        raise _missing()
    return fd, st.st_size


def image_type(head: bytes) -> Optional[str]:
    """PNG / JPEG / GIF / WebP from the magic bytes, else None."""
    if head[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return None


def _disposition(kind: str, name: str) -> str:
    quoted = urllib.parse.quote(name, safe="")
    if quoted == name:
        return f'{kind}; filename="{name}"'
    return f"{kind}; filename*=utf-8''{quoted}"


def _stream(fd: int) -> Iterator[bytes]:
    with os.fdopen(fd, "rb") as f:
        while True:
            chunk = f.read(_CHUNK)
            if not chunk:
                return
            yield chunk


# ── the hub ──────────────────────────────────────────────────────────────────

async def _call(who: str, method: str, path: str, **kw) -> Any:
    return await tclient.call(method, path, as_user=who, **kw)


async def _project(sid: str, pid: str, who: str) -> Dict[str, Any]:
    d = await _call(who, "GET", tclient.space_path(sid, "projects"))
    for pr in (d or {}).get("projects") or []:
        if pr.get("id") == pid:
            return pr
    raise ApiError(404, "project.not_found", "project not found")


async def _tickets(sid: str, pid: str, who: str) -> Dict[str, Any]:
    d = await _call(who, "GET", tclient.space_path(sid, "tickets"),
                    params={"project": pid, "open": "true", "limit": 200})
    rows = (d or {}).get("tickets") or []
    by: Dict[str, int] = {}
    for t in rows:
        by[t["status_category"]] = by.get(t["status_category"], 0) + 1

    def brief(t: Dict[str, Any]) -> Dict[str, Any]:
        return {k: t.get(k) for k in ("id", "key", "title", "status", "status_category", "priority",
                                      "assignee", "due", "trust", "updated_at")}
    return {"open": len(rows), "more": bool((d or {}).get("next_cursor")), "by_category": by,
            "assigned_to_me": [brief(t) for t in rows if t.get("assignee") == who][:10],
            "recent": [brief(t) for t in rows[:10]]}


async def _docs(sid: str, pid: str, who: str, kind: str) -> Dict[str, Any]:
    d = await _call(who, "GET", tclient.space_path(sid, "projects", pid, "docs"),
                    params={"kind": kind, "limit": 5})
    return {"items": (d or {}).get("docs") or [], "can_write": bool((d or {}).get("can_write"))}


async def _memory(sid: str, pid: str, who: str) -> Dict[str, Any]:
    d = await _call(who, "GET", tclient.space_path(sid, "projects", pid, "memories"),
                    params={"limit": 10})
    return {"items": (d or {}).get("memories") or []}


async def _activity(sid: str, pid: str, who: str) -> Dict[str, Any]:
    d = await _call(who, "GET", tclient.space_path(sid, "tickets", "feed"),
                    params={"project": pid, "latest": 15})
    return {"events": list(reversed((d or {}).get("events") or []))}


async def _chats(p: Principal, pid: str) -> Dict[str, Any]:
    from .history import routes as hroutes
    from .history import service as hsvc
    folder = hsvc.store().project_for_brain(p.user_id, pid)
    if folder is None:
        return {"folder_id": None, "conversations": []}
    d = await hroutes.list_conversations(project_id=folder["id"], pinned=None, archived=False,
                                         channel=None, category=None, scope="all", q=None, agent=None,
                                         before=None, limit=10, p=p)
    return {"folder_id": folder["id"], "conversations": d.get("results") or []}


async def _code(p: Principal, pid: str, project: Dict[str, Any]) -> Dict[str, Any]:
    """SPEC §63: the primary repo (read-only: PRs, CI, branches through the
    space's connection, for everyone who reads the project) and the ERI Code
    sessions (only with the code permission there)."""
    from .code import forge_view, work
    d = work.describe(project)
    eri = bool(project.get("has_repo")) and p.space.code_in(pid)
    sessions: list = []
    if eri:
        from .code import service as csvc
        rows = [r for r in csvc.list_visible(p, None, 200) if r.get("project_id") == pid][:10]
        sessions = [csvc.public(r) for r in rows]
    forge = (await forge_view.summary(p.space.id, d["primary"]) if d["primary"]
             else {"available": False, "reason": "no_primary"})
    return {"available": bool(d["primary"] or d["code_paths"]), "eri_code": eri,
            "primary": work.public(d)["primary"], "sessions": sessions, "forge": forge}


async def _arch_brief(p: Principal, pid: str, project: Dict[str, Any]) -> Dict[str, Any]:
    """The architecture summary: stats, source, but never the mermaid diagram."""
    a = await _architecture(p, pid, project, "services")
    return {k: a[k] for k in ("available", "reason", "repo", "stats", "generated_at", "source", "fallback") if k in a}


@router.get("/spaces/{space_id}/projects/{project_id}/code")
async def project_code(space_id: str, project_id: str, p: Principal = Depends(require_principal)):
    """The «Codice» tab on its own (the same as the hub's `code` section)."""
    who = _in_space(p, space_id)
    if not _PROJECT_RE.fullmatch(project_id or ""):
        raise ApiError(404, "project.not_found", "project not found")
    project = await _project(space_id, project_id, who)
    return {"space_id": space_id, "project_id": project_id, **(await _code(p, project_id, project))}


@router.get("/spaces/{space_id}/projects/{project_id}/forks")
async def project_forks(space_id: str, project_id: str, fresh: bool = False,
                        p: Principal = Depends(require_principal)):
    """SPEC §86: the local forks of the project's repo (worktrees, clones) with
    their state — code permission on the project."""
    from .code import forks
    who = _in_space(p, space_id)
    if not _PROJECT_RE.fullmatch(project_id or ""):
        raise ApiError(404, "project.not_found", "project not found")
    project = await _project(space_id, project_id, who)
    return {"space_id": space_id, "project_id": project_id,
            **(await forks.for_project(p, project_id, project, fresh))}


@router.get("/spaces/{space_id}/projects/{project_id}/forks/graph")
async def project_forks_graph(space_id: str, project_id: str, include: str = "",
                              limit: int = Query(300, ge=10, le=2000),
                              days: Optional[float] = Query(None, gt=0, le=3650),
                              p: Principal = Depends(require_principal)):
    """SPEC §87: the fork graph of the project's repo, laid out — code permission."""
    from .code import forks
    who = _in_space(p, space_id)
    if not _PROJECT_RE.fullmatch(project_id or ""):
        raise ApiError(404, "project.not_found", "project not found")
    project = await _project(space_id, project_id, who)
    return {"space_id": space_id, "project_id": project_id,
            **(await forks.graph_project(p, project_id, project, forks.parse_include(include), limit, days))}


@router.get("/spaces/{space_id}/projects/{project_id}/forks/commit")
async def project_forks_commit(space_id: str, project_id: str,
                               sha: str = Query(..., pattern=r"^[0-9a-fA-F]{7,40}$"),
                               p: Principal = Depends(require_principal)):
    """SPEC §87: one commit of the project's repo (message, author, date, files)."""
    from .code import forks
    who = _in_space(p, space_id)
    if not _PROJECT_RE.fullmatch(project_id or ""):
        raise ApiError(404, "project.not_found", "project not found")
    project = await _project(space_id, project_id, who)
    return await forks.commit_project(p, project_id, project, sha)


class ForksCleanupIn(BaseModel):
    # empty = every merged, clean fork («Pulisci i fork uniti»)
    paths: List[str] = Field(default_factory=list, max_length=500)


@router.post("/spaces/{space_id}/projects/{project_id}/forks/cleanup")
async def project_forks_cleanup(space_id: str, project_id: str, req: ForksCleanupIn,
                                p: Principal = Depends(require_principal)):
    """SPEC §86: remove the merged, clean forks — code permission and a space
    owner/admin; the runner checks every safety rule again."""
    from .code import forks
    who = _in_space(p, space_id)
    if not _PROJECT_RE.fullmatch(project_id or ""):
        raise ApiError(404, "project.not_found", "project not found")
    project = await _project(space_id, project_id, who)
    return await forks.clean_project(p, project_id, project, req.paths)


@router.get("/spaces/{space_id}/projects/{project_id}/hub")
async def project_hub(space_id: str, project_id: str, p: Principal = Depends(require_principal)):
    who = _in_space(p, space_id)
    if not _PROJECT_RE.fullmatch(project_id or ""):
        raise ApiError(404, "project.not_found", "project not found")
    project = await _project(space_id, project_id, who)        # 404 decides the whole page
    jobs: Dict[str, Callable[[], Awaitable[Any]]] = {
        "tickets": lambda: _tickets(space_id, project_id, who),
        "decisions": lambda: _docs(space_id, project_id, who, "decision"),
        "docs": lambda: _docs(space_id, project_id, who, "doc"),
        "memory": lambda: _memory(space_id, project_id, who),
        "activity": lambda: _activity(space_id, project_id, who),
        "chats": lambda: _chats(p, project_id),
        "code": lambda: _code(p, project_id, project),
        "architecture": lambda: _arch_brief(p, project_id, project),
    }

    async def one(name: str) -> Any:
        return await asyncio.wait_for(jobs[name](), timeout=SECTION_TIMEOUT_S)

    results = await asyncio.gather(*(one(n) for n in SECTIONS), return_exceptions=True)
    sections: Dict[str, Any] = {}
    errors: Dict[str, str] = {}
    for name, res in zip(SECTIONS, results):
        if isinstance(res, BaseException):
            errors[name] = getattr(res, "code", None) or ("timeout" if isinstance(res, asyncio.TimeoutError)
                                                          else "error")
            if not isinstance(res, ApiError):
                log.warning("hub: section %s failed (%s)", name, type(res).__name__)
        else:
            sections[name] = res
    return {"space_id": space_id, "project": project, "sections": sections, "errors": errors,
            "partial": bool(errors)}


# ── «Architettura» (issue #355) ──────────────────────────────────────────────

ARCH_LEVELS = ("services", "modules", "files")
ARCH_TTL_S = 60.0
_ARCH_CACHE: Dict[Tuple[str, str, str], Tuple[float, Dict[str, Any]]] = {}
_ARCH_FIELDS = ("repo", "level", "scope", "available", "reason", "mermaid", "details", "version",
                "generated_at", "source", "stats", "fallback")
_ARCH_SCOPE = r"^[A-Za-z0-9_.@+/-]{0,300}$"


async def _architecture(p: Principal, pid: str, project: Dict[str, Any], level: str,
                        scope: str = "") -> Dict[str, Any]:
    """`{repo, level, scope?, available, mermaid, details, version,
    generated_at, source, stats, fallback?}`, or `{available: false, reason}`: `no_repo`,
    `no_code_permission`, `not_configured`, `unavailable` (the code graph did
    not answer), `no_graph`, `empty_scope`. `fallback: code_graph` at services
    level when there is no compose model but a code graph is available."""
    from .code import graph, work
    d = work.describe(project)
    gid = graph.slug(d["graph_repo"] or (d["primary"] or {}).get("repo") or "")
    scope = "" if level == "services" else (scope or "").strip().strip("/")
    base: Dict[str, Any] = {"level": level, "available": False}
    if scope:
        base["scope"] = scope
        if any(part in ("", ".", "..") for part in scope.split("/")):
            return {**base, "reason": "bad_scope"}
    if not gid:
        return {**base, "reason": "no_repo"}
    if not p.space.code_in(pid):
        return {**base, "reason": "no_code_permission"}
    if not graph.cfg()["url"]:
        return {**base, "reason": "not_configured"}
    hit = _ARCH_CACHE.get((gid, level, scope))
    if hit and time.time() - hit[0] < ARCH_TTL_S:
        return hit[1]
    args: Dict[str, Any] = {"repo": gid, "level": level, "format": "json"}
    if scope:
        args["scope"] = scope
    try:
        raw = json.loads(await graph.call("architecture_diagram", args, max_chars=graph.JSON_MAX_CHARS))
    except (graph.GraphError, ValueError):
        return {**base, "repo": gid, "reason": "unavailable"}
    if not isinstance(raw, dict):
        return {**base, "repo": gid, "reason": "unavailable"}
    out = {k: raw[k] for k in _ARCH_FIELDS if k in raw}
    out.update(repo=gid, level=level, available=bool(raw.get("available")))
    if len(_ARCH_CACHE) > 200:
        _ARCH_CACHE.clear()
    _ARCH_CACHE[(gid, level, scope)] = (time.time(), out)
    return out


@router.get("/spaces/{space_id}/projects/{project_id}/architecture")
async def project_architecture(space_id: str, project_id: str,
                               level: str = Query("services", pattern="^(services|modules|files)$"),
                               scope: str = Query("", pattern=_ARCH_SCOPE),
                               p: Principal = Depends(require_principal)):
    """Issue #355 / ticket #10: the project's architecture diagram (Mermaid),
    one layer (services → modules → key files of a folder) with the details of
    every node and a `version` that changes only when the diagram does."""
    who = _in_space(p, space_id)
    if not _PROJECT_RE.fullmatch(project_id or ""):
        raise ApiError(404, "project.not_found", "project not found")
    project = await _project(space_id, project_id, who)
    return {"space_id": space_id, "project_id": project_id,
            **(await _architecture(p, project_id, project, level, scope))}


@router.get("/spaces/{space_id}/projects/{project_id}/architecture/render")
async def project_architecture_render(request: Request, space_id: str, project_id: str,
                                      level: str = Query("services", pattern="^(services|modules|files)$"),
                                      scope: str = Query("", pattern=_ARCH_SCOPE),
                                      theme: str = Query("light", pattern="^(light|dark)$"),
                                      lang: str = Query("en", pattern="^[a-z]{2}$"),
                                      p: Principal = Depends(require_principal)):
    """The same diagram as a sandboxed viewer page for an iframe (no network,
    nonce'd scripts: the artifacts' renderer), movable and zoomable; it tells
    the parent page which node was clicked and hands it the SVG/PNG export
    (render.ARCH_JS, postMessage only)."""
    from .artifacts import render
    if getattr(p, "space", None) is None and _SPACE_RE.fullmatch(space_id or ""):
        p = await spaces.apply(p, space_id)          # an iframe carries no X-Brain-Space
    who = _in_space(p, space_id)
    if not _PROJECT_RE.fullmatch(project_id or ""):
        raise ApiError(404, "project.not_found", "project not found")
    project = await _project(space_id, project_id, who)
    a = await _architecture(p, project_id, project, level, scope)
    if not a.get("available") or not a.get("mermaid"):
        raise ApiError(404, "architecture.unavailable", str(a.get("reason") or "no diagram"))
    title = f"{project.get('name') or project.get('slug') or ''} · {level}" + (f" · {scope}" if a.get("scope") else "")
    doc, nonce = render.document({"type": "mermaid", "title": title},
                                 {"type": "mermaid", "content": a["mermaid"]},
                                 theme=theme, lang=lang, pan=True, bridge=True)
    body = doc.encode()
    hdrs = dict(render.headers("mermaid", nonce))
    hdrs["Cache-Control"] = "private, no-store"
    hdrs["Vary"] = "Accept-Encoding"
    if "gzip" in request.headers.get("accept-encoding", ""):
        body = gzip.compress(body, compresslevel=5)
        hdrs["Content-Encoding"] = "gzip"
    return Response(body, media_type="text/html; charset=utf-8", headers=hdrs)


# ── attachments ──────────────────────────────────────────────────────────────

@router.post("/spaces/{space_id}/tickets/{ref}/attachments", status_code=201)
async def upload_attachment(space_id: str, ref: str, file: UploadFile = File(...),
                            comment_id: Optional[str] = Form(None),
                            p: Principal = Depends(require_principal)):
    who = _in_space(p, space_id)
    if not _REF_RE.fullmatch(ref or ""):
        raise ApiError(404, "tickets.not_found", "ticket not found")
    limit = max_file_bytes()
    raw = await file.read(limit + 1)
    if len(raw) > limit:
        raise ApiError(413, "tickets.file_too_large", f"at most {att_mod.human_size(limit)} per file")
    if not raw:
        raise ApiError(422, "tickets.file_empty", "empty file")
    name = att_mod.safe_filename(file.filename)
    mime = att_mod.sniff(raw, file.content_type, name)
    aid = "ta_" + _ulid()
    path = _file_path(space_id, aid)
    _space_dir(space_id, create=True)
    tmp = path + ".part"
    # a new file only (O_EXCL), never through a link planted at that name
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(raw)
    os.replace(tmp, path)
    try:
        meta = await _call(who, "POST", tclient.space_path(space_id, "tickets", ref, "attachments"),
                           json={"id": aid, "name": name, "mime": mime, "size": len(raw),
                                 "sha256": hashlib.sha256(raw).hexdigest(),
                                 **({"comment_id": comment_id} if comment_id else {})})
    except Exception:
        try:
            os.unlink(path)                     # nothing registered: nothing kept
        except OSError:
            pass
        raise
    return meta


@router.get("/spaces/{space_id}/attachments/{att_id}")
async def download_attachment(space_id: str, att_id: str, inline: bool = False,
                              p: Principal = Depends(require_principal)):
    who = _in_space(p, space_id)
    _file_path(space_id, att_id)                 # the id's shape, before asking anybody
    meta = await _call(who, "GET", tclient.space_path(space_id, "attachments", att_id))
    fd, size = _open_file(space_id, att_id)
    try:
        head = os.pread(fd, 16, 0)
    except OSError:
        os.close(fd)
        raise _missing() from None
    shown = image_type(head) if inline else None
    name = att_mod.safe_filename(meta.get("name"))
    headers = {"X-Content-Type-Options": "nosniff",
               "X-Attachment-Type": str(meta.get("mime") or "")[:100],
               "Cache-Control": "private, no-store",
               "Content-Length": str(size)}
    if shown in INLINE_TYPES:
        headers["Content-Disposition"] = _disposition("inline", name)
        # an image only: nothing it could load or run
        headers["Content-Security-Policy"] = "default-src 'none'; img-src 'self'; sandbox"
        return StreamingResponse(_stream(fd), media_type=shown, headers=headers)
    headers["Content-Disposition"] = _disposition("attachment", name)
    return StreamingResponse(_stream(fd), media_type="application/octet-stream", headers=headers)


@router.delete("/spaces/{space_id}/attachments/{att_id}")
async def delete_attachment(space_id: str, att_id: str, p: Principal = Depends(require_principal)):
    who = _in_space(p, space_id)
    path = _file_path(space_id, att_id)
    out = await _call(who, "DELETE", tclient.space_path(space_id, "attachments", att_id))
    try:
        _space_dir(space_id)                     # never through a linked folder
        os.unlink(path)
    except (OSError, ApiError):
        pass
    return out


# ── folder links: ERI Note and Nextcloud (SPEC §62) ──────────────────────────

FOLDER_KINDS = ("nextcloud_folder", "note_folder")
_NOTES_API = "/index.php/apps/notes/api/v1/notes"


def _folder_ref(kind: str, ref: str) -> str:
    """The same normalisation as eri-brain-api (`brain_core.scopes.spaces.folder_ref`)."""
    segs = [x.strip() for x in re.split(r"[/\\]+", str(ref or "")) if x.strip()]
    if not segs or any(x in (".", "..") or len(x) > 255
                       or any(ord(c) < 32 or ord(c) == 127 for c in x) for x in segs):
        raise ApiError(422, "project.bad_link", "a folder path: no '.', '..' or the account root")
    return ("/" if kind == "nextcloud_folder" else "") + "/".join(segs)


async def _space_nextcloud(p: Principal, kind: str = "note_folder"):
    """The SPACE's connector (its scope's), never the person's own, and never a fallback folder inside someone
    else's account. A folder link (`nextcloud_folder`) works on any file provider of the space (SPEC §784); a note folder
    needs Nextcloud's Notes API, so it keeps asking for the Nextcloud account."""
    from . import docstores
    conf = (await docstores.files_conf(p.space.scope_id, remote_only=True) if kind == "nextcloud_folder"
            else await docstores.nextcloud_conf(p.space.scope_id))
    return conf if conf is not None and not conf.root else None


async def _note_categories(conf) -> List[str]:
    """All note categories from the Notes API."""
    import httpx
    from . import http as _http
    try:
        r = await _http.client().get(f"{conf.url}{_NOTES_API}",
                                     params={"exclude": "content,etag,title,readonly"},
                                     auth=httpx.BasicAuth(conf.user, conf.password),
                                     headers={"Accept": "application/json", "OCS-APIRequest": "true"},
                                     timeout=15.0)
    except httpx.HTTPError:
        raise ApiError(502, "notes.provider_error", "Nextcloud unreachable")
    if r.status_code == 404:
        raise ApiError(503, "notes.unavailable", "the Notes app is not enabled on this Nextcloud")
    if r.status_code != 200:
        raise ApiError(502, "notes.provider_error", f"Nextcloud Notes answered HTTP {r.status_code}")
    try:
        rows = r.json() or []
    except ValueError:
        raise ApiError(502, "notes.provider_error", "unreadable answer from Nextcloud Notes")
    return [str(n.get("category") or "") for n in rows if isinstance(n, dict)]


async def _space_note_categories(p: Principal) -> List[str]:
    """The categories of the space's notes, one entry per note, from whichever provider holds them (SPEC §989):
    the one recorded for the space (`notes_backend.space_store`: its own Nextcloud Notes when it had an account on
    first use, else ERI's own store under the space's scope). Raises ApiError when the provider cannot be read."""
    from . import notes_backend
    kind, conf = await notes_backend.space_store(p.space.scope_id)
    if kind == "nextcloud":
        if conf is None:
            raise ApiError(503, "notes.not_configured", "this space's notes are in a Nextcloud that is not linked any more")
        return await _note_categories(conf)
    from . import notes_internal
    r = await notes_internal.call("GET", "/categories", p.space.scope_id)
    if r.status_code != 200:
        raise ApiError(502, "notes.provider_error", f"the space's notes store answered HTTP {r.status_code}")
    try:
        rows = r.json().get("categories") or []
    except ValueError:
        raise ApiError(502, "notes.provider_error", "unreadable answer from the space's notes store")
    return [str(x.get("name") or "") for x in rows if isinstance(x, dict) for _ in range(int(x.get("count") or 0))]


async def _note_count(p: Principal, category: str) -> int:
    """Notes in `category` or below it (Notes has no category endpoint)."""
    categories = await _space_note_categories(p)
    pre = category + "/"
    return sum(1 for c in categories
               if c == category or c.startswith(pre))


@router.get("/spaces/{space_id}/projects/{project_id}/links/check")
async def check_folder_link(space_id: str, project_id: str, kind: str, ref: str,
                            p: Principal = Depends(require_principal)):
    """Before linking a folder to a project: does it exist in the SPACE's
    Nextcloud? `{ok, kind, ref (normalised), reason?, exists?, notes?, link?}`.

    Nothing is copied or created: an ERI Note folder that does not exist yet
    is still `ok` (the first note creates it); a Nextcloud folder must exist.
    `reason`: `not_configured` (the space has no Nextcloud account of its own),
    `not_found`, `not_a_folder`, `provider_error`."""
    who = _in_space(p, space_id)
    if not _PROJECT_RE.fullmatch(project_id or ""):
        raise ApiError(404, "project.not_found", "project not found")
    await _project(space_id, project_id, who)                 # readable by the person, or 404
    k = (kind or "").strip().lower()
    if k not in FOLDER_KINDS:
        raise ApiError(422, "project.bad_link", "kind: nextcloud_folder or note_folder")
    r = _folder_ref(k, ref)
    out: Dict[str, Any] = {"kind": k, "ref": r}
    conf = await _space_nextcloud(p, k) if k == "nextcloud_folder" else None
    if conf is None and k == "nextcloud_folder":           # note folders also live in ERI's own store (SPEC §989)
        return {**out, "ok": False, "reason": "not_configured"}
    if k == "nextcloud_folder":
        from . import project_folders
        from .docstores import StoreError
        try:
            e = await project_folders.stat(conf, r)
        except StoreError:
            return {**out, "ok": False, "reason": "provider_error"}
        if e is None:
            return {**out, "ok": False, "reason": "not_found"}
        if not e.is_dir:
            return {**out, "ok": False, "reason": "not_a_folder"}
        return {**out, "ok": True, "exists": True, "link": project_folders.link(conf, r, True)}
    try:
        n = await _note_count(p, r)
    except ApiError:
        return {**out, "ok": False, "reason": "provider_error"}
    return {**out, "ok": True, "exists": n > 0, "notes": n}


@router.get("/spaces/{space_id}/projects/{project_id}/links/browse")
async def browse_folder_links(space_id: str, project_id: str, kind: str, path: str = "",
                              p: Principal = Depends(require_principal)):
    """Browse the subfolders of a linked folder in the SPACE's Nextcloud or
    ERI Notes. Returns `{kind, path (normalised), parent, ok, folders, reason?}`.

    Paths are normalised: empty or "/" → root; for nextcloud_folder the root
    path is "/"; for note_folder it is "". The parent path is None at the root.
    For nextcloud folders, returns WebDAV subfolders up to 500. For note
    folders, returns unique immediate category children (a level of the
    tree), with the count of notes in each subtree.

    `ok: false` with `reason`: `not_configured` (no space account), `not_found`
    (the path does not exist in Nextcloud), `provider_error` (Nextcloud or
    Notes API unreachable)."""
    who = _in_space(p, space_id)
    if not _PROJECT_RE.fullmatch(project_id or ""):
        raise ApiError(404, "project.not_found", "project not found")
    await _project(space_id, project_id, who)                 # readable by the person, or 404
    k = (kind or "").strip().lower()
    if k not in FOLDER_KINDS:
        raise ApiError(422, "project.bad_link", "kind: nextcloud_folder or note_folder")

    # Normalize path
    norm_path = path.strip() if path else ""
    if norm_path in ("/", ""):
        norm_path = ""
    else:
        norm_path = _folder_ref(k, norm_path)

    # Root path value for the answer
    root_path = "/" if k == "nextcloud_folder" else ""
    norm_path_answer = root_path if norm_path == "" else norm_path

    # Calculate parent
    if norm_path == "":
        parent = None
    elif k == "nextcloud_folder":
        # nextcloud: "/a/b" → "/a", "/a" → "/"
        stripped = norm_path.rstrip("/")
        if "/" in stripped:
            parent = stripped.rsplit("/", 1)[0] or "/"
        else:
            parent = "/"
    else:
        # note_folder: "a/b" → "a", "a" → ""
        parts = norm_path.rsplit("/", 1)
        parent = parts[0] if len(parts) > 1 else ""

    conf = await _space_nextcloud(p, k) if k == "nextcloud_folder" else None
    if conf is None and k == "nextcloud_folder":
        return {"kind": k, "path": norm_path_answer, "parent": parent, "ok": False,
                "reason": "not_configured", "folders": []}

    if k == "nextcloud_folder":
        from . import project_folders
        from .docstores import StoreError
        try:
            rows = await project_folders.browse(conf, norm_path_answer)
        except StoreError:
            return {"kind": k, "path": norm_path_answer, "parent": parent, "ok": False,
                    "reason": "provider_error", "folders": []}
        if rows is None:
            return {"kind": k, "path": norm_path_answer, "parent": parent, "ok": False,
                    "reason": "not_found", "folders": []}
        folders = rows[:500]
        return {"kind": k, "path": norm_path_answer, "parent": parent, "ok": True,
                "folders": folders}

    # note_folder
    try:
        categories = await _space_note_categories(p)
    except ApiError:
        return {"kind": k, "path": norm_path_answer, "parent": parent, "ok": False,
                "reason": "provider_error", "folders": []}

    # Build immediate children (unique first segments at this level)
    children_set: set = set()
    prefix = "" if norm_path == "" else norm_path + "/"
    for cat in categories:
        if norm_path == "":
            # root: get first segment of each category
            child = cat.split("/")[0] if cat else ""
        elif cat.startswith(prefix):
            # non-root: get the next segment after prefix
            remainder = cat[len(prefix):]
            child = remainder.split("/")[0] if remainder else ""
        else:
            continue

        if child:  # skip empty children
            children_set.add(child)

    # Count notes for each child (entire subtree)
    children_map: Dict[str, int] = {}
    for child in children_set:
        child_prefix = "" if norm_path == "" else prefix
        child_full = child_prefix + child
        child_pre = child_full + "/"
        count = sum(1 for c in categories
                    if c == child_full or c.startswith(child_pre))
        children_map[child] = count

    folders = [{"name": name, "path": ("" if norm_path == "" else prefix) + name, "notes": count}
               for name, count in sorted(children_map.items(), key=lambda x: x[0].lower())]
    folders = folders[:500]

    return {"kind": k, "path": norm_path_answer, "parent": parent, "ok": True,
            "folders": folders}

