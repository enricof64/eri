# SPDX-License-Identifier: MPL-2.0
"""Model registry: which models exist, through which provider, for whom.

One registry for ERI Chat and ERI Code (SPEC §25.4). Today every model is a
LiteLLM alias (local `eri-nothink`, `eri-high`, ...). Tomorrow the owner adds
paid API models, in one of two ways:

1. **as a LiteLLM model** (preferred): the provider key lives in LiteLLM, the
   registry entry is `{"provider": "litellm", "paid": true, "cost": {...}}`.
   This is wired end to end today, Code included (the Code egress proxy only
   talks to LiteLLM).
2. **as a direct provider** (`anthropic`, `openai`, `openrouter`,
   `openai_compatible`): the key is stored ENCRYPTED in the registry file
   (`api_key_enc`, Fernet with the same key as the MCP secrets:
   MCP_SECRET_KEY_FILE / MCP_SECRET_KEY) or named by an env var
   (`api_key_env`). Schema + validation only in P1: such models are listed with
   `available: false` until a client path (chat orchestrator / Code egress)
   learns to call them. Disabled by default.
3. **from the dashboard** (P3, `paid_models.py`): the owner pastes a provider
   key (Anthropic / OpenAI / OpenRouter) and adds models with their price;
   brain-assist registers each one in LiteLLM (`/model/new`, with a budget)
   and `load()` merges them here as `paid` LiteLLM models. This is option 1
   without editing files.

Paid models of a registry FILE are visible only to the users in
`MODEL_PAID_USERS` (default: `CODE_OWNERS`, then `OPS_OWNERS`). Models added
from the dashboard (bring your own key, SPEC §73) belong to the scope that
added them — a person, or a work space — and only that scope sees them
(`MODEL_BYOK`: `all` = every person may add keys, the default; `owners` =
only `MODEL_PAID_USERS`; `off` = nobody). Every listing carries the cost note.
An administrator may SHARE a personal key with everybody or chosen people (SPEC §200): the
models then carry `shared`, and a monthly budget per person applies (`paid_models.ensure_budget`).

Thinking controls (SPEC §37.3.1): per-model `thinking` config maps "off" and "on"
model aliases, optional reasoning levels, and a default level. Two forms:
1. Alias form (original): ASSIST_REASONING_LEVELS ("low=eri-low,medium=eri-medium,high=eri-high")
   and ASSIST_REASONING_DEFAULT_LEVEL (must be in levels or is ignored).
2. Params form (new): ASSIST_REASONING_PARAMS (JSON with model, off kwargs, on/levels kwargs).

Source: `MODEL_REGISTRY_FILE` (JSON, see `model-registry.example.json`). Without
a file the registry holds the local defaults (from ASSIST_MODEL_DEEP and
CODE_MODEL). CLI:

    python -m assist.model_registry check <file>      # validate, print problems
    python -m assist.model_registry encrypt           # stdin key -> api_key_enc
"""
from __future__ import annotations

import json
import logging
import os
import re
import sys
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from . import model_blurbs, model_sampling, thinking_presets
from .config import settings
from . import instance as _inst
from brain_core import llm_guard, model_roles

log = logging.getLogger(__name__)

KINDS = ("litellm", "openai", "anthropic", "openrouter", "openai_compatible")
DEFAULT_BASE = {"openai": "https://api.openai.com/v1", "anthropic": "https://api.anthropic.com",
                "openrouter": "https://openrouter.ai/api/v1"}
USES = ("chat", "code")
CODE_ROLES = ("executor", "planner")
ID_RX = re.compile(r"^[a-z0-9][a-z0-9._:/-]{0,79}$")
LEVEL_RX = re.compile(r"^[a-z][a-z0-9_-]{0,15}$")
# Model kinds a client can actually call today (see the module docstring).
WIRED = {"chat": ("litellm",), "code": ("litellm",)}


# SPEC §141: a local model's context when the registry does not say = the
# backend's real n_ctx (llama-server --ctx-size), set by the owner; the clients
# (eri-pi, code-runner) give Pi this minus their safety margin.
DEFAULT_CONTEXT_WINDOW = 122880


def default_context_window() -> int:
    raw = os.getenv("MODEL_CONTEXT_WINDOW", "").strip()
    try:
        n = int(raw) if raw else DEFAULT_CONTEXT_WINDOW
    except ValueError:
        return DEFAULT_CONTEXT_WINDOW
    return n if 1024 <= n <= 10_000_000 else DEFAULT_CONTEXT_WINDOW


class RegistryError(ValueError):
    pass


_SUFFIX_RX = re.compile(r"\s*[-\u2013\u2014\u00b7]\s*(locale|local|api|telefono|phone)$", re.I)
#: «Google: Gemini 4 Hydrogen» (an aggregator's naming) -> «Gemini 4 Hydrogen»
_VENDOR_PREFIX_RX = re.compile(r"^[^:\n]{1,40}:\s+(?=\S)")


def display_name(label: str, paid: bool) -> str:
    """A model's own name for every picker (web, phone, ERI Chat, ERI Code): no company prefix on an API model
    («Google: Gemini 4» -> «Gemini 4») and no «- locale» / «- API» tail — where it runs is a coloured tag the
    clients draw next to the name (SPEC §197). Idempotent."""
    base = _SUFFIX_RX.sub("", str(label or "").strip())
    if paid:
        base = _VENDOR_PREFIX_RX.sub("", base)
    return base[:80]


#: LiteLLM's local thinking aliases (`locale-1-high`…): the same model as the default, not another one
_LOCAL_VARIANT_RX = re.compile(r"^locale-\d+-(nothink|low|medium|high)$")


def local_variant(mid: Optional[str]) -> Optional[str]:
    """The reasoning option of a local thinking alias (`locale-1-high` → `high`), None for any other id."""
    m = _LOCAL_VARIANT_RX.match(mid or "")
    if not m:
        return None
    return "off" if m.group(1) == "nothink" else m.group(1)


@dataclass(frozen=True)
class Provider:
    id: str
    kind: str
    base_url: str = ""
    enabled: bool = True
    api_key_enc: str = ""
    api_key_env: str = ""
    paid: bool = False
    note: str = ""


