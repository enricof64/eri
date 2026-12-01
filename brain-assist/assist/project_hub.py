# SPDX-License-Identifier: AGPL-3.0-only
"""The project hub (SPEC §809): ONE identifier, no copies, and the rows «Chat · N» and «Wiki · N» of every project page.

A project is the first-class `pr_<ulid>` of mem0-api. Chat keeps it as `projects.brain_project_id`, the wiki as
`project:` front matter, memories as the legacy slug (read side only). This module only **maps and counts**:

- `GET  /v1/app/projects/resolve?chat_folder=<id> | legacy_slug=<slug> | wiki=<page id> | project=<pr_id>` →
  `{project_id, space_id, chat_folder_id}`; a project or folder the caller cannot reach is a plain 404 (the same answer as
  «not found»; a non-member never learns that it exists);
- `POST /v1/app/projects/promote {chat_folder}`: the explicit, lazy creation of the first-class project of a personal chat
  folder that has none (never a background backfill); it reuses the «promote» path of §126 and never invents a second id;
- `GET  /v1/app/projects/{pr_id}/rows` → the counts, computed as the CALLER by the routes that list the items
  (chats by chat visibility, wiki pages by the wiki's access rule), so a count never reveals what the caller cannot read.
  A kind that is not enabled returns `null` and the client hides the row.

Folder sharing (PR #949) is never consulted: it can show files, not chats or pages (SPEC §809.4).
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from . import brain, project_spaces
from .auth import Principal, require_principal
from .errors import ApiError

log = logging.getLogger("brain-assist.project_hub")
router = APIRouter(prefix="/v1/app/projects")

PROJECT_RE = re.compile(r"^pr_[0-9A-HJKMNP-TV-Z]{26}$")
_NOT_FOUND = ("project.not_found", "project not found")


def _nf() -> ApiError:
    return ApiError(404, *_NOT_FOUND)


def _wiki_on() -> bool:
    from . import wiki
    return wiki.enabled()


async def _by_project(uid: str, pid: str) -> Dict[str, Any]:
    if not PROJECT_RE.match(pid or ""):
        raise _nf()
    sid = await project_spaces.space_of(uid, pid)
    if sid is None:
        raise _nf()
    from .history import service as hsvc
    folder = hsvc.store().project_for_brain(uid, pid)
    return {"project_id": pid, "space_id": sid, "chat_folder_id": folder["id"] if folder else None}


@router.get("/resolve")
async def resolve(chat_folder: Optional[str] = None, legacy_slug: Optional[str] = None, wiki: Optional[str] = None,
                  project: Optional[str] = None, p: Principal = Depends(require_principal)):
    uid = p.user_id
    given = [x for x in (chat_folder, legacy_slug, wiki, project) if x]
    if len(given) != 1:
        raise ApiError(422, "project.bad_query", "give exactly one of chat_folder, legacy_slug, wiki, project")
    if project:
        return await _by_project(uid, project)
    if chat_folder:
        from .history import service as hsvc
        pr = hsvc.store().get_project(chat_folder)
        if pr is None or pr.get("owner") != uid or not pr.get("brain_project_id"):
            raise _nf()                                  # someone else's folder, or one with no project yet: the same 404
        return await _by_project(uid, pr["brain_project_id"])
    if legacy_slug:
        slug = legacy_slug.strip().lower()
        try:
            spaces = [f"personal:{uid}"] + [s["id"] for s in await brain.person_spaces(uid) if (s or {}).get("id")]
        except ApiError:
            raise ApiError(502, "upstream.unreachable", "spaces unreachable")
        for sid in dict.fromkeys(spaces):
            try:
                rows = await brain.space_projects(sid, uid)
            except ApiError:
                continue
            for r in rows:
                if slug in (str(r.get("legacy_slug") or "").lower(), str(r.get("slug") or "").lower()) and slug:
                    return await _by_project(uid, r["id"])
        raise _nf()
    from .tools import wiki as wtools                   # a wiki page: its own project link, else its wiki's
    st, page = await wtools.call("GET", f"/page/{wiki}", uid)
    if st != 200:
        raise _nf()
    pid = page.get("project_id")
    if not pid:
        st, w = await wtools.call("GET", f"/wikis/{page['space']}/{page['wiki']}", uid)
        pid = (w or {}).get("project_id") if st == 200 else None
    if not pid:
        raise _nf()
    return await _by_project(uid, pid)


class PromoteIn(BaseModel):
    chat_folder: str


@router.post("/promote")
async def promote(req: PromoteIn, p: Principal = Depends(require_principal)):
    """Give a personal chat folder its first-class project (once, on purpose). Idempotent: a folder that has one answers it."""
    from .history import service as hsvc
    from . import work_folders
    uid, st = p.user_id, hsvc.store()
    pr = st.get_project(req.chat_folder)
    if pr is None or pr.get("owner") != uid or pr.get("space_id") or (pr.get("kind") or "user") != "user":
        raise _nf()
    if not pr.get("brain_project_id"):
        bpid = await work_folders._create_personal_project(uid, pr)
        st.update_project(pr["id"], {"brain_project_id": bpid})
        log.info("promote: folder=%s linked to new personal project=%s by=%s", pr["id"], bpid, uid)
        pr = st.get_project(pr["id"]) or pr
    return await _by_project(uid, pr["brain_project_id"])


async def _chat_count(p: Principal, pid: str) -> int:
    from .history import routes as hroutes
    from .history import service as hsvc
    folder = hsvc.store().project_for_brain(p.user_id, pid)
    if folder is None:
        return 0
    d = await hroutes.list_conversations(project_id=folder["id"], pinned=None, archived=False, channel=None,
                                         category=None, scope="all", q=None, agent=None, before=None, limit=200, p=p)
    return len(d.get("results") or [])


async def _wiki_count(uid: str, pid: str) -> Optional[int]:
    if not _wiki_on():
        return None                                     # kind off: no row, no hint
    from .tools import wiki as wtools
    try:
        st, d = await wtools.call("GET", f"/projects/{pid}/summary", uid)
    except ApiError:
        return None
    if st == 200:
        return int(d.get("pages") or 0)
    return 0 if st == 404 else None


@router.get("/{project_id}/rows")
async def rows(project_id: str, p: Principal = Depends(require_principal)):
    r = await _by_project(p.user_id, project_id)
    return {**r, "rows": {"chat": await _chat_count(p, project_id), "wiki": await _wiki_count(p.user_id, project_id),
                          "brain": True},
            "links": links(project_id)}


def links(pid: str) -> Dict[str, str]:
    """The deep-link grammar of §809.5 for this project: web, Android, iOS. Ids only, nothing sensitive; the receiver re-checks."""
    return {"web": f"/projects/{pid}", "chat": f"/chat.html?p={pid}", "wiki": f"/wiki?project={pid}",
            "android": f"brain://project/{pid}", "ios": f"eri-chat://project/{pid}"}
