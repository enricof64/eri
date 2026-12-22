# SPDX-License-Identifier: MPL-2.0
"""Code maps of a work project, the «Mappe» tab (SPEC §181, P1).

The maps are made by code-runner (a `maps` job in the ERI Code sandbox,
Floorplan, the local model) and kept in its server-side store; this module
is the permission gate and the viewer in front of it:

``GET  /v1/app/spaces/{sid}/projects/{pid}/maps``
    the tab's state: the current/last job, the last map's meta (commit, when,
    model, tokens, coverage), how many commits the default branch moved since
    (`behind`), and what the caller may do (`can_generate`, `health`).
``POST /v1/app/spaces/{sid}/projects/{pid}/maps/generate``  ``{tool, model?: local|cloud, language?}``
    «Genera» / «Aggiorna»: queues a job now (code permission, from the
    person's own client: the ERI Code rule of SPEC §55.1).
``GET  /v1/app/spaces/{sid}/maps/options``
    the choices of a run before a project exists (the «Nuovo progetto»
    dialog's «Crea anche la mappa»): the space's cloud model, the languages.
``GET  /v1/app/spaces/{sid}/projects/{pid}/maps/floorplan/view``
    the map as a page for a sandboxed iframe (the space comes from the path,
    as in «Architettura»).

``PUT  /v1/app/spaces/{sid}/projects/{pid}/maps/settings``  ``{initial_model: auto|local}``
    the project's override (owner/admin of the space): `local` = never a
    cloud model for this project.
``PUT  /v1/app/spaces/{sid}/projects/{pid}/maps/auto``  ``{auto, model?: local|cloud}``
    P2 (SPEC §181.15): the automatic refresh when work lands on the default
    branch (opt-in per project, default off, owner decision 3); code
    permission, from the person's own client. The runs are that person's;
    the local model unless they choose cloud explicitly.
``POST /v1/code/internal/maps``  ``{op: check|record, …}``
    code-runner only (its bearer): before an automatic cloud run, is the
    model still the space's and within its monthly budget, and the project
    within its own (`check`); after a run, its tokens on the project's
    budget and, for a cloud run, on the space's key, once (`record`).

Archify's diagrams on demand (P4, SPEC §181.17):

``POST /v1/app/spaces/{sid}/projects/{pid}/maps/archify``  ``{question, type?, model?: local|cloud, language?}``
    «Nuovo diagramma» (and the chat's `project_diagram` tool): ONE diagram
    that answers the question, queued as an `archify` job of the maps
    queue; code permission, from the person's own client, like «Genera».
    Without a model choice, the project's last one (`diagram_model`, default
    local); cloud only with the space's Claude key, not under the local
    policy, within the key's and the project's budget (the project over its
    budget → local, `cloud_fallback`).
``GET  …/maps/archify/{slug}``
    one diagram: its meta, the runner's receipt and the JSON IR (readers).
``GET  …/maps/archify/{slug}/view``
    the standalone page for a sandboxed iframe (the artifacts' policy).
``DELETE …/maps/archify/{slug}``
    code permission.

The project's budget (SPEC §106.3, §181.16): every finished run, local or
cloud, is charged to the project (source `maps`); a project over its monthly
budget gets no cloud run — «Genera» and the automatic refresh run on the
local model instead, `cloud_fallback` says why — and the tab shows this
month's spend.

The model of a run (owner decisions 7, 8 and 9, 2026-11-08): the person
chooses per run between the local model («Tutto in locale») and the work
space's own BYOK model chosen in Settings > Models (`code_maps_model`, default:
the local model, so nothing leaves the server; with a cloud model the code
leaves the server for the provider). Without a choice: a project's FIRST map
on that cloud model when one is chosen, every refresh on the local model.
No such key in the space, or the project's `initial_model: local`, = the
cloud choice is refused (422 `maps.cloud_no_key` / `maps.cloud_policy`). A
cloud run checks the provider's monthly budget first (402) and its tokens are
recorded on the space's key once the run is done (`paid_usage`, source
`maps`). The language of the map's text is chosen per run too (LANGUAGES,
default the project's last choice, else the person's UI language, which the
client sends); the runner keeps it in the project's settings and meta.json.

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
import hmac
import json
import logging
import os
import re
import time
import urllib.parse
from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import Response
from pydantic import BaseModel

from . import http, spaces
from . import instance as _inst
from .auth import Principal, require_principal
from .errors import ApiError
from .work_hub import _PROJECT_RE, _SPACE_RE, _in_space, _project

log = logging.getLogger("brain-assist.code_maps")
router = APIRouter(prefix="/v1/app")
internal = APIRouter()

TOOLS = ("floorplan",)
#: Archify's native diagram types (code-runner's maps_archify.TYPES)
DIAGRAM_TYPES = ("architecture", "workflow", "sequence", "dataflow", "lifecycle", "erd", "class", "tree",
                 "timeline", "waterfall")
#: diagram meta fields the clients get
DIAGRAM_FIELDS = ("slug", "title", "type", "question", "commit", "generated_at", "model", "cloud", "language",
                  "duration_s", "input_tokens", "output_tokens", "requested_by", "cloud_fallback", "browser_check",
                  "reason", "html_bytes")
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")
MARK = "<script>window.FLOORPLAN = "
END = ";</script>"
#: meta fields a reader without the code permission does not get
CODE_ONLY_META = ("summary",)
MAX_HTML = 40 * 1024 * 1024
#: the languages a map can be written in (code-runner's maps_lang.LANGUAGES)
LANGUAGES = ("it", "en", "fr", "es", "de")
MODELS = ("local", "cloud")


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


#: runner settings the clients never see (a server folder, a model id)
PRIVATE_SETTINGS = ("auto_repo", "auto_cloud")


def _public_settings(settings_: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    return {k: v for k, v in (settings_ or {"initial_model": "auto"}).items() if k not in PRIVATE_SETTINGS}


def auto_view(settings_: Optional[Dict[str, Any]], state: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The automatic refresh as the tab shows it."""
    st = settings_ or {}
    model = "cloud" if st.get("auto_model") == "cloud" and st.get("auto_cloud") else "local"
    return {"enabled": bool(st.get("auto")), "model": model, "by": st.get("auto_by") or None,
            "state": {k: v for k, v in (state or {}).items()
                      if k in ("due_at", "checked_at", "submitted_at", "last_reason", "error")}}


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
    chosen in Settings > Models (`code_maps_model`; CODE_MAPS_INITIAL_MODEL in the
    environment overrides it): the model's id, or the start of its upstream id.
    Default (empty), `local`, `off`, `none` or any name that is no BYOK model of
    the space = the local model, never a cloud one."""
    from . import model_registry, paid_models
    want = (_inst.getenv("CODE_MAPS_INITIAL_MODEL", "") or "").strip()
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
        if m.get("enabled") and m.get("synced") and (m.get("id") == want or str(m.get("upstream") or "").startswith(want)):
            prov = provs.get(m.get("provider_id")) or {}
            return {"id": m["id"], "label": m.get("label") or m["upstream"], "upstream": m["upstream"],
                    "vendor": prov.get("kind") or "", "context_window": int(m.get("context_window") or 0)}
    return None


_LOCAL_WORDS = ("", "local", "off", "none")
_MODEL_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@-]{0,159}$")     # the runner's own check (code-runner maps.MODEL_RX)


def chosen_local() -> str:
    """The LOCAL model picked in Settings for a project's first map, or "" (then the runner's own model runs).
    Only a non-paid model of the registry counts (a cloud name never goes to the runner as a local one), and never
    an `eri*` name (reserved for the ERI Brain endpoint)."""
    from . import model_registry
    want = (_inst.getenv("CODE_MAPS_INITIAL_MODEL", "") or "").strip()
    if want.lower() in _LOCAL_WORDS or want.lower().startswith("eri") or not _MODEL_RX.match(want):
        return ""
    try:
        m = model_registry.load().models.get(want)
    except Exception:  # noqa: BLE001 - no registry = the runner's model
        return ""
    return want if m is not None and not m.paid else ""


def next_run(meta: Optional[Dict[str, Any]], settings_: Dict[str, Any], cloud: Optional[Dict[str, Any]],
             local_model: str) -> Dict[str, Any]:
    """What «Genera / Aggiorna» would run: `kind` initial | refresh, the
    model, and whether it is a cloud model."""
    if meta:
        return {"kind": "refresh", "model": local_model, "cloud": False}
    if cloud and (settings_ or {}).get("initial_model", "auto") == "auto":
        return {"kind": "initial", "model": cloud["id"], "label": cloud["label"], "upstream": cloud["upstream"],
                "vendor": cloud["vendor"], "cloud": True, "context_window": cloud["context_window"]}
    return {"kind": "initial", "model": chosen_local() or local_model, "cloud": False}


def choices(meta: Optional[Dict[str, Any]], settings_: Dict[str, Any], cloud: Optional[Dict[str, Any]],
            languages: Optional[list] = None) -> Dict[str, Any]:
    """The two models a person may pick for a run, the default one, and the
    languages: `cloud.available` false with `reason` no_key (no Claude key in
    the space) or policy (the project keeps everything local)."""
    policy = (settings_ or {}).get("initial_model", "auto") == "local"
    c: Dict[str, Any] = {"id": "cloud", "available": bool(cloud) and not policy}
    if cloud:
        c.update(label=cloud["label"], vendor=cloud["vendor"])
    if not c["available"]:
        c["reason"] = "policy" if cloud else "no_key"
    default = "cloud" if c["available"] and not meta else "local"
    langs = [x for x in (languages or LANGUAGES) if x in LANGUAGES] or list(LANGUAGES)
    return {"models": [{"id": "local", "available": True}, c], "default_model": default,
            "languages": langs, "language": str((settings_ or {}).get("language") or "")}


def resolve_run(choice: Optional[str], meta: Optional[Dict[str, Any]], settings_: Dict[str, Any],
                cloud: Optional[Dict[str, Any]], local_model: str) -> Dict[str, Any]:
    """The run for the person's choice (None = the default rule of `next_run`)."""
    if choice is None:
        return next_run(meta, settings_, cloud, local_model)
    kind = "refresh" if meta else "initial"
    if choice == "local":
        return {"kind": kind, "model": (chosen_local() if kind == "initial" else "") or local_model, "cloud": False}
    opt = choices(meta, settings_, cloud)["models"][1]
    if not opt["available"] or not cloud:
        if opt.get("reason") == "no_key":
            raise ApiError(422, "maps.cloud_no_key", "no Claude key in this space: add one in the settings")
        raise ApiError(422, "maps.cloud_policy", "this project keeps its maps on the local model")
    return {"kind": kind, "model": cloud["id"], "label": cloud["label"], "upstream": cloud["upstream"],
            "vendor": cloud["vendor"], "cloud": True, "context_window": cloud["context_window"]}


