"""`/v1/mcp` — connected MCP servers (SPEC §19).

Everyone sees the servers of their own account and of the shared accounts
they belong to; only the people in `MCP_OWNERS` (default: the installation
owners, `MAIL_OWNERS`) can add, change, test or delete them. A secret is
write-only: the API says whether one is configured, never its value.

`type` is `mcp` (default) or `openapi` (SPEC §19.7): an OpenAPI server is a
base URL plus the URL of its OpenAPI document (`spec_url`, default
`<url>/openapi.json`); `transport` does not apply to it. The type of a saved
server cannot change (its tool names would).
"""
from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Literal, Optional
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from ..auth import Principal, require_principal
from ..errors import ApiError
from . import crypto, netguard, openapi, protocol, registry, store, templates, userconn

router = APIRouter(prefix="/v1/mcp")

SLUG_RX = re.compile(r"^[a-z0-9][a-z0-9-]{0,23}$")
HEADER_RX = re.compile(r"^[A-Za-z0-9-]{1,64}$")
# Headers the client sets itself (or that would smuggle a second request).
RESERVED_HEADERS = {"host", "content-length", "content-type", "accept", "connection",
                    "transfer-encoding", "mcp-session-id", "mcp-protocol-version", "te", "upgrade",
                    # set by the broker only (SPEC §32): a stored auth header
                    # must never be able to pose as the caller
                    *userconn.RESERVED}


def can_manage(p: Principal) -> bool:
    # Never an `all` token: it is not a person's app.
    from .. import authz, spaces
    if getattr(p, "space", None) is not None:
        # SPEC §54.5: a work space's servers — an owner/admin of the space who
        # is also trusted with MCP servers on this install (the person)
        return spaces.manager(p) and authz.is_owner(spaces.person(p), "MCP_OWNERS", "MAIL_OWNERS")
    return authz.is_owner(p, "MCP_OWNERS", "MAIL_OWNERS")


def _max_servers() -> int:
    return int(registry._num("MCP_MAX_SERVERS", 20))


class AuthIn(BaseModel):
    header: str = Field("Authorization", max_length=64)
    # None (in a PATCH) = remove the stored secret
    value: Optional[str] = Field(None, max_length=4096)


class ToolSetting(BaseModel):
    enabled: Optional[bool] = None
    risk: Optional[Literal["read", "write"]] = None
    trusted: Optional[bool] = None


ServerType = Literal["mcp", "openapi"]


class ServerIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    slug: Optional[str] = Field(None, max_length=24)
    type: ServerType = "mcp"
    url: str = Field(min_length=8, max_length=2048)
    spec_url: Optional[str] = Field(None, max_length=2048)
    transport: Literal["auto", "streamable_http", "sse"] = "auto"
    auth: Optional[AuthIn] = None
    enabled: bool = True
    offer_to_eri: bool = True
    tool_allow: List[str] = Field(default_factory=list, max_length=100)
    tool_deny: List[str] = Field(default_factory=list, max_length=100)
    tools: Dict[str, ToolSetting] = Field(default_factory=dict)
    timeout_s: float = Field(15.0, ge=2, le=120)
    owner: Optional[str] = Field(None, max_length=64)


class ServerPatch(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=60)
    slug: Optional[str] = Field(None, max_length=24)
    url: Optional[str] = Field(None, min_length=8, max_length=2048)
    spec_url: Optional[str] = Field(None, max_length=2048)
    type: Optional[ServerType] = None
    transport: Optional[Literal["auto", "streamable_http", "sse"]] = None
    auth: Optional[AuthIn] = None
    enabled: Optional[bool] = None
    offer_to_eri: Optional[bool] = None
    tool_allow: Optional[List[str]] = Field(None, max_length=100)
    tool_deny: Optional[List[str]] = Field(None, max_length=100)
    tools: Optional[Dict[str, ToolSetting]] = None
    timeout_s: Optional[float] = Field(None, ge=2, le=120)


