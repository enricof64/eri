# SPDX-License-Identifier: AGPL-3.0-only
"""Agents API, v1 (`/v1/agents`). Contract: SPEC §17.

The caller sees its own agents, those of the shared accounts it belongs to
and every agent published with `visibility: everyone`; it edits only the
first two (like projects, SPEC §16.6). Ids it cannot see answer 404.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from .. import brain
from ..auth import Principal, require_principal
from ..errors import ApiError
from ..history import service as history
from . import autonomy, backup, caps, catalog, proposals_inbox, triggers
from . import notes as notes_mod
from . import service as svc
from . import studio

router = APIRouter(prefix="/v1/agents")
AGENCY_KEYS = ("autonomy", "alias", "callable", "can_consult", "consult_per_turn", "budget", "caps", "baseline_tools")


class AgentIn(BaseModel):
    name: Optional[str] = Field(None, max_length=200)
    description: Optional[str] = Field(None, max_length=2000)
    # SPEC §117: one short line for ERI's roster of agents (else the description's first sentence)
    summary: Optional[str] = Field(None, max_length=400)
    # SPEC §154: words that suggest this agent to ERI (a per-turn hint)
    keywords: Optional[List[str]] = Field(None, max_length=60)
    runs_on: Optional[str] = Field(None, max_length=8)   # SPEC §854.2: chat (default) or code
    emoji: Optional[str] = Field(None, max_length=32)
    color: Optional[str] = Field(None, max_length=16)
    instructions: Optional[str] = Field(None, max_length=20000)
    model: Optional[str] = Field(None, max_length=64)
    # null = every tool of the caller's role; [] = none; names or patterns
    tools: Optional[List[str]] = None
    # SPEC §245: the same selection by connector (all/some/none per server); compiled to `tools`
    tool_spec: Optional[Dict[str, Any]] = None
    knowledge: Optional[List[Any]] = None
    starters: Optional[List[str]] = None
    visibility: Optional[str] = Field(None, max_length=16)
    archived: Optional[bool] = None
    # SPEC §264: autonomy level (off|read|propose|act), @alias, callable / can_consult opt-ins, monthly budget
    autonomy: Optional[str] = Field(None, max_length=16)
    alias: Optional[str] = Field(None, max_length=40)
    callable: Optional[bool] = None
    can_consult: Optional[bool] = None
    consult_per_turn: Optional[int] = Field(None, ge=0, le=1000)   # SPEC §264.8; null/0 = global default, clipped
    baseline_tools: Optional[bool] = None   # SPEC §868: false = opt out of the baseline tools
    budget: Optional[Dict[str, Any]] = None
    # SPEC §425: per-agent caps {daily_runs, monthly_tokens, monthly_amount, stops: "unattended"} (404 while off)
    caps: Optional[Dict[str, Any]] = None
    # SPEC §422: the agent's own scratchpad notes switch, {"enabled": bool} (404 while the install flag is off)
    notes: Optional[Dict[str, Any]] = None
    # the caller (default) or a shared account it belongs to (create only)
    owner: Optional[str] = Field(None, max_length=64)
    # SPEC §446: on publishing, also share the per-person tool servers the agent uses with the group (explicit yes)
    share_servers: Optional[bool] = None
    # SPEC §447: visibility `people` = only these users (registry ids); `share_household` = slugs of servers the
    # administrator explicitly confirms «the people I share with use MY access on it»
    shared_with: Optional[List[str]] = Field(None, max_length=50)
    share_household: Optional[List[str]] = Field(None, max_length=50)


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
                            space_id=acc.space_id, viewer=acc.user_id if acc.space_id is None else None)
    prefs = svc.store().prefs(acc.viewer)
    if catalog.enabled():       # SPEC §444: a published agent of someone else is here only once added (or used)
        rows = [a for a in rows if acc.can_read(a["owner"]) or (prefs.get(a["id"]) or {}).get("added")
                or (prefs.get(a["id"]) or {}).get("last_used_at")]
    from .. import architect
    if not architect.visible_to(p):       # SPEC §814.2: the Architect agent does not exist for an app or a non-owner
        rows = [a for a in rows if not architect.is_builder_agent(a)]
    return {"results": [svc.public(a, acc, prefs) for a in rows]}


def _offered(a: Dict[str, Any], acc: Any, prefs: Dict[str, Any], p: Principal) -> Dict[str, Any]:
    return {**svc.public(a, acc, prefs), "requires": catalog.needs_for(a, p)}


@router.get("/catalog")
async def agent_catalog(p: Principal = Depends(require_principal)):
    """SPEC §444: the agents the administrator published, that the caller may add to their own roster, each with
    the services it needs and whether the CALLER has them (never the administrator's)."""
    if not catalog.enabled():
        raise catalog.off()
    acc = await history.access(p)
    prefs = svc.store().prefs(acc.viewer)
    rows = [a for a in svc.store().list([], include_public=True, archived=False, space_id=acc.space_id,
                                        viewer=acc.user_id if acc.space_id is None else None)
            if svc.published(a) and not acc.can_read(a["owner"]) and svc.can_use(a, acc)]
    return {"results": [_offered(a, acc, prefs, p) for a in rows]}


@router.post("/{aid}/add")
async def add_to_roster(aid: str, p: Principal = Depends(require_principal)):
    if not catalog.enabled():
        raise catalog.off()
    acc = await history.access(p)
    a = svc.usable(aid, acc)
    if not svc.published(a) or acc.can_read(a["owner"]):
        raise ApiError(422, "agents.not_published", "only an agent published by someone else can be added")
    svc.store().set_added(acc.viewer, aid, True)
    return _offered(a, acc, svc.store().prefs(acc.viewer), p)


@router.delete("/{aid}/add")
async def remove_from_roster(aid: str, p: Principal = Depends(require_principal)):
    if not catalog.enabled():
        raise catalog.off()
    acc = await history.access(p)
    svc.usable(aid, acc)
    svc.store().set_added(acc.viewer, aid, False)
    return {"ok": True}


def _crews_capabilities() -> Dict[str, Any]:
    """SPEC §854: the crews flag for the clients, only when on (off: nothing added)."""
    from ..crews import enabled
    return {"crews": True} if enabled() else {}


def _tool_modes_capabilities() -> Dict[str, Any]:
    from . import tool_modes          # function-local: tool_modes imports the MCP registry (import-cycle ratchet)
    return tool_modes.capabilities()


def _handoff_capabilities() -> Dict[str, Any]:
    from ..tickets import handoff
    return {"handoff_record": True} if handoff.enabled() else {}


@router.get("/tools")
async def tools(p: Principal = Depends(require_principal)):
    """What the agent editor offers: the caller's tools (checklist) and the
    models an agent may pin."""
    acc = await history.access(p)
    return {"tools": svc.catalogue(p, for_picker=True), "models": svc.models(p),
            # SPEC §264: the levels the selector may offer this caller (`act` only when the server allows them)
            "autonomy": {"levels": [lv for lv in autonomy.LEVELS if (lv != "act" or (
                autonomy.act_enabled() and bool(getattr(acc, "admin", False)))) and (
                lv != "inbox" or autonomy.inbox_enabled())],
                         **proposals_inbox.capabilities(), **caps.capabilities(), **triggers.capabilities(),
                         **({"catalog": True} if catalog.enabled() else {}),
                         # SPEC §427/§428: the hand-off record (board). Added only while on; a client never probes.
                         **_handoff_capabilities(), **_crews_capabilities(),
                         # SPEC §422: the install flag of the per-agent notes (a client never probes the route)
                         **({"agent_notes": True} if notes_mod.enabled() else {}),
                         # SPEC §891: the per-tool authorisation (allow / ask / deny) of the Studio
                         **_tool_modes_capabilities()}}


# ── Agent Studio (SPEC §17.7): templates, presets, import, writer ──────────

def _packaged_for(p: Principal) -> List[Dict[str, Any]]:
    """The packaged presets this caller may see: «ERI Architect» (SPEC §811) only for the owner, only while
    `ARCHITECT_ENABLED` is on; for everybody else it does not exist (not listed, not installable)."""
    from .. import architect
    return [pr for pr in studio.packaged() if pr["id"] != "eri-architect" or architect.visible_to(p)]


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
               for pr in _packaged_for(p)]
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
    pr = next((x for x in _packaged_for(p) if x["id"] == pid), None)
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
    if req.preset.get("format") == backup.FORMAT:
        raise ApiError(422, "agents.preset_is_bundle", "this is an agents bundle: POST /v1/agents/import/bundle")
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


