# SPDX-License-Identifier: MPL-2.0
"""Gateway for the app's sections (SPEC 1.2, additions of the evening of 2026-10-06):
Memories (detail/edit/delete), Voice diary, Documents/Files,
Tasks (projects), Contacts (notes, birthdays), Map + Photos (Immich via
proxy), Graph (per-entity explorer), System (read-only).

A separate router from `gateway.py` so as not to get tangled with whoever works
on the Assist. Same rules: every `user_id` goes through `principal.ensure()`
before touching the Brain, and memories are also checked AFTER being
read (the owner is in the memory, not in the request).
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import __version__, brain, brain_app, llm
from .config import agent_user_ids
from .auth import Principal, require_principal
from .errors import ApiError
from .lang import default_lang

router = APIRouter(prefix="/v1/app")

AUDIO_MAX_BYTES = 25 * 1024 * 1024   # ~25 min di AAC a 128 kbit/s


def _personal_scope(p: Principal) -> List[str]:
    """Principal first, then the shared groups; without the agents (BRAIN_AGENT_USER)."""
    users = [p.user_id] + [s for s in p.scopes if s != p.user_id]
    skip = agent_user_ids() | {"all"}
    return [u for u in users if u not in skip]


# ── Memorie ─────────────────────────────────────────────────────────────────
async def _owned_memory(memory_id: str, p: Principal, write: bool = False) -> dict:
    m = await brain_app.memory_get(memory_id)
    owner = (m.get("user_id") or "").strip().lower()
    if not owner or not p.allows(owner):
        # 404 and not 403: we do not confirm the existence of someone else's memory.
        raise ApiError(404, "not_found", "memory not found")
    if write and not p.can_write(owner):
        # readable (`reader` grant) but neither theirs nor of a group they belong to
        raise ApiError(403, "scope.read_only", f"memories of '{owner}' are read-only for this profile")
    return m


@router.get("/memories/{memory_id}")
async def app_memory(memory_id: str, p: Principal = Depends(require_principal)):
    return await _owned_memory(memory_id, p)


class MemoryPatch(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)
    confirm: bool = False       # SPEC §166: «Correggi» from the review — stated by the person


@router.patch("/memories/{memory_id}")
async def app_memory_update(memory_id: str, req: MemoryPatch, p: Principal = Depends(require_principal)):
    await _owned_memory(memory_id, p, write=True)
    await brain_app.memory_update(memory_id, req.text.strip(), confirm=req.confirm)
    return {"status": "updated", "id": memory_id}


# SPEC §166: review — the same eri-brain-api actions the web «Memorie» tab uses
@router.post("/memories/{memory_id}/confirm")
async def app_memory_confirm(memory_id: str, p: Principal = Depends(require_principal)):
    await _owned_memory(memory_id, p, write=True)
    return await brain_app.memory_confirm(memory_id)


class UseDocument(BaseModel):
    doc_id: Optional[str] = Field(default=None, max_length=2000)


@router.post("/memories/{memory_id}/use-document")
async def app_memory_use_document(memory_id: str, req: UseDocument, p: Principal = Depends(require_principal)):
    await _owned_memory(memory_id, p, write=True)
    return await brain_app.memory_use_document(memory_id, req.doc_id)


@router.get("/memory-review")
async def app_memory_review(user_id: Optional[str] = None, limit: int = Query(100, ge=1, le=500),
                            p: Principal = Depends(require_principal)):
    uid = p.ensure(user_id)
    res = await brain_app.memory_review(uid, limit)
    return {"user_id": uid, "results": res.get("results") or [], "counts": res.get("counts") or {}}


@router.get("/memory-about")
async def app_memory_about(q: str = Query(min_length=1, max_length=500), user_id: Optional[str] = None,
                           limit: int = Query(20, ge=1, le=50), p: Principal = Depends(require_principal)):
    uid = p.ensure(user_id)
    res = await brain_app.memory_about(uid, q, limit)
    return {"user_id": uid, "query": q, "results": res.get("results") or [],
            "documents": res.get("documents") or []}


@router.delete("/memories/{memory_id}")
async def app_memory_delete(memory_id: str, p: Principal = Depends(require_principal)):
    await _owned_memory(memory_id, p, write=True)
    await brain_app.memory_delete(memory_id)
    return {"status": "deleted", "id": memory_id}


@router.get("/memory-list")
async def app_memory_list(q: str = "", limit: int = Query(50, ge=1, le=200),
                          user_id: Optional[str] = None, category: Optional[str] = None,
                          tag: Optional[str] = None,
                          type: str = Query("memory", pattern="^(memory|journal|coding_session|all)$"),
                          p: Principal = Depends(require_principal)):
    """Like `GET /v1/app/memories`, with category, tag and type filters
    (default `memory`: without it, the list is half diary entries)."""
    uid = p.ensure(user_id)
    cat = (category or "").strip().lower() or None
    tg = (tag or "").strip().lower() or None
    res = await brain_app.memories_filtered(uid, q, limit, cat, tg, None if type == "all" else type)
    return {"user_id": uid, "results": res}


@router.get("/memory-facets")
async def app_memory_facets(user_id: Optional[str] = None, p: Principal = Depends(require_principal)):
    uid = p.ensure(user_id)
    return {"user_id": uid, **(await brain_app.memory_facets(uid))}


# ── Diario vocale ───────────────────────────────────────────────────────────
@router.post("/journal/audio")
async def app_journal_audio(audio: UploadFile = File(...), date: Optional[str] = Form(None),
                            user_id: Optional[str] = Form(None), analyze: bool = Form(True),
                            p: Principal = Depends(require_principal)):
    uid = p.ensure_write(user_id)
    raw = await audio.read(AUDIO_MAX_BYTES + 1)
    if not raw:
        raise ApiError(422, "audio.empty", "empty audio")
    if len(raw) > AUDIO_MAX_BYTES:
        raise ApiError(413, "audio.too_large", "audio over 25 MB")
    day = (date or "").strip()[:10] or None
    return await brain_app.journal_audio(raw, audio.filename or "diario.m4a", uid, day, analyze)


# ── Dettatura ───────────────────────────────────────────────────────────────
DICTATION_MAX_BYTES = 10 * 1024 * 1024   # ~5 min di PCM16 16 kHz in WAV


@router.post("/transcribe")
async def app_transcribe(audio: UploadFile = File(...), lang: Optional[str] = Form(None),
                         p: Principal = Depends(require_principal)):
    """Dictation into any composer (ERI Chat, Code): the server's STT
    (`STT_MODEL`, the same as the voice Assist), nothing stored. `{text}`.
    `lang` absent = Italian, `auto` = let the model detect it."""
    raw = await audio.read(DICTATION_MAX_BYTES + 1)
    if not raw:
        raise ApiError(422, "audio.empty", "empty audio")
    if len(raw) > DICTATION_MAX_BYTES:
        raise ApiError(413, "audio.too_large", "audio over 10 MB")
    lg = (lang or default_lang()).strip().lower()[:5]
    if lg == "auto" or not lg.replace("-", "").isalpha():
        lg = None
    text = await llm.transcribe_speech(raw, audio.filename or "dictation.wav", lang=lg,
                                       mime=audio.content_type or "audio/wav", person=p.user_id)
    return {"text": text}


# ── Documenti / file ────────────────────────────────────────────────────────
@router.get("/files/search")
async def app_files_search(q: str = Query(..., min_length=1, max_length=2000),
                           source: Optional[str] = None, user_id: Optional[str] = None,
                           limit: int = Query(15, ge=1, le=40),
                           p: Principal = Depends(require_principal)):
    users = [p.ensure(user_id)] if user_id else _personal_scope(p)
    src = (source or "").strip().lower() or None
    return {"query": q, "users": users,
            "results": await brain_app.files_search(q.strip(), users, limit, src)}


@router.get("/files/doc")
async def app_files_doc(doc_id: str = Query(..., min_length=1), user_id: Optional[str] = None,
                        source: Optional[str] = None, p: Principal = Depends(require_principal)):
    return await brain_app.file_doc(doc_id, p.ensure(user_id), (source or "").strip() or None)


# ── Task ────────────────────────────────────────────────────────────────────
@router.get("/tasks/projects")
async def app_task_projects(p: Principal = Depends(require_principal)):
    """The caller's task lists in the old app's shape (see gateway.app_tasks)."""
    from .tasks import service as task_service
    ctx = await task_service.for_principal(p)
    lists = await ctx.backend.lists()
    return {"projects": [{"id": tl.id, "title": tl.name, "hex_color": tl.color}
                         for tl in lists if not tl.readonly]}


# ── Contatti ────────────────────────────────────────────────────────────────
class NoteIn(BaseModel):
    body: str = Field(min_length=1, max_length=20_000)
    user_id: Optional[str] = None


@router.post("/contacts/{contact_id}/notes")
async def app_contact_note(contact_id: int, req: NoteIn, p: Principal = Depends(require_principal)):
    return await brain_app.contact_note(p.ensure_write(req.user_id), contact_id, req.body.strip())


@router.get("/birthdays")
async def app_birthdays(days: int = Query(30, ge=1, le=366), user_id: Optional[str] = None,
                        p: Principal = Depends(require_principal)):
    """Today's birthdays (the contacts with the birthday switch on) + the reminders in the next
    `days` days (where Monica also puts recurring greetings)."""
    uid = p.ensure_own(user_id)
    out: Dict[str, Any] = {"user_id": uid}
    try:
        out["today"] = (await brain_app.birthdays_today(uid)).get("birthdays") or []
    except ApiError as e:
        out["today"], out["today_error"] = [], e.message
    try:
        out["reminders"] = (await brain_app.crm_reminders(uid, days)).get("reminders") or []
    except ApiError as e:
        out["reminders"], out["reminders_error"] = [], e.message
    return out


# ── Mappa + foto ────────────────────────────────────────────────────────────
@router.get("/location/points")
async def app_location_points(from_: Optional[str] = Query(None, alias="from"),
                              to: Optional[str] = None,
                              max_points: int = Query(4000, ge=10, le=20000),
                              user_id: Optional[str] = None,
                              p: Principal = Depends(require_principal)):
    from . import location
    uid = p.ensure(user_id)
    # points = history: another person needs `share_history` (finding 12)
    await location.guard_app_lookup(p, uid, history=True, what="app:location/points")
    return await brain_app.location_points(uid, from_, to, max_points)


@router.get("/photos/days")
async def app_photo_days(user_id: Optional[str] = None, limit: int = Query(120, ge=1, le=2000),
                         p: Principal = Depends(require_principal)):
    uid = p.ensure_own(user_id)
    d = await brain_app.photo_days(uid)
    return {"user_id": uid, "days": (d.get("days") or [])[:limit]}


@router.get("/photos/day/{day}")
async def app_photos_of_day(day: str, user_id: Optional[str] = None,
                            p: Principal = Depends(require_principal)):
    uid = p.ensure_own(user_id)
    return {"user_id": uid, "date": day[:10], "photos": await brain_app.photos_of_day(uid, day)}


@router.get("/photos/thumb/{asset_id}")
async def app_photo_thumb(asset_id: str, size: str = Query("thumbnail", pattern="^(thumbnail|preview)$"),
                          user_id: Optional[str] = None, p: Principal = Depends(require_principal)):
    data, ctype = await brain_app.photo_thumb(p.ensure_own(user_id), asset_id, size)
    # private: the thumbnail belongs to the profile, no shared cache must keep it
    return Response(content=data, media_type=ctype,
                    headers={"Cache-Control": "private, max-age=86400"})


# ── Grafo ───────────────────────────────────────────────────────────────────
@router.get("/graph/search")
async def app_graph_search(q: str = "", limit: int = Query(30, ge=1, le=100),
                           user_id: Optional[str] = None, p: Principal = Depends(require_principal)):
    uid = p.ensure(user_id)
    idx = await brain_app.graph_index(uid)
    return {"user_id": uid, "generated_at": idx.get("generated_at"),
            "results": brain_app.graph_search(idx, q, _personal_scope(p), limit)}


@router.get("/graph/entity")
async def app_graph_entity(name: str = Query(..., min_length=1), limit: int = Query(25, ge=1, le=100),
                           user_id: Optional[str] = None, p: Principal = Depends(require_principal)):
    uid = p.ensure(user_id)
    idx = await brain_app.graph_index(uid)
    res = brain_app.graph_entity(idx, name, _personal_scope(p), limit)
    if res is None:
        raise ApiError(404, "not_found", "entity not found")
    try:
        mems = await brain.search_memories(res["entity"]["name"], uid, 5)
        res["memories"] = [{"id": m.get("id"), "text": m.get("memory"), "score": m.get("score")}
                           for m in mems]
    except ApiError:
        res["memories"] = []
    return res


# ── Sistema (sola lettura) ──────────────────────────────────────────────────
@router.get("/system")
async def app_system(p: Principal = Depends(require_principal)):
    scope = set(_personal_scope(p))
    # The sources belong to the installation: their errors (paths, folder and
    # account names, service messages) also speak of other people's data.
    # Only the administrator sees them (audit 2026-10-11, finding 26).
    from . import authz
    admin = await authz.can_administer(p)
    out: Dict[str, Any] = {"brain_assist": {"version": __version__, "ok": True}}
    # in parallel: the ingest overview alone costs a few seconds
    health, ov = await asyncio.gather(brain_app.services_health(), brain_app.ingest_overview(),
                                      return_exceptions=True)
    if isinstance(health, ApiError):
        out["services"] = {"error": health.message}
    elif isinstance(health, Exception):
        raise health
    else:
        out["services"] = health
    try:
        if isinstance(ov, Exception):
            raise ov
        sources = []
        for s in ov.get("sources") or []:
            if s.get("kind") == "ai" or s.get("key") == "prova":
                continue
            # Only the scope's counts: we do not show how much the others have.
            by = {u: v for u, v in (s.get("by_user") or {}).items() if u in scope}
            sources.append({
                "key": s.get("key"), "label": s.get("label"), "kind": s.get("kind"),
                "status": s.get("status"), "configured": bool(s.get("configured")),
                "docs": sum(int(v.get("docs") or 0) for v in by.values()),
                "chunks": sum(int(v.get("chunks") or 0) for v in by.values()),
                "last_completed_at": s.get("last_completed_at"),
                "last_error": (s.get("last_error") or "")[:300] if admin else ""})
        mem = {u: v for u, v in (ov.get("memories_by_user") or {}).items() if u in scope}
        out["ingest"] = {"sources": sources, "memories_by_user": mem,
                         "jobs": ov.get("jobs") or {}, "distill": ov.get("distill_totals") or {},
                         "generated_at": ov.get("generated_at")}
    except ApiError as e:
        out["ingest"] = {"error": e.message}
    return out