def _record_project(space_id: str, project_id: str, meta: Optional[Dict[str, Any]]) -> None:
    """SPEC §181.16: a finished run, local or cloud, on the project's budget
    (§106.3, source `maps`, ref = job id), once. Tokens are input + output
    without the prompt-cache reads (the run's own token cap counts the same:
    a local run re-reads its conversation at every call, millions of cached
    tokens that cost nothing); seconds = the run's wall time."""
    from . import work_budget
    if not isinstance(meta, dict) or not meta.get("job_id") or not meta.get("model"):
        return
    try:
        if work_budget.recorded("maps", str(meta["job_id"])):
            return
        work_budget.record(space_id, project_id, "maps", str(meta["job_id"]), str(meta["model"]),
                           int(meta.get("input_tokens") or 0), int(meta.get("output_tokens") or 0),
                           seconds=float(meta.get("duration_s") or 0),
                           person=str(meta.get("requested_by") or "") or None)
    except Exception:  # noqa: BLE001 - accounting never breaks the tab
        log.warning("maps: project usage of %s not recorded", meta.get("job_id"))


def record_runs(space_id: str, project_id: str, metas: Any) -> None:
    """Every finished run the runner still lists, on the project's budget
    (and a cloud one on the space's key), once each."""
    for m in metas or []:
        if isinstance(m, dict):
            _record_cloud(m)
            _record_project(space_id, project_id, m)