@dataclass(frozen=True)
class Model:
    id: str
    provider: str
    upstream: str
    label: str
    uses: Tuple[str, ...] = ("chat",)
    code_roles: Tuple[str, ...] = ()
    context_window: int = 122880
    max_tokens: int = 16384
    paid: bool = False
    cost: Dict[str, Any] = field(default_factory=dict)
    enabled: bool = True
    note: str = ""
    blocked: str = ""                 # why a configured model cannot be used now
    # SPEC §73: the scope that owns a bring-your-own-key model (a person, or a
    # work space's scope); "" = a model of the registry file / built-in
    owner: str = ""
    vendor: str = ""                  # anthropic | openai | gemini | mistral | openrouter (BYOK only)
    vision: bool = False
    thinking: Dict[str, Any] = field(default_factory=dict)
    # SPEC §200: who else may use a PERSONAL bring-your-own-key model: ("*",) = every person, else user ids
    shared: Tuple[str, ...] = ()
    # SPEC §73.9: the administrator extended this PERSONAL key to every project: its owner may use it in a work
    # space too (own turns only, never the space's other members)
    all_projects: bool = False
    # SPEC §223: how the model answers «where is X on this picture?»: `rel1000` (0..1000 over the picture,
    # the Qwen-VL family), `px` (pixels of the picture) or `none` (it cannot be trusted to point). Off by
    # default; on only for a LOCAL vision model whose eval passed.
    grounding: str = "none"
    # SPEC §723: an explicit one-line description for the picker, `{it?, en?}`; empty = derived from the name or none
    description: Dict[str, str] = field(default_factory=dict)
    # SPEC §842: the owner's edits of an API model's sampling record (`model_sampling`); empty = the provider rule
    sampling: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Registry:
    providers: Dict[str, Provider]
    models: Dict[str, Model]
    defaults: Dict[str, str]


def _csv(name: str) -> Tuple[str, ...]:
    return tuple(x.strip().lower() for x in os.getenv(name, "").split(",") if x.strip())


GROUNDING = ("none", "rel1000", "px")


KWARG_KEY_RX = re.compile(r"^[a-z_][a-z0-9_]{0,39}$")


def _validate_kwargs_dict(obj: Any, where: str) -> Dict[str, Any]:
    """A chat_template_kwargs object: keys match KWARG_KEY_RX, values are
    str/int/float/bool (nothing nested, no null)."""
    if not isinstance(obj, dict):
        raise RegistryError(f"{where}: must be an object")
    result = {}
    for k, v in obj.items():
        k_str = str(k).strip()
        if not KWARG_KEY_RX.match(k_str):
            raise RegistryError(f"{where}: key '{k_str}' must match pattern")
        if v is None or not isinstance(v, (str, int, float, bool)):
            raise RegistryError(f"{where}: key '{k_str}' must be a string, number or boolean")
        result[k_str] = v
    return result


def _parse_labels(raw: Any, where: str) -> Dict[str, Dict[str, str]]:
    """`labels: {option id: {lang: text}}` of a thinking record (server-owned wording of the selector)."""
    if not raw:
        return {}
    if not isinstance(raw, dict):
        raise RegistryError(f"{where}: thinking.labels must be an object")
    out: Dict[str, Dict[str, str]] = {}
    for oid, tx in raw.items():
        if isinstance(tx, str):
            tx = {"en": tx}
        if not isinstance(tx, dict):
            raise RegistryError(f"{where}: thinking.labels.{oid} must be an object of language -> text")
        out[str(oid).strip().lower()] = {str(k)[:8]: str(v)[:40] for k, v in tx.items() if str(v).strip()}
    return out


def _parse_thinking_params(raw: Dict[str, Any], where: str) -> Dict[str, Any]:
    """Params form (SPEC §37.3.2): {model, off: kwargs, on?: kwargs,
    levels?: {name: kwargs}, default_level?}. Returns the alias-form keys (every
    variant is `model`) plus `kwargs: {off, on, levels}`; {} = no Think toggle."""
    model = str(raw.get("model") or "").strip()
    if not ID_RX.match(model):
        raise RegistryError(f"{where}: thinking.model must match ID pattern")
    always_on = bool(raw.get("always_on"))          # §37.3.3: cannot be switched off
    if raw.get("off") is None and not always_on:
        raise RegistryError(f"{where}: thinking.off is required")
    off_kw = (_validate_kwargs_dict(raw.get("off"), f"{where}: thinking.off")
              if raw.get("off") is not None else None)
    on_kw = (_validate_kwargs_dict(raw["on"], f"{where}: thinking.on")
             if raw.get("on") is not None else None)
    levels_raw = raw.get("levels") or {}
    if not isinstance(levels_raw, dict):
        raise RegistryError(f"{where}: thinking.levels must be an object")
    levels: Dict[str, Dict[str, Any]] = {}
    for name, kw in levels_raw.items():
        name_str = str(name).strip().lower()
        if not LEVEL_RX.match(name_str):
            raise RegistryError(f"{where}: thinking level name '{name_str}' must match pattern")
        levels[name_str] = _validate_kwargs_dict(kw, f"{where}: thinking.levels.{name_str}")
    # default_level: same rules as the alias form
    default_level = str(raw.get("default_level") or "").strip().lower()
    if default_level:
        if default_level not in levels:
            raise RegistryError(f"{where}: thinking.default_level '{default_level}' not in levels")
    elif levels:
        same = [n for n, kw in levels.items() if on_kw is not None and kw == on_kw]
        default_level = same[0] if same else "medium" if "medium" in levels else next(iter(levels))
    if on_kw is None and levels:
        on_kw = levels[default_level]
    if always_on:
        if not levels:
            return {}      # always thinking, nothing to choose: no Think toggle
        off_kw = None
    elif on_kw is None or (off_kw == on_kw and not levels):
        return {}          # nothing to switch: no Think toggle
    out = {"off": model, "on": model, "levels": {n: model for n in levels},
           "default_level": default_level or "",
           "kwargs": {"off": off_kw, "on": on_kw, "levels": levels}}
    labels = _parse_labels(raw.get("labels"), where)
    if labels:
        out["labels"] = labels
    if always_on:
        out["always_on"] = True
    return out


REASONING_OFF = "off"   # SPEC §123: the selector's «No ragionamento» option
REASONING_ON = "on"     # … and its «Ragiona» option when the model has no levels

#: Human labels the server sends for the options a record does not label itself (a record's own
#: `labels` win; an id with no label at all is shown by its id). Clients never carry this table.
_LABELS: Dict[str, Dict[str, str]] = {
    "off": {"en": "No reasoning", "it": "Nessun ragionamento"},
    "on": {"en": "Reasoning", "it": "Ragiona"},
    "minimal": {"en": "Minimal", "it": "Minimo"},
    "low": {"en": "Low", "it": "Basso"},
    "medium": {"en": "Medium", "it": "Medio"},
    "high": {"en": "High", "it": "Alto"},
    "xhigh": {"en": "Extra high", "it": "Altissimo"},
    "max": {"en": "Maximum", "it": "Massimo"},
}


