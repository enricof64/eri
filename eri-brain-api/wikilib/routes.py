# SPDX-License-Identifier: MPL-2.0
"""REST routes of the wiki: `/v1/wiki/*` for people and `/v1/internal/wiki/*` for brain-assist (SPEC §806).

One handler set, two mounts (the `project_docs.make_router(internal=…)` pattern): the public
mount takes the caller from `any_actor` (token or dashboard identity), the internal mount
from `internal_actor` (service credential + `as_user`). Both answer 404 `wiki.disabled`
until `WIKI_ENABLED=1`; every other refusal is a plain 404 for a page or wiki the caller may
not see (SPEC §806.4).

Contract of a page write (SPEC §806.6): `PUT /v1/wiki/page/{id}` needs `If-Match: <rev>`
(428 without it); a stale rev answers 412 with the current page and writes nothing.
"""
from __future__ import annotations

import functools
import inspect
import os
from typing import Any, Callable, Dict, Mapping, Optional

from fastapi import APIRouter, Body, Depends, Header, Query, Request, Response
from fastapi.responses import JSONResponse

from .service import WikiError, WikiService

_TRUE = ("1", "true", "yes", "on")


def wiki_enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    """`WIKI_ENABLED` is on. Default off; anything unrecognised is off (the same rule as SPACES_ENABLED)."""
    e = os.environ if env is None else env
    raw = str(e.get("WIKI_ENABLED", "") or "").strip()
    if not raw and env is None:
        saved = _saved_toggle()          # the Modules setting stands in for an unset switch (SPEC 0841)
        if saved is not None:
            return saved
    return raw.lower() in _TRUE


_SAVED = {"at": 0.0, "v": None}


def _saved_toggle() -> Optional[bool]:
    """The saved `modules.wiki` toggle, read at most every 5 s (this runs on every wiki request). None = not set."""
    import time
    now = time.monotonic()
    if now - _SAVED["at"] > 5.0:
        _SAVED["at"] = now
        try:
            import instance_settings
            values, _pins = instance_settings.stored_and_pins()
            mods = values.get("modules")
            on = mods.get("wiki") if isinstance(mods, dict) else None
            _SAVED["v"] = on if isinstance(on, bool) else None
        except Exception:  # noqa: BLE001 - the settings store never decides whether the wiki answers
            _SAVED["v"] = None
    return _SAVED["v"]


def _err(e: WikiError) -> JSONResponse:
    return JSONResponse({"error": {"code": e.code, "message": e.message}, **e.extra}, status_code=e.status)