class SharePlanIn(BaseModel):
    tools: Optional[List[str]] = Field(None, max_length=200)
    shared_with: Optional[List[str]] = Field(None, max_length=50)


@router.post("/share-plan")
async def share_plan(req: SharePlanIn, p: Principal = Depends(require_principal)):
    """SPEC §447: what the administrator's share dialog shows BEFORE saving: the people who can be chosen and,
    per tool server the agent uses, its state (`per_person`, `household_unmarked`, `household`, `admin_only`,
    `shared`) with what would happen. Changes nothing. Administrator only."""
    acc = await history.access(p)
    if not getattr(acc, "admin", False) or acc.space_id:
        raise ApiError(403, "agents.publish_admin_only", "only an administrator shares an agent")
    await brain.registry()
    people = catalog._clean_people(req.shared_with, acc.user_id) if req.shared_with is not None else None
    await catalog.prefetch_members(p)
    plan = catalog.share_servers(acc, p, req.tools, True, (), people, dry=True)
    return {"people": catalog.people_choices(acc.user_id), "catalog": catalog.enabled(), "plan": plan}


@router.post("", status_code=201)
async def create_agent(req: AgentIn, p: Principal = Depends(require_principal)):
    owner, acc = await _owner(req.owner, p)
    data = req.model_dump(exclude_unset=True)
    data.pop("owner", None)
    confirm_share = data.pop("share_servers", None) is not False   # default: share per-person servers (opt-out)
    household = data.pop("share_household", None) or []
    people = data.pop("shared_with", None)
    summary = data.pop("summary", None)
    keywords = data.pop("keywords", None)
    runs_on = data.pop("runs_on", None)
    agency = {k: data.pop(k) for k in AGENCY_KEYS if k in data}
    has_notes, notes_raw = "notes" in data, data.pop("notes", None)
    fields = svc.validate(data, p)
    await brain.registry()
    await catalog.prefetch_members(p)
    if fields.get("visibility") == "people":
        fields["meta"] = svc.with_shared(fields.get("meta"), people)
    if summary:
        fields["meta"] = svc.with_summary(fields.get("meta"), summary)
    if keywords:
        fields["meta"] = svc.with_keywords(fields.get("meta"), keywords)
    if runs_on:
        fields["meta"] = svc.with_runs_on(fields.get("meta"), runs_on)
    if agency:
        fields["meta"] = autonomy.with_agency(fields.get("meta"), agency, acc=acc, store=svc.store(), owner=owner,
                                              space_id=acc.space_id)
    if has_notes:
        fields["meta"] = notes_mod.with_notes(fields.get("meta"), notes_raw)
    if fields.get("visibility") in ("everyone", "people"):
        fields["meta"] = catalog.guard_publish(acc, None, {**fields, "space_id": acc.space_id})
    pub = (catalog.share_servers(acc, p, fields.get("tools"), confirm_share, household,
                                 (fields["meta"].get("shared_with") if fields["visibility"] == "people" else None))
           if fields.get("visibility") in ("everyone", "people") and catalog.enabled() and not acc.space_id
           else None)
    a = svc.store().create(owner, fields, **svc.space_fields(p))
    studio.record_version(a, p.user_id, "create")
    return {**svc.public(a, acc), **({"publish": pub} if pub else {})}


