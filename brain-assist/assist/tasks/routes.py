# SPDX-License-Identifier: MPL-2.0
"""`/v1/tasks/*` (SPEC §36.3): the ERI Task app's API. Bearer `sbmcp_*`.

The app never sees CalDAV or Vikunja credentials: one host, one token. Every
route acts on the token's OWN user (`p.user_id`).
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import JSONResponse, Response

from .. import brain, warmcache
from ..auth import Principal, require_principal
from ..dates import tz as home_tz
from ..errors import ApiError, body
from ..lang import default_lang
from . import nlparse, planner, resolve, service, shared, shopping
from .backend import ConflictError, can_share

router = APIRouter(prefix="/v1/tasks")
BODY_MAX = 200_000


async def _json(request: Request) -> Dict[str, Any]:
    raw = await request.body()
    if len(raw) > BODY_MAX:
        raise ApiError(413, "tasks.too_large", "request too large")
    try:
        d = json.loads(raw or b"{}")
    except ValueError:
        raise ApiError(422, "tasks.invalid", "body must be JSON")
    if not isinstance(d, dict):
        raise ApiError(422, "tasks.invalid", "body must be a JSON object")
    return d


def _task_response(t, status: int = 200) -> JSONResponse:
    res = JSONResponse(t.to_json(), status_code=status)
    if t.etag:
        res.headers["ETag"] = t.etag if t.etag.startswith('"') else f'"{t.etag}"'
    return res


def _conflict(e: ConflictError) -> JSONResponse:
    return JSONResponse({**body("tasks.conflict", e.message),
                         "task": e.current.to_json() if e.current else None}, status_code=412)


# ── status and lists ────────────────────────────────────────────────────────

@router.get("/status")
async def status(p: Principal = Depends(require_principal)):
    """Whether this profile has tasks, which store, what it can do. Never
    touches the store itself."""
    r = await resolve.resolve(p.user_id)
    caps = r.backend.capabilities.to_json() if r.backend else None
    await _pending_for(p.user_id, r.backend)
    return {"configured": r.backend is not None, "backend": r.kind or None, "reason": r.reason,
            "user_id": p.user_id, "capabilities": caps}


async def _pending_for(user_id: str, backend: Optional[object]) -> None:
    """A list shared with this person while they had no Nextcloud linked:
    applied as soon as they open ERI Task with a linked store (§36.9)."""
    if not can_share(backend):
        return
    try:
        if shared.has_pending(user_id):
            await shared.apply_pending(user_id)
    except Exception:  # noqa: BLE001 — never fails a listing
        import logging
        logging.getLogger("brain-assist.tasks").exception("pending shares of %s", user_id)


@router.get("/lists")
async def lists(p: Principal = Depends(require_principal)):
    ctx = await service.for_principal(p)
    await _pending_for(p.user_id, ctx.backend)
    ls = await shared.decorate(ctx, await ctx.backend.lists())
    default = await service.default_list(ctx, ls) if ls else None
    return {"lists": [tl.to_json() for tl in ls], "default_list_id": default.id if default else None}


@router.post("/lists", status_code=201)
async def create_list(request: Request, p: Principal = Depends(require_principal)):
    d = await _json(request)
    name = " ".join(str(d.get("name") or "").split())[:100]
    if not name:
        raise ApiError(422, "tasks.invalid", "name is required")
    ctx = await service.for_principal(p)
    tl = await ctx.backend.create_list(name, d.get("color"))
    return JSONResponse(tl.to_json(), status_code=201)


@router.patch("/lists/{list_id}")
async def update_list(list_id: str, request: Request, p: Principal = Depends(require_principal)):
    d = await _json(request)
    name = " ".join(str(d.get("name") or "").split())[:100] or None
    ctx = await service.for_principal(p)
    return (await ctx.backend.update_list(list_id, name=name, color=d.get("color"))).to_json()


@router.delete("/lists/{list_id}", status_code=204)
async def delete_list(list_id: str, p: Principal = Depends(require_principal)):
    """Deletes a list and its tasks — the owner's own lists only. A list
    shared WITH me is refused (403 `tasks.not_owner`): deleting it would
    remove it for everybody; its owner can, or can stop sharing it with me."""
    ctx = await service.for_principal(p)
    if not hasattr(ctx.backend, "delete_list"):
        raise ApiError(501, "tasks.unsupported", "this task store cannot delete lists")
    tl = await shared.list_info(ctx, list_id)
    if tl is None:
        raise ApiError(404, "tasks.not_found", "list not found")
    if tl.shared:
        raise ApiError(403, "tasks.not_owner",
                       f"only its owner ({tl.owner or 'another person'}) can delete this list")
    await ctx.backend.delete_list(list_id)
    if tl.key:
        for x in shared.pending_for_list(tl.key):
            shared.drop_pending(tl.key, x["user_id"])
        shared.forget(tl.key)
    shared.forget(user_id=p.user_id)
    return Response(status_code=204)


# ── sync ────────────────────────────────────────────────────────────────────

@router.get("/sync")
async def sync(known: str = Query("", max_length=20_000), p: Principal = Depends(require_principal)):
    """`known=<list_id>:<ctag>,…` → `{lists, changed: {list_id: [tasks]}}`:
    every list (with its current ctag) and the full task set of each list whose
    ctag moved (or is new). Lists missing from `lists` were deleted/unshared."""
    ctx = await service.for_principal(p)
    seen: Dict[str, str] = {}
    for part in known.split(","):
        if ":" in part:
            lid, ctag = part.split(":", 1)
            seen[lid.strip()] = ctag.strip()
    await _pending_for(p.user_id, ctx.backend)
    ls = await shared.decorate(ctx, await ctx.backend.lists())
    stale = [tl for tl in ls if not tl.ctag or seen.get(tl.id) != tl.ctag]
    results = await asyncio.gather(*(ctx.backend.tasks(tl.id) for tl in stale), return_exceptions=True)
    changed: Dict[str, List[Dict[str, Any]]] = {}
    errors: Dict[str, str] = {}
    for tl, res in zip(stale, results):
        if isinstance(res, list):
            changed[tl.id] = [t.to_json() for t in shared.attribute(tl, res)]
        else:
            errors[tl.id] = getattr(res, "code", type(res).__name__)
    default = await service.default_list(ctx, ls) if ls else None
    out: Dict[str, Any] = {"lists": [tl.to_json() for tl in ls], "changed": changed,
                           "default_list_id": default.id if default else None, "backend": ctx.kind,
                           "user_id": p.user_id}
    if errors:
        out["errors"] = errors
        # a list we could not read must not look "unchanged" to the client
        for tl in out["lists"]:
            if tl["id"] in errors:
                tl["ctag"] = None
    return out


# ── tasks ───────────────────────────────────────────────────────────────────

@router.get("/lists/{list_id}/tasks")
async def list_tasks(list_id: str, p: Principal = Depends(require_principal)):
    ctx = await service.for_principal(p)
    tasks = await ctx.backend.tasks(list_id)
    tl = await shared.list_info(ctx, list_id) if tasks else None
    return {"tasks": [t.to_json() for t in shared.attribute(tl, tasks)]}


@router.post("/lists/{list_id}/tasks", status_code=201)
async def create_task(list_id: str, request: Request, p: Principal = Depends(require_principal)):
    ctx = await service.for_principal(p)
    t = await service.create(ctx, list_id, await _json(request))
    return _task_response(t, 201)


@router.post("", status_code=201)
async def create_in_default(request: Request, p: Principal = Depends(require_principal)):
    """A task in `list_id` (body) or the default list."""
    d = await _json(request)
    ctx = await service.for_principal(p)
    lid = d.pop("list_id", None)
    t = await service.create(ctx, str(lid) if lid else None, d)
    return _task_response(t, 201)


@router.get("/lists/{list_id}/tasks/{task_id}")
async def get_task(list_id: str, task_id: str, p: Principal = Depends(require_principal)):
    ctx = await service.for_principal(p)
    t = await ctx.backend.get(list_id, task_id)
    shared.attribute(await shared.list_info(ctx, list_id), [t])
    return _task_response(t)


@router.patch("/lists/{list_id}/tasks/{task_id}")
async def patch_task(list_id: str, task_id: str, request: Request,
                     if_match: Optional[str] = Header(None),
                     p: Principal = Depends(require_principal)):
    """Partial update; `If-Match: <etag>` → 412 `tasks.conflict` + `task` (the
    server's version) if it changed meanwhile. `done: true` on a recurring task
    moves it to the next occurrence."""
    ctx = await service.for_principal(p)
    try:
        t = await service.update(ctx, list_id, task_id, await _json(request), if_match)
    except ConflictError as e:
        return _conflict(e)
    return _task_response(t)


@router.post("/lists/{list_id}/tasks/{task_id}/move")
async def move_task(list_id: str, task_id: str, request: Request,
                    if_match: Optional[str] = Header(None),
                    p: Principal = Depends(require_principal)):
    """Move to another list: created there (same UID), then deleted here."""
    d = await _json(request)
    target = str(d.get("list_id") or "")
    if not target:
        raise ApiError(422, "tasks.invalid", "list_id is required")
    ctx = await service.for_principal(p)
    cur = await ctx.backend.get(list_id, task_id)
    if if_match and (cur.etag or "").strip('"') != if_match.strip().strip('"'):
        return _conflict(ConflictError(cur))
    if target == list_id:
        return _task_response(cur)
    cur.list_id = target
    made = await ctx.backend.create(target, cur)
    await ctx.backend.delete(list_id, task_id)
    warmcache.invalidate()
    return _task_response(made, 201)


@router.delete("/lists/{list_id}/tasks/{task_id}", status_code=204)
async def delete_task(list_id: str, task_id: str, if_match: Optional[str] = Header(None),
                      p: Principal = Depends(require_principal)):
    ctx = await service.for_principal(p)
    before = None
    if ctx.backend.capabilities.sharing and shared.is_shared(await shared.list_info(ctx, list_id)):
        try:                     # for «X ha eliminato …» to the other members
            before = await ctx.backend.get(list_id, task_id)
        except ApiError:
            before = None
    try:
        await ctx.backend.delete(list_id, task_id, if_match)
        warmcache.invalidate()
    except ConflictError as e:
        return _conflict(e)
    await shared.after_delete(ctx, list_id, before)
    return Response(status_code=204)


# ── sharing (lists shared with another person of this install) ─────────────

async def _principal_of(user_id: str, origin: Optional[str] = None) -> Optional[str]:
    """The task-store account of a Second Brain user (their Nextcloud user),
    from THEIR connectors; None if they have none, or if it lives on another
    server than `origin` (a share only works inside one Nextcloud)."""
    r = await resolve.resolve(user_id)
    b = r.backend
    if b is None or not can_share(b):
        return None
    if origin and getattr(b, "origin", None) != origin:
        return None
    return getattr(b, "user", None)


async def _people(p: Principal) -> List[Dict[str, Any]]:
    reg = await brain.registry()
    out = []
    for uid, u in (reg.get("users") or {}).items():
        if uid == p.user_id or (u.get("kind") or "human") != "human":
            continue
        out.append({"user_id": uid, "display_name": u.get("display_name") or uid})
    return out


@router.get("/lists/{list_id}/shares")
async def list_shares(list_id: str, p: Principal = Depends(require_principal)):
    """`{shares: [{user_id, display, principal, write}], people: [...]}` —
    `people` are the other humans of this install the list can be shared with
    (`shareable` false when they have no account on the same task server)."""
    ctx = await service.for_principal(p)
    shares = await ctx.backend.shares(list_id)
    people = await _people(p)
    origin = getattr(ctx.backend, "origin", None)
    principals = await asyncio.gather(*(_principal_of(x["user_id"], origin) for x in people))
    by_principal = {pr: x["user_id"] for x, pr in zip(people, principals) if pr}
    for s in shares:
        s.user_id = by_principal.get(s.principal)
    tl = await shared.list_info(ctx, list_id)
    pending = shared.pending_for_list(tl.key) if tl is not None and tl.key else []
    return {"shares": [s.to_json() for s in shares], "pending": pending,
            "people": [{**x, "shareable": bool(pr) and ctx.backend.capabilities.sharing,
                        "linked": bool(pr)}
                       for x, pr in zip(people, principals)]}


@router.put("/lists/{list_id}/shares/{user_id}")
async def share_list(list_id: str, user_id: str, request: Request,
                     p: Principal = Depends(require_principal)):
    d = await _json(request)
    ctx = await service.for_principal(p)
    if not ctx.backend.capabilities.sharing:
        raise ApiError(501, "tasks.unsupported", "this task store cannot share lists")
    target = user_id.strip().lower()
    if target == p.user_id or target not in {x["user_id"] for x in await _people(p)}:
        raise ApiError(404, "tasks.unknown_person", "no such person in this install")
    principal = await _principal_of(target, getattr(ctx.backend, "origin", None))
    write = bool(d.get("write", True))
    if not principal:
        if not d.get("when_linked"):
            raise ApiError(409, "tasks.share_target_unlinked",
                           "that person has no account on the task server (they have to link their task server first)")
        # §36.9: shared as soon as they link their Nextcloud
        tl = await shared.list_info(ctx, list_id)
        if tl is None or tl.shared:
            raise ApiError(404 if tl is None else 403, "tasks.not_found" if tl is None else "tasks.read_only",
                           "only the owner can share this list")
        shared.add_pending(p.user_id, tl, target, write, p.user_id)
        return JSONResponse({"ok": True, "user_id": target, "write": write, "pending": True}, status_code=202)
    await ctx.backend.share(list_id, principal, write)
    tl = await shared.list_info(ctx, list_id)
    if tl is not None:
        shared.drop_pending(tl.key or "", target)
        shared.forget(tl.key, target)
    return {"ok": True, "user_id": target, "write": write}


@router.delete("/lists/{list_id}/shares/{user_id}")
async def unshare_list(list_id: str, user_id: str, p: Principal = Depends(require_principal)):
    ctx = await service.for_principal(p)
    target = user_id.strip().lower()
    tl = await shared.list_info(ctx, list_id)
    dropped = shared.drop_pending(tl.key, target) if tl is not None and tl.key and not tl.shared else 0
    principal = await _principal_of(target, getattr(ctx.backend, "origin", None))
    if not principal:
        if dropped:
            return {"ok": True, "pending_removed": True}
        raise ApiError(404, "tasks.unknown_person", "no such share")
    await ctx.backend.unshare(list_id, principal)
    if tl is not None:
        shared.forget(tl.key, target)
    return {"ok": True}


# ── household lists, members, notifications, assignment (§36.9) ────────────

@router.get("/people")
async def people(p: Principal = Depends(require_principal)):
    """The other humans of this install a list can be shared with, and
    whether they have a task store on the same server (`linked`); `me` says
    whether the caller may create a list for somebody else (admin)."""
    origin = None
    try:
        ctx = await service.for_principal(p)
        origin = getattr(ctx.backend, "origin", None)
    except ApiError:
        ctx = None
    ppl = await _people(p)
    principals = await asyncio.gather(*(_principal_of(x["user_id"], origin) for x in ppl))
    return {"me": {"user_id": p.user_id, "is_admin": await shared.is_admin(p),
                   "can_share": bool(ctx and ctx.backend.capabilities.sharing)},
            "people": [{**x, "initials": shared.initials(x["display_name"]), "linked": bool(pr)}
                       for x, pr in zip(ppl, principals)]}


@router.post("/shared-lists", status_code=201)
async def create_shared_list(request: Request, p: Principal = Depends(require_principal)):
    """«Crea lista condivisa»: `{name, members: [user_id], color?, owner?,
    write?: true, notify?: false}` → a list in the owner's store (default the
    caller; somebody else: admins) shared with `members` in one step. A
    member without Nextcloud yet is `pending` and gets it when they link."""
    d = await _json(request)
    name = " ".join(str(d.get("name") or "").split())[:100]
    if not name:
        raise ApiError(422, "tasks.invalid", "name is required")
    ms = d.get("members")
    if not isinstance(ms, list) or not all(isinstance(x, str) for x in ms) or len(ms) > 20:
        raise ApiError(422, "tasks.invalid", "members must be a list of user ids")
    out = await shared.create_household_list(
        p, name, ms, owner=str(d["owner"]) if d.get("owner") else None, color=d.get("color"),
        write=bool(d.get("write", True)), notify=bool(d.get("notify", False)))
    return JSONResponse(out, status_code=201)


@router.put("/lists/{list_id}/notify")
async def set_list_notify(list_id: str, request: Request, p: Principal = Depends(require_principal)):
    """Opt in/out of the notifications of a shared list (`{enabled}`): YOUR
    preference only; you never hear about your own changes."""
    d = await _json(request)
    if not isinstance(d.get("enabled"), bool):
        raise ApiError(422, "tasks.invalid", "enabled must be a boolean")
    ctx = await service.for_principal(p)
    tl = await shared.list_info(ctx, list_id)
    if tl is None:
        raise ApiError(404, "tasks.not_found", "list not found")
    if not shared.is_shared(tl):
        raise ApiError(409, "tasks.not_shared", "this list is not shared")
    shared.set_notify(p.user_id, tl.key or "", d["enabled"])
    return {"ok": True, "list_id": list_id, "notify": d["enabled"]}


# ── work: «Lavoro: assegnati a me», read-only, opt-in (SPEC §71) ────────────

_WORK_BLOCK = "tasks_work"


def _work_prefs(uid: str) -> Dict[str, Any]:
    from .. import notify
    raw = notify.user_section(uid, _WORK_BLOCK)
    return {"enabled": bool(raw.get("enabled", False)),
            "spaces": [s for s in raw.get("spaces") or [] if isinstance(s, str)]}


@router.get("/work")
async def work_list(p: Principal = Depends(require_principal)):
    """Open work tickets assigned to the caller, as a read-only list, only
    when they turned it on; read now with their current memberships. A token
    bound to a space sees that space only."""
    from .. import spaces as _spaces
    from ..agenda import work as agenda_work
    uid = _spaces.person(p)
    pr = _work_prefs(uid)
    base = {"list": {"id": "work:assigned", "name": "Lavoro: assegnati a me", "read_only": True},
            "enabled": pr["enabled"], "spaces": pr["spaces"], "items": []}
    if not pr["enabled"]:
        return base
    bound = getattr(getattr(p, "space", None), "id", "") or ""
    want = [s for s in pr["spaces"] if not bound or s == bound] or ([bound] if bound else [])
    w = await agenda_work.my_work(uid, want)
    if w is None:
        return {**base, "available": False}
    items = agenda_work.task_items(w)
    try:
        items = await agenda_work.attach_handoffs(items, uid)     # SPEC §434: only with AGENT_HANDOFF_RECORD on
    except Exception:  # noqa: BLE001 - a chip never breaks the list
        pass
    return {**base, "available": True, "items": items}


@router.get("/work/projects")
async def work_projects(p: Principal = Depends(require_principal)):
    """SPEC §778.5: the work projects the caller is a member of, for ERI Task's «Progetti»
    section; each opens the SAME project board (editable by the caller's rights, not read-only).
    Only when the person turned the work list on; nothing is stored. Rights are re-read from
    eri-brain-api as the person, so a project they left disappears at once."""
    from .. import spaces as _spaces
    from ..agenda import work as agenda_work
    from ..tickets import client as tclient
    uid = _spaces.person(p)
    pr = _work_prefs(uid)
    base = {"enabled": pr["enabled"], "spaces": pr["spaces"], "projects": []}
    if not pr["enabled"]:
        return base
    bound = getattr(getattr(p, "space", None), "id", "") or ""
    want = [s for s in pr["spaces"] if not bound or s == bound] or ([bound] if bound else [])
    w = await agenda_work.my_work(uid, want)
    if w is None:
        return {**base, "available": False}
    out = []
    for s in w:
        sp = s.get("space") or {}
        sid = str(sp.get("id") or "")
        if not sid:
            continue
        try:
            d = await tclient.call("GET", tclient.space_path(sid, "projects"), as_user=uid, via="eri",
                                   timeout=10.0)
        except ApiError:
            continue                      # a space that does not answer is left out, never an error
        for pj in (d or {}).get("projects") or []:
            if pj.get("status") == "archived":
                continue
            out.append({"id": pj.get("id"), "key": pj.get("key"), "name": pj.get("name"),
                        "space": {"id": sid, "name": sp.get("name")}})
    out.sort(key=lambda x: (str(x["space"]["name"] or ""), str(x["name"] or "")))
    return {**base, "available": True, "projects": out}


@router.put("/work/settings")
async def work_settings(request: Request, p: Principal = Depends(require_principal)):
    from .. import notify
    from .. import spaces as _spaces
    from ..agenda import work as agenda_work
    d = await _json(request)
    block: Dict[str, Any] = {}
    if "enabled" in d:
        if not isinstance(d["enabled"], bool):
            raise ApiError(422, "tasks.invalid", "enabled: true or false")
        block["enabled"] = d["enabled"]
    if "spaces" in d:
        block["spaces"] = agenda_work.clean_spaces(d["spaces"])
    uid = _spaces.person(p)
    if block:
        await notify.set_user_section(uid, _WORK_BLOCK, block)
    return _work_prefs(uid)


@router.get("/assigned")
async def assigned_to_me(p: Principal = Depends(require_principal)):
    """Open tasks assigned to the caller, across the lists they see."""
    ctx = await service.for_principal(p)
    _, ts = await service.all_tasks(ctx)
    return {"tasks": [t.to_json() for t in ts if t.assigned_to == p.user_id and not t.done]}


# ── natural language (server fallback of the app's parser) ─────────────────

@router.post("/parse")
async def parse(request: Request, p: Principal = Depends(require_principal)):
    """`{text, lang?, now?, lists?: [names], labels?: [names]}` → the structured
    task ERI understood (`title, due, list, labels, priority, rrule,
    reminders`). The app calls it only when its own parser left words it could
    not place (e.g. «il secondo martedì del mese prossimo»)."""
    d = await _json(request)
    text = str(d.get("text") or "").strip()
    if not text or len(text) > 1000:
        raise ApiError(422, "tasks.invalid", "text must be 1–1000 characters")
    return await nlparse.parse(text, lang=str(d.get("lang") or default_lang())[:5], now=d.get("now"),
                               lists=[str(x)[:100] for x in (d.get("lists") or [])][:50],
                               labels=[str(x)[:60] for x in (d.get("labels") or [])][:100])


# ── ERI helps (§44): «Piano di oggi», «Spezza in passi» ──────────────────────

@router.post("/plan")
async def plan_today(request: Request, p: Principal = Depends(require_principal)):
    """`{now?, lang?}` → `{date, text, items: [{ref, id, list_id, title, list, due,
    priority, overdue_days, at, note}], overdue, today, events, source:
    llm|rules, style}`: the caller's overdue and today's tasks put in order
    around today's agenda, with a 2–3 sentence plan. Never fails because of
    the model (a rule-based order instead)."""
    d = await _json(request)
    now = None
    if d.get("now"):
        try:
            now = datetime.fromisoformat(str(d["now"]).replace("Z", "+00:00"))
        except ValueError:
            raise ApiError(422, "tasks.invalid", "now must be an ISO date-time")
        if now.tzinfo is None:
            now = now.replace(tzinfo=home_tz())
    ctx = await service.for_principal(p)
    return await planner.plan(ctx, now=now, lang=str(d.get("lang") or default_lang())[:5])


@router.post("/breakdown")
async def breakdown(request: Request, p: Principal = Depends(require_principal)):
    """«Spezza in passi»: `{list_id, task_id}` or `{ref}` (a task of the caller's
    store), or `{title, notes?}` (a task not synced yet); `create?: false`,
    `lang?` → `{steps: [str], parent, created: [task], style}`. With `create`
    the steps become sub-tasks of that task (`parent_uid`), in its list."""
    d = await _json(request)
    def opt(k: str, n: int) -> Optional[str]:
        v = d.get(k)
        return str(v)[:n] if isinstance(v, (str, int)) and str(v).strip() else None
    ctx = await service.for_principal(p)
    return await planner.breakdown(ctx, list_id=opt("list_id", 500), task_id=opt("task_id", 500), ref=opt("ref", 20),
                                   title=opt("title", 500), notes=str(d.get("notes") or "")[:2000],
                                   create_subtasks=d.get("create") is True, lang=str(d.get("lang") or default_lang())[:5])


# ── the Mealie shopping list (§36.10): `/v1/tasks/shopping/*` ───────────────
router.include_router(shopping.router)
