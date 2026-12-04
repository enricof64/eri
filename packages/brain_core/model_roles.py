# SPDX-License-Identifier: AGPL-3.0-only
"""Model ROLES: code asks for a role, never for a model name (SPEC 826.6).

Another install names its models differently (`local-chat`, `gpt-x`, anything), so no alias is written in the code.
A role is resolved from the instance settings (`brain_core.instance`: environment > saved value > default):

| role      | env                          | falls back to              | thinking          | local            |
|-----------|------------------------------|----------------------------|-------------------|------------------|
| chat      | ASSIST_MODEL                 | (default of the setting)   | per request       | registry         |
| fast      | FAST_MODEL / LLM_MODEL_FAST  | chat                       | off               | registry         |
| deep      | ASSIST_MODEL_DEEP            | chat                       | on                | registry         |
| batch     | BATCH_MODEL                  | fast, then chat            | BATCH_THINKING    | BATCH_MODEL_LOCAL|
| stt / tts | STT_MODEL / TTS_MODEL        | (default of the setting)   | -                 | registry         |
| embedding | EMBED_MODEL                  | none (required)            | -                 | registry         |
| vision    | VISION_MODEL                 | chat                       | off               | registry         |
| ocr       | OCR_MODEL                    | vision                     | off               | registry         |

`thinking` is a PARAMETER of the role (chat_template_kwargs), never encoded in the model name. «Local» says that the
text never leaves the machine: it gates what may use a model for sensitive material (the coding-session summary).
Pure module: callers pass the resolved settings (`instance.resolve(stored, env)`), so it works in every service.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

THINKING_LEVELS = ("off", "low", "medium", "high", "xhigh")
#: every level name any supported template knows, weakest first (`xhigh` is Qwen3.8's and Qwen4's top value)
LEVEL_ORDER = ("off", "low", "medium", "high", "xhigh")


class RoleNotConfigured(ValueError):
    """No model resolves for a role: the message names the variables to set."""


@dataclass(frozen=True)
class Role:
    name: str
    #: where the model name comes from, first non-empty wins: ("field", key) | ("env", VAR) | ("role", other)
    chain: Tuple[Tuple[str, str], ...]
    env: Tuple[str, ...]
    thinking_field: str = ""
    thinking_default: str = "off"
    local_field: str = ""


ROLES: Dict[str, Role] = {r.name: r for r in (
    Role("chat", (("field", "model_default"),), ("ASSIST_MODEL",), thinking_default="off"),
    Role("fast", (("field", "model_fast"), ("role", "chat")), ("FAST_MODEL", "LLM_MODEL_FAST")),
    Role("deep", (("field", "model_deep"), ("role", "chat")), ("ASSIST_MODEL_DEEP",), thinking_default="high"),
    Role("batch", (("field", "model_batch"), ("role", "fast"), ("env", "LLM_MODEL")), ("BATCH_MODEL",),
         thinking_field="batch_thinking", local_field="batch_local"),
    Role("stt", (("field", "stt_model"),), ("STT_MODEL",)),
    Role("tts", (("field", "tts_model"),), ("TTS_MODEL",)),
    Role("embedding", (("env", "EMBED_MODEL"),), ("EMBED_MODEL",)),
    Role("vision", (("env", "VISION_MODEL"), ("role", "chat")), ("VISION_MODEL",)),
    Role("ocr", (("env", "OCR_MODEL"), ("role", "vision")), ("OCR_MODEL",)),
)}


@dataclass(frozen=True)
class RoleModel:
    role: str
    name: str
    thinking: str
    local: bool
    source: str          # the setting or variable the name came from


def _val(resolved: Mapping[str, Mapping[str, Any]], key: str) -> Tuple[str, str]:
    """(value, source) of an instance field from `instance.resolve()` output."""
    f = resolved.get(key) or {}
    return str(f.get("value") or "").strip(), str(f.get("source") or "")


def resolve_role(role: str, resolved: Mapping[str, Mapping[str, Any]], env: Optional[Mapping[str, str]] = None,
                 _seen: Tuple[str, ...] = ()) -> RoleModel:
    """The model of `role`. `resolved` = instance.resolve(stored, env). Raises RoleNotConfigured when nothing is set."""
    r = ROLES[role]
    e = os.environ if env is None else env
    tried: List[str] = []
    for kind, ref in r.chain:
        if kind == "field":
            v, src = _val(resolved, ref)
            # a built-in DEFAULT is the last resort: an explicit setting further down the chain beats it
            if v and src != "default":
                return _make(r, v, f"{ref}:{src}", resolved)
            tried.append(ref)
        elif kind == "env":
            v = str(e.get(ref, "") or "").strip()
            if v:
                return _make(r, v, f"env:{ref}", resolved)
            tried.append(ref)
        elif kind == "role" and ref not in _seen:
            try:
                sub = resolve_role(ref, resolved, e, _seen + (role,))
                if sub.source.endswith(":default"):
                    tried.append(f"role {ref}")
                    continue
                return _make(r, sub.name, sub.source, resolved)
            except RoleNotConfigured:
                tried.append(f"role {ref}")
    # last resort: a built-in default of the chat/default field, so an install that sets nothing still works
    for kind, ref in r.chain:
        if kind == "field":
            v, _ = _val(resolved, ref)
            if v:
                return _make(r, v, f"{ref}:default", resolved)
        elif kind == "role" and ref not in _seen:
            try:
                sub = resolve_role(ref, resolved, e, _seen + (role,))
                return _make(r, sub.name, sub.source, resolved)
            except RoleNotConfigured:
                pass
    raise RoleNotConfigured(f"no model for the «{role}» role: set {' or '.join(r.env)} "
                            f"(tried {', '.join(tried) or 'nothing'}), or pick one in Settings > Models")


def _make(r: Role, name: str, source: str, resolved) -> RoleModel:
    thinking = r.thinking_default
    if r.thinking_field:
        v, _ = _val(resolved, r.thinking_field)
        thinking = v if v in THINKING_LEVELS else r.thinking_default
    local = True
    if r.local_field:
        f = resolved.get(r.local_field) or {}
        local = bool(f.get("value", True))
    return RoleModel(r.name, name, thinking, local, source)


def clamp_level(level: str, offered) -> str:
    """The level to send to a model that offers only `offered` (its server-driven levels, e.g. Qwen4's low/high/xhigh).
    A level the model has is kept; one it lacks becomes the nearest offered level NOT BELOW it (`medium` -> `high`,
    never a 500), else the highest it has. Unknown names count as `high`. Empty `offered` -> `level` unchanged."""
    have = [x for x in LEVEL_ORDER if x in set(offered or ())]
    if not have or level in have:
        return level
    want = LEVEL_ORDER.index(level) if level in LEVEL_ORDER else LEVEL_ORDER.index("high")
    for x in have:
        if LEVEL_ORDER.index(x) >= want:
            return x
    return have[-1]


def thinking_kwargs(thinking: str, offered=None) -> Dict[str, Any]:
    """chat_template_kwargs for a thinking level (the level is a parameter, not part of the model name).

    `offered` = the levels THIS model's template accepts (the registry's server-driven levels). None keeps the old
    shape (`enable_thinking` + `reasoning_effort`, for the Qwen3.x aliases). With `offered` the level is clamped to
    them and sent as `reasoning_effort` ALONE: Qwen4 answers HTTP 500 to `medium`, and to an effort next to
    `enable_thinking` («Conflicting thinking settings»). «off» is always `enable_thinking:false` alone."""
    if thinking not in LEVEL_ORDER[1:]:
        return {"enable_thinking": False}
    if offered:
        return {"reasoning_effort": clamp_level(thinking, offered)}
    return {"enable_thinking": True, "reasoning_effort": thinking}


class ModelNotAllowed(PermissionError):
    """A role resolved to a model the privacy policy does not allow for this kind of data."""


_AUDITED: set = set()


def assert_model_allowed(role: str, data_class: str, resolved: Mapping[str, Mapping[str, Any]],
                         env: Optional[Mapping[str, str]] = None, model: Optional[str] = None,
                         is_paid: Optional[Callable[[str], bool]] = None, audit: Optional[Callable[[str], None]] = None) -> RoleModel:
    """The privacy policy, in one place (SPEC 826.7). `data_class` is `private` (mail, call transcripts, chat text,
    documents: anything about a person) or `public` (public feeds): a public job is never blocked.

    `private_data_models` = `local_only` (default): a role whose model is not local raises ModelNotAllowed with an
    actionable message. `allow_cloud`: it runs, and the FIRST use of each (role, model) writes an audit line
    (`audit(text)`, default the log) so the admin UI can show a notice. `model` checks a model that is not the role's
    own (a per-purpose override). Cloud models keep their own budget and confirmation rules (SPEC 73/200): this does not
    replace them, it only decides whether private data may reach a non-local model at all."""
    e = os.environ if env is None else env
    rm = resolve_role(role, resolved, e)
    name = model or rm.name
    if data_class != "private":
        return rm
    if is_local(name, rm, e, is_paid):
        return rm
    policy = str((resolved.get("private_data_models") or {}).get("value") or "local_only")
    if str(e.get("CAPTURE_LLM_ALLOW_CLOUD", "")) in ("1", "true", "yes"):      # the older spelling of allow_cloud
        policy = "allow_cloud"
    if policy != "allow_cloud":
        raise ModelNotAllowed(f"Role {role} uses a model that is not local ({name}) and this job handles private data: "
                              f"change the {role} role to a local model, or set Privacy > Allow cloud models for private "
                              f"data (PRIVATE_DATA_MODELS=allow_cloud)")
    key = (role, name)
    if key not in _AUDITED:
        _AUDITED.add(key)
        line = f"privacy: role {role} sends private data to a non-local model ({name}) because private_data_models=allow_cloud"
        if audit:
            audit(line)
        else:
            import logging
            logging.getLogger("brain_core.model_roles").warning(line)
    return rm


def is_local(model: str, batch: Optional[RoleModel], env: Optional[Mapping[str, str]] = None,
             is_paid: Optional[Callable[[str], bool]] = None) -> bool:
    """May `model` receive material that must not leave the machine? True for the batch role's model when the role says
    local, for any model the install lists in LOCAL_MODELS (CSV), and never for a model the registry marks paid."""
    e = os.environ if env is None else env
    if not model or (is_paid and is_paid(model)):
        return False
    if batch is not None and (model == batch.name or model == str(e.get("LLM_MODEL", "")).strip()):
        # the batch role's model, or the install's generic model (a per-site pin such as AUTOTAG_MODEL that names it)
        return batch.local
    return model in {x.strip() for x in str(e.get("LOCAL_MODELS", "")).split(",") if x.strip()}
