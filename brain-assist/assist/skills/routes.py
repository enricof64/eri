"""`/v1/skills` (SPEC §42): each person's skills; administrators manage the
install-wide ones and the built-ins' defaults. Always the caller's own view:
nobody reads or changes another person's skills or choices."""
from __future__ import annotations

import os
import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from .. import authz
from ..auth import Principal, require_principal
from ..errors import ApiError
from . import collection as collection_mod
from . import importer
from . import (DESC_CHARS, MODES, NAME_CHARS, SCOPES, SHARED, TARGET_BOTH, TARGET_CHAT, TARGET_CODE,
               TARGETS, Entry, builtins, catalog, count_owned, create, default_scope, delete, entries,
               find, limits, owned_sources, resolve, set_default, set_default_scope, set_hub, set_state,
               update, view)

router = APIRouter(prefix="/v1/skills")


def _person(p: Principal) -> None:
    if p.unrestricted or p.speaker:
        raise ApiError(403, "skills.person_only", "skills belong to a person's own token")


def _check_mode(mode: Optional[str]) -> None:
    if mode is not None and mode not in MODES:
        raise ApiError(422, "skills.mode", f"mode must be one of {', '.join(MODES)}")


def _check_scope(scope: Optional[str]) -> None:
    if scope is not None and scope not in SCOPES:
        raise ApiError(422, "skills.scope", f"scope must be one of {', '.join(SCOPES)}")


def _check_target(target: Optional[str]) -> None:
    if target is not None and target not in TARGETS:
        raise ApiError(422, "skills.target", f"target must be one of {', '.join(TARGETS)}")


def _check_where(where: Optional[str]) -> None:
    if where is not None and where not in (TARGET_CHAT, TARGET_CODE):
        raise ApiError(422, "skills.where", "where must be chat or code")


def _switch(e: Entry, where: str, on: bool) -> Dict[str, Any]:
    """§42.11: turn a skill on or off for ONE side (ERI chat or ERI Code),
    leaving the other side as it is. Returns the `set_state` arguments."""
    other = TARGET_CODE if where == TARGET_CHAT else TARGET_CHAT
    other_on = e.enabled and e.reaches(other)
    if on:
        enabled, target = True, (TARGET_BOTH if other_on else where)
    elif other_on:
        enabled, target = True, other
    else:
        enabled, target = False, e.target
    return {"enabled": enabled, "target": None if target == e.skill.target else target}


class SettingsIn(BaseModel):
    default_scope: str


@router.put("/settings")
async def put_settings(req: SettingsIn, p: Principal = Depends(require_principal)):
    """SPEC §53: the scope the caller's NEW skills get (`skills_default_scope`)."""
    _person(p)
    _check_scope(req.default_scope)
    set_default_scope(p.user_id, req.default_scope)
    return {"default_scope": default_scope(p.user_id)}


def _check_text(name: Optional[str], description: Optional[str], body: Optional[str],
                mode: Optional[str], creating: bool) -> None:
    lim = limits()
    if creating or name is not None:
        if not (name or "").strip() or len(name or "") > NAME_CHARS:
            raise ApiError(422, "skills.name", f"name: 1-{NAME_CHARS} characters")
    if description is not None and len(description) > DESC_CHARS:
        raise ApiError(422, "skills.description", f"description: at most {DESC_CHARS} characters")
    if creating or body is not None:
        if not (body or "").strip() or len(body or "") > lim["body"]:
            raise ApiError(422, "skills.body", f"body: 1-{lim['body']} characters")
    _check_mode(mode)


def _always_fits(body: str, mode: Optional[str]) -> None:
    if mode == "always" and len(body or "") > limits()["always"]:
        raise ApiError(422, "skills.too_long_for_always",
                       f"an always-on skill is at most {limits()['always']} characters; "
                       "use on_request")


async def _listing(p: Principal) -> Dict[str, Any]:
    admin = await authz.is_admin(p)
    es = entries(p.user_id)
    chat = [e for e in es if e.reaches(TARGET_CHAT)]     # `in_prompt`: ERI's chat prompt (§42.11)
    always, asked = resolve(p.user_id, chat)
    where = {e.skill.id: "always" for e in always}
    where.update({e.skill.id: "on_request" for e in asked})
    where.update({e.skill.id: "catalog" for e in catalog(p.user_id, chat)})
    out = []
    for e in es:
        v = view(e, p.user_id, admin)
        v["in_prompt"] = where.get(e.skill.id)          # null = off
        out.append(v)
    return {"skills": out, "can_manage": admin, "limits": {**limits(), "collection": collection_mod.max_skills(),
                                                           "per_person": collection_mod.max_per_person()},
            "modes": list(MODES), "scopes": list(SCOPES), "targets": list(TARGETS),
            "default_scope": default_scope(p.user_id)}


