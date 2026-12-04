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
* **Discovery**: the models the UI offers are what the ONE configured OpenAI-compatible endpoint lists on
  `GET /v1/models` (any server: LiteLLM, llama-swap, vLLM, Ollama...), never hard-coded and never managed from here.
  A discovered model enters the registry when the owner switches a surface on for it.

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
#: SPEC §842: the CHAT temperature is the model's own setting (`model_sampling`, Settings > Models > Sampling) and wins over
#: the `temperature` of the chat rows below, which only stay for the other parameters (top_p, top_k, min_p) and for what a
#: caller outside a chat turn reads. Code and QuERI keep their own temperatures: code wants steadier output.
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
        if "label" in patch:
            label = str(patch["label"] or "").strip()[:60]
            if label:
                row["label"] = label
            else:
                row.pop("label", None)
        if "default_reasoning_level" in patch:        # SPEC §828: `off` or a level; empty = the class default
            d = str(patch["default_reasoning_level"] or "").strip().lower()
            if d and d not in ("off", "minimal", "low", "medium", "high", "xhigh", "max"):
                raise LocalModelsError("default reasoning must be off or a level")
            if d:
                row["default_reasoning"] = d
            else:
                row.pop("default_reasoning", None)
        if "users" in patch:
            users = [str(u).strip().lower() for u in (patch["users"] or []) if str(u).strip()]
            if len(users) > MAX_USERS:
                raise LocalModelsError("too many people")
            if users:
                row["users"] = sorted(set(users))
            else:
                row.pop("users", None)
        if patch.get("sampling_reset") or patch.get("sampling_model") is not None:
            _patch_sampling_model(row, model_id, patch)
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


def _patch_sampling_model(row: Dict[str, Any], model_id: str, patch: Dict[str, Any]) -> None:
    """SPEC §842: the model's temperature record (`sampling_model`: default_thinking, default_nothink, min, max,
    adjustable) or its reset: `vendor` = our two defaults become the vendor's figures, `default` = drop the owner's edits."""
    from . import model_sampling
    reset = str(patch.get("sampling_reset") or "")
    if reset not in ("", "vendor", "default"):
        raise LocalModelsError("sampling_reset must be 'vendor' or 'default'")
    new: Dict[str, Any] = {} if reset == "default" else dict(row.get("sampling_model") or {})
    if reset == "vendor":
        v = model_sampling.vendor_values(model_id)
        if v is None:
            raise LocalModelsError("this model has no vendor recommendation to go back to")
        new.update(v)
    try:
        new.update(model_sampling.clean_patch(patch.get("sampling_model") or {}))
    except ValueError as e:
        raise LocalModelsError(str(e))
    lo = new.get("min", model_sampling.LOCAL_DEFAULT["min"])
    hi = new.get("max", model_sampling.LOCAL_DEFAULT["max"])
    if lo > hi:
        raise LocalModelsError("min must not be above max")
    if new:
        row["sampling_model"] = new
    else:
        row.pop("sampling_model", None)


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


# ── discovery: ONE OpenAI-compatible endpoint, `GET /v1/models` ──────────────
# ERI Brain never manages the LLM layer (llama-swap, LiteLLM, vLLM, Ollama...): it connects to one endpoint
# (`LLM_BASE_URL` + `LLM_API_KEY`, see config) and lists what it offers. Extra fields some servers add to
# `/v1/models` are used when present and ignored when not.

_SIZE_RX = re.compile(r"(?<![a-z0-9])(\d{1,3}(?:\.\d)?)b(?![a-z])", re.I)
#: not a chat model (embedding, speech, rerank...): left out of the list, by the server's own `type`/`mode` when it
#: says, else by name
_NOT_CHAT_KIND = {"embedding", "embeddings", "rerank", "audio_transcription", "audio_speech", "tts", "stt", "image_generation"}
_NOT_CHAT_NAME = re.compile(r"(embed|rerank|whisper|(^|[-_/])tts|(^|[-_/])stt|speech|parakeet|(^|[-_/])bge)", re.I)


def describe(item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """One `/v1/models` entry as a settings row, or None when it is not a chat model. Only `id` is required; `name`,
    `max_model_len` / `context_length`, `capabilities` and `modalities` are read when the server sends them."""
    mid = str(item.get("id") or "")
    kind = str(item.get("type") or item.get("mode") or "").lower()
    if not mid or kind in _NOT_CHAT_KIND or _NOT_CHAT_NAME.search(mid):
        return None
    caps = [str(c).lower() for c in (item.get("capabilities") or []) if isinstance(c, (str, int))]
    mods = item.get("modalities") or (item.get("architecture") or {}).get("input_modalities") or []
    ctx = next((item[k] for k in ("max_model_len", "context_length", "context_window", "n_ctx")
                if isinstance(item.get(k), int) and item[k] > 0), None)
    m = _SIZE_RX.search(mid)
    return {"id": mid, "name": str(item.get("name") or "")[:80],
            "vision": "vision" in caps or "image" in [str(x).lower() for x in mods if isinstance(x, str)],
            "size": (m.group(1) + "B") if m else None, "context": ctx}


async def discover() -> Dict[str, Any]:
    """`{models, problem}` from the one configured endpoint. A server that does not answer is a `problem` text for the
    page, never an exception: the list then shows what is already in the registry."""
    from . import http
    from .config import settings
    base, key = settings().litellm_base, settings().litellm_key
    problem, rows = None, []
    try:
        r = await http.client().get(f"{base}/models", timeout=15,
                                    headers={"Authorization": f"Bearer {key}"} if key else {})
        if r.status_code >= 300:
            problem = f"the LLM endpoint refused the model list (HTTP {r.status_code})"
        else:
            data = r.json()
            rows = [x for x in (data.get("data") if isinstance(data, dict) else None) or [] if isinstance(x, dict)]
    except Exception as e:  # noqa: BLE001
        problem = f"the LLM endpoint is unreachable ({type(e).__name__})"
    seen, out = set(), []
    for item in rows:
        row = describe(item)
        if row and row["id"] not in seen:
            seen.add(row["id"])
            out.append(row)
    return {"models": sorted(out, key=lambda x: x["id"]), "problem": problem, "ts": time.time()}
