"""Code maps of a work project, the «Mappe» tab (SPEC §181, P1).

The maps are made by code-runner (a `maps` job in the ERI Code sandbox,
Floorplan, the local model) and kept in its server-side store; this module
is the permission gate and the viewer in front of it:

``GET  /v1/app/spaces/{sid}/projects/{pid}/maps``
    the tab's state: the current/last job, the last map's meta (commit, when,
    model, tokens, coverage), how many commits the default branch moved since
    (`behind`), and what the caller may do (`can_generate`, `health`).
``POST /v1/app/spaces/{sid}/projects/{pid}/maps/generate``  ``{tool: floorplan}``
    «Genera» / «Aggiorna»: queues a job now (code permission, from the
    person's own client: the ERI Code rule of SPEC §55.1).
``GET  /v1/app/spaces/{sid}/projects/{pid}/maps/floorplan/view``
    the map as a page for a sandboxed iframe (the space comes from the path,
    as in «Architettura»).

``PUT  /v1/app/spaces/{sid}/projects/{pid}/maps/settings``  ``{initial_model: auto|local}``
    the project's override (owner/admin of the space).

The model of a run (owner decisions 7 and 8, 2026-11-08): a project's FIRST
map (no map stored yet) runs on the configured initial model —
CODE_MAPS_INITIAL_MODEL, default a Claude Haiku model among the work space's
own BYOK models (SPEC §73), the code then leaves the server for the
provider — unless the project forces `local`; with no such model it is the
local model. Every refresh runs on the local model. A cloud run checks the
provider's monthly budget first (402) and its tokens are recorded on the
space's key once the run is done (`paid_usage`, source `maps`).

Permissions (owner decision 1, 2026-11-08): every reader of the project sees
the map; the Health list (where secrets sit, open endpoints) and the agent's
report only with the code permission on the project. The page served to a
reader is the map with its `health` block removed, made like Floorplan's own
«export» (no Ask bar, no folder path, no git remotes) for everybody. The page
is untrusted (model-written text from repository content): the artifacts'
`html` policy (§18.3) — opaque origin, inline script only, no network.
"""
from __future__ import annotations

import gzip
import json
import logging
import os
import time
import urllib.parse
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from pydantic import BaseModel

from . import http, spaces
from .auth import Principal, require_principal
from .errors import ApiError
from .work_hub import _PROJECT_RE, _SPACE_RE, _in_space, _project

log = logging.getLogger("brain-assist.code_maps")
router = APIRouter(prefix="/v1/app")

TOOLS = ("floorplan",)
MARK = "<script>window.FLOORPLAN = "
END = ";</script>"
#: meta fields a reader without the code permission does not get
CODE_ONLY_META = ("summary",)
MAX_HTML = 40 * 1024 * 1024


def _ids(space_id: str, project_id: str) -> None:
    if not _SPACE_RE.fullmatch(space_id or ""):
        raise ApiError(404, "space.not_found", "space not found")
    if not _PROJECT_RE.fullmatch(project_id or ""):
        raise ApiError(404, "project.not_found", "project not found")


async def _folder(project: Dict[str, Any]) -> Optional[str]:
    """The project's local folder under CODE_ROOT (relative), or None: a
    `code_path` link first, else a folder whose remote is the primary (§55.2)."""
    from .code import service as svc
    from .code import work
    d = work.describe(project)
    if not d["primary"] and not d["code_paths"]:
        return None
    rows = (await svc.runner("GET", "/projects", params={"details": "true", "include_worktrees": "false"})
            or {}).get("results") or []
    hits = [r for r in rows if work.matches(r, d)]
    hits.sort(key=lambda r: (str(r.get("path") or "") not in d["code_paths"], str(r.get("path") or "")))
    return str(hits[0]["path"]) if hits else None


def _public_meta(meta: Optional[Dict[str, Any]], code: bool) -> Optional[Dict[str, Any]]:
    if not isinstance(meta, dict):
        return None
    out = dict(meta)
    if not code:
        for k in CODE_ONLY_META:
            out.pop(k, None)
        out["stats"] = {k: v for k, v in (out.get("stats") or {}).items() if not k.startswith("health_")}
    return out


def initial_cloud(p: Principal) -> Optional[Dict[str, Any]]:
    """The work space's BYOK model for first maps, or None: an enabled model
    synced to LiteLLM, of the space's own scope, whose upstream id starts
    with CODE_MAPS_INITIAL_MODEL (default `claude-haiku-4-5`; `local`/`off`
    = never a cloud model)."""
    from . import model_registry, paid_models
    want = os.getenv("CODE_MAPS_INITIAL_MODEL", "claude-haiku-4-5").strip()
    if not want or want.lower() in ("local", "off", "none"):
        return None
    person, scope = model_registry.caller(p)
    if not model_registry.byok_allowed(person):
        return None
    try:
        rows = paid_models.models(owner=scope)
        provs = {x["id"]: x for x in paid_models.providers(owner=scope)}
    except Exception:  # noqa: BLE001 - no store = no cloud model
        return None
    for m in rows:
        if m.get("enabled") and m.get("synced") and str(m.get("upstream") or "").startswith(want):
            prov = provs.get(m.get("provider_id")) or {}
            return {"id": m["id"], "label": m.get("label") or m["upstream"], "upstream": m["upstream"],
                    "vendor": prov.get("kind") or "", "context_window": int(m.get("context_window") or 0)}
    return None