def _option_label(th: Dict[str, Any], oid: str) -> Dict[str, str]:
    own = (th.get("labels") or {}).get(oid)
    if isinstance(own, dict) and own:
        return {str(k): str(v) for k, v in own.items()}
    return dict(_LABELS.get(oid) or {"en": oid})


def clamp_option(option: Optional[str], options: Any, default: Optional[str] = None) -> Optional[str]:
    """The ONE rule for a selector option (`off`, `on`, a level id): an option the model offers is kept as is;
    anything else (a stale stored preference, an id of an older client, junk) becomes `default` when that is
    one of the options, else None. No ranking, no nearest-level guess: the model's record decides."""
    opts = [str(x) for x in (options or [])]
    if option in opts:
        return option
    return default if default in opts else None


def level_or_default(th: Dict[str, Any], level: Optional[str], levels: Any) -> Optional[str]:
    """`level` when the record has it, else the record's default level, else None (the record's `on`).
    A level the model does not offer is never forwarded and never an error."""
    names = list(levels or [])
    if level in names:
        return level
    d = th.get("default_level")
    return d if d in names else None


def apply_default(th: Dict[str, Any], option: Optional[str]) -> Dict[str, Any]:
    """SPEC §828.5: the model's OWN default reasoning (`off` or a level, set where the model is configured) on its
    thinking config. A level the model lacks is mapped to the nearest it has; `off` only when the model can be
    switched off; anything else (None, unknown) leaves the class default (local: its declared recommended level, API:
    `medium`)."""
    if not th or not option:
        return th
    option = str(option).strip().lower()
    out = dict(th)
    if option == REASONING_OFF:
        if th.get("always_on"):
            return th
        out["default_option"] = REASONING_OFF
        return out
    near = option if option in (th.get("levels") or {}) else ""      # a level the model lacks: the class default
    if near:
        out["default_level"] = near
        out["default_option"] = near
        # «on» without a level (the app's default, a bare `thinking: true`) means this level now
        kw = th.get("kwargs")
        if kw and (kw.get("levels") or {}).get(near) is not None:
            out["kwargs"] = dict(kw, on=kw["levels"][near])
        if th.get("levels", {}).get(near) and th.get("on") in set(th["levels"].values()):
            out["on"] = th["levels"][near]
    return out


def parse_thinking(raw: Any, where: str, model_id: str = "") -> Dict[str, Any]:
    """The thinking record of a model (SPEC §831). The levels a model offers are exactly what its record
    declares (preset or params): there is no family-based trimming."""
    return _parse_thinking(raw, where, model_id)


def _parse_thinking(raw: Any, where: str, model_id: str = "") -> Dict[str, Any]:
    """Parse the thinking config for a model. Alias form: returns {} if off/on
    are not both non-empty strings, else {off, on, levels (dict), default_level}.
    A `model` key selects the params form (SPEC §37.3.2, `_parse_thinking_params`);
    a `preset` key expands a model family's preset into it (§37.3.3; `model`
    defaults to `model_id`)."""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise RegistryError(f"{where}: thinking must be an object")
    if raw.get("preset"):
        try:
            raw = thinking_presets.expand(raw, model_id, where)
        except ValueError as e:
            raise RegistryError(str(e))
    if str(raw.get("model") or "").strip():
        return _parse_thinking_params(raw, where)

    off = str(raw.get("off") or "").strip()
    on = str(raw.get("on") or "").strip()
    levels_raw = raw.get("levels") or {}
    if not isinstance(levels_raw, dict):
        raise RegistryError(f"{where}: thinking.levels must be an object")

    # Validate all ids
    if off and not ID_RX.match(off):
        raise RegistryError(f"{where}: thinking.off must match ID pattern")
    if on and not ID_RX.match(on):
        raise RegistryError(f"{where}: thinking.on must match ID pattern")

    levels = {}
    for level_name, level_id in levels_raw.items():
        level_name_str = str(level_name).strip().lower()
        level_id_str = str(level_id or "").strip()
        if not LEVEL_RX.match(level_name_str):
            raise RegistryError(f"{where}: thinking level name '{level_name_str}' must match pattern")
        if not ID_RX.match(level_id_str):
            raise RegistryError(f"{where}: thinking level id '{level_id_str}' must match ID pattern")
        levels[level_name_str] = level_id_str

    # Determine default_level
    default_level = str(raw.get("default_level") or "").strip().lower()
    if default_level:
        if default_level not in levels:
            raise RegistryError(f"{where}: thinking.default_level '{default_level}' not in levels")
    elif levels:
        # If no explicit default_level but levels exist: use the level whose id equals "on" if any, else "medium" if present, else first
        if on and on in levels.values():
            default_level = next(k for k, v in levels.items() if v == on)
        elif "medium" in levels:
            default_level = "medium"
        elif levels:
            default_level = next(iter(levels.keys()))

    # Without "on", the default level's model thinks
    if not on and levels and default_level:
        on = levels[default_level]
    if not (off and on) or (off == on and not levels):
        return {}          # nothing to switch: no Think toggle

    return {"off": off, "on": on, "levels": dict(levels), "default_level": default_level or ""}


def _env_levels() -> Dict[str, str]:
    """Parse env ASSIST_REASONING_LEVELS formatted 'low=eri-low,medium=eri-medium,high=eri-high'."""
    raw = os.getenv("ASSIST_REASONING_LEVELS", "").strip()
    result = {}
    for pair in raw.split(","):
        pair = pair.strip()
        if "=" not in pair:
            continue
        name, mid = pair.split("=", 1)
        name = name.strip().lower()
        mid = mid.strip()
        if not LEVEL_RX.match(name) or not ID_RX.match(mid):
            continue
        result[name] = mid
    return result


def auto_thinking(reg: Optional[Registry] = None) -> Dict[str, Any]:
    """`_auto_thinking` with the default reasoning the owner saved for the default model (SPEC §828.5)."""
    th = _auto_thinking(reg)
    if not th:
        return th
    try:
        from . import local_models
        st = local_models.stored(settings().model_default) or {}
    except Exception:  # noqa: BLE001 - an unreadable store: the class default
        st = {}
    return apply_default(th, st.get("default_reasoning"))


