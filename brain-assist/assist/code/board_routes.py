"""The session board over REST (SPEC §779.4): the runner owns the board, this proxies it under the same
`require_code` / `owned` rules as every other session route, and exports it («Salva come…», §779.7).

    GET  /v1/code/sessions/{id}/board                  the board (404 board.disabled while the runner's CODE_BOARD is off)
    POST /v1/code/sessions/{id}/board/ops   {rev, ops} the closed op set; 409 board.stale carries the fresh board
    POST /v1/code/sessions/{id}/board/export {target: task|project, preview?, project_id?, confirmed?}

The `board` events ride the session's existing SSE stream (`…/events`): no new transport.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..auth import Principal, require_principal
from ..errors import ApiError
from . import service as svc

log = logging.getLogger("assist.code.board")
router = APIRouter()

TITLE_MAX = 200
NOTES_MAX = 8000
BODY_MAX = 8000
PRIORITY_TASK = {"low": 1, "normal": 0, "high": 3}
PRIORITY_TICKET = {"low": "low", "normal": "none", "high": "high"}


def _list_name(title: str) -> str:
    return ("Bacheca – " + " ".join((title or "").split())[:60]).strip(" –")


def _state_note(c: Dict[str, Any]) -> str:
    if c.get("column") == "blocked":
        b = c.get("blocked") or {}
        return f"blocked: {b.get('reason') or ''} {b.get('text') or ''}".strip()
    return ""


def task_items(board: Dict[str, Any], sid: str) -> List[Dict[str, Any]]:
    """Cards as ERI Task (CalDAV) tasks: title, notes = the prompt, done by column, priority mapped, a blocked card
    keeps the label `bloccata`. The uid is `board.<session>.<card>`: pressing twice never duplicates."""
    out = []
    for c in board.get("cards") or []:
        notes = (c.get("prompt") or "")[:NOTES_MAX]
        if c.get("result"):
            notes = (notes + "\n\nResult: " + c["result"])[:NOTES_MAX]
        out.append({"uid": f"board.{sid}.{c['id']}"[:200], "title": (c.get("title") or "")[:TITLE_MAX], "notes": notes,
                    "done": c.get("column") == "done", "priority": PRIORITY_TASK.get(c.get("priority"), 0),
                    "labels": ["bloccata"] if c.get("column") == "blocked" else []})
    return out


def ticket_items(board: Dict[str, Any], sid: str) -> List[Dict[str, Any]]:
    """Cards as project tickets: title, body = the prompt (+ result and state), status by column (done → done category,
    todo → to do, blocked → to do + label), PRs and commits as links. `key` is the Idempotency-Key."""
    out = []
    for c in board.get("cards") or []:
        body = (c.get("prompt") or "")[:BODY_MAX]
        extra = [x for x in (("Result: " + c["result"]) if c.get("result") else "", _state_note(c)) if x]
        if extra:
            body = (body + "\n\n" + "\n".join(extra))[:BODY_MAX]
        out.append({"key": f"{sid}/{c['id']}", "done": c.get("column") == "done",
                    "body": {"title": (c.get("title") or "")[:TITLE_MAX], "body": body, "type": "task",
                             "priority": PRIORITY_TICKET.get(c.get("priority"), "none"),
                             "labels": ["blocked"] if c.get("column") == "blocked" else []},
                    "links": [lk for lk in (c.get("links") or []) if lk.get("kind") in ("pr", "commit", "branch")]})
    return out


def space_rule(row: Dict[str, Any], target: str, confirmed: bool) -> Optional[str]:
    """Space separation (§73.2): a work-space session never writes into the person's personal CalDAV; a personal
    session writes a project only with the person's explicit confirmation (others can read a project)."""
    if target == "task" and row.get("space_id"):
        return "export.space_forbidden: a work-space session exports only as cards of the project"
    if target == "project" and not row.get("space_id") and not confirmed:
        return "export.cross_space: the text of a personal session would go into a project others can read; confirm it"
    return None


class OpsIn(BaseModel):
    rev: int = Field(ge=0)
    ops: List[Dict[str, Any]] = Field(min_length=1, max_length=20)


class ExportIn(BaseModel):
    target: Literal["task", "project"]
    preview: bool = False
    confirmed: bool = False
    project_id: str = Field("", max_length=64)
    space_id: str = Field("", max_length=64)


def _owned(sid: str, p: Principal) -> Dict[str, Any]:
    svc.require_code(p)
    return svc.owned(sid, p)


@router.get("/v1/code/sessions/{sid}/board")
async def board(sid: str, p: Principal = Depends(require_principal)):
    r = _owned(sid, p)
    return await svc.runner("GET", f"/sessions/{r['id']}/board")