def budget_view(space_id: str, project_id: str) -> Dict[str, Any]:
    """What the maps cost the project this month, and whether a cloud run
    would be refused now (`cloud_blocked`: the project is over its budget)."""
    from . import work_budget
    use = work_budget.source_month(space_id, project_id, "maps")
    blocked = work_budget.over(space_id, project_id)
    return {**use, "month": time.strftime("%Y-%m"), "cloud_blocked": blocked}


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
                "can_draw": False, "status": st.get("status"), "meta": _public_meta(st.get("meta"), code),
                "diagrams": [public_diagram(m) for m in st.get("diagrams") or [] if isinstance(m, dict)]}
    st = await svc.runner("GET", f"/maps/{space_id}/{project_id}", params={"repo": folder})
    record_runs(space_id, project_id, [st.get("meta"), *(st.get("history") or []), *(st.get("diagrams") or [])])
    settings_ = st.get("settings") or {"initial_model": "auto"}
    cloud = initial_cloud(p)
    nxt = next_run(st.get("meta"), settings_, cloud, str(st.get("local_model") or ""))
    enabled = bool(st.get("enabled", True))
    return {**base, "choices": choices(st.get("meta"), settings_, cloud, st.get("languages")), "available": True,
            "enabled": enabled, "can_generate": code and enabled, "can_auto": code and enabled,
            "auto": auto_view(settings_, st.get("auto_state")),
            "can_manage": bool(p.space.manager), "settings": _public_settings(settings_), "next_run": nxt,
            "status": st.get("status"), "meta": _public_meta(st.get("meta"), code),
            "head": st.get("head"), "behind": st.get("behind"), "budget": budget_view(space_id, project_id),
            "history": [_public_meta(m, code) for m in st.get("history") or []],
            # P4 (SPEC §181.17): Archify's diagrams on demand
            "diagrams": [public_diagram(m) for m in st.get("diagrams") or [] if isinstance(m, dict)],
            "diagram_status": st.get("archify_status"), "can_draw": code and enabled,
            "diagram_types": list(DIAGRAM_TYPES), "diagram_model": settings_.get("diagram_model") or "local",
            "diagrams_max": st.get("archify_max")}