def _auto_thinking(reg: Optional[Registry] = None) -> Dict[str, Any]:
    """The thinking config of «Automatico» (no model picked). Precedence:
    1. Registry entry for ASSIST_MODEL with thinking config
    2. ASSIST_REASONING_PARAMS env (params form JSON)
    3. ASSIST_REASONING_LEVELS env (alias form, original)"""
    try:
        if reg is None:
            reg = load()
    except RegistryError:
        pass

    # Check if the default model has thinking config
    if reg:
        default_model = next((m for m in reg.models.values() if m.id == settings().model_default), None)
        if default_model and default_model.thinking:
            return dict(default_model.thinking)

    # SPEC §37.3.2: ASSIST_REASONING_PARAMS (params form) before the alias env
    params_json = os.getenv("ASSIST_REASONING_PARAMS", "").strip()
    if params_json:
        try:
            obj = json.loads(params_json)
            if not isinstance(obj, dict) or not (str(obj.get("model") or "").strip() or obj.get("preset")):
                raise RegistryError("must be a JSON object with a 'model' or a 'preset'")
            if not obj.get("default_level"):
                env_level = os.getenv("ASSIST_REASONING_DEFAULT_LEVEL", "").strip().lower()
                if env_level and env_level in (obj.get("levels") or {}):
                    obj = dict(obj, default_level=env_level)
            result = parse_thinking(obj, "ASSIST_REASONING_PARAMS", settings().model_default)
            if result:
                return result
        except (ValueError, RegistryError) as e:
            log.warning("ASSIST_REASONING_PARAMS ignored (%s): using the alias env", e)

    # Fall back to alias form (original)
    s = settings()
    levels = _env_levels()
    default_level = os.getenv("ASSIST_REASONING_DEFAULT_LEVEL", "").strip().lower()

    # If levels and default level mismatches, ignore the bad default_level
    if default_level and default_level not in levels:
        default_level = ""

    try:
        result = parse_thinking(
            {"off": s.model_default, "on": s.model_deep, "levels": levels,
             "default_level": default_level or None},
            "ASSIST_REASONING_LEVELS")
        # If no thinking support from env, return {}
        if not result:
            return {}
        return result
    except RegistryError:
        # Fallback: try without default_level if it was bad
        if default_level:
            try:
                return parse_thinking(
                    {"off": s.model_default, "on": s.model_deep, "levels": levels, "default_level": None},
                    "ASSIST_REASONING_LEVELS")
            except RegistryError:
                pass
        return {}


def caps(th: Dict[str, Any]) -> Dict[str, Any]:
    """Thinking capabilities: supports_thinking, reasoning_levels, default_reasoning_level,
    thinking_toggle, and (SPEC §123) the one selector's `reasoning_options` (in order:
    `off` when it can be switched off, then the levels, or `on` without levels) and
    `default_reasoning` (the option a chat starts from without a choice or a preference:
    `off` — a turn without `thinking` does not reason — or, for a model that always
    thinks, its default level)."""
    if not th:
        return {"supports_thinking": False, "reasoning_levels": [], "default_reasoning_level": None,
                "thinking_toggle": False, "can_disable_thinking": False, "default_reasoning_option": None,
                "reasoning_options": [], "default_reasoning": None, "reasoning_options_detail": []}
    levels = list(th.get("levels") or {})
    default_level = (th.get("default_level") or None) if levels else None
    toggle = not th.get("always_on")
    options = ([REASONING_OFF] if toggle else []) + (levels or [REASONING_ON])
    # SPEC §828: what a NEW chat starts at on this model — its own default (off or a level), else the recommended level
    d_opt = th.get("default_option")
    start_opt = d_opt if d_opt in options else (default_level or (REASONING_ON if REASONING_ON in options else options[0]))
    # thinking_toggle False = always thinks (§37.3.3): only the level is chosen
    detail = [{"id": o, "label": _option_label(th, o), "off": o == REASONING_OFF, "default": o == start_opt}
              for o in options]
    return {"supports_thinking": True, "reasoning_levels": levels,
            "reasoning_options_detail": detail,
            "default_reasoning_level": default_level,
            "thinking_toggle": toggle,
            "can_disable_thinking": toggle,
            "default_reasoning_option": start_opt,
            "reasoning_options": options,
            "default_reasoning": REASONING_OFF if toggle else (default_level or options[0])}


def thinking_of(model_id: Optional[str], reg: Optional[Registry] = None) -> Dict[str, Any]:
    """The thinking config of a model: auto_thinking for default model, else from registry."""
    if not model_id or model_id == settings().model_default:
        return auto_thinking(reg)
    try:
        if reg is None:
            reg = load()
        m = reg.models.get(model_id)
        return dict(m.thinking) if m else {}
    except RegistryError:
        return {}


def resolve_thinking(th: Dict[str, Any], thinking: Optional[bool], level: Optional[str]) -> Optional[str]:
    """Resolve thinking flag and level to a model id. Returns None if not supported."""
    if not th or thinking is None:
        return None
    if not thinking:
        return th.get("off")
    levels = th.get("levels") or {}
    lv = level_or_default(th, level, levels) if level is not None else None   # a level the model lacks -> its default
    return levels[lv] if lv else th.get("on")


def resolve_thinking_kwargs(th: Dict[str, Any], thinking: Optional[bool], level: Optional[str]) -> Optional[Dict[str, Any]]:
    """Resolve thinking flag and level to chat_template_kwargs. Returns None if not supported
    or no kwargs configured. The returned dict is a copy and safe to modify."""
    if not th or thinking is None:
        return None
    kwargs = th.get("kwargs") or {}
    if not kwargs:
        return None
    if not thinking and not th.get("always_on"):
        off_kw = kwargs.get("off")
        return dict(off_kw) if off_kw else None
    levels_kw = kwargs.get("levels") or {}
    lv = level_or_default(th, level, levels_kw) if level is not None else None  # a level the model lacks -> its default
    if lv:
        kw = levels_kw[lv]
        return dict(kw) if kw else None
    on_kw = kwargs.get("on")
    return dict(on_kw) if on_kw else None


def _variants(th: Dict[str, Any]) -> set:
    return ({th.get("off"), th.get("on")} | set((th.get("levels") or {}).values())) - {None, ""}


def hidden_chat_ids(reg: Registry) -> set:
    """Chat models not listed in the picker: the «Automatico» model itself and
    every thinking variant (of «Automatico» or of another model): the Think
    toggle and the level chip choose them. They stay accepted if sent."""
    s = settings()
    # the default model is listed apart (`default_row`); its deep alias and the
    # alias-form level models are variants of it, never picker entries
    hidden = {s.model_default, s.model_deep} | set(_env_levels().values()) | _variants(auto_thinking(reg))
    hidden |= {m.id for m in reg.models.values() if not m.paid and local_variant(m.id)}
    for m in reg.models.values():
        if m.thinking:
            hidden |= _variants(m.thinking) - {m.id}
    return hidden


