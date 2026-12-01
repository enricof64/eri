# SPDX-License-Identifier: AGPL-3.0-only
"""The ONE list of local models and their per-surface settings (owner-edited, on the web).

ERI Chat, ERI Code and QuERI show the SAME local models. The owner adds or edits a model in one place
(Settings, «Local models») and all three surfaces follow:

* **Seed**: `ASSIST_CHAT_MODELS` / `ASSIST_CODE_MODELS` (env, see `model_registry`) name the models the
  server starts with. A model in `ASSIST_CHAT_MODELS` is on all three surfaces unless its row says
  `uses` otherwise; `ASSIST_CODE_MODELS` rows are code-only (and QuERI) as before; the same id in both
  lists is ONE model (the uses are united), no longer an error.
* **Stored values win**: what the owner saves in the settings page is kept in `LOCAL_MODELS_STORE`
  (`/data/local_models.json`) and overrides the seed: per model, the switches «visible in Chat / Code /
  QuERI», the people it is limited to (empty = everybody, the household default), sampling overrides of
  that model; per surface, the default model and the sampling parameters.
* **Discovery**: the models the UI offers are read from LiteLLM (`/model/info`), never hard-coded. A
  discovered model enters the registry when the owner switches a surface on for it.

Sampling (local models only: an API model keeps its provider's defaults). Resolution, last wins:

    global default of the surface  <  the model's own default  <  the surface setting  <  the request

«The request» is what a client sends itself (a QuERI flag, a person's own style profile, SPEC §199): it
is never overridden. Structured calls (extraction, condensation, pointing) keep their own fixed
temperature and never come here. Values are clamped to `RANGES` on write. Changes are picked up
without a restart: the store's mtime is part of the registry cache key, and a write resets it.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from typing import Any, Dict, List, Optional

log = logging.getLogger("brain-assist.local_models")

SURFACES = ("chat", "code", "queri")
MODES = ("plain", "think")
#: the parameters llama.cpp / ik-llama honour through the OpenAI API (`top_k`, `min_p`, `repeat_penalty` are
#: llama.cpp's own extras, which LiteLLM forwards as they are). (min, max, integer?)
RANGES: Dict[str, tuple] = {
    "temperature": (0.0, 2.0, False),
    "top_p": (0.0, 1.0, False),
    "top_k": (0, 200, True),
    "min_p": (0.0, 1.0, False),
    "presence_penalty": (-2.0, 2.0, False),
    "repeat_penalty": (0.5, 2.0, False),
}
#: the thinking temperature of ERI Chat is 1.0 (owner decision 2026-12-01: the vendor / ThinkingCap guidance, temp 1.0,
#: top_p 0.95, top_k 20, min_p 0). Code and QuERI are lower: code wants steadier output.
DEFAULT_SAMPLING: Dict[str, Dict[str, Dict[str, float]]] = {
    "chat": {"plain": {"temperature": 0.6, "top_p": 0.95, "top_k": 20},
             "think": {"temperature": 1.0, "top_p": 0.95, "top_k": 20, "min_p": 0.0}},
    "code": {"plain": {"temperature": 0.3, "top_p": 0.95, "top_k": 20},
             "think": {"temperature": 0.6, "top_p": 0.95, "top_k": 20, "min_p": 0.0}},
    "queri": {"plain": {"temperature": 0.3, "top_p": 0.95, "top_k": 20},
              "think": {"temperature": 0.6, "top_p": 0.95, "top_k": 20, "min_p": 0.0}},
}
MAX_USERS = 50
_ID_RX = re.compile(r"^[a-z0-9][a-z0-9._:/-]{0,79}$")
_LOCK = asyncio.Lock()
_CACHE: Dict[str, Any] = {}


class LocalModelsError(ValueError):
    pass


def _path() -> str:
    return os.getenv("LOCAL_MODELS_STORE", "/data/local_models.json")


def _stamp() -> Any:
    try:
        st = os.stat(_path())
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def version() -> Any:
    """Part of the registry's cache key: a change of the store is seen by every worker without a restart."""
    return _stamp()


def _empty() -> Dict[str, Any]:
    return {"models": {}, "defaults": {}, "sampling": {}}