def public_diagram(m: Dict[str, Any]) -> Dict[str, Any]:
    """A diagram's meta as the clients see it (no agent report, no job ids)."""
    return {k: m[k] for k in DIAGRAM_FIELDS if m.get(k) is not None}


class GenerateIn(BaseModel):
    tool: str = "floorplan"
    model: Optional[str] = None          # local | cloud; None = the default rule
    language: Optional[str] = None       # LANGUAGES; None = the project's last choice


@router.post("/spaces/{space_id}/projects/{project_id}/maps/generate")
async def project_maps_generate(space_id: str, project_id: str, body: GenerateIn,
                                p: Principal = Depends(require_principal)):
    from .code import service as svc
    who = _in_space(p, space_id)
    _ids(space_id, project_id)
    if body.tool not in TOOLS:
        raise ApiError(422, "maps.bad_tool", f"unknown tool {body.tool!r}")
    if body.model is not None and body.model not in MODELS:
        raise ApiError(422, "maps.bad_model", "model: local or cloud")
    language = (body.language or "").strip().lower()
    if language and language not in LANGUAGES:
        raise ApiError(422, "maps.bad_language", f"language: one of {', '.join(LANGUAGES)}")
    project = await _project(space_id, project_id, who)
    svc.require_code(p)
    if not p.space.code_in(project_id):
        raise ApiError(403, "maps.code_forbidden", "generating a map needs the code permission on this project")
    folder = await _folder(project)
    if folder is None:
        raise ApiError(422, "maps.no_local_repo",
                       "the project has no local copy of its repository on this server")
    st = await svc.runner("GET", f"/maps/{space_id}/{project_id}")
    nxt = resolve_run(body.model, st.get("meta"), st.get("settings") or {}, initial_cloud(p),
                      str(st.get("local_model") or ""))
    job_in: Dict[str, Any] = {"space_id": space_id, "project_id": project_id, "repo": folder, "tool": body.tool,
                              "requested_by": spaces.person(p), "reason": "manual"}
    if language:
        job_in["language"] = language
    if nxt["cloud"]:
        from . import work_budget
        over = work_budget.over(space_id, project_id)
        if over:
            # SPEC §181.16: the project spent its budget: the run goes local, and says why
            nxt = {"kind": nxt["kind"], "model": str(st.get("local_model") or ""), "cloud": False,
                   "cloud_fallback": over}
            job_in["cloud_fallback"] = over
    if not nxt["cloud"] and nxt["kind"] == "initial" and nxt["model"] and nxt["model"] == chosen_local():
        job_in["model"] = nxt["model"]          # the local model picked in Settings (otherwise the runner's own)
    if nxt["cloud"]:
        from . import paid_models
        paid_models.ensure_budget(nxt["model"], spaces.person(p))        # 402 models.budget_exceeded
        job_in.update(model=nxt["model"], context_window=nxt.get("context_window") or 0, cloud=True)
    d = await svc.runner("POST", "/maps/jobs", json_body=job_in)
    return {"space_id": space_id, "project_id": project_id, "job": (d or {}).get("job"), "run": nxt}