def paid_users() -> Tuple[str, ...]:
    from . import authz
    return authz.owners("MODEL_PAID_USERS", "CODE_OWNERS", "OPS_OWNERS", default_primary=False)


BYOK_MODES = ("all", "owners", "off")


def byok_mode() -> str:
    m = _inst.getenv("MODEL_BYOK", "").strip().lower() or "all"
    return m if m in BYOK_MODES else "off"           # a typo never opens it wider


def byok_allowed(person: str) -> bool:
    """May this PERSON add and use their own (or their space's) API keys?"""
    mode = byok_mode()
    if not person or mode == "off":
        return False
    return True if mode == "all" else can_use_paid(person)


def caller(p: Any) -> Tuple[str, str]:
    """(person, scope) of a principal: the scope owns BYOK models — the
    person in Personal, the work scope in a work space."""
    if getattr(p, "space", None) is not None:
        return (getattr(p, "speaker", "") or p.user_id), p.user_id
    return p.user_id, p.user_id


def may_use(m: "Model", person: str, scope: Optional[str] = None) -> bool:
    """Local models: everybody. A registry-file paid model: the paid users.
    A BYOK model: only its owner scope, and only while BYOK is allowed."""
    if not m.paid:
        from . import local_models
        return local_models.person_ok(m.id, person)
    if m.owner:
        if m.owner == (scope or person) and byok_allowed(person):
            return True
        # SPEC §73.9: a personal key extended to every project, in a work space, for its owner's own turns
        # (`person` is the speaker; a member of the space is somebody else and never gets it)
        if m.all_projects and scope and scope != person and (person or "").lower() == m.owner and byok_allowed(person):
            return True
        # SPEC §53.11 (fence-removal plan): in a project nobody else reads, the person's own key serves the
        # owner's own turns without the administrator's switch (same egress as §73.9, same spend rules)
        if scope and scope != person and (person or "").lower() == m.owner and byok_allowed(person):
            from . import spaces
            if spaces.scope_is_solo(scope):
                return True
        # SPEC §200: a key its administrator shared. Personal scope only (a work space never runs on a
        # personal key), and only while BYOK is not switched off; the grant itself replaces `byok_allowed`
        # (`MODEL_BYOK=owners` must not silently kill sharing).
        p = (person or "").lower()
        if not (m.shared and (scope or person) == person and byok_mode() != "off" and p != m.owner):
            return False
        if p in m.shared:
            return True
        if "*" in m.shared:                 # «everybody»: people only (see paid_models.shared_with_person)
            from . import authz
            return str((authz._users(None).get(p) or {}).get("kind") or "human") == "human"
        return False
    return can_use_paid(person)


def space_note_applies(person: str, reg: "Registry") -> bool:
    """SPEC §73.2/§73.9: in a work space, does a personal cloud key stay out of the list (so the picker's note is
    true)? No personal key at all, or one not extended: yes. Every personal key extended: no."""
    mine = [m for m in reg.models.values() if m.paid and m.owner == person and "chat" in m.uses]
    return not mine or any(not m.all_projects for m in mine)


def code_executor_default() -> str:
    """The Code executor: CODE_MODEL, else the «fast» model the owner chose (Settings > Models, or FAST_MODEL), else the
    install's raw model (LLM_MODEL_FAST / LLM_MODEL, then the one documented default `llm_guard.RAW_MODEL`).
    Only an EXPLICIT fast model counts: the chat fallback of the role is not taken (it may be the ERI Brain endpoint, and
    `eri*` names are reserved for it). No alias is written here."""
    explicit = os.getenv("CODE_MODEL", "").strip()
    if explicit:
        return explicit
    try:
        fast = model_roles.resolve_role("fast", _inst.resolved_full(), os.environ)
        if fast.source.startswith("model_fast:") and not fast.source.endswith(":default"):
            return fast.name
    except model_roles.RoleNotConfigured:
        pass
    return llm_guard.raw_model()


def default_document() -> Dict[str, Any]:
    """Local models only: what this server has without a registry file.

    When the Code executor is one of the base model's own thinking aliases (`locale-1-high`), the
    chat's default model is listed too, as THE local model: the pickers fold the aliases into it
    (`variant_of`) instead of showing «ERI» and «ERI (ragiona)» next to «Auto»."""
    s = settings()
    executor = code_executor_default()
    planner = s.model_deep
    raw_name = _inst.getenv("ASSIST_MODEL_LABEL", "").strip()[:60] or "ERI"
    name = display_name(raw_name, False)
    models = []
    if local_variant(executor) and s.model_default not in (executor, planner):
        models.append({"id": s.model_default, "provider": "litellm", "label": name, "uses": ["chat", "code"],
                       "code_roles": ["executor", "planner"]})
    models.append({"id": executor, "provider": "litellm", "label": name, "uses": ["chat", "code"],
                   "code_roles": ["executor", "planner"]})
    if planner != executor:
        models.append({"id": planner, "provider": "litellm", "label": display_name(f"{raw_name} (ragiona)", False),
                       "uses": ["chat", "code"], "code_roles": ["planner", "executor"], "max_tokens": 32768})
    ids = {m["id"] for m in models}
    return {"providers": [{"id": "litellm", "kind": "litellm"}],
            "models": models + [x for x in local_rows(ids)],
            "defaults": _stored_defaults({"code_executor": executor, "code_planner": planner},
                                         ids | {x["id"] for x in local_rows(ids)})}


def env_chat_models() -> List[Dict[str, Any]]:
    """ASSIST_CHAT_MODELS (SPEC §25.4.1): a JSON list of extra local chat models,
    `[{"id", "label", "vision"?, "thinking"?: {"preset": ...}, "uses"?: ["chat","code"],
    "code_roles"?}]`, all LiteLLM models. `uses` defaults to ALL surfaces (chat, code; QuERI follows code): one
    local model, one list. Say `"uses": ["chat"]` to keep a model out of ERI Code. Invalid JSON: none (logged)."""
    raw = os.getenv("ASSIST_CHAT_MODELS", "").strip()
    if not raw:
        return []
    try:
        rows = json.loads(raw)
        if not isinstance(rows, list):
            raise ValueError("not a list")
    except ValueError as e:
        log.warning("ASSIST_CHAT_MODELS ignored (%s)", e)
        return []
    out = []
    for r in rows:
        if isinstance(r, dict) and r.get("id"):
            # `uses: ["chat","code"]` offers the same local model to ERI Code and QuERI too (their model list is
            # this registry); without it the model is chat only, as before
            uses = [u for u in (r.get("uses") or list(USES)) if u in USES] or list(USES)
            row = {k: r[k] for k in ("id", "vision", "thinking", "context_window", "max_tokens", "grounding", "default_reasoning")
                   if k in r} | {"label": display_name(str(r.get("label") or r["id"]), False),
                                 "provider": "litellm", "uses": uses}
            if "code" in uses:
                row["code_roles"] = [x for x in (r.get("code_roles") or ["executor"]) if x in CODE_ROLES] or ["executor"]
            out.append(row)
    return out