class ProbeIn(BaseModel):
    url: str = Field(min_length=8, max_length=2048)
    type: ServerType = "mcp"
    spec_url: Optional[str] = Field(None, max_length=2048)
    transport: Literal["auto", "streamable_http", "sse"] = "auto"
    auth: Optional[AuthIn] = None
    timeout_s: float = Field(15.0, ge=2, le=120)


# ── helpers ─────────────────────────────────────────────────────────────────

def _slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:24].strip("-")
    return s or "server"


def _unique_slug(base: str) -> str:
    slug, i = base, 2
    while store.by_slug(slug) is not None:
        suffix = f"-{i}"
        slug = base[: 24 - len(suffix)] + suffix
        i += 1
    return slug


def _patterns(items: List[str]) -> List[str]:
    out = []
    for x in items:
        x = registry.clean_text(x, 128)
        if x:
            out.append(x)
    return list(dict.fromkeys(out))


def _check_header(name: str) -> str:
    name = (name or "Authorization").strip()
    if not HEADER_RX.match(name) or name.lower() in RESERVED_HEADERS:
        raise ApiError(422, "mcp.auth_header", "invalid or reserved auth header name")
    return name


async def _vet(url: str) -> None:
    try:
        await netguard.vet(url)
    except netguard.BlockedURL as e:
        raise ApiError(422, "mcp.url_blocked", str(e))


async def _spec(kind: str, url: str, spec_url: Optional[str]) -> Optional[str]:
    """Stored `spec_url` of an OpenAPI server (vetted like the base URL);
    None for MCP servers or for the default `<url>/openapi.json`."""
    if kind != "openapi":
        return None
    raw = (spec_url or "").strip() or None
    await _vet(openapi.spec_url_of(url.strip(), raw))
    return raw


def _secret(auth: AuthIn) -> Optional[str]:
    if auth.value is None or not auth.value.strip():
        return None
    if not crypto.available():
        raise ApiError(422, "mcp.no_key", "no encryption key on the server (MCP_SECRET_KEY): "
                                           "secrets cannot be stored")
    return crypto.encrypt(auth.value.strip())