class DiagramIn(BaseModel):
    question: str
    type: Optional[str] = None           # DIAGRAM_TYPES; None/"" = the agent chooses
    model: Optional[str] = None          # local | cloud; None = the project's last choice
    language: Optional[str] = None


async def draw(p: Principal, space_id: str, project_id: str, body: DiagramIn) -> Dict[str, Any]:
    """Queue ONE Archify diagram (the route and the chat tool): code
    permission from the person's own client, the project's folder, the
    model (cloud only with the key, the policy and the budgets)."""
    from .code import service as svc
    who = _in_space(p, space_id)
    _ids(space_id, project_id)
    question = " ".join(str(body.question or "").split())
    if not 3 <= len(question) <= 500:
        raise ApiError(422, "maps.bad_question", "the question needs 3 to 500 characters")
    dtype = (body.type or "").strip().lower()
    if dtype in ("auto",):
        dtype = ""
    if dtype and dtype not in DIAGRAM_TYPES:
        raise ApiError(422, "maps.bad_type", f"type: one of {', '.join(DIAGRAM_TYPES)}")
    if body.model is not None and body.model not in MODELS:
        raise ApiError(422, "maps.bad_model", "model: local or cloud")
    language = (body.language or "").strip().lower()
    if language and language not in LANGUAGES:
        raise ApiError(422, "maps.bad_language", f"language: one of {', '.join(LANGUAGES)}")
    project = await _project(space_id, project_id, who)
    svc.require_code(p)
    if not p.space.code_in(project_id):
        raise ApiError(403, "maps.code_forbidden", "drawing a diagram needs the code permission on this project")
    folder = await _folder(project)
    if folder is None:
        raise ApiError(422, "maps.no_local_repo", "the project has no local copy of its repository on this server")
    st = await svc.runner("GET", f"/maps/{space_id}/{project_id}")
    settings_ = st.get("settings") or {}
    choice = body.model or (settings_.get("diagram_model") or "local")
    try:
        run = resolve_run(choice, {"diagram": True}, settings_, initial_cloud(p), str(st.get("local_model") or ""))
    except ApiError as e:
        if body.model is not None:
            raise
        # the project's remembered cloud choice is no longer possible: local, and why
        run = {"kind": "diagram", "model": str(st.get("local_model") or ""), "cloud": False,
               "cloud_fallback": "policy" if e.code == "maps.cloud_policy" else "models.unavailable"}
    run["kind"] = "diagram"
    job_in: Dict[str, Any] = {"space_id": space_id, "project_id": project_id, "repo": folder, "tool": "archify",
                              "requested_by": spaces.person(p), "reason": "manual", "question": question,
                              "diagram": dtype}
    if language:
        job_in["language"] = language
    if run["cloud"]:
        from . import work_budget
        over = work_budget.over(space_id, project_id)
        if over:
            run = {"kind": "diagram", "model": str(st.get("local_model") or ""), "cloud": False,
                   "cloud_fallback": over}
    if run.get("cloud_fallback"):
        job_in["cloud_fallback"] = run["cloud_fallback"]
    if run["cloud"]:
        from . import paid_models
        paid_models.ensure_budget(run["model"], spaces.person(p))         # 402 models.budget_exceeded
        job_in.update(model=run["model"], context_window=run.get("context_window") or 0, cloud=True)
    d = await svc.runner("POST", "/maps/jobs", json_body=job_in)
    if body.model is not None and body.model != settings_.get("diagram_model"):
        await svc.runner("PUT", f"/maps/{space_id}/{project_id}/settings", json_body={"diagram_model": body.model})
    log.info("maps archify: %s/%s queued by %s (%s)", space_id, project_id, spaces.person(p),
             "cloud" if run["cloud"] else "local")
    return {"space_id": space_id, "project_id": project_id, "job": (d or {}).get("job"), "run": run}


@router.post("/spaces/{space_id}/projects/{project_id}/maps/archify")
async def project_diagram_new(space_id: str, project_id: str, body: DiagramIn,
                              p: Principal = Depends(require_principal)):
    return await draw(p, space_id, project_id, body)


def _slug(slug: str) -> str:
    if not _SLUG_RE.fullmatch(slug or ""):
        raise ApiError(404, "maps.not_found", "no such diagram")
    return slug