@router.post("/v1/code/sessions/{sid}/board/ops")
async def board_ops(sid: str, req: OpsIn, p: Principal = Depends(require_principal)):
    r = _owned(sid, p)
    if r["status"] in svc.CLOSED:
        raise ApiError(409, "code.state", f"session is {r['status']}")
    svc.drive(r, p)
    try:
        return await svc.runner("POST", f"/sessions/{r['id']}/board/ops", req.model_dump())
    except ApiError as e:
        if e.code == "board.stale":
            fresh = await svc.runner("GET", f"/sessions/{r['id']}/board")
            return JSONResponse({"error": {"code": e.code, "message": e.message, "board": fresh}}, status_code=409)
        raise


async def _write_tasks(p: Principal, board_: Dict[str, Any], sid: str, title: str) -> Dict[str, Any]:
    from ..tasks import service as ts
    ctx = await ts.for_principal(p)
    name = _list_name(title)
    lists = await ctx.backend.lists()
    lst = ts.match_list(lists, name)
    if lst is None or lst.name != name:
        lst = await ctx.backend.create_list(name)
    n = 0
    for it in task_items(board_, sid):
        await ts.create(ctx, lst.id, it)
        n += 1
    return {"target": "task", "list": lst.name, "written": n}


async def _write_tickets(p: Principal, board_: Dict[str, Any], sid: str, space_id: str, project_id: str) -> Dict[str, Any]:
    from .. import spaces
    from ..tickets import client as tc
    who = spaces.person(p) if getattr(p, "space", None) is not None else p.user_id
    made, failed = 0, []
    for it in ticket_items(board_, sid):
        try:
            t = await tc.call("POST", tc.space_path(space_id, "projects", project_id, "tickets"), as_user=who, via="eri",
                              json=it["body"], headers={"Idempotency-Key": it["key"]})
            for lk in it["links"]:
                await tc.call("POST", tc.space_path(space_id, "tickets", t["id"], "links"), as_user=who, via="eri",
                              json={"kind": lk["kind"], "ref": lk["ref"], "meta": {}})
            await tc.call("POST", tc.space_path(space_id, "tickets", t["id"], "links"), as_user=who, via="eri",
                          json={"kind": "code_session", "ref": sid, "meta": {"deep_link": f"brain://code/{sid}"}})
            if it["done"]:
                await tc.call("POST", tc.space_path(space_id, "tickets", t["id"], "transition"), as_user=who, via="eri",
                              json={"status": "done"})
            made += 1
        except Exception as e:  # noqa: BLE001 - one bad card must not lose the others; the key makes a retry safe
            log.warning("board export: %s: %s", it["key"], e)
            failed.append(it["key"].split("/")[-1])
    return {"target": "project", "written": made, "failed": failed}


@router.post("/v1/code/sessions/{sid}/board/export")
async def board_export(sid: str, req: ExportIn, p: Principal = Depends(require_principal)):
    """«Salva come…»: the board stays as it is and stays ephemeral; nothing is created in the Brain (no memory, no
    journal entry). `preview` lists what would be written and where, without writing."""
    r = _owned(sid, p)
    bad = space_rule(r, req.target, req.confirmed)
    if bad:
        code, _, msg = bad.partition(": ")
        raise ApiError(403 if code == "export.space_forbidden" else 409, "code." + code.replace(".", "_"), msg)
    snap = await svc.runner("GET", f"/sessions/{r['id']}/board")
    cards = snap.get("cards") or []
    if not cards:
        raise ApiError(409, "board.empty", "the board has no cards")
    space_id = str(r.get("space_id") or req.space_id or "")
    title = str(r.get("title") or r.get("task") or "")
    if req.target == "project" and not (space_id and (req.project_id or r.get("project_id"))):
        raise ApiError(422, "board.export_project", "a project is needed (project_id)")
    project_id = req.project_id or str(r.get("project_id") or "")
    items = task_items(snap, r["id"]) if req.target == "task" else ticket_items(snap, r["id"])
    where = _list_name(title) if req.target == "task" else f"project {project_id}"
    preview = {"target": req.target, "where": where, "count": len(items),
               "items": [{"title": (i.get("title") or i["body"]["title"]), "done": i["done"]} for i in items],
               "cross_space": bool(req.target == "project" and not r.get("space_id"))}
    if req.preview:
        return {"preview": preview}
    out = await (_write_tasks(p, snap, r["id"], title) if req.target == "task"
                 else _write_tickets(p, snap, r["id"], space_id, project_id))
    return {**out, "preview": preview}
