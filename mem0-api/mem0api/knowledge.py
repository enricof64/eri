# SPDX-License-Identifier: AGPL-3.0-only
"""SiYuan knowledge base proxy (/v1/knowledge)."""

import httpx
import os
from fastapi import APIRouter, HTTPException
from typing import Dict
from .config import SIYUAN_PROJECTS_NOTEBOOK, SIYUAN_URL, _siyuan_headers
from .store import get_pg_conn
from .identity import require_owner
from .models import (
    KnowledgeAppendRequest,
    KnowledgeDocUpdateRequest,
    KnowledgeNoteRequest,
    KnowledgeSearchRequest,
    ProjectDocRequest,
)
from .project_registry import _ensure_projects_table
from . import knowledge_wiki as _kw

router = APIRouter()


def _wiki_call(fn):
    """Run `fn(service, actor)` against the native wiki; a wiki refusal becomes the same HTTP status."""
    from wikilib.service import WikiError
    svc, act = _kw.ctx()
    try:
        return fn(svc, act)
    except WikiError as e:
        raise HTTPException(e.status, e.message, headers={"X-Error-Code": e.code})

# ── SiYuan knowledge proxy ───────────────────────────────────────────────────

@router.post("/v1/knowledge/search")
async def knowledge_search(req: KnowledgeSearchRequest):
    require_owner()
    if _kw.backend_is_wiki():
        return _wiki_call(lambda svc, act: _kw.search(svc, act, req.query, req.limit))
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(f"{SIYUAN_URL}/api/search/fullTextSearchBlock",
            json={"query": req.query, "method": 0, "pageSize": req.limit, "page": 1},
            headers=_siyuan_headers())
        r.raise_for_status()
        return r.json()

@router.get("/v1/knowledge/doc/{block_id}")
async def knowledge_get(block_id: str):
    require_owner()
    if _kw.backend_is_wiki():
        return _wiki_call(lambda svc, act: _kw.get_doc(svc, act, block_id))
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(f"{SIYUAN_URL}/api/block/getBlockKramdown",
            json={"id": block_id}, headers=_siyuan_headers())
        r.raise_for_status()
        return r.json()

# Documents per SQL page and the ceiling of the whole listing. SiYuan truncates a
# query without LIMIT to its search limit, so the loop pages like mem0-ingest.
_TREE_PAGE = 1000
_TREE_MAX = 20000


@router.get("/v1/knowledge/tree")
async def knowledge_tree():
    """Every document of every open notebook with its storage `path` — the real
    parent chain (`/<rootId>/<childId>/<id>.sy`) the dashboard Wiki builds its
    tree from — plus `hpath` (titles) and `box` (notebook id). Owner-only like
    the rest of /v1/knowledge. The statement is fixed: no request value reaches
    the SQL."""
    require_owner()
    if not _kw.siyuan_source_on() and not _kw.backend_is_wiki():
        return {"docs": [], "truncated": False, "siyuan_source": False}
    if _kw.backend_is_wiki():
        out = _wiki_call(lambda svc, act: _kw.tree(svc, act))
        if not _kw.siyuan_source_on():
            out["siyuan_source"] = False
        return out
    docs, offset = [], 0
    async with httpx.AsyncClient(timeout=30) as c:
        while offset < _TREE_MAX:
            r = await c.post(f"{SIYUAN_URL}/api/query/sql",
                json={"stmt": "SELECT id, content, hpath, path, box, updated FROM blocks "
                              f"WHERE type='d' ORDER BY id LIMIT {_TREE_PAGE} OFFSET {offset}"},
                headers=_siyuan_headers())
            r.raise_for_status()
            body = r.json()
            if body.get("code", 0) != 0:
                raise HTTPException(502, f"SiYuan sql: {body.get('msg')}")
            page = body.get("data") or []
            docs.extend({"id": d.get("id"), "title": d.get("content") or "",
                         "hpath": d.get("hpath") or "", "path": d.get("path") or "",
                         "box": d.get("box") or "", "updated": d.get("updated") or ""}
                        for d in page if d.get("id"))
            if len(page) < _TREE_PAGE:
                break
            offset += _TREE_PAGE
    return {"docs": docs, "truncated": len(docs) >= _TREE_MAX}