def next_run(meta: Optional[Dict[str, Any]], settings_: Dict[str, Any], cloud: Optional[Dict[str, Any]],
             local_model: str) -> Dict[str, Any]:
    """What «Genera / Aggiorna» would run: `kind` initial | refresh, the
    model, and whether it is a cloud model."""
    if meta:
        return {"kind": "refresh", "model": local_model, "cloud": False}
    if cloud and (settings_ or {}).get("initial_model", "auto") == "auto":
        return {"kind": "initial", "model": cloud["id"], "label": cloud["label"], "upstream": cloud["upstream"],
                "vendor": cloud["vendor"], "cloud": True, "context_window": cloud["context_window"]}
    return {"kind": "initial", "model": local_model, "cloud": False}


def _record_cloud(meta: Optional[Dict[str, Any]]) -> None:
    """Record a finished cloud run's tokens on the space's key, once."""
    from . import paid_models
    if not isinstance(meta, dict) or not meta.get("cloud") or not meta.get("job_id"):
        return
    try:
        if not paid_models.is_paid(meta.get("model")):
            return
        if not paid_models.recorded("maps", meta["job_id"]):
            paid_models.record(str(meta.get("requested_by") or ""), meta["model"], "maps", meta["job_id"],
                               int(meta.get("input_tokens") or 0), int(meta.get("output_tokens") or 0))
    except Exception:  # noqa: BLE001 - accounting never breaks the tab
        log.warning("maps: cloud usage of %s not recorded", meta.get("job_id"))


@router.get("/spaces/{space_id}/projects/{project_id}/maps")
async def project_maps(space_id: str, project_id: str, p: Principal = Depends(require_principal)):
    from .code import service as svc
    who = _in_space(p, space_id)
    _ids(space_id, project_id)
    project = await _project(space_id, project_id, who)
    code = bool(p.space.code_in(project_id))
    base: Dict[str, Any] = {"space_id": space_id, "project_id": project_id, "tools": list(TOOLS),
                            "health": code}
    if not svc.cfg()["url"]:
        return {**base, "available": False, "reason": "not_configured", "can_generate": False}
    folder = await _folder(project)
    if folder is None:
        from .code import work
        d = work.describe(project)
        reason = "no_local_repo" if (d["primary"] or d["code_paths"]) else "no_repo"
        st = await svc.runner("GET", f"/maps/{space_id}/{project_id}")
        return {**base, "available": bool(st.get("meta")), "reason": reason, "can_generate": False,
                "status": st.get("status"), "meta": _public_meta(st.get("meta"), code)}
    st = await svc.runner("GET", f"/maps/{space_id}/{project_id}", params={"repo": folder})
    _record_cloud(st.get("meta"))
    settings_ = st.get("settings") or {"initial_model": "auto"}
    nxt = next_run(st.get("meta"), settings_, initial_cloud(p), str(st.get("local_model") or ""))
    return {**base, "available": True, "enabled": bool(st.get("enabled", True)),
            "can_generate": code and bool(st.get("enabled", True)),
            "can_manage": bool(p.space.manager), "settings": settings_, "next_run": nxt,
            "status": st.get("status"), "meta": _public_meta(st.get("meta"), code),
            "head": st.get("head"), "behind": st.get("behind"),
            "history": [_public_meta(m, code) for m in st.get("history") or []]}


class GenerateIn(BaseModel):
    tool: str = "floorplan"


@router.post("/spaces/{space_id}/projects/{project_id}/maps/generate")
async def project_maps_generate(space_id: str, project_id: str, body: GenerateIn,
                                p: Principal = Depends(require_principal)):
    from .code import service as svc
    who = _in_space(p, space_id)
    _ids(space_id, project_id)
    if body.tool not in TOOLS:
        raise ApiError(422, "maps.bad_tool", f"unknown tool {body.tool!r}")
    project = await _project(space_id, project_id, who)
    svc.require_code(p)
    if not p.space.code_in(project_id):
        raise ApiError(403, "maps.code_forbidden", "generating a map needs the code permission on this project")
    folder = await _folder(project)
    if folder is None:
        raise ApiError(422, "maps.no_local_repo",
                       "the project has no local copy of its repository on this server")
    st = await svc.runner("GET", f"/maps/{space_id}/{project_id}")
    nxt = next_run(st.get("meta"), st.get("settings") or {}, initial_cloud(p), str(st.get("local_model") or ""))
    job_in: Dict[str, Any] = {"space_id": space_id, "project_id": project_id, "repo": folder, "tool": body.tool,
                              "requested_by": spaces.person(p), "reason": "manual"}
    if nxt["cloud"]:
        from . import paid_models
        paid_models.ensure_budget(nxt["model"])        # 402 models.budget_exceeded
        job_in.update(model=nxt["model"], context_window=nxt.get("context_window") or 0, cloud=True)
    d = await svc.runner("POST", "/maps/jobs", json_body=job_in)
    return {"space_id": space_id, "project_id": project_id, "job": (d or {}).get("job"), "run": nxt}