# ── backups (SPEC §186): bundle export/import, trash, automatic copy ───────

@router.get("/export")
async def export_bundle(owner: Optional[str] = Query(None, max_length=64),
                        ids: Optional[str] = Query(None, max_length=8000),
                        p: Principal = Depends(require_principal)):
    """Every agent of the caller (or of a shared account it belongs to) that
    it may edit, archived ones too, as one versioned bundle file. `ids`
    (comma separated) narrows it. Never published anywhere: it is a download."""
    o, acc = await _owner(owner, p)
    want = [x for x in (ids or "").split(",") if x.strip()] or None
    return backup.bundle(backup.editable_agents(acc, o, want))


class BundleIn(BaseModel):
    bundle: Any
    owner: Optional[str] = Field(None, max_length=64)
    on_conflict: str = Field("copy", max_length=16)
    decisions: Optional[Dict[str, str]] = None   # entry index -> copy | overwrite | skip
    dry_run: bool = False


@router.post("/import/bundle")
async def import_bundle(req: BundleIn, p: Principal = Depends(require_principal)):
    """A bundle (or a single preset, or a list of presets): `dry_run` lists
    what would happen to each entry (create, or the conflict and its
    decision); otherwise applies it. New agents are always private."""
    o, acc = await _owner(req.owner, p)
    entries = backup.parse(req.bundle)
    return backup.run_import(entries, p, acc, o, req.on_conflict, req.decisions, req.dry_run)