def make_router(*, get_service: Callable[[], WikiService], any_actor, enabled: Callable[[], bool] = wiki_enabled,
                internal: bool = False, extra: Optional[Callable[..., None]] = None,
                get_share: Optional[Callable[[], Any]] = None) -> APIRouter:
    router = APIRouter()
    from . import transfer as _transfer
    extra = extra or _transfer.add_routes
    B = "/v1/internal/wiki" if internal else "/v1/wiki"

    def guarded(fn):
        if inspect.iscoroutinefunction(fn):                       # the body-reading routes (import, upload) are async
            @functools.wraps(fn)
            async def awrap(*a, **kw):
                try:
                    if not enabled():
                        raise WikiError(404, "wiki.disabled", "the wiki is not enabled on this server")
                    return await fn(*a, **kw)
                except WikiError as e:
                    return _err(e)
            return awrap

        @functools.wraps(fn)
        def wrap(*a, **kw):
            try:
                if not enabled():
                    raise WikiError(404, "wiki.disabled", "the wiki is not enabled on this server")
                return fn(*a, **kw)
            except WikiError as e:
                return _err(e)
        return wrap

    def svc() -> WikiService:
        return get_service()

    def source_of(header: str) -> str:
        """Who is writing. The public mount is a person ("app"). The internal mount defaults to **"assistant"** (the secret guard
        applies, SEC V6-H2): only brain-assist's pass-through for the apps, which forwards a person's own edit and never lets the
        client set headers, says `X-Wiki-Source: app`."""
        return "app" if (not internal or str(header or "").strip().lower() == "app") else "assistant"

    def page_resp(page: Dict[str, Any], status: int = 200) -> JSONResponse:
        return JSONResponse(page, status_code=status, headers={"ETag": page.get("etag", "")})

    @router.get(f"{B}/status")
    @guarded
    def status(act=Depends(any_actor)):
        uid = getattr(act, "user_id", "")
        return {"enabled": True, "personal_space": f"personal:{uid}",
                "spaces": svc().access.spaces_of(act),
                "templates": sorted(["note", "runbook", "meeting", "decision", "daily"])}

    # -- wikis ------------------------------------------------------------------
    @router.get(f"{B}/wikis")
    @guarded
    def wikis(act=Depends(any_actor)):
        return {"wikis": svc().list_wikis(act)}

    @router.post(f"{B}/wikis", status_code=201)
    @guarded
    def create_wiki(d: Dict[str, Any] = Body(...), act=Depends(any_actor)):
        return svc().create_wiki(act, str(d.get("space") or ""), str(d.get("slug") or ""), d.get("title"),
                                 str(d.get("kind") or "custom"), str(d.get("icon") or ""), d.get("project_id"),
                                 str(d.get("graph") or "auto"))

    @router.get(B + "/wikis/{space}/{slug}")
    @guarded
    def get_wiki(space: str, slug: str, act=Depends(any_actor)):
        return svc().get_wiki(act, space, slug)

    @router.patch(B + "/wikis/{space}/{slug}")
    @guarded
    def patch_wiki(space: str, slug: str, d: Dict[str, Any] = Body(...), act=Depends(any_actor)):
        return svc().update_wiki(act, space, slug, d)

    @router.get(B + "/wikis/{space}/{slug}/tree")
    @guarded
    def tree(space: str, slug: str, act=Depends(any_actor)):
        return {"tree": svc().tree(act, space, slug)}

    @router.get(B + "/wikis/{space}/{slug}/templates")
    @guarded
    def templates(space: str, slug: str, act=Depends(any_actor)):
        return {"templates": svc().list_templates(act, space, slug)}

    @router.put(B + "/wikis/{space}/{slug}/templates/{name}")
    @guarded
    def put_template(space: str, slug: str, name: str, d: Dict[str, Any] = Body(...), act=Depends(any_actor),
                     x_wiki_source: str = Header("")):
        return svc().save_template(act, space, slug, name, str(d.get("text") or ""), source=source_of(x_wiki_source))

    @router.post(B + "/wikis/{space}/{slug}/daily")
    @guarded
    def daily(space: str, slug: str, date: str = Query(""), act=Depends(any_actor)):
        return svc().daily_page(act, space, slug, date)

    @router.get(B + "/wikis/{space}/{slug}/trash")
    @guarded
    def trash(space: str, slug: str, act=Depends(any_actor)):
        return {"pages": svc().trash(act, space, slug)}

    @router.post(B + "/wikis/{space}/{slug}/scan")
    @guarded
    def scan(space: str, slug: str, force: bool = Query(False), act=Depends(any_actor)):
        return svc().scan(act, space, slug, force=force)

    @router.get(B + "/wikis/{space}/{slug}/views")
    @guarded
    def views(space: str, slug: str, act=Depends(any_actor)):
        return {"views": svc().list_views(act, space, slug)}

    @router.put(B + "/wikis/{space}/{slug}/views/{name}")
    @guarded
    def put_view(space: str, slug: str, name: str, d: Dict[str, Any] = Body(...), act=Depends(any_actor)):
        return svc().save_view(act, space, slug, name, d)

    @router.get(B + "/wikis/{space}/{slug}/views/{name}/run")
    @guarded
    def run_view(space: str, slug: str, name: str, act=Depends(any_actor)):
        return svc().run_view(act, space, slug, name)

    # -- pages ------------------------------------------------------------------
    @router.get(f"{B}/pages")
    @guarded
    def pages(space: Optional[str] = Query(None), wiki: Optional[str] = Query(None),
              project: Optional[str] = Query(None), act=Depends(any_actor)):
        return {"pages": svc().list_pages(act, space, wiki, project)}

    @router.post(f"{B}/pages", status_code=201)
    @guarded
    def create_page(d: Dict[str, Any] = Body(...), act=Depends(any_actor), x_wiki_source: str = Header("")):
        return page_resp(svc().create_page(act, d, source=source_of(x_wiki_source)), 201)

    @router.get(B + "/page/{pid}")
    @guarded
    def get_page(pid: str, act=Depends(any_actor), if_none_match: str = Header("")):
        p = svc().get_page(act, pid)
        if if_none_match and if_none_match.strip() == p["etag"]:
            return Response(status_code=304, headers={"ETag": p["etag"]})
        return page_resp(p)

    @router.put(B + "/page/{pid}")
    @guarded
    def put_page(pid: str, d: Dict[str, Any] = Body(...), act=Depends(any_actor), if_match: str = Header(""),
                 x_wiki_source: str = Header("")):
        if not if_match.strip():
            raise WikiError(428, "wiki.precondition_required", "send If-Match: <rev> (the rev you read)")
        return page_resp(svc().update_page(act, pid, d, if_match, source=source_of(x_wiki_source)))

    @router.post(B + "/page/{pid}/edit")
    @guarded
    def edit_page(pid: str, d: Dict[str, Any] = Body(...), act=Depends(any_actor)):
        return page_resp(svc().edit_page(act, pid, d, source="assistant" if internal else "app"))

    @router.post(B + "/page/{pid}/move")
    @guarded
    def move_page(pid: str, d: Dict[str, Any] = Body(...), act=Depends(any_actor)):
        return page_resp(svc().move_page(act, pid, parent=d.get("parent") or None, wiki=d.get("wiki") or None,
                                         root=bool(d.get("root"))))

    @router.post(B + "/page/{pid}/duplicate", status_code=201)
    @guarded
    def duplicate_page(pid: str, d: Dict[str, Any] = Body(default={}), act=Depends(any_actor),
                       x_wiki_source: str = Header("")):
        return page_resp(svc().duplicate_page(act, pid, str((d or {}).get("title") or ""), source=source_of(x_wiki_source)), 201)

    @router.delete(B + "/page/{pid}", status_code=204)
    @guarded
    def delete_page(pid: str, act=Depends(any_actor)):
        svc().delete_page(act, pid)
        return Response(status_code=204)

    @router.post(B + "/page/{pid}/restore")
    @guarded
    def restore_page(pid: str, act=Depends(any_actor)):
        return page_resp(svc().restore_page(act, pid))

    @router.delete(B + "/page/{pid}/purge", status_code=204)
    @guarded
    def purge_page(pid: str, act=Depends(any_actor)):
        svc().purge_page(act, pid)
        return Response(status_code=204)

    @router.get(B + "/page/{pid}/versions")
    @guarded
    def versions(pid: str, act=Depends(any_actor)):
        return {"versions": svc().versions(act, pid)}

    @router.get(B + "/page/{pid}/versions/{vid}")
    @guarded
    def version(pid: str, vid: int, act=Depends(any_actor)):
        return svc().version(act, pid, vid)

    @router.post(B + "/page/{pid}/versions/{vid}/restore")
    @guarded
    def restore_version(pid: str, vid: int, act=Depends(any_actor)):
        return page_resp(svc().restore_version(act, pid, vid))

    @router.get(B + "/page/{pid}/diff")
    @guarded
    def diff(pid: str, a: int = Query(..., alias="from"), b: Optional[int] = Query(None, alias="to"),
             act=Depends(any_actor)):
        return svc().diff(act, pid, a, b)

    @router.get(B + "/page/{pid}/backlinks")
    @guarded
    def backlinks(pid: str, act=Depends(any_actor)):
        return {"backlinks": svc().backlinks(act, pid)}

    @router.get(B + "/page/{pid}/outgoing")
    @guarded
    def outgoing(pid: str, act=Depends(any_actor)):
        return {"links": svc().outgoing(act, pid)}

    @router.get(B + "/page/{pid}/mentions")
    @guarded
    def mentions(pid: str, semantic: bool = Query(False), act=Depends(any_actor)):
        return {"mentions": svc().unlinked_mentions(act, pid, semantic=semantic)}

    @router.post(B + "/page/{pid}/link-mention")
    @guarded
    def link_mention(pid: str, d: Dict[str, Any] = Body(...), act=Depends(any_actor)):
        """`pid` is the page that mentions; body: `target` (page id) and `text` (the mention)."""
        return page_resp(svc().link_mention(act, pid, str(d.get("target") or ""), str(d.get("text") or "")))

    @router.get(B + "/page/{pid}/render")
    @guarded
    def render(pid: str, act=Depends(any_actor)):
        return svc().render(act, pid)

    @router.get(B + "/page/{pid}/daily")
    @guarded
    def daily_view(pid: str, act=Depends(any_actor)):
        return {"blocks": svc().daily_view(act, pid)}

    @router.post(B + "/wikis/{space}/{slug}/mirror")
    @guarded
    def mirror_(space: str, slug: str, dry_run: bool = Query(True), act=Depends(any_actor)):
        """Opt-in two-way mirror with a folder (WIKI_MIRROR_DIR); dry run unless told otherwise (SPEC §806.10)."""
        from . import mirror as _m
        s = svc()
        with s.lock:                                  # the same lock as every wiki write: no sync in the middle of an edit
            w = s._wiki(act, space, slug, write=True)
            report = _m.mirror(s.vault, space, slug, os.getenv("WIKI_MIRROR_DIR", ""), dry_run=dry_run)
            if not dry_run:
                report["scan"] = s._scan(w, force=False)    # what the folder brought in reaches the index now, not at the next tick
        return report

    # -- search, views, project hub ----------------------------------------------
    @router.get(f"{B}/search")
    @guarded
    def search(q: str = Query("", max_length=300), space: Optional[str] = Query(None),
               wiki: Optional[str] = Query(None), project: Optional[str] = Query(None),
               limit: int = Query(30, ge=1, le=100), act=Depends(any_actor)):
        return {"hits": svc().search(act, q, space=space, wiki=wiki, project=project, limit=limit)}

    @router.get(f"{B}/query")
    @guarded
    def query(request: Request, space: Optional[str] = Query(None), wiki: Optional[str] = Query(None),
              sort: str = Query("title"), desc: bool = Query(False), columns: str = Query(""),
              act=Depends(any_actor)):
        flt = {k[2:]: v for k, v in request.query_params.items() if k.startswith("f.")}
        cols = [c for c in columns.split(",") if c] or None
        return svc().query(act, space=space, wiki=wiki, filters=flt, sort=sort, desc=desc, columns=cols)

    @router.get(B + "/projects/{project_id}/summary")
    @guarded
    def project_summary(project_id: str, act=Depends(any_actor)):
        """«Wiki · N» of a project page: counts only what the caller may read (SPEC §809.3)."""
        return {"project_id": project_id, "pages": svc().count_for_project(act, project_id)}

    if extra:
        extra(router, guarded, B, svc, any_actor)
    if get_share is not None:                                     # sharing a Files-backed wiki (SPEC 1001, W3)
        from . import share as _share
        _share.add_routes(router, guarded, B, get_share, any_actor)
    return router
