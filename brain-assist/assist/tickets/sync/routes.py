# SPDX-License-Identifier: AGPL-3.0-only
"""A project's tracker, for the space's people (SPEC §68).

  GET  /v1/app/spaces/{sid}/projects/{pid}/tracker            the tracker links, their sync state
  GET  /v1/app/spaces/{sid}/projects/{pid}/tracker/preview    dry run of the import (owners/admins)
  POST /v1/app/spaces/{sid}/projects/{pid}/tracker/import     start syncing (owners/admins)

The caller's space comes from their principal (``X-Brain-Space``) and must be
the one in the path; the project must be one they can read (mem0-api decides,
as them). Preview and import call the tracker with the SPACE's connection, so
only the space's owners and admins may run them. ``?ref=`` picks one tracker
when a project has several.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, Query

from ...auth import Principal, require_principal
from ...errors import ApiError
from ... import spaces
from .. import client as tickets_client
from .. import providers
from ..providers import ProviderError
from . import engine, worker

router = APIRouter()
PREVIEW_AUTHORS = 50


async def _project_trackers(space_id: str, project_id: str, p: Principal, *,
                            manage: bool = False) -> List[Dict[str, Any]]:
    sp = getattr(p, "space", None)
    if sp is None or sp.id != space_id:
        raise ApiError(404, "space.not_found", "space not found")
    if manage and not sp.manager:
        raise ApiError(403, "space.forbidden", "owners and admins run the tracker import")
    d = await tickets_client.call("GET", tickets_client.space_path(space_id, "projects"),
                                  as_user=spaces.person(p), via="app")
    if not any(x.get("id") == project_id for x in d.get("projects") or []):
        raise ApiError(404, "project.not_found", "project not found")
    return [t for t in await engine.trackers()
            if t.get("project_id") == project_id and t.get("space_id") == space_id]


def _pick(trs: List[Dict[str, Any]], ref: Optional[str]) -> Dict[str, Any]:
    if ref:
        from ...code.repo_inventory import repo_key
        trs = [t for t in trs if repo_key(t.get("ref") or "") == repo_key(ref)]
    if not trs:
        raise ApiError(404, "tracker.not_found", "this project has no tracker link")
    if len(trs) > 1:
        raise ApiError(422, "tracker.ambiguous", "several trackers: pass ?ref=")
    return trs[0]


def _view(t: Dict[str, Any]) -> Dict[str, Any]:
    st = t.get("state") or {}
    meta = t.get("meta") or {}
    problem = ""
    try:
        engine.check_tracker(t)
    except engine.SyncError as e:
        problem = e.code
    return {"ref": t.get("ref"), "provider": engine.provider_key(t),
            "connection_id": meta.get("connection_id"),
            "import_closed_days": int(meta.get("import_closed_days") or 30),
            "export": str(meta.get("export") or "ask"), "direction": str(meta.get("direction") or "two_way"),
            "imported": bool(st.get("imported_at")), "imported_at": st.get("imported_at"),
            "last_run_at": st.get("last_run_at"), "paused_reason": st.get("paused_reason") or problem or None,
            "last_error": st.get("last_error")}


@router.get("/v1/app/spaces/{space_id}/projects/{project_id}/tracker")
async def tracker_status(space_id: str, project_id: str, p: Principal = Depends(require_principal)):
    trs = await _project_trackers(space_id, project_id, p)
    return {"project_id": project_id, "sync_enabled": engine.enabled(),
            "providers": list(providers.enabled_keys()), "trackers": [_view(t) for t in trs],
            "can_manage": bool(getattr(p.space, "manager", False))}


@router.get("/v1/app/spaces/{space_id}/projects/{project_id}/tracker/preview")
async def tracker_preview(space_id: str, project_id: str, ref: Optional[str] = Query(default=None),
                          p: Principal = Depends(require_principal)):
    tr = _pick(await _project_trackers(space_id, project_id, p, manage=True), ref)
    try:
        prov, repo, cred = await engine.resolve_async(tr)
    except engine.SyncError as e:
        raise ApiError(409, f"tracker.{e.code}", e.code)
    days = int((tr.get("meta") or {}).get("import_closed_days") or 30)
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    try:
        info = await prov.repo_info(cred, repo)
        opened = await prov.list_issues(cred, repo, "open")
        closed = await prov.list_issues(cred, repo, "closed", engine._iso(cutoff))
    except ProviderError as e:
        raise ApiError(502 if e.code in ("upstream", "unreachable", "bad_answer") else 409,
                       f"tracker.{e.code}", e.code)
    o = [i for i in opened.items if not i.is_pull_request]
    c = [i for i in closed.items if not i.is_pull_request
         and (providers.parse_time(i.closed_at) or cutoff) >= cutoff]
    labels = sorted({lb for i in o + c for lb in i.labels}, key=str.lower)
    authors = sorted({i.author for i in o + c if i.author}, key=str.lower)
    meta = tr.get("meta") or {}
    return {"ref": tr.get("ref"), "repo": repo.key, "open": len(o), "closed_recent": len(c),
            # SPEC §69: what goes out — the UI pre-ticks «Pubblica su GitHub» for private repos only
            "private": info["private"], "can_write": info["push"],
            "export": str(meta.get("export") or "ask"), "direction": str(meta.get("direction") or "two_way"),
            "import_closed_days": days, "truncated": opened.truncated or closed.truncated,
            "labels": labels, "authors": authors[:PREVIEW_AUTHORS], "authors_total": len(authors),
            "already_imported": bool((tr.get("state") or {}).get("imported_at")),
            "sync_enabled": engine.enabled()}


@router.post("/v1/app/spaces/{space_id}/projects/{project_id}/tracker/import", status_code=202)
async def tracker_import(space_id: str, project_id: str, body: Dict[str, Any] = Body(default={}),
                         p: Principal = Depends(require_principal)):
    tr = _pick(await _project_trackers(space_id, project_id, p, manage=True),
               (body or {}).get("ref"))
    if not engine.enabled():
        raise ApiError(409, "tracker.sync_disabled",
                       "tracker sync is off on this server (TICKETS_SYNC_ENABLED)")
    try:
        await engine.resolve_async(tr)
    except engine.SyncError as e:
        raise ApiError(409, f"tracker.{e.code}", e.code)
    await engine.put_state(tr, imported=True, paused_reason=None, last_error=None)
    worker.kick()
    return {"ref": tr.get("ref"), "queued": True}


# ── webhooks, optional (SPEC §70) ────────────────────────────────────────────

def _hooks_on() -> None:
    from . import hooks
    if not hooks.enabled():
        raise ApiError(409, "tracker.webhooks_disabled",
                       "webhooks are off on this server (TICKETS_WEBHOOKS_ENABLED, TICKETS_WEBHOOK_BASE_URL)")


@router.get("/v1/app/spaces/{space_id}/projects/{project_id}/tracker/webhook")
async def webhook_status(space_id: str, project_id: str, ref: Optional[str] = Query(default=None),
                         p: Principal = Depends(require_principal)):
    from . import hooks
    tr = _pick(await _project_trackers(space_id, project_id, p, manage=True), ref)
    return {"ref": tr.get("ref"), "enabled": hooks.enabled(),
            **hooks.public(hooks.for_tracker(project_id, str(tr.get("ref"))))}


@router.post("/v1/app/spaces/{space_id}/projects/{project_id}/tracker/webhook", status_code=201)
async def webhook_create(space_id: str, project_id: str, body: Dict[str, Any] = Body(default={}),
                         p: Principal = Depends(require_principal)):
    """A new hook for the tracker (any previous one is replaced and removed
    from GitHub). Installed through the API when the token may; otherwise the
    answer carries the URL and the secret to paste once — never shown again."""
    from . import hooks
    _hooks_on()
    tr = _pick(await _project_trackers(space_id, project_id, p, manage=True), (body or {}).get("ref"))
    try:
        prov, repo, cred = await engine.resolve_async(tr)
    except engine.SyncError as e:
        raise ApiError(409, f"tracker.{e.code}", e.code)
    if not hasattr(prov, "install_webhook"):
        raise ApiError(409, "tracker.webhooks_unsupported", "this tracker has no webhooks")
    old = hooks.for_tracker(project_id, str(tr.get("ref")))
    if old and old.get("remote_hook_id"):
        try:
            await prov.remove_webhook(cred, repo, old["remote_hook_id"])
        except ProviderError:
            pass                                   # best effort: the old secret is gone anyway
    row = hooks.create(space_id, project_id, str(tr.get("ref")), spaces.person(p))
    url = hooks.url_for(row["hook_id"])
    try:
        remote = await prov.install_webhook(cred, repo, url, row["secret"])
    except ProviderError as e:
        hooks.delete(row["hook_id"])
        raise ApiError(502 if e.code in ("upstream", "unreachable", "bad_answer", "timeout") else 409,
                       f"tracker.{e.code}", e.code)
    hooks.set_remote(row["hook_id"], remote)
    out = {"ref": tr.get("ref"), **hooks.public(hooks.get(row["hook_id"]))}
    if remote is None:
        # GitHub → Settings → Webhooks → Add webhook: this URL, content type JSON, this secret
        out.update(secret=row["secret"], content_type="application/json", events=list(hooks.EVENTS),
                   manual=True)
    return out


@router.delete("/v1/app/spaces/{space_id}/projects/{project_id}/tracker/webhook")
async def webhook_delete(space_id: str, project_id: str, ref: Optional[str] = Query(default=None),
                         p: Principal = Depends(require_principal)):
    from . import hooks
    tr = _pick(await _project_trackers(space_id, project_id, p, manage=True), ref)
    row = hooks.for_tracker(project_id, str(tr.get("ref")))
    if row is None:
        raise ApiError(404, "tracker.webhook_not_found", "no webhook for this tracker")
    removed = False
    if row.get("remote_hook_id"):
        try:
            prov, repo, cred = await engine.resolve_async(tr)
            await prov.remove_webhook(cred, repo, row["remote_hook_id"])
            removed = True
        except (engine.SyncError, ProviderError):
            removed = False
    hooks.delete(row["hook_id"])
    return {"ref": tr.get("ref"), "configured": False, "removed_from_tracker": removed}


@router.post("/v1/app/spaces/{space_id}/projects/{project_id}/tracker/webhook/test")
async def webhook_test(space_id: str, project_id: str, body: Dict[str, Any] = Body(default={}),
                       p: Principal = Depends(require_principal)):
    """Self-test of the public path (proxy route, login bypass, firewall):
    a signed `ping` sent to the hook's public URL, as GitHub would."""
    import httpx
    from ... import http
    from . import hooks
    _hooks_on()
    tr = _pick(await _project_trackers(space_id, project_id, p, manage=True), (body or {}).get("ref"))
    row = hooks.for_tracker(project_id, str(tr.get("ref")))
    if row is None:
        raise ApiError(404, "tracker.webhook_not_found", "no webhook for this tracker")
    payload = b'{"zen":"self-test","hook_id":0}'
    headers = {"Content-Type": "application/json", "X-GitHub-Event": "ping",
               "X-GitHub-Delivery": "self-test", "User-Agent": "GitHub-Hookshot/second-brain-self-test",
               "X-Hub-Signature-256": hooks.sign(hooks.secret_of(row), payload)}
    try:
        r = await http.client().post(hooks.url_for(row["hook_id"]), content=payload, headers=headers,
                                     timeout=10.0, follow_redirects=False)
        status = r.status_code
    except httpx.HTTPError as e:
        return {"reachable": False, "status": None, "error": type(e).__name__}
    hint = {302: "the login proxy intercepted the path: route /hooks/github/ around it",
            401: "the signature was refused", 403: "a firewall rule blocked the request",
            404: "the path does not reach brain-assist"}.get(status)
    return {"reachable": status == 204, "status": status, **({"hint": hint} if hint and status != 204 else {})}
