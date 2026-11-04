"""Agents API, v1 (`/v1/agents`). Contract: SPEC §17.

The caller sees its own agents, those of the shared accounts it belongs to
and every agent published with `visibility: everyone`; it edits only the
first two (like projects, SPEC §16.6). Ids it cannot see answer 404.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from ..auth import Principal, require_principal
from ..errors import ApiError
from ..history import service as history
from . import service as svc
from . import studio

router = APIRouter(prefix="/v1/agents")


class AgentIn(BaseModel):
    name: Optional[str] = Field(None, max_length=200)
    description: Optional[str] = Field(None, max_length=2000)
    # SPEC §117: one short line for ERI's roster of agents (else the description's first sentence)
    summary: Optional[str] = Field(None, max_length=400)
    # SPEC §154: words that suggest this agent to ERI (a per-turn hint)
    keywords: Optional[List[str]] = Field(None, max_length=60)
    emoji: Optional[str] = Field(None, max_length=32)
    color: Optional[str] = Field(None, max_length=16)
    instructions: Optional[str] = Field(None, max_length=20000)
    model: Optional[str] = Field(None, max_length=64)
    # null = every tool of the caller's role; [] = none; names or patterns
    tools: Optional[List[str]] = None
    knowledge: Optional[List[Any]] = None
    starters: Optional[List[str]] = None
    visibility: Optional[str] = Field(None, max_length=16)
    archived: Optional[bool] = None
    # the caller (default) or a shared account it belongs to (create only)
    owner: Optional[str] = Field(None, max_length=64)


async def _owner(owner: Optional[str], p: Principal) -> tuple:
    acc = await history.access(p)
    o = (owner or "").strip().lower() or p.user_id
    if not acc.can_read(o):
        raise ApiError(403, "scope.denied", f"user '{o}' is not this profile nor one of its groups")
    return o, acc


@router.get("")
async def list_agents(archived: Optional[bool] = False,
                      scope: str = Query("all", pattern="^(mine|shared|all)$"),
                      p: Principal = Depends(require_principal)):
    """Agents for the chat UI's picker: own, shared accounts', public ones."""
    acc = await history.access(p)
    rows = svc.store().list(acc.scoped(scope), include_public=scope == "all", archived=archived,
                            space_id=acc.space_id)
    prefs = svc.store().prefs(acc.viewer)
    return {"results": [svc.public(a, acc, prefs) for a in rows]}


@router.get("/tools")
async def tools(p: Principal = Depends(require_principal)):
    """What the agent editor offers: the caller's tools (checklist) and the
    models an agent may pin."""
    return {"tools": svc.catalogue(p), "models": svc.models(p)}


# ── Agent Studio (SPEC §17.7): templates, presets, import, writer ──────────

def _servers_of(p: Principal) -> set:
    try:
        from ..mcp_client import registry as mcp
        from ..mcp_client import store as mcp_store
        return {s["slug"] for s in mcp_store.for_owners(mcp.owners_for(p))}
    except Exception:  # noqa: BLE001 - the Studio works without MCP
        return set()


@router.get("/templates")
async def templates(lang: str = Query("en", max_length=8), p: Principal = Depends(require_principal)):
    """Instruction templates for the builder and the packaged presets shelf
    (with the tool servers each one needs and whether the caller installed it)."""
    lg = studio.lang_of(lang)
    have = _servers_of(p)
    presets = [studio.preset_card(pr, have, studio.installed_preset(p.user_id, pr), lang)
               for pr in studio.packaged()]
    return {"templates": studio.templates(lg), "presets": presets}


class InstallIn(BaseModel):
    owner: Optional[str] = Field(None, max_length=64)
    # the caller's language (§17.8); absent = the preset's own language
    lang: Optional[str] = Field(None, max_length=16)
    # SPEC §42.12: the preset's tools the person ticked (absent = every listed tool)
    tools: Optional[List[str]] = Field(None, max_length=200)


@router.post("/presets/{pid}/install", status_code=201)
async def install_preset(pid: str, req: InstallIn, p: Principal = Depends(require_principal)):
    """A private agent of the caller (or of a shared account it belongs to)
    from a packaged preset. Once per owner: a second install is a 409."""
    owner, acc = await _owner(req.owner, p)
    pr = next((x for x in studio.packaged() if x["id"] == pid), None)
    if pr is None:
        raise ApiError(404, "agents.preset_not_found", "preset not found")
    key = studio.PRESET_SOURCE + pid
    if studio.installed_preset(owner, pr) is not None:
        raise ApiError(409, "agents.preset_installed", "this preset is already installed")
    from ..hub import catalog, permissions
    preset = {k: v for k, v in pr.items() if k != "id"}
    perms = permissions.compute_agent(preset.get("tools"), {}, svc.catalogue(p), _servers_of(p))
    final = preset.get("tools") if req.tools is None else permissions.consented_tools(perms, req.tools)
    a = studio.import_preset({**preset, "tools": final}, p, owner, source_key=key, origin=pid, lang=req.lang)
    a = catalog.finish_agent(a, perms, final, f"bundled/{pid}", pr.get("version"), catalog.preset_sha(pr),
                             p.user_id)
    return svc.public(a, acc)


class ImportIn(BaseModel):
    preset: Dict[str, Any]
    owner: Optional[str] = Field(None, max_length=64)
    lang: Optional[str] = Field(None, max_length=16)


@router.post("/import", status_code=201)
async def import_agent(req: ImportIn, p: Principal = Depends(require_principal)):
    """A new private agent from a preset JSON (the export format)."""
    owner, acc = await _owner(req.owner, p)
    return svc.public(studio.import_preset(req.preset, p, owner, lang=req.lang), acc)


class HubInstallIn(BaseModel):
    url: str = Field(max_length=2048)          # the hub: GitHub repository/folder or index.json URL
    commit: Optional[str] = Field(None, max_length=40)   # the preview's (none for an index URL)
    id: str = Field(max_length=63)
    sha256: str = Field(max_length=64)         # the agent.json sha256 the person reviewed
    owner: Optional[str] = Field(None, max_length=64)
    lang: Optional[str] = Field(None, max_length=16)
    # SPEC §42.12: the tools the person ticked (absent = every tool the review listed)
    tools: Optional[List[str]] = Field(None, max_length=200)


@router.post("/hub/install", status_code=201)
async def install_from_hub(req: HubInstallIn, p: Principal = Depends(require_principal)):
    """A private agent from a second-brain-hub index (SPEC §42.9.2): its
    `agent.json` and `i18n/<lang>.json` at the reviewed commit, each checked
    against the index's sha256, installed like a preset file (§17.8) in the
    caller's language. Once per owner and hub agent. Returns the agent and
    the `requires` the person still has to satisfy."""
    from .. import authz
    from ..hub import catalog, permissions
    from ..skills import collection
    # SPEC §42.12: hubs are the operator's; any other URL only for an administrator
    if not catalog.is_configured(req.url) and not await authz.is_admin(p):
        raise ApiError(403, "hub.admin_only",
                       "only an administrator installs agents from a hub that is not configured")
    owner, acc = await _owner(req.owner, p)
    r, a, preset = await collection.hub_agent(req.url, req.commit or "", req.id.strip(), req.lang)
    if a["sha256"] != req.sha256.strip().lower():
        raise ApiError(409, "agents.hub_changed", "the agent changed in the hub since the review: look again")
    where = catalog.where_of(r, req.url)
    key = f"hub:{where}/{a['id']}"
    legacy = f"hub:{r.owner}/{r.repo}/{a['id']}" if r is not None else key
    if svc.store().by_source(owner, key) is not None or svc.store().by_source(owner, legacy) is not None:
        raise ApiError(409, "agents.preset_installed", "this hub agent is already installed")
    perms = permissions.compute_agent(preset.get("tools"), a.get("requires"), svc.catalogue(p), _servers_of(p))
    final = preset.get("tools") if req.tools is None else permissions.consented_tools(perms, req.tools)
    # the review already showed the item: no second confirmation, but the same
    # rule for writing tools of an unverified item as /v1/hub/install
    if permissions.writes_of(perms, final) and not permissions.unverified_writes_allowed():
        raise ApiError(403, "hub.unverified_writes",
                       "this agent writes and is not verified: an administrator must allow unverified "
                       "writing items (HUB_ALLOW_UNVERIFIED_WRITES), or untick its writing tools")
    agent = studio.import_preset({**preset, "tools": final}, p, owner, source_key=key,
                                 origin=f"hub:{a['id']}", lang=req.lang)
    commit = req.commit or ""
    agent = catalog.finish_agent(agent, perms, final, f"{where}/{a['id']}" + (f"@{commit}" if commit else ""),
                                 a.get("version") or None, a["sha256"], p.user_id)
    known = svc.known_tools(p)
    req_ = a.get("requires") or {}
    return {"agent": svc.public(agent, acc), "requires": req_, "consented": final,
            "missing_tools": [t for t in req_.get("eri_tools", []) if t not in known],
            "unmapped_tools": (agent.get("meta") or {}).get("unmapped_tools") or []}


class WriterIn(BaseModel):
    name: Optional[str] = Field(None, max_length=200)
    description: Optional[str] = Field(None, max_length=2000)
    instructions: Optional[str] = Field(None, max_length=20000)
    goal: Optional[str] = Field(None, max_length=2000)
    tools: Optional[List[str]] = Field(None, max_length=200)
    starters: Optional[List[str]] = Field(None, max_length=20)
    lang: str = Field("en", max_length=8)


@router.post("/instructions")
async def write_instructions(req: WriterIn, p: Principal = Depends(require_principal)):
    """«Help me write it»: a draft (or an improvement) of the instructions.
    Nothing is saved: the builder shows it and the person decides."""
    text = await studio.write_instructions(req.model_dump(), studio.lang_of(req.lang))
    return {"instructions": text}


@router.post("", status_code=201)
async def create_agent(req: AgentIn, p: Principal = Depends(require_principal)):
    owner, acc = await _owner(req.owner, p)
    data = req.model_dump(exclude_unset=True)
    data.pop("owner", None)
    summary = data.pop("summary", None)
    keywords = data.pop("keywords", None)
    fields = svc.validate(data, p)
    if summary:
        fields["meta"] = svc.with_summary(fields.get("meta"), summary)
    if keywords:
        fields["meta"] = svc.with_keywords(fields.get("meta"), keywords)
    a = svc.store().create(owner, fields, **svc.space_fields(p))
    studio.record_version(a, p.user_id, "create")
    return svc.public(a, acc)


@router.get("/{aid}")
async def get_agent(aid: str, p: Principal = Depends(require_principal)):
    acc = await history.access(p)
    a = svc.store().get(aid)
    if a is None or not svc.can_use(a, acc):
        raise ApiError(404, "agents.not_found", "agent not found")
    return svc.public(a, acc)


@router.patch("/{aid}")
async def patch_agent(aid: str, req: AgentIn, p: Principal = Depends(require_principal)):
    acc = await history.access(p)
    before = svc.editable(aid, acc)
    data = req.model_dump(exclude_unset=True)
    data.pop("owner", None)
    has_summary, summary = "summary" in data, data.pop("summary", None)
    has_kw, keywords = "keywords" in data, data.pop("keywords", None)
    fields: Dict[str, Any] = svc.validate(data, p, partial=True)
    if has_summary:
        fields["meta"] = svc.with_summary(before.get("meta"), summary)
    if has_kw:
        fields["meta"] = svc.with_keywords(fields.get("meta", before.get("meta")), keywords)
    studio.ensure_baseline(before)
    svc.store().update(aid, fields)
    a = svc.store().get(aid)
    if studio.to_preset(a) != studio.to_preset(before):  # type: ignore[arg-type]
        studio.record_version(a, p.user_id, "edit")       # type: ignore[arg-type]
    return svc.public(a, acc)  # type: ignore[arg-type]


@router.get("/{aid}/export")
async def export_agent(aid: str, p: Principal = Depends(require_principal)):
    """The agent as a portable preset (same JSON as the packaged agents)."""
    acc = await history.access(p)
    return studio.to_preset(svc.usable(aid, acc))


@router.get("/{aid}/versions")
async def list_versions(aid: str, p: Principal = Depends(require_principal)):
    acc = await history.access(p)
    svc.editable(aid, acc)
    return {"versions": [studio.public_version(v) for v in svc.store().versions(aid)]}


@router.post("/{aid}/versions/{n}/restore")
async def restore_version(aid: str, n: int, p: Principal = Depends(require_principal)):
    """Brings back version `n` (as a new version: nothing is lost). Tools the
    caller no longer has are dropped, like on import."""
    acc = await history.access(p)
    before = svc.editable(aid, acc)
    v = svc.store().version(aid, n)
    if v is None:
        raise ApiError(404, "agents.version_not_found", "version not found")
    fields, dropped = studio.portable(v["snapshot"], p, keep_visibility=True)
    meta = svc.with_summary(before.get("meta"), v["snapshot"].get("summary"))
    meta = svc.with_keywords(meta, v["snapshot"].get("keywords"))
    lg = studio.norm_lang(v["snapshot"].get("lang"))
    if lg and lg in (meta.get("i18n") or {}):
        meta["lang"] = lg
    if dropped:
        meta["unmapped_tools"] = dropped
    else:
        meta.pop("unmapped_tools", None)
    fields["meta"] = meta
    svc.store().update(aid, fields)
    a = svc.store().get(aid)
    studio.record_version(a, p.user_id, f"restore {n}")  # type: ignore[arg-type]
    return svc.public(a, acc)  # type: ignore[arg-type]


class LanguageIn(BaseModel):
    lang: str = Field(..., max_length=16)


@router.put("/{aid}/language")
async def put_language(aid: str, req: LanguageIn, p: Principal = Depends(require_principal)):
    """Switches an agent installed with several languages (§17.8) to another
    one: its name, description, instructions and starters become that
    language's; a new version, so the previous texts can be restored."""
    acc = await history.access(p)
    a = svc.editable(aid, acc)
    return svc.public(studio.switch_language(a, req.lang, p), acc)


