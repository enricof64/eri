# SPDX-License-Identifier: MPL-2.0
"""Settings → Models → «Background jobs»: the model and the thinking option of each background job (SPEC 840).

    GET /v1/models/jobs                    owner: the default of all jobs, the jobs (own override or inherit, effective) + the models
    PUT /v1/models/jobs/{job}              owner: {model: <registry id>|"default", reasoning?: <option id>|""}; `default` = all jobs
    GET /v1/internal/job-models/{job}      service token: the resolved choice for eri-brain-api / eri-brain-ingest (`brain_core.job_models`)

The job list is `brain_core.job_models.JOBS`. The store (`JOB_MODELS_STORE`, default `/data/job_models.json`) holds the default of all jobs and the per-job
overrides. Order: the job's override > the default > the built-in default (the install's batch role). The per-job
environment variables are not read; they are copied once into the store on the first start (`_seed`).
The thinking options are the model's own record (`model_registry.caps`, SPEC 839): a level the chosen model does not
offer resolves to the model's default, never an error and never forwarded. Callers of a thinking model read the final
`content`, never `reasoning_content`; `resolve()` returns the `max_tokens` floor that makes room for the thought.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from brain_core import job_models as spec
from brain_core import llm_guard

from . import authz, llm, model_registry
from .auth import Principal, require_principal
from .config import settings
from .errors import ApiError

log = logging.getLogger("brain-assist.job_models")

router = APIRouter()
OWNER_VARS = ("LOCAL_MODEL_OWNERS", "OPS_OWNERS")
DEFAULT = spec.DEFAULT
_LOCK = asyncio.Lock()
_CACHE: Dict[str, Any] = {}
#: room for the thought of a LOCAL model by level (an API model uses `llm.think_room`); `on` without a level = medium
#: `xhigh` (Qwen3.8 / Qwen4's top level) must never get LESS room than `high`: an unknown level used to fall on
#: _FLOOR_ON (8192), below `high`, and the thought ate the whole budget (empty `content`)
_FLOOR = {"low": 4096, "medium": 8192, "high": 16384, "xhigh": 32768}
_FLOOR_ON = 8192


def floor_for(level: Optional[str]) -> int:
    """`max_tokens` room for a thinking `level`. A level the table does not know gets the `high` floor (more room
    than needed beats an empty answer); no level (`on`) keeps the default."""
    if not level:
        return _FLOOR_ON
    return _FLOOR.get(level, _FLOOR["high"])


class JobModelsError(ValueError):
    pass


# ── store ───────────────────────────────────────────────────────────────────────────────────────────────────────
def _path() -> str:
    return os.getenv("JOB_MODELS_STORE", "/data/job_models.json")


def _stamp() -> Any:
    try:
        st = os.stat(_path())
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _load() -> Dict[str, Any]:
    """The store: {jobs: {id: {model, reasoning}}, default: {model, reasoning}|None, seeded: bool}, cached by mtime.
    A missing file is seeded ONCE from the environment of the install (`_seed`, SPEC 840.4)."""
    stamp = _stamp()
    if _CACHE.get("stamp") == stamp and "doc" in _CACHE:
        return _CACHE["doc"]
    if stamp is None and not _CACHE.get("seed_tried"):
        _CACHE["seed_tried"] = True
        try:
            _seed()
        except Exception:  # noqa: BLE001 - the jobs keep their built-in default
            log.exception("job models: first-start seed failed")
        stamp = _stamp()
    doc: Dict[str, Any] = {"jobs": {}, "default": None, "seeded": stamp is not None}
    if stamp is not None:
        try:
            with open(_path(), encoding="utf-8") as f:
                raw = json.load(f) or {}
            for jid, v in (raw.get("jobs") or {}).items():
                if jid in spec.BY_ID and isinstance(v, dict) and str(v.get("model") or "").strip():
                    doc["jobs"][jid] = {"model": str(v["model"]).strip(), "reasoning": str(v.get("reasoning") or "").strip()}
            d = raw.get("default")
            if isinstance(d, dict) and str(d.get("model") or "").strip() not in ("", DEFAULT):
                doc["default"] = {"model": str(d["model"]).strip(), "reasoning": str(d.get("reasoning") or "").strip()}
        except (OSError, ValueError, AttributeError):
            log.exception("job models store unreadable: %s", _path())
    _CACHE.update(stamp=stamp, doc=doc)
    return doc


def state() -> Dict[str, Dict[str, str]]:
    """{job id: {model, reasoning}} of the jobs that have their own override."""
    return _load()["jobs"]


def default_state() -> Optional[Dict[str, str]]:
    """The default of ALL background jobs set in the UI ({model, reasoning}), None = the built-in default."""
    return _load()["default"]


def _save(jobs: Dict[str, Dict[str, str]], default: Optional[Dict[str, str]]) -> None:
    path = _path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"seeded": True, "default": default, "jobs": jobs}, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, path)
    _CACHE.pop("stamp", None)
    _CACHE.pop("doc", None)


def _seed() -> None:
    """FIRST START ONLY (no store file yet): copy what the install runs on today, once, so nothing changes when the
    settings take over. The default = the batch role (BATCH_MODEL / BATCH_THINKING through the instance settings); a job
    whose own pin (`Job.seed_env`: JOBS_MODEL, MAIL_MODEL, ...) names another model gets an override. A model the
    registry does not know is not seeded (the job keeps its built-in default). After this the variables are not read
    again, and nothing is deleted from the environment: removing the store file seeds again (rollback)."""
    s = settings()
    default: Optional[Dict[str, str]] = None
    jobs: Dict[str, Dict[str, str]] = {}
    base = s.batch_model
    if base and _exists(base):
        opts = _caps(base).get("reasoning_options") or []
        default = {"model": base, "reasoning": model_registry.clamp_option(s.batch_thinking, opts, None) or ""}
    for j in spec.JOBS:
        if j.service != "brain-assist":
            continue
        _, pin = spec.env_pin(j)
        if pin and pin != base and _exists(pin):
            jobs[j.id] = {"model": pin, "reasoning": ""}
    _save(jobs, default)
    log.info("job models seeded once from the environment: default=%s overrides=%s", default,
             json.dumps(jobs, sort_keys=True))


# ── the models a job may run on ─────────────────────────────────────────────────────────────────────────────────
def _reg() -> Optional[model_registry.Registry]:
    try:
        return model_registry.load()
    except model_registry.RegistryError:
        return None


def pickable(person: str = "", reg: Optional[model_registry.Registry] = None) -> List[Dict[str, Any]]:
    """The models a system job may run on: the install's local and API models, plus the API models of the key of
    `person` (the owner who is choosing: the choice is explicit and the bill is theirs). Never another person's key or
    a key shared by someone else. Each row carries the model's thinking options as the server defines them
    (`reasoning_options_detail`)."""
    reg = reg or _reg()
    if reg is None:
        return []
    hidden = model_registry.hidden_chat_ids(reg)     # the off/on/level variants of a model are not models of their own
    rows = [model_registry.default_row(reg)]
    for m in reg.models.values():
        if m.id == rows[0]["id"] or m.id in hidden or not m.enabled or "chat" not in m.uses:
            continue
        if m.owner and m.owner != person:
            continue
        ok, why = model_registry.available(m, reg, "chat")
        row = {"id": m.id, "label": m.label, "paid": m.paid, "available": ok, **model_registry.caps(m.thinking)}
        if not ok:
            row["reason"] = why
        rows.append(row)
    for r in rows:
        r.setdefault("paid", False)
        r["local"] = not r["paid"]
    return rows


def _exists(model_id: str) -> bool:
    reg = _reg()
    return reg is not None and (model_id == settings().model_default or model_id in reg.models)


def _caps(model_id: str) -> Dict[str, Any]:
    return model_registry.caps(model_registry.thinking_of(model_id))


def _policy_allows(job: spec.Job, model_id: str) -> bool:
    """SPEC 826.7: a job that reads personal text may use an API model only when the install allows cloud models."""
    if job.data != "private" or not model_registry.is_paid(model_id):
        return True
    return _cloud_allowed()


# ── resolution ──────────────────────────────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Resolved:
    model: str
    #: chat_template_kwargs for `llm.chat(template_kwargs=...)`; None = the caller's own behaviour (default choice);
    #: {} = an explicit «no thinking» that must not be turned back on by the batch role's thinking level
    template_kwargs: Optional[Dict[str, Any]]
    max_tokens_floor: int
    local: bool
    source: str                       # default (built-in) | inherited (the UI default) | stored (the job's own)
    option: Optional[str] = None      # the thinking option in force (an id of the model's record), None = not chosen


def thinking_plan(model_id: str, option: Optional[str]) -> Dict[str, Any]:
    """The ONE place that turns (model, thinking option) into what is sent: the option is clamped to the model's own
    record (a stale or unsupported one becomes its default), then kwargs or an alias variant, plus the token floor."""
    mr = model_registry
    th = mr.thinking_of(model_id)
    c = mr.caps(th)
    opts = c.get("reasoning_options") or []
    if not th or not opts:
        return {"model": model_id, "kwargs": {}, "floor": 0, "option": None}
    opt = mr.clamp_option(option or None, opts, c.get("default_reasoning_option"))
    thinking = opt != mr.REASONING_OFF
    level = opt if opt not in (mr.REASONING_OFF, mr.REASONING_ON) else None
    out_model, kw = model_id, {}
    if th.get("kwargs"):
        kw = mr.resolve_thinking_kwargs(th, thinking, level) or {}
    else:
        out_model = mr.resolve_thinking(th, thinking, level) or model_id        # alias form: another model id
    floor = 0
    if thinking:
        floor = floor_for(level)
        if mr.is_paid(model_id):
            floor = max(llm.think_room(model_id, level or "medium"), floor)
    return {"model": out_model, "kwargs": kw, "floor": floor, "option": opt}


def _choice_for(job_id: str) -> Tuple[Optional[Dict[str, str]], str]:
    """(entry, source): the job's own override, else the UI default for all jobs, else (None, 'default')."""
    ent = state().get(job_id)
    if ent and ent["model"] != DEFAULT:
        return ent, "stored"
    d = default_state()
    return (d, "inherited") if d else (None, "default")