_notebook_cache: Dict[str, str] = {}

# SiYuan notebook where notes without an explicit `notebook` end up (by
# NAME). It used to be hard-wired to the author's notebook; empty = no default, and the
# request without a notebook gets 422 instead of writing who knows where.
SIYUAN_DEFAULT_NOTEBOOK = (os.getenv("SIYUAN_DEFAULT_NOTEBOOK") or "").strip()

def _get_notebook_id(name: str) -> str:
    """Lookup (cached) — best-effort, sync httpx since only used for defaults."""
    if name in _notebook_cache:
        return _notebook_cache[name]
    r = httpx.post(f"{SIYUAN_URL}/api/notebook/lsNotebooks", json={}, headers=_siyuan_headers(), timeout=10)
    r.raise_for_status()
    for nb in r.json().get("data", {}).get("notebooks", []):
        _notebook_cache[nb["name"]] = nb["id"]
    return _notebook_cache.get(name, "")

@router.post("/v1/knowledge/note")
async def knowledge_note(req: KnowledgeNoteRequest):
    """Upsert a note at an hPath. SiYuan's createDocWithMd creates a NEW doc
    every time even when the path already exists (this piled up wiki duplicates
    — same bug the compose-docs importer had). So: if doc(s) already live at
    this hPath, replace the first one's content in place via updateBlock (works
    on the doc root id, keeps the doc id stable) and purge any surplus copies;
    only create when the path is genuinely new. NB: removeDocByID is async in
    SiYuan — never delete+recreate the same path back-to-back."""
    require_owner()
    if _kw.backend_is_wiki():
        name = req.notebook or SIYUAN_DEFAULT_NOTEBOOK
        space, slug = _kw._resolve_wiki(name)
        if not space:
            raise HTTPException(422, "notebook required: pass `notebook` or set SIYUAN_DEFAULT_NOTEBOOK "
                                     "(a name listed in KNOWLEDGE_WIKI_MAP)")
        return _wiki_call(lambda svc, act: _kw.upsert_note(svc, act, space, slug, req.path, req.markdown))
    notebook = req.notebook or (_get_notebook_id(SIYUAN_DEFAULT_NOTEBOOK) if SIYUAN_DEFAULT_NOTEBOOK else "")
    if not notebook:
        raise HTTPException(422, "notebook required: pass `notebook` or set SIYUAN_DEFAULT_NOTEBOOK")
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(f"{SIYUAN_URL}/api/filetree/getIDsByHPath",
            json={"notebook": notebook, "path": req.path},
            headers=_siyuan_headers())
        r.raise_for_status()
        ids = r.json().get("data") or []
        if ids:
            r = await c.post(f"{SIYUAN_URL}/api/block/updateBlock",
                json={"id": ids[0], "data": req.markdown, "dataType": "markdown"},
                headers=_siyuan_headers())
            r.raise_for_status()
            body = r.json()
            if body.get("code", 0) != 0:
                raise HTTPException(502, f"SiYuan updateBlock: {body.get('msg')}")
            for surplus in ids[1:]:   # purge pre-existing duplicate copies
                await c.post(f"{SIYUAN_URL}/api/filetree/removeDocByID",
                    json={"id": surplus}, headers=_siyuan_headers())
            return {"code": 0, "msg": "", "data": ids[0], "updated": True}
        r = await c.post(f"{SIYUAN_URL}/api/filetree/createDocWithMd",
            json={"notebook": notebook, "path": req.path, "markdown": req.markdown},
            headers=_siyuan_headers())
        r.raise_for_status()
        return r.json()

@router.get("/v1/knowledge/notebooks")
async def knowledge_notebooks():
    require_owner()
    if _kw.backend_is_wiki():
        return _kw.notebooks(SIYUAN_DEFAULT_NOTEBOOK)
    if not _kw.siyuan_source_on():
        return {"notebooks": [], "default": SIYUAN_DEFAULT_NOTEBOOK, "siyuan_source": False}
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.post(f"{SIYUAN_URL}/api/notebook/lsNotebooks", json={},
                         headers=_siyuan_headers())
        r.raise_for_status()
        nbs = (r.json().get("data") or {}).get("notebooks") or []
        return {"notebooks": [{"id": n.get("id"), "name": n.get("name"),
                               "closed": n.get("closed")} for n in nbs],
                "default": SIYUAN_DEFAULT_NOTEBOOK}

