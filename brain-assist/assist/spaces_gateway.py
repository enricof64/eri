# SPDX-License-Identifier: MPL-2.0
"""The apps' door to the spaces API of eri-brain-api (SPEC §56.4, /v1/app/spaces*).

The Android apps speak only to brain-assist. Spaces, members, projects and the
install setting live in eri-brain-api (SPEC §49, §51), so these routes forward them
**as the calling person**: the request goes upstream with the app's OWN bearer
token, which eri-brain-api verifies and resolves to the same person with the same
rights. Never with the service token (it reads every scope, and `as_user` would
make brain-assist the one deciding who may do what), never with the person's
`X-Brain-Space` (the spaces routes address a space by its id in the path, and
the install setting must be reached outside every work space, SPEC §50.2).

A request without a bearer token (the dashboard's proxied identity) is refused:
the dashboard calls eri-brain-api directly through its own `/api/` route.

Errors pass through with eri-brain-api's status and code: `{"error": {code,
message}}` like every brain-assist error, plus the `X-Error-Code` header.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response

from . import auth, http, work_folders
from .auth import Principal, require_principal
from .config import settings
from .errors import body

router = APIRouter(prefix="/v1/app")

# Path ids are forwarded inside a URL: no '/', no '.', nothing to traverse with.
_ID = re.compile(r"[A-Za-z0-9_:-]{1,80}")
_TIMEOUT = 15.0
# Forwarded as they are when the app sends them (tickets, SPEC §58.3); bounded and printable.
_PASS_HEADERS = ("Idempotency-Key", "If-Match")
_HEADER_VALUE = re.compile(r"[A-Za-z0-9_:.\-]{1,120}")


def _seg(value: str) -> str:
    v = str(value or "")
    if not _ID.fullmatch(v):
        raise _Fail(404, "space.not_found", "not found")
    return quote(v, safe=":")


class _Fail(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(body(code, message), status_code=status, headers={"X-Error-Code": code})


async def _forward(request: Request, method: str, path: str, *,
                   json_body: Any = None, params: Optional[Dict[str, Any]] = None,
                   extra_headers: Optional[Dict[str, str]] = None) -> Response:
    token = auth._bearer(request.headers)
    if not token:
        return _error(403, "spaces.bearer_only",
                      "the app routes of spaces need the app's own token")
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json",
               **(extra_headers or {})}
    try:
        r = await http.client().request(method, f"{settings().mem0_api}{path}", headers=headers,
                                        json=json_body, params=params, timeout=_TIMEOUT)
    except httpx.TimeoutException:
        return _error(504, "upstream.timeout", "timeout calling the spaces API")
    except httpx.HTTPError as e:
        return _error(502, "upstream.unreachable", type(e).__name__)
    if r.status_code >= 400:
        code = r.headers.get("X-Error-Code") or ""
        message = ""
        try:
            d = r.json()
            detail = d.get("detail") if isinstance(d, dict) else None
            if isinstance(detail, str):
                message = detail
            elif isinstance(detail, dict):
                message = str(detail.get("message") or "")
                code = code or str(detail.get("code") or "")
        except ValueError:
            pass
        status = 502 if r.status_code >= 500 else r.status_code
        return _error(status, code or f"upstream.{r.status_code}", message[:300])
    if r.status_code == 204 or not r.content:
        return Response(status_code=204)
    try:
        return JSONResponse(r.json(), status_code=r.status_code)
    except ValueError:
        return _error(502, "upstream.error", "the spaces API answered without JSON")


async def _json(request: Request) -> Any:
    try:
        return await request.json()
    except ValueError:
        return None


async def _go(request: Request, method: str, path_fn, *ids: str, with_body: bool = False,
              params: Optional[Dict[str, Any]] = None,
              query: Tuple[str, ...] = ()) -> Response:
    try:
        path = path_fn(*[_seg(i) for i in ids])
    except _Fail as f:
        return _error(f.status, f.code, f.message)
    payload = await _json(request) if with_body else None
    if with_body and not isinstance(payload, dict):
        return _error(422, "request.invalid", "a JSON object is required")
    if query:
        # only the filters the upstream route documents: nothing else rides along
        params = {**(params or {}), **{k: v for k, v in request.query_params.items() if k in query}}
    # the two headers of the tickets API (SPEC §58.3): a replayed create, a versioned edit
    extra = {k: v for k, v in ((h, request.headers.get(h)) for h in _PASS_HEADERS)
             if v and _HEADER_VALUE.fullmatch(v)}
    return await _forward(request, method, path, json_body=payload, params=params,
                          extra_headers=extra)


# ── spaces ──────────────────────────────────────────────────────────────────

@router.get("/spaces")
async def app_spaces(request: Request, _p: Principal = Depends(require_principal)):
    return await _go(request, "GET", lambda: "/v1/spaces")


@router.post("/spaces")
async def app_space_create(request: Request, _p: Principal = Depends(require_principal)):
    return await _go(request, "POST", lambda: "/v1/spaces", with_body=True)


@router.get("/spaces/{space_id}")
async def app_space(space_id: str, request: Request, _p: Principal = Depends(require_principal)):
    return await _go(request, "GET", lambda s: f"/v1/spaces/{s}", space_id)


@router.patch("/spaces/{space_id}")
async def app_space_patch(space_id: str, request: Request,
                          _p: Principal = Depends(require_principal)):
    return await _go(request, "PATCH", lambda s: f"/v1/spaces/{s}", space_id, with_body=True)


@router.delete("/spaces/{space_id}")
async def app_space_delete(space_id: str, request: Request,
                           _p: Principal = Depends(require_principal)):
    return await _go(request, "DELETE", lambda s: f"/v1/spaces/{s}", space_id)


# ── members ─────────────────────────────────────────────────────────────────

@router.get("/spaces/{space_id}/members")
async def app_members(space_id: str, request: Request, _p: Principal = Depends(require_principal)):
    return await _go(request, "GET", lambda s: f"/v1/spaces/{s}/members", space_id)


@router.get("/spaces/{space_id}/candidates")
async def app_candidates(space_id: str, request: Request,
                         _p: Principal = Depends(require_principal)):
    return await _go(request, "GET", lambda s: f"/v1/spaces/{s}/candidates", space_id)


@router.post("/spaces/{space_id}/members")
async def app_member_add(space_id: str, request: Request,
                         _p: Principal = Depends(require_principal)):
    return await _go(request, "POST", lambda s: f"/v1/spaces/{s}/members", space_id,
                     with_body=True)


@router.patch("/spaces/{space_id}/members/{user_id}")
async def app_member_patch(space_id: str, user_id: str, request: Request,
                           _p: Principal = Depends(require_principal)):
    return await _go(request, "PATCH", lambda s, u: f"/v1/spaces/{s}/members/{u}",
                     space_id, user_id, with_body=True)


@router.delete("/spaces/{space_id}/members/{user_id}")
async def app_member_delete(space_id: str, user_id: str, request: Request,
                            _p: Principal = Depends(require_principal)):
    return await _go(request, "DELETE", lambda s, u: f"/v1/spaces/{s}/members/{u}",
                     space_id, user_id)


# ── projects ────────────────────────────────────────────────────────────────

@router.get("/spaces/{space_id}/projects")
async def app_projects(space_id: str, request: Request, _p: Principal = Depends(require_principal)):
    return await _go(request, "GET", lambda s: f"/v1/spaces/{s}/projects", space_id)


@router.post("/spaces/{space_id}/projects")
async def app_project_create(space_id: str, request: Request,
                             _p: Principal = Depends(require_principal)):
    r = await _go(request, "POST", lambda s: f"/v1/spaces/{s}/projects", space_id,
                  with_body=True)
    work_folders.forget(space_id)       # SPEC §98: its chat folder at the next listing
    return r


@router.patch("/spaces/{space_id}/projects/{project_id}")
async def app_project_patch(space_id: str, project_id: str, request: Request,
                            _p: Principal = Depends(require_principal)):
    r = await _go(request, "PATCH", lambda s, p: f"/v1/spaces/{s}/projects/{p}",
                  space_id, project_id, with_body=True)
    work_folders.forget(space_id)       # SPEC §98: name and archive follow at the next listing
    return r


@router.get("/spaces/{space_id}/projects/{project_id}/members")
async def app_project_members(space_id: str, project_id: str, request: Request,
                              _p: Principal = Depends(require_principal)):
    return await _go(request, "GET", lambda s, p: f"/v1/spaces/{s}/projects/{p}/members",
                     space_id, project_id)


@router.put("/spaces/{space_id}/projects/{project_id}/members/{user_id}")
async def app_project_member_set(space_id: str, project_id: str, user_id: str, request: Request,
                                 _p: Principal = Depends(require_principal)):
    return await _go(request, "PUT",
                     lambda s, p, u: f"/v1/spaces/{s}/projects/{p}/members/{u}",
                     space_id, project_id, user_id, with_body=True)


@router.delete("/spaces/{space_id}/projects/{project_id}/members/{user_id}")
async def app_project_member_delete(space_id: str, project_id: str, user_id: str,
                                    request: Request, _p: Principal = Depends(require_principal)):
    return await _go(request, "DELETE",
                     lambda s, p, u: f"/v1/spaces/{s}/projects/{p}/members/{u}",
                     space_id, project_id, user_id)


# ── tracker identities: remote login → member (SPEC §68) ────────────────────

@router.get("/spaces/{space_id}/sync/identities")
async def app_sync_identities(space_id: str, request: Request,
                              _p: Principal = Depends(require_principal)):
    return await _go(request, "GET", lambda s: f"/v1/spaces/{s}/sync/identities", space_id)


@router.put("/spaces/{space_id}/sync/identities/{provider}/{login}")
async def app_sync_identity_set(space_id: str, provider: str, login: str, request: Request,
                                _p: Principal = Depends(require_principal)):
    return await _go(request, "PUT", lambda s, pv, lg: f"/v1/spaces/{s}/sync/identities/{pv}/{lg}",
                     space_id, provider, login, with_body=True)


@router.delete("/spaces/{space_id}/sync/identities/{provider}/{login}")
async def app_sync_identity_delete(space_id: str, provider: str, login: str, request: Request,
                                   _p: Principal = Depends(require_principal)):
    return await _go(request, "DELETE", lambda s, pv, lg: f"/v1/spaces/{s}/sync/identities/{pv}/{lg}",
                     space_id, provider, login)


@router.get("/spaces/{space_id}/sync/held")
async def app_sync_held(space_id: str, request: Request, _p: Principal = Depends(require_principal)):
    return await _go(request, "GET", lambda s: f"/v1/spaces/{s}/sync/held", space_id)


@router.post("/spaces/{space_id}/sync/comments/{comment_id}/publish")
async def app_sync_publish(space_id: str, comment_id: str, request: Request,
                           _p: Principal = Depends(require_principal)):
    return await _go(request, "POST", lambda s, c: f"/v1/spaces/{s}/sync/comments/{c}/publish",
                     space_id, comment_id)


# ── the trash of tickets and comments (SPEC §74) ────────────────────────────

@router.get("/spaces/{space_id}/trash")
async def app_trash(space_id: str, request: Request, _p: Principal = Depends(require_principal)):
    project = request.query_params.get("project")
    return await _go(request, "GET", lambda s: f"/v1/spaces/{s}/trash", space_id,
                     params={"project": project} if project else None)


@router.post("/spaces/{space_id}/trash/{item_id}/restore")
async def app_trash_restore(space_id: str, item_id: str, request: Request,
                            _p: Principal = Depends(require_principal)):
    return await _go(request, "POST", lambda s, i: f"/v1/spaces/{s}/trash/{i}/restore", space_id, item_id)


@router.delete("/spaces/{space_id}/trash/{item_id}")
async def app_trash_purge(space_id: str, item_id: str, request: Request,
                          _p: Principal = Depends(require_principal)):
    return await _go(request, "DELETE", lambda s, i: f"/v1/spaces/{s}/trash/{i}", space_id, item_id)


@router.delete("/spaces/{space_id}/trash")
async def app_trash_empty(space_id: str, request: Request, _p: Principal = Depends(require_principal)):
    project = request.query_params.get("project")
    return await _go(request, "DELETE", lambda s: f"/v1/spaces/{s}/trash", space_id,
                     params={"project": project} if project else None)


# ── tickets, «my work», documents and links (SPEC §77: the Lavoro shell) ────
# The same door, as the person, for the work data the apps show: tickets
# (SPEC §58), «my work» (§59.2), decisions and documents (§61.1) and the
# project links (§51.2, §62). The space is in the path; eri-brain-api decides.

_TICKET_FILTERS = ("project", "status", "category", "assignee", "label", "type", "q", "open",
                   "updated_since", "limit", "cursor")


@router.get("/me/work")
async def app_my_work(request: Request, _p: Principal = Depends(require_principal)):
    return await _go(request, "GET", lambda: "/v1/me/work")


@router.get("/spaces/{space_id}/tickets")
async def app_tickets(space_id: str, request: Request, _p: Principal = Depends(require_principal)):
    return await _go(request, "GET", lambda s: f"/v1/spaces/{s}/tickets", space_id,
                     query=_TICKET_FILTERS)


@router.get("/spaces/{space_id}/tickets/feed")
async def app_ticket_feed(space_id: str, request: Request,
                          _p: Principal = Depends(require_principal)):
    # no long-poll through the gateway: the apps refresh, they do not wait
    return await _go(request, "GET", lambda s: f"/v1/spaces/{s}/tickets/feed", space_id,
                     query=("after", "limit", "project", "latest"))


@router.post("/spaces/{space_id}/projects/{project_id}/tickets")
async def app_ticket_create(space_id: str, project_id: str, request: Request,
                            _p: Principal = Depends(require_principal)):
    return await _go(request, "POST", lambda s, p: f"/v1/spaces/{s}/projects/{p}/tickets",
                     space_id, project_id, with_body=True)


@router.get("/spaces/{space_id}/tickets/{ref}")
async def app_ticket(space_id: str, ref: str, request: Request,
                     _p: Principal = Depends(require_principal)):
    return await _go(request, "GET", lambda s, t: f"/v1/spaces/{s}/tickets/{t}", space_id, ref)


@router.patch("/spaces/{space_id}/tickets/{ref}")
async def app_ticket_patch(space_id: str, ref: str, request: Request,
                           _p: Principal = Depends(require_principal)):
    return await _go(request, "PATCH", lambda s, t: f"/v1/spaces/{s}/tickets/{t}", space_id, ref,
                     with_body=True)


@router.delete("/spaces/{space_id}/tickets/{ref}")
async def app_ticket_delete(space_id: str, ref: str, request: Request,
                            _p: Principal = Depends(require_principal)):
    return await _go(request, "DELETE", lambda s, t: f"/v1/spaces/{s}/tickets/{t}", space_id, ref)


@router.post("/spaces/{space_id}/tickets/{ref}/transition")
async def app_ticket_transition(space_id: str, ref: str, request: Request,
                                _p: Principal = Depends(require_principal)):
    return await _go(request, "POST", lambda s, t: f"/v1/spaces/{s}/tickets/{t}/transition",
                     space_id, ref, with_body=True)


@router.post("/spaces/{space_id}/tickets/{ref}/move")
async def app_ticket_move(space_id: str, ref: str, request: Request,
                          _p: Principal = Depends(require_principal)):
    """SPEC §778.3: status and order in one call (the project board). Never starts an agent."""
    return await _go(request, "POST", lambda s, t: f"/v1/spaces/{s}/tickets/{t}/move",
                     space_id, ref, with_body=True)


@router.get("/spaces/{space_id}/projects/{project_id}/board")
async def app_project_board(space_id: str, project_id: str, request: Request,
                            _p: Principal = Depends(require_principal)):
    return await _go(request, "GET", lambda s, p: f"/v1/spaces/{s}/projects/{p}/board",
                     space_id, project_id, query=("since", "assignee", "label", "q"))


@router.get("/spaces/{space_id}/tickets/{ref}/comments")
async def app_ticket_comments(space_id: str, ref: str, request: Request,
                              _p: Principal = Depends(require_principal)):
    return await _go(request, "GET", lambda s, t: f"/v1/spaces/{s}/tickets/{t}/comments",
                     space_id, ref)


@router.post("/spaces/{space_id}/tickets/{ref}/comments")
async def app_ticket_comment(space_id: str, ref: str, request: Request,
                             _p: Principal = Depends(require_principal)):
    return await _go(request, "POST", lambda s, t: f"/v1/spaces/{s}/tickets/{t}/comments",
                     space_id, ref, with_body=True)


@router.patch("/spaces/{space_id}/tickets/{ref}/comments/{comment_id}")
async def app_ticket_comment_patch(space_id: str, ref: str, comment_id: str, request: Request,
                                   _p: Principal = Depends(require_principal)):
    return await _go(request, "PATCH",
                     lambda s, t, c: f"/v1/spaces/{s}/tickets/{t}/comments/{c}",
                     space_id, ref, comment_id, with_body=True)


@router.delete("/spaces/{space_id}/tickets/{ref}/comments/{comment_id}")
async def app_ticket_comment_delete(space_id: str, ref: str, comment_id: str, request: Request,
                                    _p: Principal = Depends(require_principal)):
    return await _go(request, "DELETE",
                     lambda s, t, c: f"/v1/spaces/{s}/tickets/{t}/comments/{c}",
                     space_id, ref, comment_id)


@router.get("/spaces/{space_id}/tickets/{ref}/events")
async def app_ticket_events(space_id: str, ref: str, request: Request,
                            _p: Principal = Depends(require_principal)):
    return await _go(request, "GET", lambda s, t: f"/v1/spaces/{s}/tickets/{t}/events",
                     space_id, ref, query=("after", "limit"))


@router.get("/spaces/{space_id}/projects/{project_id}/workflow")
async def app_workflow(space_id: str, project_id: str, request: Request,
                       _p: Principal = Depends(require_principal)):
    return await _go(request, "GET", lambda s, p: f"/v1/spaces/{s}/projects/{p}/workflow",
                     space_id, project_id)


@router.get("/spaces/{space_id}/projects/{project_id}/goals")
async def app_goals(space_id: str, project_id: str, request: Request,
                    _p: Principal = Depends(require_principal)):
    return await _go(request, "GET", lambda s, p: f"/v1/spaces/{s}/projects/{p}/goals",
                     space_id, project_id)


@router.post("/spaces/{space_id}/projects/{project_id}/goals")
async def app_goal_create(space_id: str, project_id: str, request: Request,
                          _p: Principal = Depends(require_principal)):
    return await _go(request, "POST", lambda s, p: f"/v1/spaces/{s}/projects/{p}/goals",
                     space_id, project_id, with_body=True)


@router.patch("/spaces/{space_id}/projects/{project_id}/goals/{goal_id}")
async def app_goal_patch(space_id: str, project_id: str, goal_id: str, request: Request,
                         _p: Principal = Depends(require_principal)):
    return await _go(request, "PATCH", lambda s, p, g: f"/v1/spaces/{s}/projects/{p}/goals/{g}",
                     space_id, project_id, goal_id, with_body=True)


@router.delete("/spaces/{space_id}/projects/{project_id}/goals/{goal_id}")
async def app_goal_delete(space_id: str, project_id: str, goal_id: str, request: Request,
                          _p: Principal = Depends(require_principal)):
    return await _go(request, "DELETE", lambda s, p, g: f"/v1/spaces/{s}/projects/{p}/goals/{g}",
                     space_id, project_id, goal_id)


@router.get("/spaces/{space_id}/projects/{project_id}/docs")
async def app_docs(space_id: str, project_id: str, request: Request,
                   _p: Principal = Depends(require_principal)):
    return await _go(request, "GET", lambda s, p: f"/v1/spaces/{s}/projects/{p}/docs",
                     space_id, project_id, query=("kind", "status", "q", "limit"))


@router.get("/spaces/{space_id}/projects/{project_id}/docs/{doc_id}")
async def app_doc(space_id: str, project_id: str, doc_id: str, request: Request,
                  _p: Principal = Depends(require_principal)):
    return await _go(request, "GET", lambda s, p, d: f"/v1/spaces/{s}/projects/{p}/docs/{d}",
                     space_id, project_id, doc_id)


@router.get("/spaces/{space_id}/projects/{project_id}/links")
async def app_links(space_id: str, project_id: str, request: Request,
                    _p: Principal = Depends(require_principal)):
    return await _go(request, "GET", lambda s, p: f"/v1/spaces/{s}/projects/{p}/links",
                     space_id, project_id)


@router.post("/spaces/{space_id}/projects/{project_id}/links")
async def app_link_add(space_id: str, project_id: str, request: Request,
                       _p: Principal = Depends(require_principal)):
    return await _go(request, "POST", lambda s, p: f"/v1/spaces/{s}/projects/{p}/links",
                     space_id, project_id, with_body=True)


@router.delete("/spaces/{space_id}/projects/{project_id}/links")
async def app_link_remove(space_id: str, project_id: str, request: Request,
                          _p: Principal = Depends(require_principal)):
    return await _go(request, "DELETE", lambda s, p: f"/v1/spaces/{s}/projects/{p}/links",
                     space_id, project_id, query=("kind", "ref"))


# ── the install setting (server administrators; outside every work space) ───

@router.get("/admin/settings/spaces")
async def app_admin_settings(request: Request, _p: Principal = Depends(require_principal)):
    return await _go(request, "GET", lambda: "/v1/admin/settings/spaces")


@router.patch("/admin/settings/spaces")
async def app_admin_settings_patch(request: Request, _p: Principal = Depends(require_principal)):
    return await _go(request, "PATCH", lambda: "/v1/admin/settings/spaces", with_body=True)


# ── the person's account pages, read-only in the apps (SPEC §188.3) ─────────
# «Accessi alle memorie» and «Collega l'app» are edited on the web; the apps
# show them. As the person, like everything above: eri-brain-api decides.

@router.get("/memory-access")
async def app_memory_access(request: Request, _p: Principal = Depends(require_principal)):
    return await _go(request, "GET", lambda: "/v1/memory-access")


@router.get("/linked-apps")
async def app_linked_apps(request: Request, p: Principal = Depends(require_principal)):
    """The person's phone tokens (`app-<person>-<device>`): names and expiry, never a hash."""
    from . import spaces
    import json as _json
    uid = spaces.person(p)
    res = await _go(request, "GET", lambda u: f"/v1/mcp-tokens/owned/{u}", uid)
    if not isinstance(res, JSONResponse) or res.status_code != 200:
        return res
    try:
        d = _json.loads(bytes(res.body))
    except ValueError:
        return _error(502, "upstream.error", "unreadable token list")
    prefix = f"app-{uid}-"
    rows = [{"id": t.get("id"), "name": t.get("name"), "device": str(t.get("name") or "")[len(prefix):],
             "expires_at": t.get("expires_at")}
            for t in (d.get("tokens") or []) if str(t.get("name") or "").startswith(prefix)]
    return {"user_id": uid, "apps": rows}