def _settings(tools: Dict[str, ToolSetting], base: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    out = dict(base or {})
    for name, st in tools.items():
        name = registry.clean_text(name, 128)
        cur = dict(out.get(name) or {})
        for k, v in st.model_dump(exclude_unset=True).items():
            if v is None:
                cur.pop(k, None)
            else:
                cur[k] = v
        if cur:
            out[name] = cur
        else:
            out.pop(name, None)
    return out


async def _visible(sid: str, p: Principal) -> Dict[str, Any]:
    from .. import spaces
    s = store.get(sid)
    if (s is None or s["owner"] not in await registry.owners_for_async(p)
            or (s.get("space_id") or None) not in (None, spaces.space_id(p))
            or (s.get("space_id") and spaces.space_id(p) is None)):
        raise ApiError(404, "mcp.not_found", "MCP server not found")
    return s


async def _manageable(sid: str, p: Principal) -> Dict[str, Any]:
    s = await _visible(sid, p)
    if not can_manage(p):
        raise ApiError(403, "mcp.forbidden", "only the owners can manage MCP servers")
    return s


def public(s: Dict[str, Any], p: Principal) -> Dict[str, Any]:
    ents = registry.entries(s)
    return {"id": s["id"], "owner": s["owner"], "shared": s["owner"] != p.user_id, "slug": s["slug"],
            "name": s["name"], "type": s["kind"], "url": s["url"], "transport": s["transport"],
            "spec_url": (openapi.spec_url_of(s["url"], s.get("spec_url"))
                         if s["kind"] == "openapi" else None),
            "detected_transport": s.get("detected_transport"), "enabled": s["enabled"],
            "offer_to_eri": s["offer_to_eri"], "tool_allow": s["tool_allow"], "tool_deny": s["tool_deny"],
            "tool_settings": s["tool_settings"], "timeout_s": s["timeout_s"],
            "auth": {"header": s.get("auth_header") or "Authorization",
                     "configured": bool(s.get("auth_enc"))},
            "tools_count": len(ents), "tools_available": sum(1 for e in ents if e["available"]),
            "tools_fetched_at": s.get("tools_fetched_at"), "last_error": s.get("last_error"),
            "last_ok_at": s.get("last_ok_at"), "server_info": s.get("server_info") or {},
            "created_at": s["created_at"], "updated_at": s["updated_at"], "can_manage": can_manage(p),
            "template": s.get("template")}


def _public_tool(e: Dict[str, Any]) -> Dict[str, Any]:
    return {k: e.get(k) for k in ("name", "title", "description", "exposed_name", "selector", "risk",
                                  "risk_source", "preview", "trusted", "enabled", "needs_approval", "available",
                                  "reason", "annotations", "input_schema", "kind")} | (
        {"method": e["openapi"]["method"], "path": e["openapi"]["path"]} if e.get("openapi") else {})


def _origin(url: str):
    p = urlsplit(url)
    return (p.scheme or "").lower(), (p.hostname or "").lower(), p.port


async def _probe(s: Dict[str, Any]) -> Dict[str, Any]:
    t0 = time.perf_counter()
    try:
        s = await registry.refresh(s["id"])
    except protocol.McpError as e:
        return {"ok": False, "ms": round((time.perf_counter() - t0) * 1000),
                "error": {"code": e.code, "message": e.message}}
    info = s.get("server_info") or {}
    return {"ok": True, "ms": round((time.perf_counter() - t0) * 1000),
            "transport": s.get("detected_transport"), "protocol_version": info.get("protocol_version"),
            "server_info": {"name": info.get("name"), "version": info.get("version")},
            "tools_count": len(s.get("tools_cache") or [])}


# ── routes ──────────────────────────────────────────────────────────────────

@router.get("")
async def overview(p: Principal = Depends(require_principal)):
    return {"enabled": registry.enabled(), "can_manage": can_manage(p),
            "approvals_available": registry.approvals_possible(),
            "encryption_available": crypto.available(), "max_servers": _max_servers(),
            "transports": list(protocol.TRANSPORTS), "types": ["mcp", "openapi"]}


@router.get("/servers")
async def list_servers(p: Principal = Depends(require_principal)):
    from .. import spaces
    return {"servers": [public(s, p) for s in store.for_owners(await registry.owners_for_async(p),
                                                               spaces.space_id(p))],
            "can_manage": can_manage(p)}


@router.post("/servers", status_code=201)
async def create_server(req: ServerIn, p: Principal = Depends(require_principal)):
    return await _create(req, p)


async def _create(req: ServerIn, p: Principal, template: Optional[str] = None,
                  slug_flexible: bool = False) -> Dict[str, Any]:
    if not can_manage(p):
        raise ApiError(403, "mcp.forbidden", "only the owners can manage MCP servers")
    owner = (req.owner or p.user_id).strip().lower()
    if owner not in await registry.owners_for_async(p):
        raise ApiError(403, "scope.denied", f"owner '{owner}' is outside this profile's scope")
    if store.count(owner) >= _max_servers():
        raise ApiError(409, "mcp.too_many", "too many MCP servers for this account")
    if req.slug is not None and slug_flexible:
        slug = _unique_slug(req.slug.strip().lower())
    elif req.slug is not None:
        slug = req.slug.strip().lower()
        if not SLUG_RX.match(slug):
            raise ApiError(422, "mcp.slug", "slug: lowercase letters, digits and dashes, max 24")
        if store.by_slug(slug) is not None:
            raise ApiError(409, "mcp.slug_taken", "slug already in use")
    else:
        slug = _unique_slug(_slugify(req.name))
    await _vet(req.url)
    spec_url = await _spec(req.type, req.url, req.spec_url)
    header, enc = None, None
    if req.auth is not None:
        header = _check_header(req.auth.header)
        enc = _secret(req.auth)
    s = store.insert({"owner": owner, "slug": slug, "name": registry.clean_text(req.name, 60),
                      "kind": req.type, "spec_url": spec_url,
                      "url": req.url.strip(), "transport": req.transport, "auth_header": header,
                      "auth_enc": enc, "enabled": req.enabled, "offer_to_eri": req.offer_to_eri,
                      "tool_allow": _patterns(req.tool_allow), "tool_deny": _patterns(req.tool_deny),
                      "tool_settings": _settings(req.tools), "timeout_s": req.timeout_s,
                      "created_by": p.user_id, "template": template,
                      **({"space_id": p.space.id} if getattr(p, "space", None) is not None else {})})
    if s["enabled"]:
        registry._refresh_later(s["id"])
    return public(s, p)


@router.get("/servers/{sid}")
async def get_server(sid: str, p: Principal = Depends(require_principal)):
    return public(await _visible(sid, p), p)


@router.patch("/servers/{sid}")
async def patch_server(sid: str, req: ServerPatch, p: Principal = Depends(require_principal)):
    s = await _manageable(sid, p)
    f: Dict[str, Any] = {}
    sent = req.model_fields_set
    if req.type is not None and req.type != s["kind"]:
        raise ApiError(422, "mcp.type_fixed", "the type of a server cannot change: add a new one")
    if req.name is not None:
        f["name"] = registry.clean_text(req.name, 60)
    if req.slug is not None and req.slug.strip().lower() != s["slug"]:
        slug = req.slug.strip().lower()
        if not SLUG_RX.match(slug):
            raise ApiError(422, "mcp.slug", "slug: lowercase letters, digits and dashes, max 24")
        if store.by_slug(slug) is not None:
            raise ApiError(409, "mcp.slug_taken", "slug already in use")
        f["slug"] = slug
    if req.url is not None and req.url.strip() != s["url"]:
        await _vet(req.url)
        # A stored secret never follows the server to another origin by itself.
        if s.get("auth_enc") and _origin(req.url) != _origin(s["url"]) and "auth" not in sent:
            raise ApiError(422, "mcp.auth_required",
                           "re-enter the secret (or remove it) when changing the server address")
        f["url"] = req.url.strip()
    if s["kind"] == "openapi" and ("spec_url" in sent or "url" in f):
        f["spec_url"] = await _spec("openapi", f.get("url", s["url"]),
                                    req.spec_url if "spec_url" in sent else s.get("spec_url"))
    if "auth" in sent:
        if req.auth is None:
            f["auth_header"], f["auth_enc"] = None, None
        else:
            f["auth_header"] = _check_header(req.auth.header)
            if "value" in req.auth.model_fields_set:
                f["auth_enc"] = _secret(req.auth)
    for k in ("transport", "enabled", "offer_to_eri", "timeout_s"):
        v = getattr(req, k)
        if v is not None:
            f[k] = v
    if req.tool_allow is not None:
        f["tool_allow"] = _patterns(req.tool_allow)
    if req.tool_deny is not None:
        f["tool_deny"] = _patterns(req.tool_deny)
    if req.tools is not None:
        f["tool_settings"] = _settings(req.tools, s.get("tool_settings"))
    store.update(sid, f)
    if any(k in f for k in ("url", "spec_url", "transport", "auth_enc", "auth_header", "slug")):
        protocol.forget_session(sid)
        if (f.get("enabled", s["enabled"])):
            registry._refresh_later(sid)
    return public(store.get(sid) or s, p)


@router.delete("/servers/{sid}")
async def delete_server(sid: str, p: Principal = Depends(require_principal)):
    await _manageable(sid, p)
    protocol.forget_session(sid)
    return {"deleted": store.delete(sid)}


@router.get("/servers/{sid}/tools")
async def server_tools(sid: str, refresh: bool = Query(False), p: Principal = Depends(require_principal)):
    s = await _visible(sid, p)
    error = None
    if refresh or not s.get("tools_fetched_at"):
        if refresh and not can_manage(p):
            raise ApiError(403, "mcp.forbidden", "only the owners can refresh MCP servers")
        try:
            s = await registry.refresh(sid)
        except protocol.McpError as e:
            error = {"code": e.code, "message": e.message}
            s = store.get(sid) or s
    return {"server_id": sid, "tools": [_public_tool(e) for e in registry.entries(s)],
            "fetched_at": s.get("tools_fetched_at"), "error": error,
            "approvals_available": registry.approvals_possible()}


@router.patch("/servers/{sid}/tools/{tool}")
async def patch_tool(sid: str, tool: str, req: ToolSetting, p: Principal = Depends(require_principal)):
    s = await _manageable(sid, p)
    if len(tool) > 128:
        raise ApiError(422, "mcp.tool", "tool name too long")
    store.update(sid, {"tool_settings": _settings({tool: req}, s.get("tool_settings"))})
    s = store.get(sid) or s
    e = next((x for x in registry.entries(s) if x["name"] == tool), None)
    if e is None:
        raise ApiError(404, "mcp.tool_not_found", "tool not found on this server (refresh the list)")
    return _public_tool(e)


@router.post("/servers/{sid}/test")
async def test_server(sid: str, p: Principal = Depends(require_principal)):
    return await _probe(await _manageable(sid, p))


@router.post("/test")
async def test_unsaved(req: ProbeIn, p: Principal = Depends(require_principal)):
    """Try a server before saving it (nothing is stored)."""
    if not can_manage(p):
        raise ApiError(403, "mcp.forbidden", "only the owners can manage MCP servers")
    return await _probe_unsaved(req)


async def _probe_unsaved(req: ProbeIn) -> Dict[str, Any]:
    # SSRF: protocol/openapi vet every connection through netguard
    headers = {}
    if req.auth is not None and req.auth.value:
        headers[_check_header(req.auth.header)] = req.auth.value.strip()
    ep = protocol.Endpoint(url=req.url.strip(), headers=headers, transport=req.transport,
                           timeout_s=req.timeout_s)
    t0 = time.perf_counter()
    try:
        if req.type == "openapi":
            tools, meta = await openapi.list_tools(ep, req.spec_url)
        else:
            tools, meta = await protocol.list_tools(ep)
    except protocol.McpError as e:
        return {"ok": False, "ms": round((time.perf_counter() - t0) * 1000),
                "error": {"code": e.code, "message": e.message}}
    info = meta.get("server_info") or {}
    return {"ok": True, "ms": round((time.perf_counter() - t0) * 1000), "transport": meta.get("transport"),
            "protocol_version": meta.get("protocol_version"),
            "server_info": {"name": registry.clean_text(info.get("name"), 80),
                            "version": registry.clean_text(info.get("version"), 40)},
            "tools_count": len(tools),
            "tools": [{"name": registry.clean_text(x.get("name"), 128),
                       "description": registry.clean_text(x.get("description"), 300)} for x in tools[:100]]}


@router.get("/catalog")
async def catalog(p: Principal = Depends(require_principal)):
    """Selectable MCP tools for agent allowlists (`selector` = `mcp:<slug>:<tool>`;
    `mcp:<slug>:*` selects a whole server)."""
    out = []
    for s in store.for_owners(await registry.owners_for_async(p)):
        for e in registry.entries(s):
            out.append({"selector": e["selector"], "exposed_name": e["exposed_name"],
                        "server_id": s["id"], "server": s["slug"], "server_name": s["name"],
                        "type": s["kind"],
                        "tool": e["name"], "description": registry.clean_text(e.get("description"), 300),
                        "risk": e["risk"], "needs_approval": e["needs_approval"],
                        "available": e["available"] and s["enabled"]})
    return {"tools": out}


# ── Agent Studio «Tool sources» (SPEC §19.8): templates, agent from a server ─

class TemplateIn(BaseModel):
    values: Dict[str, str] = Field(default_factory=dict)
    name: Optional[str] = Field(None, min_length=1, max_length=60)
    owner: Optional[str] = Field(None, max_length=64)
    enabled: bool = True
    offer_to_eri: Optional[bool] = None


def _template(tid: str) -> Dict[str, Any]:
    tp = templates.get(tid)
    if tp is None:
        raise ApiError(404, "mcp.template_not_found", "template not found")
    return tp


def _lang(raw: Optional[str]) -> str:
    return "it" if str(raw or "").lower().startswith("it") else "en"


@router.get("/templates")
async def list_templates(lang: str = Query("en", max_length=8), p: Principal = Depends(require_principal)):
    """Ready-made tool servers (fields to fill, never a secret)."""
    have = {templates.of_server(s) for s in store.for_owners(await registry.owners_for_async(p))}
    return {"groups": list(templates.GROUPS), "can_manage": can_manage(p),
            "templates": [{**templates.public(tp, _lang(lang)), "added": tp["id"] in have}
                          for tp in templates.TEMPLATES]}


@router.post("/templates/{tid}/test")
async def test_template(tid: str, req: TemplateIn, p: Principal = Depends(require_principal)):
    """Connect with the filled template and list its tools (nothing stored)."""
    if not can_manage(p):
        raise ApiError(403, "mcp.forbidden", "only the owners can manage MCP servers")
    body = templates.build(_template(tid), req.values)
    return await _probe_unsaved(ProbeIn(**{k: v for k, v in body.items() if k in ProbeIn.model_fields}))


@router.post("/templates/{tid}", status_code=201)
async def add_from_template(tid: str, req: TemplateIn, p: Principal = Depends(require_principal)):
    """Adds the server of a template. ERI's own agents keep their fixed slug
    (their presets name `oapi__<slug>__*`); the others get a free one."""
    tp = _template(tid)
    body = templates.build(tp, req.values)
    if req.name:
        body["name"] = req.name
    if req.offer_to_eri is not None:
        body["offer_to_eri"] = req.offer_to_eri
    body["enabled"] = req.enabled
    if req.owner:
        body["owner"] = req.owner
    return await _create(ServerIn(**body), p, template=tid, slug_flexible=tp["group"] != "eri")


@router.get("/servers/{sid}/agent-draft")
async def agent_draft(sid: str, lang: str = Query("en", max_length=8),
                      p: Principal = Depends(require_principal)):
    """«Create agent from this server»: a pre-filled agent for the Studio's
    builder (nothing is created here). A server of ERI's own agents points to
    its packaged preset; any other gets the «tool specialist» template with
    the server's tools."""
    from ..agents import studio
    s = await _visible(sid, p)
    lg = _lang(lang)
    tp = templates.get(s.get("template") or "") or {}
    preset_id = (tp.get("agent") or {}).get("preset")
    if preset_id:
        pr = next((x for x in studio.packaged() if x["id"] == preset_id), None)
        if pr is not None:
            return {"preset": preset_id, "agent": {k: v for k, v in pr.items() if k != "id"}}
    prefix = registry.KIND_PREFIX[s["kind"]][0]
    ents = [e for e in registry.entries(s) if e["available"]]
    names = [e["name"] for e in ents][:30]
    base = studio.template("server", lg) or {}
    fill = {"name": s["name"], "server": s["name"],
            "tools": ", ".join(names) if names else s["name"]}
    agent = {"name": s["name"], "emoji": tp.get("emoji") or "🔌", "color": None,
             "description": registry.clean_text((not tp.get("custom") and _l_desc(tp, lg))
                                                or base.get("description") or "", 300),
             "visibility": "private", "model": None,
             "tools": [f"{prefix}{s['slug']}__*", "ask_user"],
             "starters": [studio.fill(x, **fill) for x in base.get("starters") or []],
             "instructions": studio.fill(base.get("instructions") or "", **fill)}
    return {"preset": None, "agent": agent}


def _l_desc(tp: Dict[str, Any], lang: str) -> str:
    d = tp.get("description") or {}
    return (d.get(lang) or d.get("en") or "") if isinstance(d, dict) else str(d)