def resolve(job_id: str, fallback_model: str = "") -> Resolved:
    """What `job_id` runs on now: its own override > the UI default > `fallback_model` (the built-in default: the
    install's batch role, as before). The job's environment variables are NOT read any more (SPEC 840.4). Never raises."""
    fallback_model = fallback_model or settings().batch_model
    default = Resolved(fallback_model, None, 0, not model_registry.is_paid(fallback_model), "default")
    job = spec.BY_ID.get(job_id)
    ent, source = _choice_for(job_id)
    if job is None or not ent:
        return default
    try:
        mid = ent["model"]
        if not _exists(mid):
            log.warning("job %s: model %r is not in the registry: using the built-in default", job_id, mid)
            return default
        if not _policy_allows(job, mid):
            log.warning("job %s: model %r is not allowed for private data (SPEC 826.7): using the built-in default", job_id, mid)
            return default
        plan = thinking_plan(mid, ent.get("reasoning"))
        return Resolved(plan["model"], plan["kwargs"], plan["floor"], not model_registry.is_paid(mid), source,
                        plan["option"])
    except Exception:  # noqa: BLE001 - a job never stops because its setting is odd
        log.exception("job %s: choice not resolved: using the built-in default", job_id)
        return default


async def chat(job_id: str, fallback_model: str, messages: List[dict], max_tokens: int,
               timeout: Optional[float] = None, tools: Optional[List[dict]] = None, **kw: Any) -> Dict[str, Any]:
    """`llm.chat` for a background job (no tools unless the caller passes a closed `tools` list; `kw` = `response_format`, `temperature`): the job's model and
    thinking, `max_tokens` raised to make room for the thought. Read the answer from `message.content`, never from
    `reasoning_content`."""
    r = resolve(job_id, fallback_model)
    if r.template_kwargs is not None:
        kw["template_kwargs"] = r.template_kwargs
    elif "template_kwargs" not in kw and not llm.is_batch_only_model(r.model):
        # no owner choice: a structured job says «no thinking» itself (Q4-1), it does not trust an alias to do it.
        # The batch role's own model is left alone: `llm._payload` applies BATCH_THINKING to it.
        kw["template_kwargs"] = llm_guard.no_thinking()
    if r.max_tokens_floor:
        timeout = max(timeout or 0, 300)            # a thinking model takes longer than the batch role's budget
    tokens = max(max_tokens, r.max_tokens_floor)
    # SPEC 73.9 / audit P-10: the check is on the model that is ABOUT to run, after resolution, so the built-in
    # default (`fallback_model`, which never went through `_policy_allows`) is covered too. A job over public data
    # (`news_digest`) is exempt; every other one is private. llm.chat raises `privacy.cloud_model_blocked`.
    job = spec.BY_ID.get(job_id)
    public = bool(job and job.data == "public")
    with (llm.public_data() if public else contextlib.nullcontext()):
        if timeout:
            return await llm.chat(messages, tools, r.model, tokens, timeout, **kw)
        return await llm.chat(messages, tools, r.model, tokens, **kw)