def env_code_models() -> List[Dict[str, Any]]:
    """ASSIST_CODE_MODELS (SPEC §709): a JSON list of extra local models for ERI Code and QuERI only,
    `[{"id", "label", "code_roles"?, "context_window"?, "max_tokens"?}]`, all LiteLLM models. They have no
    `thinking` on purpose (a model trained or served with thinking off): the clients then show no reasoning
    selector for them. Not offered to chat. Invalid JSON: none (logged)."""
    raw = os.getenv("ASSIST_CODE_MODELS", "").strip()
    if not raw:
        return []
    try:
        rows = json.loads(raw)
        if not isinstance(rows, list):
            raise ValueError("not a list")
    except ValueError as e:
        log.warning("ASSIST_CODE_MODELS ignored (%s)", e)
        return []
    out = []
    for r in rows:
        if isinstance(r, dict) and r.get("id"):
            roles = [x for x in (r.get("code_roles") or ["executor"]) if x in CODE_ROLES] or ["executor"]
            out.append({k: r[k] for k in ("id", "context_window", "max_tokens") if k in r}
                       | {"label": display_name(str(r.get("label") or r["id"]), False),
                          "provider": "litellm", "uses": ["code"], "code_roles": roles})
    return out


def _stored_defaults(defaults: Dict[str, str], ids: set) -> Dict[str, str]:
    """The owner's default Code model (settings page) over the server's, when it is a model we have."""
    from . import local_models
    d = local_models.default_for("code")
    return {**defaults, "code_executor": d} if d and d in ids else defaults


def local_rows(known: Optional[set] = None) -> List[Dict[str, Any]]:
    """The local models the server offers beyond the base ones: the env seed rows (ASSIST_CHAT_MODELS and
    ASSIST_CODE_MODELS, the same id in both = ONE model with the uses united) and the models the owner
    switched on in the settings page (`local_models`), whose stored switches override the seed."""
    from . import local_models
    rows: Dict[str, Dict[str, Any]] = {}
    for r in env_chat_models() + env_code_models():
        cur = rows.get(r["id"])
        if cur is None:
            rows[r["id"]] = dict(r)
            continue
        cur["uses"] = [u for u in USES if u in set(cur["uses"]) | set(r["uses"])]
        roles = [x for x in CODE_ROLES if x in set(cur.get("code_roles") or []) | set(r.get("code_roles") or [])]
        if roles:
            cur["code_roles"] = roles
        for k, v in r.items():
            cur.setdefault(k, v)
    for mid, st in local_models.state()["models"].items():
        if mid not in rows and (known is None or mid not in known) and any(st.get(x) for x in local_models.SURFACES):
            rows[mid] = {"id": mid, "label": display_name(mid, False), "provider": "litellm", "uses": [],
                         "code_roles": ["executor"]}
    out = []
    for mid, r in rows.items():
        st = local_models.stored(mid)
        if st is not None:
            if st.get("label"):
                r["label"] = display_name(str(st["label"]), False)
            if st.get("default_reasoning"):
                r["default_reasoning"] = str(st["default_reasoning"])
            r["uses"] = [u for u in USES if (st.get(u) if u in st else u in r["uses"])
                         or (u == "code" and st.get("queri"))]
        if not r["uses"]:
            continue
        if "code" in r["uses"] and not r.get("code_roles"):
            r["code_roles"] = ["executor"]
        out.append(r)
    return out


def default_row(reg: Registry) -> Dict[str, Any]:
    """The chat's default model (what answers when no `model` is sent), named:
    the first entry of the picker (SPEC §25.4.1). Label: ASSIST_MODEL_LABEL,
    else the registry label of ASSIST_MODEL, else its id."""
    mid = settings().model_default
    m = reg.models.get(mid)
    label = display_name(
        _inst.getenv("ASSIST_MODEL_LABEL", "").strip()[:60] or (m.label if m and m.label != mid else "") or mid,
        bool(m and m.paid))
    vision = bool(m and m.vision) or mid.lower() in _csv("MODEL_VISION_IDS")
    return {"id": mid, "label": label, "default": True, "paid": False, "available": True,
            "vision": vision, **caps(auto_thinking(reg)), **model_sampling.wire(mid, reg)}


def _key_available(p: Provider) -> bool:
    if p.kind == "litellm":
        return True
    if p.api_key_env:
        return bool(os.getenv(p.api_key_env, "").strip())
    if p.api_key_enc:
        from .mcp_client import crypto
        try:
            return bool(crypto.decrypt(p.api_key_enc))
        except crypto.SecretError:
            return False
    return False


