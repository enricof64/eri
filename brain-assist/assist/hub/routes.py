# SPDX-License-Identifier: AGPL-3.0-only
"""`/v1/hub` (SPEC §42.12): one catalogue of the bundled presets and the
configured hubs, the permissions of an item recomputed locally, and an install
that enables only what the person consented to.

Always the caller's own view, with a person's token (like `/v1/skills`). Hubs
are configured by the operator only (`SKILLS_HUB_URL`, `HUB_EXTRA_URLS`): no
endpoint here takes a hub URL.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from .. import skills as sk
from ..agents import routes as agents_routes
from ..agents import service as svc
from ..agents import studio
from ..auth import Principal, require_principal
from ..errors import ApiError
from ..skills import collection
from ..skills import routes as skills_routes
from . import catalog, discovery, permissions

router = APIRouter(prefix="/v1/hub")

KINDS = ("agent", "skill")
_SHA = re.compile(r"^[0-9a-f]{40}$")


def _kind(kind: Optional[str]) -> None:
    if kind is not None and kind not in KINDS:
        raise ApiError(422, "hub.kind", "kind: agent or skill")


def _badge(hub: str, url: Optional[str]) -> str:
    if hub == catalog.BUNDLED:
        return "bundled"
    return "official" if url and catalog.is_official(url) else "other"


def _installed_agent(owner: str, r: Any, url: str, aid: str) -> Optional[Dict[str, Any]]:
    """The owner's agent installed from this hub item, under the canonical
    source key or the one written before the hub was renamed."""
    keys = [f"hub:{catalog.where_of(r, url)}/{aid}"]
    if r is not None:
        keys.append(f"hub:{r.owner}/{r.repo}/{aid}")
    for k in keys:
        a = svc.store().by_source(owner, k)
        if a is not None:
            return a
    return None


def _item(hub: str, kind: str, iid: str, url: Optional[str], **kw: Any) -> Dict[str, Any]:
    out = {"key": f"{hub}:{kind}:{iid}", "hub": hub, "kind": kind, "id": iid, "name": iid,
           "description": "", "emoji": None, "color": None, "version": None, "licence": None,
           "lang": None, "languages": [], "sha256": None, "installed_id": None,
           "verified": permissions.verified(hub), "badge": _badge(hub, url), "missing_servers": []}
    out.update({k: v for k, v in kw.items() if k in out})
    return out


# ── catalogue ───────────────────────────────────────────────────────────────

@router.get("/catalog")
async def get_catalog(kind: Optional[str] = Query(None), lang: Optional[str] = Query(None),
                      p: Principal = Depends(require_principal)):
    """Every agent and skill the caller can install: the bundled ones, then
    each configured hub's. A hub that cannot be read gets `error`."""
    skills_routes._person(p)
    _kind(kind)
    lang = (lang or "")[:16] or None
    have = agents_routes._servers_of(p)
    items: List[Dict[str, Any]] = []
    builtin_ids = {s.id for s in sk.builtins()}
    packaged = agents_routes._packaged_for(p)
    hubs: List[Dict[str, Any]] = [{"id": catalog.BUNDLED, "name": None, "url": None, "official": True,
                                   "verified": True, "error": None,
                                   "count": len(packaged) + len(builtin_ids)}]
    if kind in (None, "agent"):
        for pr in packaged:
            inst = studio.installed_preset(p.user_id, pr)
            card = studio.preset_card(pr, have, inst, lang)
            items.append(_item(catalog.BUNDLED, "agent", pr["id"], None, name=card["name"],
                               description=card["description"], emoji=card["emoji"], color=card["color"],
                               version=pr.get("version"), lang=card["lang"], languages=card["languages"],
                               sha256=catalog.preset_sha(pr), installed_id=card["installed_id"],
                               missing_servers=card["missing_servers"]))
    if kind in (None, "skill"):
        for s in sk.builtins():
            items.append(_item(catalog.BUNDLED, "skill", s.id, None, name=s.name,
                               description=s.description, sha256=s.sha256, installed_id=s.id))
    mine = {**sk.owned_sources(sk.SHARED), **sk.owned_sources(p.user_id)}
    for hid, url in catalog.hub_urls():
        h: Dict[str, Any] = {"id": hid, "name": None, "url": url, "official": catalog.is_official(url),
                             "verified": False, "error": None, "count": 0}
        hubs.append(h)
        try:
            r, _commit, base, idx = await catalog.index(url, lang)
        except ApiError as e:
            h["error"] = e.code
            continue
        h["name"] = idx.get("name") or None
        h["count"] = len(idx["agents"]) + len(idx["skills"])
        if kind in (None, "agent"):
            for a in idx["agents"]:
                inst = _installed_agent(p.user_id, r, url, a["id"])
                need = [t["slug"] for t in a["requires"]["tool_servers"] if t.get("slug")]
                items.append(_item(hid, "agent", a["id"], url, name=a["name"] or a["id"],
                                   description=a["description"], emoji=a["emoji"] or None,
                                   version=a["version"] or None, licence=a["licence"] or None,
                                   lang=a["lang"], languages=a["languages"], sha256=a["sha256"] or None,
                                   installed_id=inst["id"] if inst else None,
                                   missing_servers=[s for s in need if s not in have]))
        if kind in (None, "skill"):
            for x in idx["skills"]:
                if x["id"] in builtin_ids:
                    continue
                sid = mine.get(skills_routes._hub_source(r, base, x["loc"]))
                items.append(_item(hid, "skill", x["id"], url, name=x["name"] or x["id"],
                                   description=x["description"], version=x["version"] or None,
                                   licence=x["licence"] or None, lang=x["lang"] or None,
                                   languages=x["languages"], sha256=x["sha256"] or None, installed_id=sid))
    return {"hubs": hubs, "items": items,
            "unverified_writes_allowed": permissions.unverified_writes_allowed()}


