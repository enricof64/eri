# SPDX-License-Identifier: MPL-2.0
"""Photos together (roadmap C4): link a contact to a person of the photo service, list the recent photos with them, and bring the
days of photos together into the heatmap.

**Read-only against the photo service**, with the connector's own address and key (the registry the ingest reads, through the same SSRF
guard): the only calls are `GET /api/people`, `GET /api/people/{id}` and `POST /api/search/metadata` (a search, not a write). **Only the
link is stored** (eri-pim: the service's person id inside the person's own account) and, for the heatmap, the *count* of photos a day.
Asset ids are returned to the caller and never stored; no bytes, thumbnail or caption leave the photo service through here.

The answers say nothing about WHY a call failed (no URL, no upstream body, no key): a refusal is a code. Nothing in this module logs
a name, an id or a count.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Set

import httpx
from brain_core.auth.deps import require_actor as any_actor
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict

from . import connector_guard
from . import pim_client as _pim
from .identity import _guard_service, service_config

router = APIRouter()
log = logging.getLogger(__name__)
# httpx logs "HTTP Request: GET <url>" at INFO: here the url holds the id of a person of the photo service. Not in a log.
logging.getLogger("httpx").setLevel(logging.WARNING)

_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
PAGE = 1000
MAX_PAGES = 50                 # 50 000 photos of one person is beyond any family album: refused, never silently cut
MAX_DAYS = 4000                # what eri-pim accepts in one answer
LIST_MAX = 100
TIMEOUT = 30.0


def _fail(status: int, code: str, text: str) -> HTTPException:
    return HTTPException(status, text, headers={"X-Error-Code": code})


def _needs_pim() -> None:
    if not _pim.on("crm"):
        raise _fail(503, "people.pim_required", "photos together need the pim backend (CRM_BACKEND=pim)")


def _config(uid: str) -> Dict[str, str]:
    cfg = dict(service_config(uid, "immich") or {})
    if not (cfg.get("url") and cfg.get("token")):
        try:
            from .identity import registry
            if uid == registry().get("primary"):
                from .services import _with_env
                cfg = {**_with_env("immich", {}), **{k: v for k, v in cfg.items() if v}}
        except Exception:  # noqa: BLE001 - no registry, no fallback
            pass
    url, token = str(cfg.get("url") or "").strip().rstrip("/"), str(cfg.get("token") or "").strip()
    if not url or not token:
        raise _fail(409, "people.photos_not_connected", "the photo service is not connected for this person")
    return {"url": url, "token": token}


def _client(uid: str) -> httpx.AsyncClient:
    return connector_guard.client(uid, timeout=TIMEOUT)


async def _photo_call(uid: str, cfg: Dict[str, str], method: str, path: str, *, params: Optional[dict] = None,
                      json: Optional[dict] = None) -> Any:
    """One call to the photo service. Whatever goes wrong is a code, never the address, the key or what the service said."""
    try:
        async with _client(uid) as c:
            r = await c.request(method, cfg["url"] + path, params=params, json=json,
                                headers={"x-api-key": cfg["token"], "Accept": "application/json"})
    except HTTPException:
        raise
    except httpx.HTTPError:
        raise _fail(502, "people.photos_unreachable", "the photo service did not answer") from None
    if r.status_code == 404:
        raise _fail(404, "people.photo_person_unknown", "the photo service does not know that person")
    if r.status_code != 200:
        raise _fail(502, "people.photos_error", "the photo service refused the request")
    try:
        return r.json()
    except ValueError:
        raise _fail(502, "people.photos_error", "the photo service refused the request") from None


def _check_id(v: Any) -> str:
    if not isinstance(v, str) or not _ID.match(v):
        raise _fail(422, "people.bad_photo_id", "not a valid id of the photo service")
    return v


async def _own_links(act: Any, uid: str, person_id: int) -> List[str]:
    """The ids, in the person's own library, of the photo service's people linked to the contact."""
    d = await _pim.call(act, "GET", f"/v1/pim/people/{int(person_id)}/photo-links", params={"user_id": uid})
    return [l["provider_person_id"] for l in (d or {}).get("links") or []
            if l.get("provider") == "immich" and l.get("provider_account") == uid]


def _taken(a: Dict[str, Any]) -> str:
    return str(a.get("localDateTime") or a.get("fileCreatedAt") or "")[:10]


def _verified(items: List[Dict[str, Any]], wanted: Set[str]) -> List[Dict[str, Any]]:
    """Keep an asset only if the service itself says all the wanted people are in it: a service that ignored the filter would otherwise
    hand us anybody's photos."""
    out = []
    for a in items:
        have = {str(p.get("id")) for p in (a.get("people") or []) if isinstance(p, dict)}
        if wanted <= have and _taken(a):
            out.append(a)
    return out


async def _search(uid: str, cfg: Dict[str, str], wanted: List[str], *, size: int, page: int = 1, order: str = "desc") -> Dict[str, Any]:
    d = await _photo_call(uid, cfg, "POST", "/api/search/metadata",
                          json={"personIds": wanted, "size": size, "page": page, "order": order, "withPeople": True})
    box = (d or {}).get("assets") or {}
    items = [a for a in box.get("items") or [] if isinstance(a, dict)]
    return {"items": items, "more": bool(box.get("nextPage"))}


# ── who in the photo service could this contact be ────────────────────────────────────────