@router.get("/trash")
async def list_trash(p: Principal = Depends(require_principal)):
    """Deleted agents the caller could edit, newest first, kept
    `TRASH_DAYS` days with their versions."""
    acc = await history.access(p)
    svc.store().expire_trash()
    rows = [r for r in svc.store().trashed(acc.scoped("all")) if svc.can_edit(r, acc)]
    return {"results": [backup.trash_view(r) for r in rows]}


def _trashed(aid: str, acc: Any) -> Dict[str, Any]:
    r = svc.store().trashed_one(aid)
    if r is None or not svc.can_edit(r, acc):
        raise ApiError(404, "agents.not_found", "agent not found in the trash")
    return r


@router.post("/trash/{aid}/restore")
async def restore_trash(aid: str, p: Principal = Depends(require_principal)):
    """Brings a deleted agent back with its id, its versions and its link
    to the hub; conversations bound to it find it again."""
    acc = await history.access(p)
    _trashed(aid, acc)
    a = svc.store().untrash(aid)
    if a is None:
        raise ApiError(409, "agents.trash_conflict", "an agent with this id exists")
    studio.record_version(a, p.user_id, "restore from trash")
    return svc.public(a, acc)


@router.delete("/trash/{aid}")
async def purge_trash(aid: str, p: Principal = Depends(require_principal)):
    acc = await history.access(p)
    _trashed(aid, acc)
    svc.store().delete(aid)
    return {"deleted": aid}


class BackupIn(BaseModel):
    enabled: Optional[bool] = None
    folder: Optional[str] = Field(None, max_length=300)


def _backup_view(d: Dict[str, Any], nextcloud: bool) -> Dict[str, Any]:
    return {"enabled": bool(d.get("enabled")), "folder": d.get("folder") or backup.DEFAULT_FOLDER,
            "file": backup.BACKUP_FILE, "nextcloud": nextcloud, "last_at": d.get("last_at"),
            "last_status": d.get("last_status"), "last_path": d.get("last_path")}


async def _has_nextcloud(uid: str) -> bool:
    from .. import docstores
    try:
        return await docstores.nextcloud_conf(uid) is not None
    except Exception:  # noqa: BLE001 - the registry may be down: just say «no»
        return False


@router.get("/backup")
async def get_backup(p: Principal = Depends(require_principal)):
    """The caller's automatic copy of its own agents in its own Nextcloud."""
    return _backup_view(svc.store().backup_prefs(p.user_id), await _has_nextcloud(p.user_id))