@router.get("")
async def list_skills(p: Principal = Depends(require_principal)):
    _person(p)
    return await _listing(p)


# ── the catalog: installed skills + the install's hub (SPEC §42.11) ─────────

HUB_TTL = 600.0                   # the hub index is read at most every ten minutes
_HUB_CACHE: Dict[Any, Any] = {}


def hub_url() -> str:
    return (os.getenv("SKILLS_HUB_URL") or "").strip()


async def _hub(lang: Optional[str]):
    """(repo, commit, base, index) of `SKILLS_HUB_URL`, cached per language."""
    url = hub_url()
    key = (url, lang or "")
    hit = _HUB_CACHE.get(key)
    if hit and time.monotonic() - hit[0] < HUB_TTL:
        return hit[1]
    got = await collection_mod._hub_from(url, "", lang)
    if len(_HUB_CACHE) > 16:
        _HUB_CACHE.clear()
    _HUB_CACHE[key] = (time.monotonic(), got)
    return got


def _hub_source(r, base: str, loc: str) -> str:
    """Where an installed hub skill says it came from (as `_hub_selected`
    stores it: at the branch, not the commit)."""
    from urllib.parse import urljoin
    if loc.lower().startswith("https://"):
        return loc
    if r is None:
        return urljoin(base, loc)
    return urljoin(collection_mod._raw(r, r.ref, r.path, collection_mod.HUB_INDEX), loc)


def _cat_item(e: Entry) -> Dict[str, Any]:
    s = e.skill
    return {"id": s.id, "hub_id": None, "name": s.name, "description": s.description,
            "origin": s.origin, "installed": True, "enabled": e.enabled, "mode": e.mode,
            "target": e.target, "chars": s.chars, "collection": s.collection or None}


@router.get("/catalog")
async def get_catalog(target: Optional[str] = Query(None), lang: Optional[str] = Query(None),
                      p: Principal = Depends(require_principal)):
    """Every skill the caller can turn on: the installed ones and those of
    the install's hub (`SKILLS_HUB_URL`) not installed yet. `target`
    (`chat` | `code`): only the skills that reach that side."""
    _person(p)
    _check_where(target)
    lang = (lang or "")[:16] or None
    es = entries(p.user_id)
    items = [_cat_item(e) for e in es]
    by_src = {e.skill.source_url: it for e, it in zip(es, items) if e.skill.source_url}
    hub: Dict[str, Any] = {"configured": bool(hub_url()), "name": None, "error": None, "count": 0}
    if hub_url():
        try:
            r, _commit, base, idx = await _hub(lang)
            hub["name"] = idx.get("name") or None
            hub["count"] = len(idx["skills"])
            have = {s.id for s in builtins()}
            for h in idx["skills"]:
                src = _hub_source(r, base, h["loc"])
                if src in by_src:
                    by_src[src]["hub_id"] = h["id"]
                    continue
                if h["id"] in have:
                    continue
                items.append({"id": None, "hub_id": h["id"], "name": h["name"] or h["id"],
                              "description": h["description"], "origin": "hub", "installed": False,
                              "enabled": False, "mode": h["mode"], "target": h["target"],
                              "chars": None, "collection": None})
        except ApiError as e:
            hub["error"] = e.code
    if target:
        items = [it for it in items if it["target"] in (target, TARGET_BOTH)]
    return {"skills": items, "hub": hub, "targets": list(TARGETS)}


class CatalogInstallIn(BaseModel):
    hub_id: str
    where: Optional[str] = None   # chat | code: the side it is turned on for (default: its target)
    lang: Optional[str] = None


