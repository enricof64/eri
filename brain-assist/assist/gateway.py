# SPDX-License-Identifier: AGPL-3.0-only
"""App gateway (SPEC 1.2, /v1/app/*): proxy towards mem0-api and
eri-rag-api within the token's scope.

Every `user_id` goes through `principal.ensure()` BEFORE touching the Brain: the
service token brain-assist uses to talk to mem0-api sees everything, so the
scope is applied here or nowhere.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import brain, crm_fact_state, crm_forget, crm_privacy, doc_files, owner
from .auth import Principal, require_principal
from .errors import ApiError
from .tasks import service as task_service

router = APIRouter(prefix="/v1/app")


@router.get("/today")
async def app_today(user_id: Optional[str] = None, p: Principal = Depends(require_principal)):
    return await brain.today(p.ensure_own(user_id, shared=True))


@router.get("/memories")
async def app_memories(q: str = "", limit: int = Query(20, ge=1, le=200),
                       user_id: Optional[str] = None, p: Principal = Depends(require_principal)):
    uid = p.ensure(user_id)
    if q.strip():
        res = await brain.search_memories(q.strip(), uid, min(limit, 100))
    else:
        res = await brain.list_memories(uid, limit)
    return {"user_id": uid, "results": res}


class MemoryIn(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)
    user_id: Optional[str] = None
    tags: Optional[List[str]] = None
    category: Optional[str] = None
    infer: bool = True


@router.post("/memories")
async def app_add_memory(req: MemoryIn, p: Principal = Depends(require_principal)):
    uid = p.ensure_write(req.user_id)
    tags = [t.strip().lower() for t in (req.tags or []) if t.strip()] or ["brain-app"]
    # SPEC §166: typed by the person in the app
    return await brain.add_memory(req.text, uid, tags=tags, category=req.category, infer=req.infer,
                                  provenance={"kind": "stated", "channel": "app"}, source_ui="app")


@router.get("/journal")
async def app_journal(limit: int = Query(30, ge=1, le=200), user_id: Optional[str] = None,
                      p: Principal = Depends(require_principal)):
    return await brain.journal_list(p.ensure(user_id), limit)


class JournalIn(BaseModel):
    text: str = Field(min_length=1, max_length=100_000)
    user_id: Optional[str] = None
    date: Optional[str] = None
    tags: Optional[List[str]] = None


@router.post("/journal")
async def app_add_journal(req: JournalIn, p: Principal = Depends(require_principal)):
    return await brain.journal_add(req.text, p.ensure_write(req.user_id), req.tags, req.date)


# ── Task: the person's own store (SPEC §36), the old app's shape ────────────
# The old Second Brain app (Tasks and Calls screens) and the chat app's share
# sheet still speak this pre-§36 shape (the old Vikunja proxy's: `due_date`,
# `description`, `project_id`). Since 2026-10-13 it is served from the
# caller's own task store, like ERI Task's `/v1/tasks/*`: the `id` is the
# task's short ref, `project_id` its list. Before, it read the install's
# single legacy Vikunja account through mem0-api.

def _app_task(t: Any) -> Dict[str, Any]:
    return {"id": t.ref, "title": t.title, "done": t.done, "due_date": t.due,
            "priority": t.priority, "project_id": t.list_id, "description": t.notes}


def _app_changes(fields: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for src, dst in (("title", "title"), ("done", "done"), ("due_date", "due"),
                     ("description", "notes")):
        if fields.get(src) is not None:
            out[dst] = fields[src]
    if fields.get("priority") is not None:
        # Vikunja's 0-5 scale → 0 (none) to 3 (high)
        out["priority"] = max(0, min(3, int(fields["priority"])))
    return out


@router.get("/tasks")
async def app_tasks(done: bool = False, project_id: Optional[str] = None,
                    p: Principal = Depends(require_principal)):
    ctx = await task_service.for_principal(p)
    _, tasks = await task_service.all_tasks(ctx)
    return {"tasks": [_app_task(t) for t in tasks
                      if t.done == done and (not project_id or t.list_id == str(project_id))]}


class TaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    project_id: Optional[str] = None
    description: str = ""
    due_date: Optional[str] = None
    priority: int = 0


@router.post("/tasks")
async def app_task_create(req: TaskIn, p: Principal = Depends(require_principal)):
    ctx = await task_service.for_principal(p)
    raw = _app_changes(req.model_dump())
    raw["title"] = req.title
    t = await task_service.create(ctx, str(req.project_id) if req.project_id else None, raw)
    return _app_task(t)


class TaskPatch(BaseModel):
    title: Optional[str] = None
    done: Optional[bool] = None
    due_date: Optional[str] = None
    description: Optional[str] = None
    priority: Optional[int] = None


@router.post("/tasks/{task_id}")
async def app_task_update(task_id: str, req: TaskPatch, p: Principal = Depends(require_principal)):
    fields = _app_changes(req.model_dump())
    if not fields:
        raise ApiError(422, "tasks.empty_patch", "nothing to update")
    ctx = await task_service.for_principal(p)
    cur = await task_service.find_by_ref(ctx, task_id)
    if cur is None:
        raise ApiError(404, "tasks.not_found", "task not found")
    return _app_task(await task_service.update(ctx, cur.list_id, cur.id, fields))


@router.get("/calendar")
async def app_calendar(from_: Optional[str] = Query(None, alias="from"),
                       to: Optional[str] = None, user_id: Optional[str] = None,
                       p: Principal = Depends(require_principal)):
    return await brain.calendar_events(p.ensure_own(user_id, shared=True), from_, to)


@router.get("/contacts")
async def app_contacts(q: str = "", limit: int = Query(50, ge=1, le=100),
                       user_id: Optional[str] = None, p: Principal = Depends(require_principal)):
    return await brain.contacts(p.ensure_own(user_id, shared=True), q, limit)


@router.get("/contacts/{contact_id}")
async def app_contact(contact_id: int, user_id: Optional[str] = None,
                      p: Principal = Depends(require_principal)):
    uid = p.ensure_own(user_id, shared=True)
    return await brain.contact(uid, contact_id,
                               include_sensitive=crm_privacy.sensitive_allowed(p, None, uid))


class NotePatchIn(BaseModel):
    text: Optional[str] = Field(None, max_length=20_000)
    tags: Optional[List[str]] = Field(None, max_length=12)
    user_id: Optional[str] = None


def _fact_note_guard(p: Principal, uid: str, note_id: int) -> Optional[Dict[str, Any]]:
    """A note this system wrote as a fact is touched only by whoever may read it."""
    st = crm_fact_state.by_note(uid, note_id)
    if st is not None and not crm_privacy.sensitive_allowed(p, None, uid):
        raise ApiError(403, "crm.sensitive_denied", "this fact is for the owner in a personal context only")
    return st


@router.patch("/contacts/{contact_id}/notes/{note_id}")
async def app_contact_note_patch(contact_id: int, note_id: int, req: NotePatchIn,
                                 p: Principal = Depends(require_principal)):
    """Edit one fact note (text/tags). It becomes `manual`: the sync never overwrites it."""
    from brain_core import crm_facts
    uid = p.ensure_write(req.user_id)
    st = _fact_note_guard(p, uid, note_id)
    res = await brain.crm_patch_note(uid, note_id, text=req.text, tags=req.tags)
    fid = (res or {}).get("fact_id") or (st or {}).get("fact_id")
    if fid:
        crm_fact_state.record(uid, contact_id, fid, note_id, "manual", crm_facts.body_hash(res.get("body") or ""))
    return res


class ForgetIn(BaseModel):
    memory_ids: List[str] = Field(default_factory=list, max_length=50)
    user_id: Optional[str] = None


@router.delete("/contacts/{contact_id}/notes/{note_id}")
async def app_contact_note_delete(contact_id: int, note_id: int, forget: bool = True,
                                  user_id: Optional[str] = None, p: Principal = Depends(require_principal)):
    """Delete one note. For a fact the sync wrote, `forget=true` (default) is «Elimina e non
    riproporre»: the cascade of `crm_forget.forget_fact` (note, RAG document, linked memories,
    caches) plus a tombstone, so the same fact is never written again."""
    uid = p.ensure_write(user_id)
    st = _fact_note_guard(p, uid, note_id)
    if st is not None and forget:
        return await crm_forget.forget_fact(uid, contact_id, fact_id=st["fact_id"], note_id=note_id)
    res = await brain.crm_delete_note(uid, note_id)
    if st is not None:
        crm_fact_state.record(uid, contact_id, st["fact_id"], None, "gone")
    return res


@router.get("/contacts/{contact_id}/notes/{note_id}/forget-preview")
async def app_contact_note_forget_preview(contact_id: int, note_id: int, user_id: Optional[str] = None,
                                          p: Principal = Depends(require_principal)):
    """What the cascade would touch: the memories found by exact text, for the owner to pick."""
    uid = p.ensure_write(user_id)
    _fact_note_guard(p, uid, note_id)
    return await crm_forget.candidates(uid, contact_id, note_id=note_id)


@router.post("/contacts/{contact_id}/notes/{note_id}/forget")
async def app_contact_note_forget(contact_id: int, note_id: int, req: ForgetIn,
                                  p: Principal = Depends(require_principal)):
    """The cascade with the memories the owner picked in the preview."""
    uid = p.ensure_write(req.user_id)
    _fact_note_guard(p, uid, note_id)
    return await crm_forget.forget_fact(uid, contact_id, note_id=note_id, memory_ids=req.memory_ids)


@router.get("/contacts/{contact_id}/facts/{fact_id}/audit")
async def app_fact_audit(contact_id: int, fact_id: str, user_id: Optional[str] = None,
                         p: Principal = Depends(require_principal)):
    """Verification after a forget: hits per layer for the fact id (counts only)."""
    uid = p.ensure_write(user_id)
    if not crm_privacy.sensitive_allowed(p, None, uid):
        raise ApiError(403, "crm.sensitive_denied", "owner in a personal context only")
    return await crm_forget.audit(uid, contact_id, fact_id)


@router.get("/monica-review")
async def app_monica_review(status: Optional[str] = None, p: Principal = Depends(require_principal)):
    """The facts the Monica sync read from chats: dry-run, written and waiting for review.
    Owner only, personal context (they are the facts themselves)."""
    from .matrix import monica_sync
    if not crm_privacy.sensitive_allowed(p) or p.user_id != owner.user_id():
        raise ApiError(403, "crm.sensitive_denied", "owner in a personal context only")
    return {"rows": monica_sync.review_rows(status), "pending": monica_sync.pending_count()}


class AskIn(BaseModel):
    query: str = Field(min_length=1, max_length=8_000)
    limit: int = Field(12, ge=1, le=50)


@router.post("/ask")
async def app_ask(req: AskIn, p: Principal = Depends(require_principal)):
    return await brain.ask(req.query, p.user_id, include_shared=p.include_shared,
                           limit=req.limit, timeout=30)


@router.get("/documents")
async def app_documents(q: str = Query(..., min_length=1), limit: int = Query(8, ge=1, le=30),
                        user_id: Optional[str] = None, p: Principal = Depends(require_principal)):
    return await brain.documents_search(q, p.ensure(user_id), limit)


@router.get("/document")
async def app_document_q(doc_id: str = Query(..., min_length=1, max_length=500),
                         user_id: Optional[str] = None, p: Principal = Depends(require_principal)):
    """Same as `/documents/{doc_id}`, with the id in the query: a Nextcloud id
    starts with `/`, and a proxy may merge the slashes of a path (SPEC §37.1).
    SPEC §156: `file_url` when the original PDF can be opened at a page."""
    uid = p.ensure(user_id)
    return doc_files.with_file_url(await brain.document(doc_id, uid), uid)


@router.get("/document/file")
async def app_document_file(doc_id: str = Query(..., min_length=1, max_length=1000),
                            user_id: Optional[str] = None,
                            p: Principal = Depends(require_principal)):
    """SPEC §156: the original PDF of a readable document, inline (the browser
    opens it at `#page=N`, the phone renders the page)."""
    data, name = await doc_files.fetch(doc_id, p.ensure(user_id))
    safe = "".join(ch if ch.isalnum() or ch in "._- " else "_" for ch in name)[:120] or "document.pdf"
    return Response(content=data, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{safe}"',
                             "Cache-Control": "private, max-age=300",
                             "X-Content-Type-Options": "nosniff"})


@router.get("/documents/{doc_id:path}")
async def app_document(doc_id: str, user_id: Optional[str] = None,
                       p: Principal = Depends(require_principal)):
    uid = p.ensure(user_id)
    return doc_files.with_file_url(await brain.document(doc_id, uid), uid)


@router.get("/location/current")
async def app_location(user_id: Optional[str] = None, p: Principal = Depends(require_principal)):
    from . import location
    uid = p.ensure(user_id)
    await location.guard_app_lookup(p, uid, history=False, what="app:location/current")
    return await brain.location_current(uid)


@router.get("/offline-pack")
async def app_offline_pack(since: Optional[str] = None, p: Principal = Depends(require_principal)):
    # TODO(roadmap: offline-pack): "Brain in your pocket" pack: person, main contacts,
    # recent/pinned memories, open tasks, 30 days of calendar, key documents; versioned
    # JSON with generated_at and a cursor (SPEC 1.2).
    raise ApiError(501, "not_implemented", "offline-pack arrives in phase P4")