class PrefsIn(BaseModel):
    hidden: Optional[bool] = None


@router.put("/{aid}/prefs")
async def put_prefs(aid: str, req: PrefsIn, p: Principal = Depends(require_principal)):
    """The caller's own view of an agent (gallery): `hidden` hides it from its
    gallery only; other people, and the agent itself, are untouched."""
    acc = await history.access(p)
    a = svc.store().get(aid)
    if a is None or not svc.can_use(a, acc):
        raise ApiError(404, "agents.not_found", "agent not found")
    if req.hidden is not None:
        svc.store().set_hidden(acc.viewer, aid, req.hidden)
    return svc.public(a, acc)


@router.post("/{aid}/used")
async def mark_used(aid: str, p: Principal = Depends(require_principal)):
    """Moves the agent to the top of the caller's «Recent» (picked in the
    gallery, before the first message); turns record it by themselves."""
    acc = await history.access(p)
    a = svc.usable(aid, acc)
    svc.store().touch(acc.viewer, aid)
    return svc.public(a, acc)


class DuplicateIn(BaseModel):
    name: Optional[str] = Field(None, max_length=200)
    owner: Optional[str] = Field(None, max_length=64)


@router.post("/{aid}/duplicate", status_code=201)
async def duplicate_agent(aid: str, req: DuplicateIn, p: Principal = Depends(require_principal)):
    """A private, editable copy of an agent the caller can use."""
    owner, acc = await _owner(req.owner, p)
    src = svc.usable(aid, acc)
    a = svc.duplicate(src, p, owner, req.name)
    studio.record_version(a, p.user_id, "duplicate")
    return svc.public(a, acc)


@router.delete("/{aid}")
async def delete_agent(aid: str, p: Principal = Depends(require_principal)):
    """Conversations bound to a deleted agent keep their messages and continue
    as plain ERI. The owner (or a member of the owning shared account) may
    delete; an admin may also remove an agent published to everyone."""
    acc = await history.access(p)
    svc.deletable(aid, acc)
    svc.store().delete(aid)
    return {"deleted": aid}
