# SPDX-License-Identifier: AGPL-3.0-only
"""Settings → «Local models»: the one list and the per-surface sampling (owner only). See `local_models`.

    GET   /v1/models/local                    the models of the ONE configured LLM endpoint (`GET /v1/models`) + stored choices, defaults, sampling, ranges
    PATCH /v1/models/local/models/{id}        {label?, chat?, code?, queri?, users?, sampling?, sampling_model?, sampling_reset?}
    PUT   /v1/models/local/sampling/{surface} {plain?: {...}, think?: {...}}  (empty = back to the defaults)
    PUT   /v1/models/local/defaults           {chat?, code?, queri?}  ('' clears)
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from . import authz, local_models, model_registry, model_sampling
from .auth import Principal, require_principal
from .config import settings
from .errors import ApiError

router = APIRouter(prefix="/v1/models/local")
OWNER_VARS = ("LOCAL_MODEL_OWNERS", "OPS_OWNERS")


def _owner(p: Principal) -> str:
    if not authz.is_owner(p, *OWNER_VARS):
        raise ApiError(403, "models.forbidden", "only an owner can edit the local models")
    return p.user_id


def _fail(e: Exception) -> ApiError:
    return ApiError(422, "models.invalid", str(e))


def _reasoning_view(mid: str, m: Any, st: Dict[str, Any]) -> Dict[str, Any]:
    """SPEC §828: the levels the model offers, the default the owner saved (`default_reasoning_level`, '' = the class
    default) and the one in force, so the page offers only what the model supports."""
    from . import model_registry as mr
    th = mr.auto_thinking() if mid == settings().model_default else (dict(m.thinking) if m else {})
    c = mr.caps(th)
    return {"reasoning_options": c["reasoning_options"], "can_disable_thinking": c["can_disable_thinking"],
            "default_reasoning_level": (st["models"].get(mid) or {}).get("default_reasoning") or "",
            "effective_reasoning_level": c["default_reasoning_option"],
            "reasoning_options_detail": c["reasoning_options_detail"]}


async def _document() -> Dict[str, Any]:
    found = await local_models.discover()
    st = local_models.state()
    by_id = {m["id"]: m for m in found["models"]}
    try:
        reg = model_registry.load()
    except model_registry.RegistryError:
        reg = None
    for mid, m in (reg.models.items() if reg else ()):
        if m.paid:
            by_id.pop(mid, None)        # an API model has its own page (Settings > My models), not this list
        elif mid not in by_id and mid in {r["id"] for r in model_registry.local_rows()}:
            by_id[mid] = {"id": mid, "name": "", "vision": m.vision, "size": None, "context": None}
    for mid in st["models"]:
        by_id.setdefault(mid, {"id": mid, "name": "", "vision": False, "size": None, "context": None})
    rows = []
    for mid, d in sorted(by_id.items()):
        m = reg.models.get(mid) if reg else None
        row = {**d,
               "label": m.label if m else model_registry.display_name(d.get("name") or mid, False),
               "in_registry": bool(m), "vision": bool(d.get("vision") or (m and m.vision)),
               "surfaces": {s: bool(m is not None and local_models.surface_ok(mid, s) and (
                   (s == "chat" and "chat" in m.uses) or (s != "chat" and "code" in m.uses))) for s in
                   local_models.SURFACES},
               "users": (st["models"].get(mid) or {}).get("users") or [],
               **_reasoning_view(mid, m, st),
               "sampling_params": (st["models"].get(mid) or {}).get("sampling") or {},
               "sampling": model_sampling.settings_view(mid, reg)}      # SPEC §842: the model's temperature record
        rows.append(row)
    return {"models": rows, "defaults": st["defaults"], "sampling": local_models.sampling_view(),
            "ranges": {k: {"min": v[0], "max": v[1], "integer": v[2]} for k, v in local_models.RANGES.items()},
            "surfaces": list(local_models.SURFACES), "problem": found.get("problem"),
            "note": "Seed rows (ASSIST_CHAT_MODELS / ASSIST_CODE_MODELS) are the defaults; what is saved here overrides them."}


@router.get("")
async def get_local(p: Principal = Depends(require_principal)):
    _owner(p)
    return await _document()


class ModelPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: Optional[str] = None
    chat: Optional[bool] = None
    code: Optional[bool] = None
    queri: Optional[bool] = None
    users: Optional[list] = None
    default_reasoning_level: Optional[str] = Field(None, max_length=8)     # SPEC §828: off | a level | "" = class default
    sampling: Optional[Dict[str, Dict[str, Any]]] = None
    # SPEC §842: the model's temperature record (default_thinking, default_nothink, min, max, adjustable) and its reset
    sampling_model: Optional[Dict[str, Any]] = None
    sampling_reset: Optional[str] = Field(None, max_length=8)


@router.patch("/models/{mid:path}")
async def patch_model(mid: str, req: ModelPatch, p: Principal = Depends(require_principal)):
    who = _owner(p)
    try:
        await local_models.patch_model(who, mid, req.model_dump(exclude_unset=True))
    except local_models.LocalModelsError as e:
        raise _fail(e)
    return await _document()


class SamplingPut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plain: Optional[Dict[str, Any]] = None
    think: Optional[Dict[str, Any]] = None


@router.put("/sampling/{surface}")
async def put_sampling(surface: str, req: SamplingPut, p: Principal = Depends(require_principal)):
    who = _owner(p)
    try:
        await local_models.put_sampling(who, surface, req.model_dump())
    except local_models.LocalModelsError as e:
        raise _fail(e)
    return await _document()


class DefaultsPut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    chat: Optional[str] = None
    code: Optional[str] = None
    queri: Optional[str] = None


@router.put("/defaults")
async def put_defaults(req: DefaultsPut, p: Principal = Depends(require_principal)):
    who = _owner(p)
    try:
        await local_models.put_defaults(who, req.model_dump(exclude_unset=True))
    except local_models.LocalModelsError as e:
        raise _fail(e)
    return await _document()