@router.put("/backup")
async def put_backup(req: BackupIn, p: Principal = Depends(require_principal)):
    kw: Dict[str, Any] = {}
    if req.folder is not None:
        kw["folder"] = backup.clean_folder(req.folder)
    if req.enabled is not None:
        kw["enabled"] = req.enabled
    has = await _has_nextcloud(p.user_id)
    if req.enabled and not has:
        raise ApiError(409, "agents.backup_no_nextcloud", "connect your Nextcloud first")
    return _backup_view(svc.store().set_backup_prefs(p.user_id, **kw), has)


@router.post("/backup/run")
async def run_backup(p: Principal = Depends(require_principal)):
    """Writes the copy now (even when nothing changed)."""
    out = await backup.backup_now(p.user_id, force=True)
    if out["status"] == "no_nextcloud":
        raise ApiError(409, "agents.backup_no_nextcloud", "connect your Nextcloud first")
    if out["status"] == "error":
        raise ApiError(502, "agents.backup_failed", "Nextcloud did not accept the file")
    return {**_backup_view(svc.store().backup_prefs(p.user_id), True), "agents": out["agents"]}


# ── proposals of unattended runs (SPEC §264) ───────────────────────────────

def _decider(p: Principal) -> bool:
    """Who may decide a proposal: the strong approvers of the approvals flow (the owner's app token or real web
    login, SPEC §26) acting as themselves. A schedule's token, a service token and a stray API key never."""
    from .. import approvals
    pp = approvals._as_person(p)
    return approvals.is_approver_token(pp) or approvals.web_approver(pp)


@router.get("/proposals")
async def my_proposals(status: str = Query("pending", pattern="^(pending|approved|rejected|executed|failed|all)$"),
                       p: Principal = Depends(require_principal)):
    acc = await history.access(p)
    rows = svc.store().proposals(status=None if status == "all" else status, limit=300, owners=list(acc.owners))
    out = []
    for r in rows:
        a = svc.store().get(r["agent_id"])
        if a is not None and svc.can_edit(a, acc):
            out.append(proposals_inbox.decorate({**autonomy.proposal_public(r), "agent_name": a["name"]}))
    return {"results": out}


@router.get("/proposals/summary")
async def proposals_summary(p: Principal = Depends(require_principal)):
    """SPEC §423: what waits for THIS person in THIS space, grouped by agent (the apps' badge and inbox)."""
    if not proposals_inbox.inbox_enabled():
        raise ApiError(404, "agents.proposals_inbox_off", "the proposals inbox is not enabled")
    from .. import spaces
    acc = await history.access(p)
    me, sid = str(spaces.person(p) or p.user_id), spaces.space_id(p)
    st = svc.store()
    rows, names = [], {}
    for r in st.proposals(status="pending", limit=300, owners=list(acc.owners)):
        a = st.get(r["agent_id"])
        if a is not None and svc.can_edit(a, acc) and str(r.get("person") or r["owner"]) == me \
                and (r.get("space_id") or None) == sid:
            rows.append(r)
            names[r["agent_id"]] = a["name"]
    return proposals_inbox.summary(rows, names)


@router.get("/{aid}/proposals")
async def agent_proposals(aid: str, status: str = Query("pending", pattern="^(pending|approved|rejected|executed|failed|all)$"),
                          p: Principal = Depends(require_principal)):
    acc = await history.access(p)
    svc.usable(aid, acc)
    rows = svc.store().proposals(agent_id=aid, status=None if status == "all" else status)
    return {"results": [autonomy.proposal_public(r) for r in rows]}