@router.get("/v1/people/photos/candidates")
async def photo_candidates(user_id: str = "", name: str = "", limit: int = 30, act=Depends(any_actor)):
    """The named people of the person's photo service (id and name, nothing else), narrowed by `name`, for the person to pick."""
    uid = _guard_service(act, user_id)
    _needs_pim()
    cfg = _config(uid)
    needle = name.strip().lower()[:80]
    out: List[Dict[str, str]] = []
    for page in range(1, 11):
        d = await _photo_call(uid, cfg, "GET", "/api/people", params={"page": page, "size": 500, "withHidden": "false"})
        for p in (d or {}).get("people") or []:
            n = str(p.get("name") or "").strip()
            if n and (not needle or needle in n.lower()) and _ID.match(str(p.get("id") or "")):
                out.append({"id": str(p["id"]), "name": n[:120]})
        if not (d or {}).get("hasNextPage") or len(out) >= max(1, min(limit, LIST_MAX)):
            break
    return {"user_id": uid, "candidates": out[:max(1, min(limit, LIST_MAX))]}


# ── the link ──────────────────────────────────────────────────────────────────────────────

class LinkReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str = ""
    provider_person_id: str


@router.post("/v1/people/{person_id}/photo-link")
async def photo_link(person_id: int, req: LinkReq, act=Depends(any_actor)):
    """Link a contact to a person of the photo service. The photo service must know that person; eri-pim decides who may link (a
    person, not an agent) and keeps only the link."""
    uid = _guard_service(act, req.user_id)
    _needs_pim()
    pp = _check_id(req.provider_person_id)
    await _photo_call(uid, _config(uid), "GET", f"/api/people/{pp}")
    return await _pim.call(act, "POST", f"/v1/pim/people/{int(person_id)}/photo-links",
                           body={"user_id": uid, "provider": "immich", "provider_account": uid, "provider_person_id": pp})


@router.delete("/v1/people/photo-links/{link_id}")
async def photo_unlink(link_id: int, user_id: str = "", act=Depends(any_actor)):
    uid = _guard_service(act, user_id)
    _needs_pim()
    return await _pim.call(act, "DELETE", f"/v1/pim/photo-links/{int(link_id)}", params={"user_id": uid})


@router.get("/v1/people/{person_id}/photo-links")
async def photo_links(person_id: int, user_id: str = "", act=Depends(any_actor)):
    uid = _guard_service(act, user_id)
    _needs_pim()
    return await _pim.call(act, "GET", f"/v1/pim/people/{int(person_id)}/photo-links", params={"user_id": uid})


# ── the photos ────────────────────────────────────────────────────────────────────────────

@router.get("/v1/people/{person_id}/photos")
async def recent_photos(person_id: int, user_id: str = "", limit: int = 20, with_person: Optional[int] = None,
                        act=Depends(any_actor)):
    """The most recent photos with the contact (and, with `with_person`, with that other contact too): asset ids and dates only.
    A contact linked to several people of the service is searched through the oldest link."""
    uid = _guard_service(act, user_id)
    _needs_pim()
    limit = max(1, min(limit, LIST_MAX))
    mine = await _own_links(act, uid, person_id)
    theirs = await _own_links(act, uid, with_person) if with_person is not None else []
    if not mine or (with_person is not None and not theirs):
        return {"person_id": person_id, "with": with_person, "linked": False, "assets": [], "more": False}
    wanted = [mine[0]] + theirs[:1]
    got = await _search(uid, _config(uid), wanted, size=min(PAGE, limit * 2))
    keep = _verified(got["items"], set(wanted))
    return {"person_id": person_id, "with": with_person, "linked": True,
            "assets": [{"id": str(a.get("id")), "taken_at": _taken(a)} for a in keep[:limit]],
            "more": got["more"] or len(keep) > limit}


class SyncReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str = ""


@router.post("/v1/people/{person_id}/photos/sync")
async def sync_photo_days(person_id: int, req: SyncReq, act=Depends(any_actor)):
    """Count the photos a day with the contact and hand the counts to eri-pim (the heatmap's photo days). Counts only; the whole of
    it is read again each time, so a photo that left the service stops counting. A person with too many photos is refused, not cut."""
    uid = _guard_service(act, req.user_id)
    _needs_pim()
    links = await _own_links(act, uid, person_id)
    if not links:
        raise _fail(409, "people.no_photo_link", "the contact is not linked to a person of the photo service")
    cfg = _config(uid)
    seen: Set[str] = set()                 # an asset in two of the contact's links counts once
    per_day: Dict[str, int] = {}
    for link in links:
        for page in range(1, MAX_PAGES + 1):
            got = await _search(uid, cfg, [link], size=PAGE, page=page)
            for a in _verified(got["items"], {link}):
                if str(a.get("id")) in seen:
                    continue
                seen.add(str(a.get("id")))
                per_day[_taken(a)] = per_day.get(_taken(a), 0) + 1
            if not got["more"] and len(got["items"]) < PAGE:
                break
        else:
            raise _fail(413, "people.photos_too_many", "too many photos to count in one go")
    days = sorted(per_day.items(), reverse=True)[:MAX_DAYS]
    res = await _pim.call(act, "PUT", f"/v1/pim/people/{int(person_id)}/photo-days",
                          body={"user_id": uid, "days": [{"day": d, "n": n} for d, n in days]})
    return {"person_id": person_id, "photos": len(seen), "days": (res or {}).get("days", len(days))}