@router.get("/discover")
async def discover(q: str = Query(..., min_length=2, max_length=200), kind: Optional[str] = Query(None),
                   limit: int = Query(8, ge=1, le=20), p: Principal = Depends(require_principal)):
    """SPEC §852: a keyword search over the cached copy of the hubs' indexes, for the clients that
    suggest Hub items themselves (ERI Code, QuERI). Read-only; installing stays `POST /install`
    (or the approval card of `hub_propose_install`). Third-party text, shortened."""
    skills_routes._person(p)
    _kind(kind)
    if not discovery.enabled_for(p.user_id):
        return {"enabled": False, "items": []}
    data = await discovery.corpus()
    items = [{"hub": h["hub"], "kind": h["kind"], "id": h["id"], "name": discovery.clean(h["name"], 80),
              "description": discovery.clean(h["description"], 300), "tags": [discovery.clean(t, 30) for t in h["tags"]],
              "licence": discovery.clean(h["licence"], 60) or None, "official": h["official"],
              "has_scripts": h["has_scripts"], "files": h["files"]}
             for h in discovery.search(data, q, kind, limit)]
    return {"enabled": True, "items": items, "fetched": data.get("fetched") or None}


# ── one item: what it is and what it may do ─────────────────────────────────

async def _resolve(hub: str, kind: str, iid: str, lang: Optional[str], commit: str,
                   p: Principal) -> Dict[str, Any]:
    """The item read from its own files (at `commit` for a GitHub hub) and
    its permissions computed for THIS caller."""
    _kind(kind)
    have = agents_routes._servers_of(p)
    if hub == catalog.BUNDLED:
        if kind == "agent":
            pr = next((x for x in agents_routes._packaged_for(p) if x["id"] == iid), None)
            if pr is None:
                raise ApiError(404, "hub.item_not_found", "no such item in the hub")
            preset = {k: v for k, v in pr.items() if k != "id"}
            texts, chosen, variants = studio.localize(preset, lang)
            perms = permissions.compute_agent(preset.get("tools"), {}, svc.catalogue(p), have)
            item = _item(hub, kind, iid, None, name=texts.get("name") or iid,
                         description=texts.get("description") or "", emoji=pr.get("emoji"),
                         color=pr.get("color"), version=pr.get("version"), lang=chosen,
                         languages=sorted(variants), sha256=catalog.preset_sha(pr))
            item.update(instructions=texts.get("instructions") or "", starters=texts.get("starters") or [],
                        tools=preset.get("tools"))
            return {"item": item, "preset": preset, "perms": perms, "commit": None,
                    "sha256": item["sha256"], "where": catalog.BUNDLED, "version": pr.get("version"),
                    "url": None, "r": None}
        s = next((x for x in sk.builtins() if x.id == iid), None)
        if s is None:
            raise ApiError(404, "hub.item_not_found", "no such item in the hub")
        item = _item(hub, kind, iid, None, name=s.name, description=s.description, sha256=s.sha256,
                     installed_id=s.id)
        item["body"] = s.body
        return {"item": item, "perms": permissions.compute_skill([]), "commit": None,
                "sha256": s.sha256, "where": catalog.BUNDLED, "version": None, "url": None, "r": None}
    url = catalog.url_of(hub)
    if url is None:
        raise ApiError(404, "hub.not_found", "no such hub")
    commit = (commit or "").strip().lower()
    if commit and not _SHA.match(commit):
        raise ApiError(422, "skills.collection_commit", "commit: the 40-hex commit of the review")
    r, commit, base, idx = await catalog.index(url, lang, commit)
    where = catalog.where_of(r, url)
    if kind == "agent":
        a = next((x for x in idx["agents"] if x["id"] == iid), None)
        if a is None:
            raise ApiError(404, "hub.item_not_found", "no such item in the hub")
        preset = await collection.hub_agent_preset(base, a)
        texts, chosen, _ = studio.localize(preset, lang)
        perms = permissions.compute_agent(preset.get("tools"), a["requires"], svc.catalogue(p), have)
        inst = _installed_agent(p.user_id, r, url, iid)
        item = _item(hub, kind, iid, url, name=str(texts.get("name") or a["name"] or iid)[:80],
                     description=str(texts.get("description") or a["description"])[:300],
                     emoji=a["emoji"] or preset.get("emoji"), color=preset.get("color"),
                     version=a["version"] or None, licence=a["licence"] or None, lang=chosen or a["lang"],
                     languages=a["languages"], sha256=a["sha256"], installed_id=inst["id"] if inst else None)
        item.update(instructions=str(texts.get("instructions") or "")[:20000],
                    starters=list(texts.get("starters") or [])[:10], tools=preset.get("tools"))
        return {"item": item, "preset": preset, "perms": perms, "commit": commit or None,
                "sha256": a["sha256"], "where": where, "version": a["version"] or None, "url": url,
                "r": r, "entry": a}
    h = next((x for x in idx["skills"] if x["id"] == iid), None)
    if h is None:
        raise ApiError(404, "hub.item_not_found", "no such item in the hub")
    if not h["sha256"]:
        raise ApiError(422, "skills.hub_no_sha", "the hub index gives no sha256 for this skill")
    label, keep, skipped = await collection.fetch_selected(url, commit or "", "", {h["id"]: h["sha256"]},
                                                           "hub", lang)
    if not keep:
        reason = skipped[0]["reason"] if skipped else "skills.import_not_found"
        raise ApiError(409 if reason == "skills.import_changed" else 502, reason,
                       "the skill could not be read from the hub")
    it = keep[0]
    item = _item(hub, kind, iid, url, name=it["name"], description=it["description"],
                 version=it.get("version") or h["version"] or None, licence=it.get("licence"),
                 lang=it.get("lang"), languages=it.get("languages") or [], sha256=h["sha256"])
    item["body"] = it["body"]
    return {"item": item, "perms": permissions.compute_skill(it.get("notes")), "commit": commit or None,
            "sha256": h["sha256"], "where": where, "version": item["version"], "url": url, "r": r,
            "base": base, "entry": h, "fetched": it, "label": label}