def state() -> Dict[str, Any]:
    stamp = _stamp()
    if _CACHE.get("stamp") == stamp and "doc" in _CACHE:
        return _CACHE["doc"]
    doc = _empty()
    if stamp is not None:
        try:
            with open(_path(), encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                doc["models"] = {k: v for k, v in (raw.get("models") or {}).items() if isinstance(v, dict)}
                doc["defaults"] = {k: str(v) for k, v in (raw.get("defaults") or {}).items() if k in SURFACES and v}
                doc["sampling"] = {k: v for k, v in (raw.get("sampling") or {}).items()
                                   if k in SURFACES and isinstance(v, dict)}
        except (OSError, ValueError):
            log.exception("local models store unreadable: %s", _path())
    _CACHE.update(stamp=stamp, doc=doc)
    return doc


def _save(doc: Dict[str, Any]) -> None:
    path = _path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, path)
    _CACHE.clear()
    try:
        from . import model_registry
        model_registry.reset()
    except Exception:  # noqa: BLE001 - the mtime in the cache key covers it anyway
        pass


# ── per-model switches ──────────────────────────────────────────────────────

def stored(model_id: str) -> Optional[Dict[str, Any]]:
    return state()["models"].get(model_id)


def surface_ok(model_id: str, surface: str) -> bool:
    """Is the model switched on for `surface`? A model the owner never touched is on everywhere."""
    row = stored(model_id)
    if not row:
        return True
    v = row.get(surface)
    return True if v is None else bool(v)


def person_ok(model_id: str, person: str) -> bool:
    """Local models are for the whole household unless the owner limited this one to some people."""
    row = stored(model_id)
    users = (row or {}).get("users")
    if not users:
        return True
    return (person or "").strip().lower() in {str(u).lower() for u in users}


def default_for(surface: str) -> Optional[str]:
    return state()["defaults"].get(surface) or None


# ── sampling ────────────────────────────────────────────────────────────────

def _clean(values: Any) -> Dict[str, float]:
    """Keep the known parameters, clamp them to their range. Anything not a number is an error."""
    out: Dict[str, float] = {}
    for k, v in (values or {}).items():
        if k not in RANGES:
            raise LocalModelsError(f"unknown sampling parameter {k!r} (one of {', '.join(RANGES)})")
        if v is None or v == "":
            continue
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise LocalModelsError(f"{k} must be a number")
        lo, hi, integer = RANGES[k]
        x = min(max(float(v), lo), hi)
        out[k] = int(round(x)) if integer else round(x, 4)
    return out


def sampling_for(surface: str, model_id: Optional[str], thinking: bool) -> Dict[str, float]:
    """The sampling parameters of a LOCAL model on `surface`: global default < the model's own < the surface
    setting. A client's own explicit value is applied by the caller on top (it is never overridden)."""
    mode = "think" if thinking else "plain"
    out = dict(DEFAULT_SAMPLING.get(surface, DEFAULT_SAMPLING["chat"])[mode])
    st = state()
    mrow = (st["models"].get(model_id or "") or {}).get("sampling") or {}
    out.update(mrow.get(mode) or {})
    out.update(((st["sampling"].get(surface) or {}).get(mode)) or {})
    return out


def sampling_view() -> Dict[str, Any]:
    st = state()
    return {s: {m: {"effective": sampling_for(s, None, m == "think"),
                    "default": dict(DEFAULT_SAMPLING[s][m]),
                    "stored": dict(((st["sampling"].get(s) or {}).get(m)) or {})}
                for m in MODES} for s in SURFACES}


# ── writes (owner only: the router checks) ──────────────────────────────────

def _audit(actor: str, what: str, **detail: Any) -> None:
    log.info("AUDIT local_models actor=%s %s %s", actor, what, json.dumps(detail, ensure_ascii=False, sort_keys=True))


async def patch_model(actor: str, model_id: str, patch: Dict[str, Any]) -> Dict[str, Any]:
    if not _ID_RX.match(model_id or ""):
        raise LocalModelsError("invalid model id")
    async with _LOCK:
        doc = json.loads(json.dumps(state()))
        row = doc["models"].setdefault(model_id, {})
        for s in SURFACES:
            if s in patch and patch[s] is not None:
                row[s] = bool(patch[s])
        if "users" in patch:
            users = [str(u).strip().lower() for u in (patch["users"] or []) if str(u).strip()]
            if len(users) > MAX_USERS:
                raise LocalModelsError("too many people")
            if users:
                row["users"] = sorted(set(users))
            else:
                row.pop("users", None)
        if "sampling" in patch:
            samp = {}
            for m in MODES:
                vals = _clean((patch["sampling"] or {}).get(m))
                if vals:
                    samp[m] = vals
            if samp:
                row["sampling"] = samp
            else:
                row.pop("sampling", None)
        _save(doc)
    _audit(actor, "model", id=model_id, patch=patch)
    return row