def extras_for(model_id: str, plan: Dict[str, Any]) -> Dict[str, Any]:
    """Request-body fields for a service that calls the gateway itself: an API model takes the effort as a top-level
    `reasoning_effort` (LiteLLM maps it per provider), a local one `chat_template_kwargs`."""
    from . import thinking_presets
    kw = {k: v for k, v in thinking_presets.legal_kwargs(plan["kwargs"]).items() if k != thinking_presets.SYSTEM_KEY}
    if not plan["kwargs"] and plan["option"] is None:
        return {}
    if model_registry.is_paid(model_id):
        return {"reasoning_effort": kw["reasoning_effort"]} if kw.get("reasoning_effort") else {}
    return {"chat_template_kwargs": kw}            # {} off with no kwargs is sent as an explicit empty dict


# ── the owner's page ────────────────────────────────────────────────────────────────────────────────────────────
def _entry_view(ent: Optional[Dict[str, str]], job: Optional[spec.Job], builtin: str, source: str) -> Dict[str, Any]:
    """The effective model/option of an entry for the page: what is applied, or the built-in default when blocked."""
    if not ent:
        return {"model": builtin, "option": None, "source": "default", "blocked": False}
    mid = ent["model"]
    ok = _exists(mid) and (job is None or _policy_allows(job, mid))
    if not ok:
        return {"model": builtin, "option": None, "source": "default", "blocked": True}
    return {"model": mid, "option": thinking_plan(mid, ent.get("reasoning"))["option"], "source": source, "blocked": False}