@router.post("/catalog/install", status_code=201)
async def catalog_install(req: CatalogInstallIn, p: Principal = Depends(require_principal)):
    """One tap: install a hub skill for the caller (their own copy, the text
    checked against the hub index's sha256) and turn it on."""
    _person(p)
    _check_where(req.where)
    if not hub_url():
        raise ApiError(404, "skills.no_hub", "no skills hub configured (SKILLS_HUB_URL)")
    lang = (req.lang or "")[:16] or None
    r, commit, base, idx = await _hub(lang)
    h = next((x for x in idx["skills"] if x["id"] == req.hub_id), None)
    if h is None:
        raise ApiError(404, "skills.not_found", "no such skill in the hub")
    src = _hub_source(r, base, h["loc"])
    it, label = None, ""
    if not _installed(p, src):
        if not h["sha256"]:
            raise ApiError(422, "skills.hub_no_sha", "the hub index gives no sha256 for this skill")
        label, keep, skipped = await collection_mod.fetch_selected(
            hub_url(), commit or "", "", {h["id"]: h["sha256"]}, "hub", lang)
        if not keep:
            reason = skipped[0]["reason"] if skipped else "skills.import_not_found"
            raise ApiError(409 if reason == "skills.import_changed" else 502, reason,
                           "the skill could not be installed from the hub")
        it = keep[0]
    from ..hub.catalog import where_of
    e = install_hub_skill(p, it, h, label, commit or "", src, req.where, where_of(r, hub_url()))
    return {**_cat_item(e), "hub_id": h["id"]}


def _installed(p: Principal, src: str) -> Optional[str]:
    return owned_sources(p.user_id).get(src) or owned_sources(SHARED).get(src)


def install_hub_skill(p: Principal, it: Optional[Dict[str, Any]], h: Dict[str, Any], label: str,
                      commit: str, src: str, where: Optional[str], ref_where: str) -> Entry:
    """The caller's own copy of a hub skill already fetched and checked
    (`it`, from `fetch_selected`), turned on for `where`; an installed one
    (same source) is only turned on. Records where it came from and its
    base (SPEC §42.12). Shared by the one-tap catalog and `/v1/hub/install`."""
    sid = _installed(p, src)
    if sid is None:
        if it is None:
            raise ApiError(409, "skills.import_changed", "the skill could not be installed from the hub")
        if count_owned(p.user_id) + 1 > collection_mod.max_per_person():
            raise ApiError(422, "skills.too_many",
                           f"at most {collection_mod.max_per_person()} skills each: delete some first")
        mode = it.get("suggested_mode") if it.get("suggested_mode") in ("always", "on_request") else "on_request"
        if mode == "always" and it["chars"] > limits()["always"]:
            mode = "on_request"
        s = create(p.user_id, it["name"], it["description"], it["body"], mode, p.user_id,
                   source_url=it["source_url"], licence=it["licence"] or "",
                   version=it["version"] or (commit or "")[:12], collection=label,
                   target=it.get("target") or h["target"])
        set_hub(s.id, f"{ref_where}/{h['id']}" + (f"@{commit}" if commit else ""),
                it["version"] or h.get("version") or None, s.sha256, it["body"])
        sid = s.id
    e = next(x for x in entries(p.user_id) if x.skill.id == sid)
    set_state(p.user_id, sid, **(_switch(e, where, True) if where else {"enabled": True}))
    return next(x for x in entries(p.user_id) if x.skill.id == sid)


@router.get("/{sid}")
async def get_skill(sid: str, p: Principal = Depends(require_principal)):
    _person(p)
    e = next((x for x in entries(p.user_id) if x.skill.id == sid), None)
    if e is None:
        raise ApiError(404, "skills.not_found", "no such skill")
    return view(e, p.user_id, await authz.is_admin(p), body=True)