async def _decide(pid: str, p: Principal, approve: bool) -> Dict[str, Any]:
    acc = await history.access(p)
    st = svc.store()
    r = st.proposal(pid)
    a = st.get(r["agent_id"]) if r else None
    if r is None or a is None or not svc.can_edit(a, acc):
        raise ApiError(404, "agents.proposal_not_found", "proposal not found")
    from .. import spaces
    if str(spaces.person(p) or p.user_id) != str(r.get("person") or r["owner"]):
        # executed with THEIR connectors: only the member the run acted for decides (like an approval card)
        raise ApiError(403, "agents.proposal_forbidden", "only the person this run acted for can decide it")
    if not _decider(p):
        raise ApiError(403, "agents.proposal_forbidden", "only the owner's app or web login can decide a proposal")
    if not st.claim_proposal(pid, "approved" if approve else "rejected", p.token_name):
        raise ApiError(409, "agents.proposal_decided", "this proposal was already decided")
    if approve:
        import json
        from ..mcp_client import registry as mcp
        row = {"id": pid, "owner": r["owner"], "space_id": r.get("space_id"), "requested_by": r.get("person"),
               "token_name": "agent-proposal", "label": r.get("label") or r["tool"], "arg": r["tool"],
               "payload": json.dumps({"server_id": r["server_id"], "tool": r["tool"], "args": json.loads(r["args"] or "{}"),
                                      "acting_user": r.get("person") or r["owner"]})}
        try:
            ok, _title, text = await mcp.execute_approved(row)
        except Exception as e:  # noqa: BLE001 - a failed execution is reported, never lost
            ok, text = False, type(e).__name__
        st.finish_proposal(pid, "executed" if ok else "failed", text or "")
    return autonomy.proposal_public(st.proposal(pid))  # type: ignore[arg-type]


@router.post("/proposals/{pid}/approve")
async def approve_proposal(pid: str, p: Principal = Depends(require_principal)):
    return await _decide(pid, p, True)


@router.post("/proposals/{pid}/reject")
async def reject_proposal(pid: str, p: Principal = Depends(require_principal)):
    return await _decide(pid, p, False)


@router.get("/{aid}")
async def get_agent(aid: str, p: Principal = Depends(require_principal)):
    acc = await history.access(p)
    a = svc.store().get(aid)
    if a is None or not svc.can_use(a, acc):
        raise ApiError(404, "agents.not_found", "agent not found")
    from .. import architect
    if architect.is_builder_agent(a) and not architect.visible_to(p):
        raise ApiError(404, "agents.not_found", "agent not found")     # SPEC §814.2: not for an app or a non-owner
    return svc.public(a, acc)


@router.patch("/{aid}")
async def patch_agent(aid: str, req: AgentIn, p: Principal = Depends(require_principal)):
    acc = await history.access(p)
    before = svc.editable(aid, acc)
    data = req.model_dump(exclude_unset=True)
    data.pop("owner", None)
    confirm_share = data.pop("share_servers", None) is not False   # default: share per-person servers (opt-out)
    household = data.pop("share_household", None) or []
    has_people, people = "shared_with" in data, data.pop("shared_with", None)
    has_summary, summary = "summary" in data, data.pop("summary", None)
    has_kw, keywords = "keywords" in data, data.pop("keywords", None)
    has_ro, runs_on = "runs_on" in data, data.pop("runs_on", None)
    agency = {k: data.pop(k) for k in AGENCY_KEYS if k in data}
    has_notes, notes_raw = "notes" in data, data.pop("notes", None)
    fields: Dict[str, Any] = svc.validate(data, p, partial=True)
    if has_summary:
        fields["meta"] = svc.with_summary(before.get("meta"), summary)
    if has_kw:
        fields["meta"] = svc.with_keywords(fields.get("meta", before.get("meta")), keywords)
    if has_ro:
        fields["meta"] = svc.with_runs_on(fields.get("meta", before.get("meta")), runs_on)
    if agency:
        fields["meta"] = autonomy.with_agency(fields.get("meta", before.get("meta")), agency, acc=acc,
                                              store=svc.store(), owner=before["owner"],
                                              space_id=before.get("space_id"), aid=aid)
    if has_notes:
        fields["meta"] = notes_mod.with_notes(fields.get("meta", before.get("meta")), notes_raw)
    vis_after = fields.get("visibility", before.get("visibility"))
    await brain.registry()
    await catalog.prefetch_members(p)
    if has_people and vis_after == "people":
        fields["meta"] = svc.with_shared(fields.get("meta", before.get("meta")), people)
    if svc.published({"visibility": vis_after}) or svc.published(before):
        fields["meta"] = catalog.guard_publish(acc, before, fields)
    pub = None
    if svc.published({"visibility": vis_after}) and catalog.enabled() and not before.get("space_id"):
        pub = catalog.share_servers(acc, p, fields.get("tools", before.get("tools")), confirm_share, household,
                                    (fields["meta"].get("shared_with") if vis_after == "people" else None))
    studio.ensure_baseline(before)
    svc.store().update(aid, fields)
    a = svc.store().get(aid)
    if studio.to_preset(a) != studio.to_preset(before):  # type: ignore[arg-type]
        studio.record_version(a, p.user_id, "edit")       # type: ignore[arg-type]
    return {**svc.public(a, acc), **({"publish": pub} if pub else {})}  # type: ignore[arg-type]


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
    meta = svc.with_runs_on(meta, v["snapshot"].get("runs_on"))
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