def parse(doc: Dict[str, Any]) -> Tuple[Registry, List[str]]:
    """Validate a registry document. Hard errors raise RegistryError; soft
    problems (e.g. an enabled direct provider without a usable key, which is
    then treated as disabled) are returned as warnings."""
    if not isinstance(doc, dict):
        raise RegistryError("registry must be a JSON object")
    warnings: List[str] = []
    providers: Dict[str, Provider] = {}
    for raw in doc.get("providers") or []:
        pid = str(raw.get("id") or "")
        kind = str(raw.get("kind") or "")
        if not ID_RX.match(pid) or pid in providers:
            raise RegistryError(f"provider id invalid or duplicated: {pid!r}")
        if kind not in KINDS:
            raise RegistryError(f"provider {pid}: kind must be one of {', '.join(KINDS)}")
        base = str(raw.get("base_url") or DEFAULT_BASE.get(kind, "")).rstrip("/")
        if kind == "openai_compatible" and not base:
            raise RegistryError(f"provider {pid}: base_url is required for openai_compatible")
        if base and not (base.startswith("https://") or kind in ("litellm", "openai_compatible")):
            raise RegistryError(f"provider {pid}: base_url must be https")
        if raw.get("api_key") is not None:
            raise RegistryError(f"provider {pid}: plaintext api_key is not allowed "
                                "(use api_key_enc or api_key_env)")
        if raw.get("api_key_env") and not re.match(r"^[A-Z][A-Z0-9_]{1,63}$", str(raw["api_key_env"])):
            raise RegistryError(f"provider {pid}: api_key_env must be an env var name")
        # direct providers are opt-in: disabled unless explicitly enabled
        enabled = bool(raw.get("enabled", kind == "litellm"))
        p = Provider(pid, kind, base, enabled, str(raw.get("api_key_enc") or ""),
                     str(raw.get("api_key_env") or ""), bool(raw.get("paid", kind != "litellm")),
                     str(raw.get("note") or "")[:300])
        if p.enabled and not _key_available(p):
            warnings.append(f"provider {pid}: enabled but no usable key; treated as disabled")
            p = Provider(**{**p.__dict__, "enabled": False})
        providers[pid] = p
    vision_ids = _csv("MODEL_VISION_IDS")
    models: Dict[str, Model] = {}
    for raw in doc.get("models") or []:
        mid = str(raw.get("id") or "")
        if not ID_RX.match(mid) or mid in models:
            raise RegistryError(f"model id invalid or duplicated: {mid!r}")
        prov = providers.get(str(raw.get("provider") or ""))
        if prov is None:
            raise RegistryError(f"model {mid}: unknown provider {raw.get('provider')!r}")
        uses = tuple(raw.get("uses") or ["chat"])
        roles = tuple(raw.get("code_roles") or (CODE_ROLES[:1] if "code" in uses else ()))
        if any(u not in USES for u in uses) or any(r not in CODE_ROLES for r in roles):
            raise RegistryError(f"model {mid}: uses ⊆ {USES}, code_roles ⊆ {CODE_ROLES}")
        paid = bool(raw.get("paid", prov.paid))
        cost = raw.get("cost") or {}
        if not isinstance(cost, dict):
            raise RegistryError(f"model {mid}: cost must be an object")
        if paid and not (cost or raw.get("note")):
            raise RegistryError(f"model {mid}: a paid model needs a cost or a note")
        upstream = str(raw.get("upstream") or mid)
        vision = bool(raw.get("vision")) or (mid.lower() in vision_ids or upstream.lower() in vision_ids)
        thinking = apply_default(parse_thinking(raw.get("thinking"), f"model {mid}", mid),
                                 None if paid else raw.get("default_reasoning"))
        grounding = str(raw.get("grounding") or "none")
        if grounding not in GROUNDING:
            raise RegistryError(f"model {mid}: grounding must be one of {', '.join(GROUNDING)}")
        if grounding != "none" and (paid or not vision):
            raise RegistryError(f"model {mid}: grounding needs a local vision model (no paid model until the "
                                "API-model hop is built, SPEC §223)")
        models[mid] = Model(mid, prov.id, upstream,
                            str(raw.get("label") or mid)[:60], uses, roles,
                            int(raw.get("context_window") or default_context_window()),
                            int(raw.get("max_tokens") or 16384),
                            paid, dict(cost), bool(raw.get("enabled", True)), str(raw.get("note") or "")[:300],
                            vision=vision, thinking=thinking, grounding=grounding,
                            description=model_blurbs.clean(raw.get("description")) or {})
    defaults = {k: str(v) for k, v in (doc.get("defaults") or {}).items()}
    for k, v in defaults.items():
        if v not in models:
            raise RegistryError(f"default {k}: unknown model {v!r}")
        if models[v].paid:
            # nothing paid is ever used without an explicit choice
            raise RegistryError(f"default {k}: {v!r} is a paid model; defaults must be local")
    return Registry(providers, models, defaults), warnings


_CACHE: Dict[str, Any] = {}


def load() -> Registry:
    path = os.getenv("MODEL_REGISTRY_FILE", "").strip()
    try:
        mtime = os.stat(path).st_mtime if path else None
    except OSError:
        mtime = None
    from . import local_models, paid_models
    key = (path, mtime, code_executor_default(), settings().model_deep, paid_models.version(),
           os.getenv("ASSIST_CHAT_MODELS", ""), os.getenv("ASSIST_CODE_MODELS", ""), local_models.version())
    if _CACHE.get("key") == key:
        return _CACHE["reg"]
    if path and mtime is not None:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
        base = default_document()
        doc.setdefault("defaults", base["defaults"])
        known = {str(x.get("id")) for x in doc.get("models") or []}
        if any(p.get("id") == "litellm" for p in doc.get("providers") or []):
            doc["models"] = list(doc.get("models") or []) + local_rows(known)
            doc["defaults"] = _stored_defaults(doc["defaults"], known | {x["id"] for x in local_rows(known)})
    else:
        doc = default_document()
    reg, _ = parse(doc)
    _merge_paid(reg)
    _CACHE.update(key=key, reg=reg)
    return reg


def _json_dict(raw: Any) -> Dict[str, Any]:
    try:
        v = json.loads(raw) if isinstance(raw, str) and raw else raw
    except ValueError:
        return {}
    return dict(v) if isinstance(v, dict) else {}


def _merge_paid(reg: Registry) -> None:
    """Paid models added from the dashboard (paid_models.py): LiteLLM models
    (`<kind>/<upstream>`), paid, with their price. A model not (yet)
    registered in LiteLLM is listed as unavailable."""
    from . import paid_models
    vision_ids = _csv("MODEL_VISION_IDS")
    for row in paid_models.registry_rows():
        if row["id"] in reg.models or not ID_RX.match(row["id"]):
            continue
        pid = f"paid-{row['provider_id']}"[:80]
        if pid not in reg.providers:
            reg.providers[pid] = Provider(pid, "litellm", "", True, paid=True,
                                          note=paid_models.KINDS.get(row["kind"], {}).get("label", ""))
        uses = tuple(u for u in json.loads(row["uses"]) if u in USES)
        roles = tuple(r for r in json.loads(row["code_roles"]) if r in CODE_ROLES)
        model_id = row["id"]
        vision = bool(row.get("vision")) or (model_id.lower() in vision_ids)
        # the price the picker shows is the one applied (a pending or seen figure never reaches it); it names its
        # currency (the provider's), so no client has to guess or convert
        cost = {**json.loads(row["cost"])}
        if cost:
            cost.setdefault("currency", row.get("currency") or "USD")
        reg.models[model_id] = Model(
            model_id, pid, model_id, display_name(str(row.get("label") or model_id), True), uses, roles,
            int(row["context_window"]), int(row["max_tokens"]), True, cost,
            bool(row["enabled"]), paid_models.cost_note(row, row.get("currency") or "USD"),
            "" if row["synced"] else "not registered in LiteLLM", str(row.get("owner") or ""),
            str(row.get("kind") or ""), vision=vision,
            thinking=(apply_default(parse_thinking(paid_models.thinking_config(
                          model_id, str(row.get('upstream') or ''),
                          None if row.get("can_disable") is None else bool(row["can_disable"])),
                          f"model {model_id}", model_id), row.get("default_reasoning"))
                      if paid_models.reasoning_of(row) else {}),
            shared=tuple(row.get("shared") or ()) if not row.get("space_id") else (),
            all_projects=bool(row.get("all_projects")) and not row.get("space_id"),
            sampling=_json_dict(row.get("sampling")))