class SkillIn(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    body: Optional[str] = None
    mode: Optional[str] = None
    shared: bool = False          # install-wide (administrators only)
    default_on: Optional[bool] = None   # install-wide only: does it start on for everyone?
    target: Optional[str] = None  # chat | code | both (§42.11; default both)


@router.post("", status_code=201)
async def create_skill(req: SkillIn, p: Principal = Depends(require_principal)):
    _person(p)
    mode = req.mode or "on_request"
    _check_text(req.name, req.description, req.body, mode, creating=True)
    _check_target(req.target)
    _always_fits(req.body or "", mode)
    admin = await authz.is_admin(p)
    if req.shared and not admin:
        raise ApiError(403, "skills.admin_only", "only an administrator adds install-wide skills")
    owner = SHARED if req.shared else p.user_id
    s = create(owner, (req.name or "").strip(), (req.description or "").strip(), req.body or "",
               mode, p.user_id, target=req.target or TARGET_BOTH)
    if req.shared:
        set_default(s.id, p.user_id, default_on=bool(req.default_on))
    e = next(x for x in entries(p.user_id) if x.skill.id == s.id)
    return view(e, p.user_id, admin, body=True)


def _editable(sid: str, p: Principal, admin: bool):
    s = find(p.user_id, sid)
    if s is None:
        raise ApiError(404, "skills.not_found", "no such skill")
    if s.builtin:
        raise ApiError(403, "skills.builtin", "a built-in skill cannot be changed; turn it off instead")
    if s.owner == SHARED and not admin:
        raise ApiError(403, "skills.admin_only", "only an administrator changes install-wide skills")
    return s


@router.patch("/{sid}")
async def edit_skill(sid: str, req: SkillIn, p: Principal = Depends(require_principal)):
    _person(p)
    admin = await authz.is_admin(p)
    s = _editable(sid, p, admin)
    _check_text(req.name, req.description, req.body, req.mode, creating=False)
    _check_target(req.target)
    body = req.body if req.body is not None else s.body
    _always_fits(body, req.mode or s.mode)
    update(sid, {"name": req.name.strip() if req.name is not None else None,
                 "description": req.description.strip() if req.description is not None else None,
                 "body": req.body, "mode": req.mode, "target": req.target})
    e = next(x for x in entries(p.user_id) if x.skill.id == sid)
    return view(e, p.user_id, admin, body=True)


@router.delete("/{sid}", status_code=204)
async def delete_skill(sid: str, p: Principal = Depends(require_principal)):
    _person(p)
    _editable(sid, p, await authz.is_admin(p))
    delete(sid)


class StateIn(BaseModel):
    enabled: Optional[bool] = None
    mode: Optional[str] = None
    scope: Optional[str] = None   # SPEC §53: personal | work | everywhere
    target: Optional[str] = None  # §42.11: chat | code | both
    where: Optional[str] = None   # §42.11: with `enabled`, on/off for this side only (chat | code)
    reset: bool = False           # back to the defaults


@router.put("/{sid}/state")
async def put_state(sid: str, req: StateIn, p: Principal = Depends(require_principal)):
    """The caller's own choice for a skill they can see: on/off, mode."""
    _person(p)
    s = find(p.user_id, sid)
    if s is None:
        raise ApiError(404, "skills.not_found", "no such skill")
    _check_mode(req.mode)
    _check_scope(req.scope)
    _check_target(req.target)
    _check_where(req.where)
    _always_fits(s.body, req.mode)
    if req.reset:
        set_state(p.user_id, sid, enabled=None, mode=None, scope=None, target=None)
    else:
        sw: Dict[str, Any] = {}
        if req.where and req.enabled is not None:
            sw = _switch(next(x for x in entries(p.user_id) if x.skill.id == sid), req.where, req.enabled)
        elif req.target is not None:
            sw = {"target": None if req.target == s.target else req.target}
        set_state(p.user_id, sid,
                  enabled=sw.get("enabled", req.enabled if req.enabled is not None else ...),
                  mode=req.mode if req.mode is not None else ...,
                  scope=req.scope if req.scope is not None else ...,
                  target=sw.get("target", ...))
    e = next(x for x in entries(p.user_id) if x.skill.id == sid)
    return view(e, p.user_id, await authz.is_admin(p))


class DefaultIn(BaseModel):
    default_on: Optional[bool] = None
    mode: Optional[str] = None


@router.put("/{sid}/default")
async def put_default(sid: str, req: DefaultIn, p: Principal = Depends(require_principal)):
    """Administrators: does a built-in or install-wide skill start on for
    everyone, and in which mode. A person's own choice still wins."""
    _person(p)
    if not await authz.is_admin(p):
        raise ApiError(403, "skills.admin_only", "only an administrator sets install-wide defaults")
    s = find(p.user_id, sid)
    if s is None or not (s.builtin or s.owner == SHARED):
        raise ApiError(404, "skills.not_found", "no such install-wide skill")
    _check_mode(req.mode)
    _always_fits(s.body, req.mode)
    set_default(sid, p.user_id,
                default_on=req.default_on if req.default_on is not None else ...,
                mode=req.mode if req.mode is not None else ...)
    e = next(x for x in entries(p.user_id) if x.skill.id == sid)
    return view(e, p.user_id, True)


# ── import from the internet (SPEC §42.7) ───────────────────────────────────

class ImportPreviewIn(BaseModel):
    url: str


@router.post("/import/preview")
async def import_preview(req: ImportPreviewIn, p: Principal = Depends(require_principal)):
    """Fetch and parse a SKILL.md for the person to review; nothing stored."""
    _person(p)
    return await importer.fetch(req.url)


class ImportIn(BaseModel):
    url: str
    sha256: str                   # of the text the person reviewed
    mode: Optional[str] = None
    enabled: bool = False         # imported skills start off unless asked
    shared: bool = False
    default_on: Optional[bool] = None
    target: Optional[str] = None  # §42.11; default: what the skill declares, else inferred


@router.post("/import", status_code=201)
async def import_skill(req: ImportIn, p: Principal = Depends(require_principal)):
    _person(p)
    admin = await authz.is_admin(p)
    if req.shared and not admin:
        raise ApiError(403, "skills.admin_only", "only an administrator adds install-wide skills")
    mode = req.mode or "on_request"
    _check_mode(mode)
    _check_target(req.target)
    pv = await importer.fetch(req.url)
    same, now = importer.unchanged(pv, req.sha256)
    if not same:
        raise ApiError(409, "skills.import_changed",
                       f"the text changed since the preview (now {now[:12]}): review it again")
    _always_fits(pv["body"], mode)
    s = create(SHARED if req.shared else p.user_id, pv["name"], pv["description"], pv["body"], mode,
               p.user_id, source_url=pv["source_url"], licence=pv["licence"] or "",
               version=pv["version"] or pv["ref"] or "", target=req.target or pv.get("target") or TARGET_BOTH)
    if req.shared:
        set_default(s.id, p.user_id, default_on=bool(req.default_on))
    else:
        set_state(p.user_id, s.id, enabled=bool(req.enabled))
    e = next(x for x in entries(p.user_id) if x.skill.id == s.id)
    return view(e, p.user_id, admin, body=True)


class UpdateIn(BaseModel):
    apply: bool = False
    sha256: Optional[str] = None  # required with apply: the new text the person reviewed


@router.post("/{sid}/update")
async def update_from_source(sid: str, req: UpdateIn, p: Principal = Depends(require_principal)):
    """Check (and, with `apply`, take) the current text at an imported skill's
    source. Manual only: nothing is ever updated in the background."""
    _person(p)
    admin = await authz.is_admin(p)
    s = _editable(sid, p, admin)
    if not s.source_url:
        raise ApiError(422, "skills.no_source", "this skill was not imported from a URL")
    pv = await importer.fetch(s.source_url)
    changed = pv["sha256"] != s.sha256
    if not req.apply:
        return {"changed": changed, "current_sha256": s.sha256, **pv}
    same, now = importer.unchanged(pv, req.sha256)
    if not same:
        raise ApiError(409, "skills.import_changed",
                       f"the text changed since the check (now {now[:12]}): review it again")
    e0 = next(x for x in entries(p.user_id) if x.skill.id == sid)
    _always_fits(pv["body"], e0.mode)
    update(sid, {"name": pv["name"], "description": pv["description"], "body": pv["body"],
                 "licence": pv["licence"] or "", "version": pv["version"] or pv["ref"] or ""})
    e = next(x for x in entries(p.user_id) if x.skill.id == sid)
    return view(e, p.user_id, admin, body=True)


# ── a whole repository as a catalog (SPEC §42.8) ────────────────────────────

class CollectionPreviewIn(BaseModel):
    url: str
    filter: str = ""              # words in the skill's path (a big collection, a piece at a time)
    lang: Optional[str] = None    # the person's language: a hub's per-language variants (§42.9.1)


@router.post("/collection/preview")
async def collection_preview(req: CollectionPreviewIn, p: Principal = Depends(require_principal)):
    """Find the skills of a GitHub repository (or folder) and summarise each
    for review: nothing stored, only the SKILL.md files are downloaded."""
    _person(p)
    out = await collection_mod.preview(req.url, req.filter[:120], (req.lang or "")[:16] or None)
    have = owned_sources(p.user_id)
    if out.get("hub"):
        from ..agents import service as agents_svc
        known = agents_svc.known_tools(p)
        for a in out["hub"]["agent_list"]:
            a["missing_tools"] = [t for t in (a.get("requires") or {}).get("eri_tools", []) if t not in known]
    for it in out["skills"]:
        src = it.pop("source_url", None) or (collection_mod._raw(
            collection_mod.parse(req.url), out["ref"], out["folder"], it["path"]) if out["kind"] == "skills" else "")
        it["installed"] = have.get(src)
        if it["installed"]:
            it["selected"] = False
    return out


class CollectionItem(BaseModel):
    path: str
    sha256: str                   # of the text the person reviewed


class CollectionIn(BaseModel):
    url: str
    commit: Optional[str] = ""    # the preview's commit: what was reviewed (none: an index URL)
    folder: str = ""
    kind: str = "skills"          # the preview's kind: skills (a tree) | hub (an index.json)
    lang: Optional[str] = None    # the same language as the preview (hub variants)
    items: List[CollectionItem]
    mode: Optional[str] = None    # default: catalog (hub: each skill's suggested mode)
    enabled: bool = True          # a catalog costs nothing until asked for
    shared: bool = False
    default_on: Optional[bool] = None


@router.post("/collection", status_code=201)
async def collection_import(req: CollectionIn, p: Principal = Depends(require_principal)):
    """Store the ticked skills of a reviewed collection (same commit, same
    text). Already installed ones (same source) are skipped."""
    _person(p)
    admin = await authz.is_admin(p)
    if req.shared and not admin:
        raise ApiError(403, "skills.admin_only", "only an administrator adds install-wide skills")
    _check_mode(req.mode)
    if not req.items:
        raise ApiError(422, "skills.collection_empty", "tick at least one skill")
    owner = SHARED if req.shared else p.user_id
    if count_owned(owner) + len(req.items) > collection_mod.max_per_person():
        raise ApiError(422, "skills.too_many",
                       f"at most {collection_mod.max_per_person()} skills each: delete some first")
    label, keep, skipped = await collection_mod.fetch_selected(
        req.url, req.commit or "", req.folder, {i.path: i.sha256 for i in req.items}, req.kind,
        (req.lang or "")[:16] or None)
    have = owned_sources(owner)
    hub_kind = req.kind == "hub" or collection_mod.is_index_url(req.url)
    if hub_kind:
        from ..hub.catalog import where_for_url
        where = where_for_url(req.url)
    made = []
    for it in keep:
        mode = req.mode or it.get("suggested_mode") or "catalog"
        if it["source_url"] in have:
            skipped.append({"path": it["path"], "reason": "skills.already_installed"})
            continue
        if mode == "always" and it["chars"] > limits()["always"]:
            skipped.append({"path": it["path"], "reason": "skills.too_long_for_always"})
            continue
        s = create(owner, it["name"], it["description"], it["body"], mode, p.user_id,
                   source_url=it["source_url"], licence=it["licence"] or "",
                   version=it["version"] or (req.commit or "")[:12], collection=label,
                   target=it.get("target") or TARGET_BOTH)
        if hub_kind:      # SPEC §42.12: where it came from and its base
            set_hub(s.id, f"{where}/{it['path']}" + (f"@{req.commit}" if req.commit else ""),
                    it["version"] or None, s.sha256, it["body"])
        if req.shared:
            set_default(s.id, p.user_id, default_on=bool(req.default_on))
        else:
            set_state(p.user_id, s.id, enabled=bool(req.enabled))
        made.append({"id": s.id, "name": s.name, "path": it["path"], "chars": s.chars, "mode": mode,
                     "target": s.target})
    return {"collection": label, "commit": req.commit or None, "mode": req.mode or "catalog",
            "imported": made, "skipped": skipped}


class BulkIn(BaseModel):
    ids: List[str] = []
    collection: Optional[str] = None   # every skill of that collection the caller sees
    enabled: Optional[bool] = None
    mode: Optional[str] = None
    reset: bool = False
    delete: bool = False               # only skills the caller may delete


@router.post("/bulk")
async def bulk(req: BulkIn, p: Principal = Depends(require_principal)):
    """One choice for many skills (a catalog of a hundred is not ticked one by
    one): on/off, mode, back to the default, or delete."""
    _person(p)
    _check_mode(req.mode)
    admin = await authz.is_admin(p)
    es = entries(p.user_id)
    want = set(req.ids)
    chosen = [e for e in es if e.skill.id in want
              or (req.collection and e.skill.collection == req.collection)]
    if not chosen:
        raise ApiError(404, "skills.not_found", "no such skills")
    done, skipped = [], []
    for e in chosen:
        s = e.skill
        if req.delete:
            if s.builtin or (s.owner == SHARED and not admin) or (s.owner not in (SHARED, p.user_id)):
                skipped.append({"id": s.id, "reason": "skills.not_editable"})
                continue
            delete(s.id)
        elif req.reset:
            set_state(p.user_id, s.id, enabled=None, mode=None)
        else:
            if req.mode == "always" and s.chars > limits()["always"]:
                skipped.append({"id": s.id, "reason": "skills.too_long_for_always"})
                continue
            set_state(p.user_id, s.id,
                      enabled=req.enabled if req.enabled is not None else ...,
                      mode=req.mode if req.mode is not None else ...)
        done.append(s.id)
    return {"done": done, "skipped": skipped}