class HubUpdateIn(BaseModel):
    mode: str = Field(..., max_length=16)               # merge | replace | ignore
    sha256: str = Field(..., max_length=64)              # the preview's latest.sha256
    commit: Optional[str] = Field(None, max_length=40)   # the preview's latest.commit
    accept_tools: Optional[List[str]] = Field(None, max_length=200)
    confirm_unverified: bool = False


@router.get("/{aid}/hub-update")
async def hub_update_preview(aid: str, p: Principal = Depends(require_principal)):
    """What the hub's current version changes, field by field, against the
    installed one and the local edits (SPEC §186.4). Editors only."""
    from ..hub import update
    acc = await history.access(p)
    return await update.preview(svc.editable(aid, acc), p)


@router.post("/{aid}/hub-update")
async def hub_update_apply(aid: str, req: HubUpdateIn, p: Principal = Depends(require_principal)):
    """«Aggiorna mantenendo le mie modifiche» (merge), «Sostituisci» (replace)
    or «Ignora» (ignore). Every change is a new version."""
    from ..hub import update
    acc = await history.access(p)
    out = await update.apply(svc.editable(aid, acc), p, req.mode.strip(), req.sha256, req.commit or "",
                             req.accept_tools, req.confirm_unverified)
    return {**out, "agent": svc.public(out["agent"], acc)}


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


class ToSpaceIn(BaseModel):
    space_id: str = Field(..., max_length=64)
    name: Optional[str] = Field(None, max_length=200)


@router.post("/{aid}/copy-to-space", status_code=201)
async def copy_to_space(aid: str, req: ToSpaceIn, p: Principal = Depends(require_principal)):
    """SPEC §245: a COPY of one of the caller's personal agents inside a work space
    they belong to (no `knowledge`, tools revalidated against the space). Called
    from the personal space; the source agent is not touched."""
    from .. import spaces
    if getattr(p, "space", None) is not None:
        raise ApiError(422, "agents.copy_from_personal", "copy an agent into a space from your personal space")
    acc = await history.access(p)
    src = svc.usable(aid, acc)
    if src.get("space_id") or src["owner"] != p.user_id:
        raise ApiError(403, "agents.forbidden", "only your own personal agents can be copied into a space")
    tp = await spaces.apply(p, req.space_id)
    if getattr(tp, "space", None) is None:
        raise ApiError(422, "agents.not_a_work_space", "the target must be a work space")
    if tp.space.selected:
        raise ApiError(403, "agents.forbidden", "a project-scoped member cannot create agents in the space")
    a = svc.copy_to_space(src, tp, req.name)
    studio.record_version(a, p.user_id, "copy")
    return svc.public(a, await history.access(tp))


@router.delete("/{aid}")
async def delete_agent(aid: str, p: Principal = Depends(require_principal)):
    """Conversations bound to a deleted agent keep their messages and continue
    as plain ERI. The owner (or a member of the owning shared account) may
    delete; an admin may also remove an agent published to everyone."""
    acc = await history.access(p)
    svc.deletable(aid, acc)
    svc.store().trash(aid, p.user_id)        # SPEC §186.3: restorable for TRASH_DAYS days
    return {"deleted": aid, "trash": True}