def reset() -> None:
    _CACHE.clear()


def available(m: Model, reg: Registry, use: str) -> Tuple[bool, str]:
    p = reg.providers[m.provider]
    if not (m.enabled and p.enabled):
        return False, "disabled"
    if m.blocked:
        return False, m.blocked
    if use not in m.uses:
        return False, f"not for {use}"
    if p.kind not in WIRED.get(use, ()):
        return False, "provider not wired yet"
    return True, ""


def can_use_paid(user_id: str) -> bool:
    return (user_id or "").lower() in paid_users()


def visible(user_id: str, use: str, reg: Optional[Registry] = None,
            scope: Optional[str] = None, surface: Optional[str] = None) -> List[Dict[str, Any]]:
    """The models a user sees for `use` (chat|code), with availability and
    cost. `scope`: whose BYOK models (default: the person's own). `surface`
    (chat|code|queri, default = `use`): QuERI reads the Code list through its own switch."""
    from . import local_models
    reg = reg or load()
    surface = surface or use
    hidden = hidden_chat_ids(reg) if use == "chat" else set()
    out = []
    for m in reg.models.values():
        if use not in m.uses or not m.enabled:
            continue
        if use == "chat" and m.id in hidden:
            continue
        if not may_use(m, user_id, scope):
            continue
        if not m.paid and not local_models.surface_ok(m.id, surface):
            continue
        ok, why = available(m, reg, use)
        row = {"id": m.id, "label": m.label, "provider": m.provider, "kind": reg.providers[m.provider].kind,
               "paid": m.paid, "available": ok, "context_window": m.context_window, "vision": m.vision}
        # ONE row schema for every surface (model_catalog.py): the capabilities of the model, then what a surface
        # does not use is simply ignored by its picker (`surface` of the answer says which sliders it shows)
        row["code_roles"] = list(m.code_roles)
        row.update(caps(m.thinking))
        row.update(model_sampling.wire(m.id, reg))
        blurb = model_blurbs.lookup(m.label, m.id, m.description or None)
        if blurb:
            row["description"] = blurb
        if m.paid:
            row["cost"] = m.cost
            row["cost_note"] = m.note or "Paid API model: usage is billed by the provider."
            # SPEC §73: the conversation leaves this server for the provider
            row["cloud"] = True
            if m.vendor:
                row["vendor"] = m.vendor
            if m.owner:
                row["key"] = ("own" if m.owner == user_id else
                              "shared" if m.shared and (scope or user_id) == user_id else "space")
        if not ok:
            row["reason"] = why
        out.append(row)
    return out


def chat_model_ok(user_id: str, model_id: Optional[str], scope: Optional[str] = None) -> bool:
    """May `user_id` ask for `model_id` in a chat turn? (a registry chat
    model, available; paid ones per `may_use`, BYOK ones of `scope` only)."""
    if not model_id:
        return False
    try:
        reg = load()
    except RegistryError:
        return False
    m = reg.models.get(model_id)
    if m is None or not m.enabled or "chat" not in m.uses:
        return False
    if not may_use(m, user_id, scope):
        return False
    from . import local_models
    if not m.paid and not local_models.surface_ok(m.id, "chat"):
        return False
    return available(m, reg, "chat")[0]


def grounding(model_id: Optional[str]) -> str:
    """The pointing convention of a model (`rel1000` | `px`), `none` when it was not
    cleared for it. Registry flag first, else `MODEL_GROUNDING_IDS` (`id` = rel1000, or
    `id=px`). Never for a paid model."""
    mid = (model_id or "").strip()
    if not mid or is_paid(mid):
        return "none"
    try:
        m = load().models.get(mid)
    except RegistryError:
        m = None
    if m is not None and m.grounding != "none":
        return m.grounding
    for item in os.getenv("MODEL_GROUNDING_IDS", "").split(","):
        name, _, conv = item.strip().partition("=")
        if name.strip().lower() == mid.lower():
            return (conv.strip().lower() or "rel1000") if (conv.strip().lower() or "rel1000") in GROUNDING else "none"
    return "none"


def is_paid(model_id: Optional[str]) -> bool:
    try:
        # a Code session's `<id>@<option>` (SPEC §125) is its registry model
        m = load().models.get((model_id or "").split("@", 1)[0])
    except RegistryError:
        return False
    return bool(m and m.paid)


def resolve_code(user_id: str, executor: Optional[str], planner: Optional[str],
                 scope: Optional[str] = None) -> Tuple[Model, Optional[Model]]:
    """Validate a Code session's model choice; RegistryError when not allowed."""
    reg = load()

    def pick(mid: str, role: str) -> Model:
        m = reg.models.get(mid)
        if m is None or not m.enabled or "code" not in m.uses or role not in m.code_roles:
            raise RegistryError(f"model {mid!r} is not available as Code {role}")
        if not may_use(m, user_id, scope):
            raise RegistryError(f"model {mid!r} is not available to you here")
        from . import local_models
        if not m.paid and not local_models.surface_ok(mid, "code"):
            raise RegistryError(f"model {mid!r} is not offered in ERI Code")
        ok, why = available(m, reg, "code")
        if not ok:
            raise RegistryError(f"model {mid!r}: {why}")
        return m

    ex = pick(executor or reg.defaults.get("code_executor") or next(iter(reg.models)), "executor")
    pl = pick(planner, "planner") if planner else None
    return ex, pl


def main(argv: List[str]) -> int:
    if len(argv) >= 2 and argv[0] == "check":
        with open(argv[1], encoding="utf-8") as f:
            try:
                reg, warns = parse(json.load(f))
            except RegistryError as e:
                print(f"ERROR: {e}")
                return 1
        print(f"ok: {len(reg.providers)} providers, {len(reg.models)} models")
        for w in warns:
            print(f"warning: {w}")
        return 0
    if argv[:1] == ["encrypt"]:
        from .mcp_client import crypto
        print(crypto.encrypt(sys.stdin.read().strip()))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