class SettingsIn(BaseModel):
    initial_model: str


@router.put("/spaces/{space_id}/projects/{project_id}/maps/settings")
async def project_maps_settings(space_id: str, project_id: str, body: SettingsIn,
                                p: Principal = Depends(require_principal)):
    """The project's override: `local` keeps even the first map on the local
    model (nothing leaves the server); `auto` = the default rule. An owner or
    admin of the space (it decides where the space's code goes)."""
    from .code import service as svc
    who = _in_space(p, space_id)
    _ids(space_id, project_id)
    if body.initial_model not in ("auto", "local"):
        raise ApiError(422, "maps.bad_setting", "initial_model: auto or local")
    await _project(space_id, project_id, who)
    if not p.space.manager:
        raise ApiError(403, "maps.manage_forbidden", "only an owner or admin of the space changes this")
    d = await svc.runner("PUT", f"/maps/{space_id}/{project_id}/settings",
                         json_body={"initial_model": body.initial_model})
    return {"space_id": space_id, "project_id": project_id, "settings": (d or {}).get("settings")}


def floorplan_view(html: str, health: bool, now: Optional[float] = None) -> str:
    """The stored map as served: Floorplan's own «export» shape (`meta.exported`
    hides the Ask bar and the «Fix with…» prompts; no folder path, no git
    remotes, which can carry a sign-in token) and, without the code
    permission, no `health` block at all (it is never only hidden)."""
    a = html.find(MARK)
    b = html.find(END, a + len(MARK)) if a >= 0 else -1
    if a < 0 or b < 0:
        raise ApiError(404, "maps.unreadable", "the stored map is not a Floorplan page")
    try:
        g = json.loads(html[a + len(MARK):b])
    except ValueError:
        raise ApiError(404, "maps.unreadable", "the stored map is not a Floorplan page")
    if not isinstance(g, dict):
        raise ApiError(404, "maps.unreadable", "the stored map is not a Floorplan page")
    meta = dict(g.get("meta") or {}) if isinstance(g.get("meta"), dict) else {}
    meta["root"] = None
    meta["repos"] = [{k: v for k, v in r.items() if k != "remote"} for r in meta.get("repos") or []
                     if isinstance(r, dict)]
    include = ["flows", "notes", "recent"] + (["health"] if health else [])
    meta["exported"] = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now or time.time())),
                        "include": include}
    g["meta"] = meta
    if not health:
        g.pop("health", None)
    js = (json.dumps(g, ensure_ascii=False, separators=(",", ":"))
          .replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))
    return html[:a + len(MARK)] + js + html[b:]


async def _stored(space_id: str, project_id: str, rel: str) -> str:
    from .code import service as svc
    c = svc.cfg()
    if not c["url"]:
        raise ApiError(404, "maps.not_configured", "code maps are not configured on this server")
    q = urllib.parse.urlencode({"path": rel})
    try:
        r = await http.client().get(f"{c['url']}/maps/{space_id}/{project_id}/file?{q}",
                                    headers={"Authorization": f"Bearer {c['token']}"}, timeout=60)
    except Exception as e:  # noqa: BLE001
        raise ApiError(502, "code.runner_down", f"code-runner unreachable ({type(e).__name__})")
    if r.status_code == 404:
        raise ApiError(404, "maps.not_found", "no map yet")
    if r.status_code >= 400:
        raise ApiError(502, "code.runner_error", f"runner HTTP {r.status_code}")
    if len(r.content) > MAX_HTML:
        raise ApiError(413, "maps.too_big", "the stored map is too big to show")
    return r.content.decode("utf-8", errors="replace")


@router.get("/spaces/{space_id}/projects/{project_id}/maps/{tool}/view")
async def project_maps_view(request: Request, space_id: str, project_id: str, tool: str,
                            p: Principal = Depends(require_principal)):
    from .artifacts import render
    if tool not in TOOLS:
        raise ApiError(404, "maps.not_found", "no such map")
    if getattr(p, "space", None) is None and _SPACE_RE.fullmatch(space_id or ""):
        p = await spaces.apply(p, space_id)          # an iframe carries no X-Brain-Space
    who = _in_space(p, space_id)
    _ids(space_id, project_id)
    await _project(space_id, project_id, who)        # the project's read permission
    page = floorplan_view(await _stored(space_id, project_id, "floorplan/index.html"),
                          health=bool(p.space.code_in(project_id)))
    body = page.encode()
    hdrs = dict(render.headers("html", ""))
    hdrs["Cache-Control"] = "private, no-store"
    hdrs["Vary"] = "Accept-Encoding"
    if "gzip" in request.headers.get("accept-encoding", ""):
        body = gzip.compress(body, compresslevel=5)
        hdrs["Content-Encoding"] = "gzip"
    return Response(body, media_type="text/html; charset=utf-8", headers=hdrs)