@router.get("/items/{hub}/{kind}/{iid}/permissions")
async def item_permissions(hub: str, kind: str, iid: str, lang: Optional[str] = Query(None),
                           commit: Optional[str] = Query(None), p: Principal = Depends(require_principal)):
    """What the item is and what it may do, before installing it. `commit`
    pins what was reviewed; send it back with the install."""
    skills_routes._person(p)
    res = await _resolve(hub, kind, iid, (lang or "")[:16] or None, commit or "", p)
    verified = permissions.verified(hub)
    blocked = None
    if not verified and permissions.writes_of(res["perms"], None) \
            and not permissions.unverified_writes_allowed():
        blocked = "hub.unverified_writes"
    return {"item": res["item"], "permissions": res["perms"], "commit": res["commit"],
            "sha256": res["sha256"], "verified": verified, "badge": res["item"]["badge"], "blocked": blocked}


# ── install ─────────────────────────────────────────────────────────────────

class HubItemInstallIn(BaseModel):
    hub: str = Field(max_length=16)
    kind: str = Field(max_length=8)
    id: str = Field(max_length=63)
    sha256: Optional[str] = Field(None, max_length=64)   # what the person reviewed
    commit: Optional[str] = Field(None, max_length=40)   # the review's (GitHub hubs)
    lang: Optional[str] = Field(None, max_length=16)
    owner: Optional[str] = Field(None, max_length=64)
    tools: Optional[List[str]] = Field(None, max_length=200)  # agents: the rows ticked
    confirm_unverified: bool = False
    where: Optional[str] = Field(None, max_length=8)     # skills: chat | code