def document(person: str = "") -> Dict[str, Any]:
    st, rows, dflt = state(), pickable(person), default_state()
    builtin = settings().batch_model
    jobs = []
    for j in spec.JOBS:
        ent = st.get(j.id) or {}
        mid = ent.get("model") or DEFAULT
        _, source = _choice_for(j.id)
        row: Dict[str, Any] = {"id": j.id, "service": j.service, "data": j.data, "model": mid,
                               "reasoning": ent.get("reasoning") or "", "inherits": mid == DEFAULT,
                               "effective": _entry_view(ent if mid != DEFAULT else dflt, j, builtin, source)}
        jobs.append(row)
    default = {"model": (dflt or {}).get("model") or DEFAULT, "reasoning": (dflt or {}).get("reasoning") or "",
               "builtin_model": builtin,
               "effective": _entry_view(dflt, None, builtin, "stored" if dflt else "default")}
    return {"jobs": jobs, "default": default, "models": rows, "cloud_for_private": _cloud_allowed()}


def _cloud_allowed() -> bool:
    return llm.cloud_allowed()


def _audit(actor: str, **detail: Any) -> None:
    log.info("AUDIT job_models actor=%s %s", actor, json.dumps(detail, ensure_ascii=False, sort_keys=True))


def _clean_choice(actor: str, model: str, reasoning: str, job: Optional[spec.Job]) -> Dict[str, str]:
    if model not in {r["id"] for r in pickable(actor)}:
        raise JobModelsError(f"{model!r} is not a model of this install")
    if job is None and model_registry.is_paid(model) and not _cloud_allowed():
        raise JobModelsError("the default of all jobs must be a local model while the install allows only local models "
                             "for private data (Privacy > Allow cloud models for private data)")
    if job is not None and not _policy_allows(job, model):
        raise JobModelsError("this job reads personal text and the install allows only local models for it "
                             "(Privacy > Allow cloud models for private data)")
    opts = _caps(model).get("reasoning_options") or []
    # an option the model does not offer is not an error: it is stored empty = the model's default
    return {"model": model, "reasoning": model_registry.clamp_option((reasoning or "").strip() or None, opts, None) or ""}