@router.put("/v1/knowledge/doc/{block_id}")
async def knowledge_update_doc(block_id: str, req: KnowledgeDocUpdateRequest):
    """Rewrites the markdown content of a document (updateBlock on the root doc
    id: keeps the id stable, same technique as knowledge_note)."""
    require_owner()
    if _kw.backend_is_wiki():
        return _wiki_call(lambda svc, act: _kw.put_doc(svc, act, block_id, req.markdown))
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(f"{SIYUAN_URL}/api/block/updateBlock",
            json={"id": block_id, "data": req.markdown, "dataType": "markdown"},
            headers=_siyuan_headers())
        r.raise_for_status()
        body = r.json()
        if body.get("code", 0) != 0:
            raise HTTPException(502, f"SiYuan updateBlock: {body.get('msg')}")
        return {"code": 0, "id": block_id, "updated": True}

@router.post("/v1/knowledge/append")
async def knowledge_append(req: KnowledgeAppendRequest):
    require_owner()
    if _kw.backend_is_wiki():
        return _wiki_call(lambda svc, act: _kw.append(svc, act, req.parent_id, req.markdown))
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(f"{SIYUAN_URL}/api/block/appendBlock",
            json={"parentID": req.parent_id, "data": req.markdown, "dataType": "markdown"},
            headers=_siyuan_headers())
        r.raise_for_status()
        return r.json()

@router.post("/v1/knowledge/project-doc/{slug}")
async def knowledge_project_doc_append(slug: str, req: ProjectDocRequest):
    """Append to (or create) the SiYuan doc root for a project. Reads/writes
    projects.siyuan_doc_id so repeated calls append to the same doc."""
    require_owner()
    slug = slug.strip().lower()
    if _kw.backend_is_wiki():
        return _wiki_call(lambda svc, act: _kw.project_doc_append(svc, act, slug, req.markdown))
    _ensure_projects_table()
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT siyuan_doc_id FROM projects WHERE slug=%s", (slug,))
            row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        raise HTTPException(404, f"project '{slug}' not found in registry")
    doc_id = row[0]
    async with httpx.AsyncClient(timeout=30) as c:
        if not doc_id:
            notebook = SIYUAN_PROJECTS_NOTEBOOK or _get_notebook_id("Projects")
            r = await c.post(f"{SIYUAN_URL}/api/filetree/createDocWithMd",
                json={"notebook": notebook, "path": f"/{slug}", "markdown": req.markdown},
                headers=_siyuan_headers())
            r.raise_for_status()
            doc_id = r.json()["data"]
            conn = get_pg_conn()
            try:
                with conn, conn.cursor() as cur:
                    cur.execute("UPDATE projects SET siyuan_doc_id=%s WHERE slug=%s", (doc_id, slug))
            finally:
                conn.close()
            return {"doc_id": doc_id, "status": "created"}
        r = await c.post(f"{SIYUAN_URL}/api/block/appendBlock",
            json={"parentID": doc_id, "data": req.markdown, "dataType": "markdown"},
            headers=_siyuan_headers())
        r.raise_for_status()
        return {"doc_id": doc_id, "status": "appended"}

@router.get("/v1/knowledge/project-doc/{slug}")
async def knowledge_project_doc_get(slug: str):
    require_owner()
    slug = slug.strip().lower()
    if _kw.backend_is_wiki():
        doc = _wiki_call(lambda svc, act: _kw.project_doc_get(svc, act, slug))
        if doc is None:
            raise HTTPException(404, f"no project doc yet for '{slug}'")
        return doc
    _ensure_projects_table()
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT siyuan_doc_id FROM projects WHERE slug=%s", (slug,))
            row = cur.fetchone()
    finally:
        conn.close()
    if not row or not row[0]:
        raise HTTPException(404, f"no SiYuan doc yet for project '{slug}'")
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(f"{SIYUAN_URL}/api/block/getBlockKramdown",
            json={"id": row[0]}, headers=_siyuan_headers())
        r.raise_for_status()
        return r.json()