@router.post("/install", status_code=201)
async def install(req: HubItemInstallIn, p: Principal = Depends(require_principal)):
    """Installs one item for the caller with only the consented tools.
    Unverified items need `confirm_unverified`; their writing tools need an
    administrator's `HUB_ALLOW_UNVERIFIED_WRITES`."""
    skills_routes._person(p)
    _kind(req.kind)
    lang = (req.lang or "")[:16] or None
    bundled = req.hub == catalog.BUNDLED
    if req.kind == "skill":
        return await _install_skill(req, p, lang)
    owner, acc = await agents_routes._owner(req.owner, p)
    if not bundled and not (req.sha256 or "").strip():
        raise ApiError(422, "hub.sha256_required", "sha256: the one of the reviewed item")
    res = await _resolve(req.hub, "agent", req.id.strip(), lang, req.commit or "", p)
    if req.sha256 and req.sha256.strip().lower() != (res["sha256"] or ""):
        raise ApiError(409, "agents.hub_changed", "the agent changed since the review: look again")
    perms = res["perms"]
    final = permissions.consented_tools(perms, req.tools)
    permissions.gate(req.hub, perms, final, req.confirm_unverified)
    iid = res["item"]["id"]
    if bundled:
        key, ref, origin = studio.PRESET_SOURCE + iid, f"bundled/{iid}", iid
        pr = next((x for x in agents_routes._packaged_for(p) if x["id"] == iid), None)
        taken = studio.installed_preset(owner, pr) if pr else svc.store().by_source(owner, key)
    else:
        key, origin = f"hub:{res['where']}/{iid}", f"hub:{iid}"
        ref = f"{res['where']}/{iid}" + (f"@{res['commit']}" if res["commit"] else "")
        taken = _installed_agent(owner, res["r"], res["url"], iid)
    if taken is not None:
        raise ApiError(409, "agents.preset_installed", "this agent is already installed")
    preset = {**res["preset"], "tools": final}
    agent = studio.import_preset(preset, p, owner, source_key=key, origin=origin, lang=req.lang)
    agent = catalog.finish_agent(agent, perms, final, ref, res["version"], res["sha256"], p.user_id)
    missing = [e["tool"] for e in perms["entries"]
               if not e["available"] and e["group"] in ("read", "write")
               and (final is None or e["tool"] in final)]
    return {"agent": svc.public(agent, acc), "consented": final, "permissions": perms,
            "missing_tools": missing, "unmapped_tools": (agent.get("meta") or {}).get("unmapped_tools") or []}


async def _install_skill(req: HubItemInstallIn, p: Principal, lang: Optional[str]) -> Dict[str, Any]:
    skills_routes._check_where(req.where)
    if req.hub == catalog.BUNDLED:
        raise ApiError(409, "skills.already_installed", "built-in skills are already installed")
    sha = (req.sha256 or "").strip().lower()
    if not sha:
        raise ApiError(422, "hub.sha256_required", "sha256: the one of the reviewed item")
    res = await _resolve(req.hub, "skill", req.id.strip(), lang, req.commit or "", p)
    if sha != res["sha256"]:
        raise ApiError(409, "skills.import_changed", "the skill changed since the review: look again")
    permissions.gate(req.hub, res["perms"], [], req.confirm_unverified)
    src = skills_routes._hub_source(res["r"], res["base"], res["entry"]["loc"])
    e = skills_routes.install_hub_skill(p, res["fetched"], res["entry"], res["label"], res["commit"] or "",
                                        src, req.where, res["where"])
    return {"skill": skills_routes._cat_item(e), "hub_id": res["entry"]["id"]}