async def put_sampling(actor: str, surface: str, values: Dict[str, Any]) -> Dict[str, Any]:
    if surface not in SURFACES:
        raise LocalModelsError(f"surface must be one of {', '.join(SURFACES)}")
    new = {}
    for m in MODES:
        vals = _clean(values.get(m))
        if vals:
            new[m] = vals
    async with _LOCK:
        doc = json.loads(json.dumps(state()))
        if new:
            doc["sampling"][surface] = new
        else:
            doc["sampling"].pop(surface, None)
        _save(doc)
    _audit(actor, "sampling", surface=surface, values=new)
    return new


async def put_defaults(actor: str, defaults: Dict[str, Optional[str]]) -> Dict[str, str]:
    async with _LOCK:
        doc = json.loads(json.dumps(state()))
        for s, v in defaults.items():
            if s not in SURFACES:
                raise LocalModelsError(f"surface must be one of {', '.join(SURFACES)}")
            if v:
                if not _ID_RX.match(v):
                    raise LocalModelsError("invalid model id")
                doc["defaults"][s] = v
            else:
                doc["defaults"].pop(s, None)
        _save(doc)
    _audit(actor, "defaults", defaults=defaults)
    return doc["defaults"]


# ── discovery (LiteLLM + llama-swap), for the settings page ─────────────────

_SIZE_RX = re.compile(r"(?<![a-z0-9])(\d{1,3}(?:\.\d)?)b(?![a-z])", re.I)
_NOT_CHAT = ("embedding", "audio_transcription", "audio_speech", "image_generation", "rerank", "moderation")


#: a direct (llama-swap / LLM) model is a ROLE nickname: `local`, `local-nothink`, `local-keyboard`, `local-uncensored`.
#: `eri-*` is reserved for API models that point at the Brain (the harness), see docs/operate/model-names.md
NICKNAME_RX = re.compile(r"^local(-[a-z0-9][a-z0-9-]{0,30})?$")
#: weights do not belong in a nickname (the owner swaps the model behind it): a warning, never an error
_WEIGHT_WORDS = ("qwen", "gemma", "llama", "mistral", "heretic", "thinkingcap", "deepseek", "phi", "glm", "gpt-oss")


def check_nickname(name: str) -> List[str]:
    """Warnings for a valid nickname; LocalModelsError when it breaks the convention."""
    name = (name or "").strip()
    if name.startswith("eri-") or name == "eri":
        raise LocalModelsError("eri-* is reserved for API models that point at the Brain; a direct model is local[-role]")
    if not NICKNAME_RX.match(name):
        raise LocalModelsError("a nickname is `local` or `local-<role>` (lowercase letters, digits, dashes)")
    hits = [w for w in _WEIGHT_WORDS if w in name]
    return [f"the name mentions the weights ({', '.join(hits)}): a nickname names a role, the model behind it can change"] if hits else []


def thinking_defaults(deployment: Dict[str, Any]) -> Dict[str, Any]:
    """The thinking parameters that belong to the nickname itself (`local-nothink` = enable_thinking false)."""
    params = deployment.get("litellm_params") or {}
    out: Dict[str, Any] = {}
    for src in (params.get("extra_body") or {}, params):
        kw = (src.get("chat_template_kwargs") if isinstance(src, dict) else None) or {}
        for k in ("enable_thinking", "reasoning_effort"):
            if k in kw:
                out[k] = kw[k]
    if "reasoning_effort" in params:
        out["reasoning_effort"] = params["reasoning_effort"]
    return out


def swap_id(upstream: str) -> str:
    """`openai/qwen38-27b` -> `qwen38-27b`: the llama-swap model id behind a LiteLLM deployment."""
    return upstream.split("/", 1)[1] if "/" in upstream else upstream


def describe(deployment: Dict[str, Any], loaded: Optional[set]) -> Optional[Dict[str, Any]]:
    """One LiteLLM deployment as a settings row, or None when it is not a local chat model."""
    alias = str(deployment.get("model_name") or "")
    info = deployment.get("model_info") or {}
    params = deployment.get("litellm_params") or {}
    if not alias or info.get("eri_paid") or str(info.get("mode") or "chat") in _NOT_CHAT:
        return None
    upstream = str(params.get("model") or alias)
    kind = upstream.split("/", 1)[0] if "/" in upstream else ""
    if kind in ("anthropic", "openrouter", "gemini", "mistral", "azure", "bedrock", "vertex_ai"):
        return None
    name = upstream.rsplit("/", 1)[-1]
    m = _SIZE_RX.search(name) or _SIZE_RX.search(alias)
    return {"id": alias, "upstream": upstream, "model": swap_id(upstream), "deployment": info.get("id") or "",
            "thinking": thinking_defaults(deployment),
            "vision": bool(info.get("supports_vision")),
            "size": (m.group(1) + "B") if m else None,
            "mtp": bool(info.get("eri_mtp")) or "mtp" in name.lower(),
            "loaded": (name in loaded or alias in loaded) if loaded is not None else None}