async def put(actor: str, job_id: str, model: str, reasoning: str = "") -> None:
    """Save the choice of `actor` (an owner): `job_id` is a job, or `default` for the default of all jobs.
    `model` 'default' removes the override (a job inherits again; the default goes back to the built-in)."""
    job = spec.BY_ID.get(job_id)
    if job is None and job_id != DEFAULT:
        raise JobModelsError(f"unknown job {job_id!r}")
    model = (model or DEFAULT).strip() or DEFAULT
    async with _LOCK:
        jobs, dflt = json.loads(json.dumps(state())), default_state()
        entry = None if model == DEFAULT else _clean_choice(actor, model, reasoning, job)
        if job is None:
            dflt = entry
        elif entry is None:
            jobs.pop(job_id, None)
        else:
            jobs[job_id] = entry
        _save(jobs, dflt)
    _audit(actor, job=job_id, model=model, reasoning=reasoning)


def _owner(p: Principal) -> str:
    if not authz.is_owner(p, *OWNER_VARS):
        raise ApiError(403, "models.forbidden", "only an owner can edit the background jobs' models")
    return p.user_id


@router.get("/v1/models/jobs")
async def get_jobs(p: Principal = Depends(require_principal)):
    return document(_owner(p))


class JobPut(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str = Field(DEFAULT, max_length=120)
    reasoning: str = Field("", max_length=40)


@router.put("/v1/models/jobs/{job_id}")
async def put_job(job_id: str, req: JobPut, p: Principal = Depends(require_principal)):
    who = _owner(p)
    try:
        await put(who, job_id, req.model, req.reasoning)
    except JobModelsError as e:
        raise ApiError(422, "models.invalid", str(e))
    return document(who)


def _internal(request: Request) -> None:
    from .internal import require_internal         # lazy: internal.py imports jobs, which imports this module
    require_internal(request)


@router.get("/v1/internal/job-models/{job_id}", dependencies=[Depends(_internal)])
async def internal_choice(job_id: str):
    """The choice for a job of another service (eri-brain-api, eri-brain-ingest). `model` '' = keep the job's own model."""
    if job_id not in spec.BY_ID:
        raise ApiError(404, "models.unknown_job", "unknown job")
    r = resolve(job_id, "")
    if r.source == "default":
        return {"job": job_id, "source": "default", "model": "", "extras": {}, "max_tokens_floor": 0, "local": True}
    ent, source = _choice_for(job_id)
    plan = thinking_plan(ent["model"], ent.get("reasoning"))
    return {"job": job_id, "source": source, "model": plan["model"], "extras": extras_for(ent["model"], plan),
            "max_tokens_floor": plan["floor"], "local": r.local}