@router.get("/spaces/{space_id}/projects/{project_id}/maps/archify/{slug}")
async def project_diagram(space_id: str, project_id: str, slug: str, p: Principal = Depends(require_principal)):
    """One diagram for its readers: meta, the runner's receipt, the JSON IR."""
    who = _in_space(p, space_id)
    _ids(space_id, project_id)
    _slug(slug)
    await _project(space_id, project_id, who)
    return {"space_id": space_id, "project_id": project_id, **await diagram_data(space_id, project_id, slug)}


async def diagram_data(space_id: str, project_id: str, slug: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key, name in (("meta", "meta.json"), ("receipt", "receipt.json"), ("ir", "candidate.json")):
        raw = await _stored(space_id, project_id, f"archify/{slug}/{name}")
        try:
            out[key] = json.loads(raw)
        except ValueError:
            raise ApiError(404, "maps.unreadable", "the stored diagram is unreadable")
    out["meta"] = public_diagram({**(out["meta"] if isinstance(out["meta"], dict) else {}), "slug": slug})
    return out


@router.get("/spaces/{space_id}/projects/{project_id}/maps/archify/{slug}/view")
async def project_diagram_view(request: Request, space_id: str, project_id: str, slug: str,
                               p: Principal = Depends(require_principal)):
    """The diagram's standalone page for a sandboxed iframe: the artifacts'
    `html` policy (opaque origin, inline script only, no network)."""
    if getattr(p, "space", None) is None and _SPACE_RE.fullmatch(space_id or ""):
        p = await spaces.apply(p, space_id)          # an iframe carries no X-Brain-Space
    who = _in_space(p, space_id)
    _ids(space_id, project_id)
    _slug(slug)
    await _project(space_id, project_id, who)
    return _page(request, await _stored(space_id, project_id, f"archify/{slug}/diagram.html"))


@router.delete("/spaces/{space_id}/projects/{project_id}/maps/archify/{slug}")
async def project_diagram_delete(space_id: str, project_id: str, slug: str,
                                 p: Principal = Depends(require_principal)):
    from .code import service as svc
    who = _in_space(p, space_id)
    _ids(space_id, project_id)
    _slug(slug)
    await _project(space_id, project_id, who)
    if not p.space.code_in(project_id):
        raise ApiError(403, "maps.code_forbidden", "deleting a diagram needs the code permission on this project")
    await svc.runner("DELETE", f"/maps/{space_id}/{project_id}/archify/{slug}")
    return {"space_id": space_id, "project_id": project_id, "deleted": slug}


@router.get("/spaces/{space_id}/maps/options")
async def maps_options(space_id: str, p: Principal = Depends(require_principal)):
    """What a map of a NEW project could run on (before the project exists):
    the same `choices` as a project without a map."""
    _in_space(p, space_id)
    return {"space_id": space_id, **choices(None, {}, initial_cloud(p))}


class SettingsIn(BaseModel):
    initial_model: str


@router.put("/spaces/{space_id}/projects/{project_id}/maps/settings")
async def project_maps_settings(space_id: str, project_id: str, body: SettingsIn,
                                p: Principal = Depends(require_principal)):
    """The project's override: `local` = never a cloud model for this
    project, whoever generates (nothing leaves the server); `auto` = the
    person chooses per run. An owner or admin of the space (it decides where
    the space's code goes)."""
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
    return {"space_id": space_id, "project_id": project_id, "settings": _public_settings((d or {}).get("settings"))}


class AutoIn(BaseModel):
    auto: bool
    model: Optional[str] = None          # local | cloud; None = local


@router.put("/spaces/{space_id}/projects/{project_id}/maps/auto")
async def project_maps_auto(space_id: str, project_id: str, body: AutoIn,
                            p: Principal = Depends(require_principal)):
    """P2 (SPEC §181.15): turn the automatic refresh on or off. The code
    permission on the project, from the person's own client (the runs are
    theirs, as «Genera» would be). The local model unless `model: cloud` —
    the space's Claude BYOK model, refused without a key or under the
    project's local policy; its budget is checked now and at every run."""
    from .code import service as svc
    who = _in_space(p, space_id)
    _ids(space_id, project_id)
    if body.model is not None and body.model not in MODELS:
        raise ApiError(422, "maps.bad_model", "model: local or cloud")
    project = await _project(space_id, project_id, who)
    svc.require_code(p)
    if not p.space.code_in(project_id):
        raise ApiError(403, "maps.code_forbidden", "automatic maps need the code permission on this project")
    patch: Dict[str, Any] = {"auto": bool(body.auto)}
    if body.auto:
        folder = await _folder(project)
        if folder is None:
            raise ApiError(422, "maps.no_local_repo",
                           "the project has no local copy of its repository on this server")
        patch.update(auto_repo=folder, auto_by=spaces.person(p), auto_model="local", clear_auto_cloud=True)
        if body.model == "cloud":
            st = await svc.runner("GET", f"/maps/{space_id}/{project_id}")
            run = resolve_run("cloud", st.get("meta"), st.get("settings") or {}, initial_cloud(p),
                              str(st.get("local_model") or ""))
            from . import paid_models
            paid_models.ensure_budget(run["model"], spaces.person(p))     # 402 models.budget_exceeded
            patch.pop("clear_auto_cloud")
            patch.update(auto_model="cloud", auto_cloud={"model": run["model"],
                                                         "context_window": run.get("context_window") or 0})
    d = await svc.runner("PUT", f"/maps/{space_id}/{project_id}/settings", json_body=patch)
    settings_ = (d or {}).get("settings") or {}
    log.info("maps auto: %s/%s %s by %s (%s)", space_id, project_id, "on" if body.auto else "off",
             spaces.person(p), patch.get("auto_model") or "-")
    return {"space_id": space_id, "project_id": project_id, "auto": auto_view(settings_, None),
            "settings": _public_settings(settings_)}


@internal.post("/v1/code/internal/maps")
async def maps_internal(request: Request, body: Dict[str, Any] = Body(default={})):
    """code-runner only (bearer CODE_RUNNER_TOKEN), SPEC §181.15. `check`:
    the model of an automatic cloud run is still a paid model of this server
    (enabled) and its provider has budget left (402 otherwise: the runner
    then runs it on the local model). `record`: a finished cloud run's
    tokens on the space's key, once per job."""
    from . import paid_models
    from .code import service as svc
    want = svc.cfg().get("token") or ""
    got = request.headers.get("authorization") or ""
    if not want or not hmac.compare_digest(got.encode(), f"Bearer {want}".encode()):
        raise ApiError(401, "code.runner_only", "code-runner's bearer required")
    _ids(str(body.get("space_id") or ""), str(body.get("project_id") or ""))
    op = body.get("op")
    if op == "check":
        mid = str(body.get("model") or "")
        m = paid_models.model(mid) if mid else None
        if m is None or not m.get("enabled"):
            raise ApiError(422, "models.unavailable", "this model is no longer available")
        paid_models.ensure_budget(mid, str(body.get("requested_by") or ""))  # 402 models.budget_exceeded
        from . import work_budget
        over = work_budget.over(body["space_id"], body["project_id"])
        if over:                                       # SPEC §181.16: the project's own budget
            raise ApiError(402, over, "the project is over its monthly budget")
        return {"ok": True}
    if op == "record":
        meta = body.get("meta") if isinstance(body.get("meta"), dict) else {}
        record_runs(body["space_id"], body["project_id"], [meta])
        return {"ok": True}
    raise ApiError(422, "maps.bad_op", "op: check or record")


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
    if tool not in TOOLS:
        raise ApiError(404, "maps.not_found", "no such map")
    if getattr(p, "space", None) is None and _SPACE_RE.fullmatch(space_id or ""):
        p = await spaces.apply(p, space_id)          # an iframe carries no X-Brain-Space
    who = _in_space(p, space_id)
    _ids(space_id, project_id)
    await _project(space_id, project_id, who)        # the project's read permission
    page = floorplan_view(await _stored(space_id, project_id, "floorplan/index.html"),
                          health=bool(p.space.code_in(project_id)))
    return _page(request, page)


def _page(request: Request, page: str) -> Response:
    """A stored page as served: the artifacts' `html` policy, no caching, gzip."""
    from .artifacts import render
    body = page.encode()
    hdrs = dict(render.headers("html", ""))
    hdrs["Cache-Control"] = "private, no-store"
    hdrs["Vary"] = "Accept-Encoding"
    if "gzip" in request.headers.get("accept-encoding", ""):
        body = gzip.compress(body, compresslevel=5)
        hdrs["Content-Encoding"] = "gzip"
    return Response(body, media_type="text/html; charset=utf-8", headers=hdrs)