async def discover() -> Dict[str, Any]:
    """`{models: [...], problem}`: best effort. LiteLLM says which models exist; llama-swap (`/running`) says which
    are loaded now. Size and MTP come from the name (LiteLLM has no such field): a hint, not a measurement."""
    from . import http, paid_models
    from .config import settings
    url, admin = paid_models.litellm_admin()
    key = admin or settings().litellm_key
    problem = None
    rows: List[Dict[str, Any]] = []
    try:
        r = await http.client().get(f"{url}/model/info", timeout=15,
                                    headers={"Authorization": f"Bearer {key}"} if key else {})
        if r.status_code >= 300:
            problem = f"LiteLLM refused the model list (HTTP {r.status_code})"
        else:
            rows = [x for x in (r.json().get("data") or []) if isinstance(x, dict)]
    except Exception as e:  # noqa: BLE001
        problem = f"LiteLLM unreachable ({type(e).__name__})"
    loaded: Optional[set] = None
    swap = os.getenv("LLAMA_SWAP_URL", "http://llama-swap:8080").rstrip("/")
    try:
        r = await http.client().get(f"{swap}/running", timeout=5)
        if r.status_code < 300:
            loaded = {str(x.get("model")) for x in (r.json().get("running") or []) if isinstance(x, dict)}
    except Exception:  # noqa: BLE001 - llama-swap is optional: «loaded» stays unknown
        loaded = None
    swap_models: List[str] = []
    try:
        r = await http.client().get(f"{swap}/v1/models", timeout=5)
        if r.status_code < 300:
            swap_models = sorted({str(x.get("id")) for x in (r.json().get("data") or []) if isinstance(x, dict) and x.get("id")})
    except Exception:  # noqa: BLE001 - the list of models to choose from is then empty
        swap_models = []
    seen, out = set(), []
    for d in rows:
        row = describe(d, loaded)
        if row and row["id"] not in seen:
            seen.add(row["id"])
            out.append(row)
    return {"models": sorted(out, key=lambda x: x["id"]), "swap_models": swap_models, "problem": problem,
            "ts": time.time()}


async def set_nickname_model(actor: str, nickname: str, model: str, create: bool = False) -> Dict[str, Any]:
    """Point the nickname at another llama-swap model through LiteLLM's own API (`STORE_MODEL_IN_DB`: no restart).
    `create` registers a NEW nickname with the connection settings of an existing local one."""
    from . import paid_models
    warnings = check_nickname(nickname)
    if not _ID_RX.match(model or ""):
        raise LocalModelsError("invalid model id")
    found = await discover()
    if found["swap_models"] and model not in found["swap_models"]:
        raise LocalModelsError(f"llama-swap has no model {model!r}")
    cur = next((m for m in found["models"] if m["id"] == nickname), None)
    if cur is None and not create:
        raise LocalModelsError(f"no nickname {nickname!r}")
    rows = await paid_models._deployments()
    by_name = {d.get("model_name"): d for d in rows}
    if cur is not None:
        lid = cur.get("deployment")
        if not lid:
            raise LocalModelsError("LiteLLM reports no deployment id: change it in LiteLLM")
        r = await paid_models._admin_call("PATCH", f"/model/{lid}/update", json={
            "litellm_params": {"model": f"openai/{model}"}})
    else:
        template = next((by_name[m["id"]] for m in found["models"] if m["id"] in by_name
                         and (by_name[m["id"]].get("litellm_params") or {}).get("api_base")), None)
        if template is None:
            raise LocalModelsError("no existing local model to copy the connection from")
        params = {**template["litellm_params"], "model": f"openai/{model}"}
        r = await paid_models._admin_call("POST", "/model/new", json={
            "model_name": nickname, "litellm_params": params, "model_info": {"eri_local": True}})
    if r.status_code >= 300:
        raise LocalModelsError(f"LiteLLM refused the change (HTTP {r.status_code}); the mapping needs STORE_MODEL_IN_DB")
    _audit(actor, "nickname", nickname=nickname, model=model, created=cur is None)
    return {"nickname": nickname, "model": model, "warnings": warnings}
