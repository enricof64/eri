# SPDX-License-Identifier: AGPL-3.0-only
"""ERI Code's model choice as ERI Chat's: a model plus a reasoning option (SPEC §125).

The clients pick a *base* model (a row of the Code registry, named by its label: «Qwen 3.8
27B», never the alias) and one of its `reasoning_options` (`off`, a level, or `on`). This
module turns that pair into what the runner needs, on the server only:

- a model whose thinking is switched by LiteLLM aliases (alias form, §37.3.1) → that alias
  (`eri-high`);
- a model whose thinking is switched by request parameters (params form, §37.3.2) → a
  session-local id `<base>@<option>` with the real `upstream` and the `chat_template_kwargs`
  the egress proxy adds to every call of that id (the sandbox never chooses them);
- a model without reasoning → the model itself.

`describe()` goes the other way: any id a session stores (`eri-nothink`, `eri-high`,
`eri-nothink@high`, a paid model) → base model, label, reasoning option, location fields.
"""
from __future__ import annotations

import os
from typing import Any, Dict, Optional, Tuple

from .. import model_registry as mr
from ..config import settings

SEP = "@"
# room for the reasoning on top of the answer (the deep alias's own budget, §25.4)
THINK_MAX_TOKENS = 32768


def base_id(mid: Optional[str]) -> str:
    """The registry id of a stored model id (`eri-nothink@high` → `eri-nothink`)."""
    return (mid or "").split(SEP, 1)[0]


def _reg() -> Optional[mr.Registry]:
    try:
        return mr.load()
    except mr.RegistryError:
        return None


def _thinking(mid: str, reg: Optional[mr.Registry]) -> Dict[str, Any]:
    if reg is None:
        return {}
    m = reg.models.get(mid)
    if m is not None and m.paid:
        # SPEC §286: an API model's level is a top-level `reasoning_effort` (llm._payload); the Code relay and
        # egress send `chat_template_kwargs`, which is local-only: no `@level` variants for API models
        return {}
    return mr.thinking_of(mid, reg)


def options(mid: str, reg: Optional[mr.Registry] = None) -> Dict[str, Any]:
    """The reasoning caps of a base model (same fields as the chat rows, §123)."""
    reg = reg if reg is not None else _reg()
    return mr.caps(_thinking(mid, reg))


def _label(mid: str, reg: Optional[mr.Registry]) -> str:
    if reg is None:
        return mid
    if mid == settings().model_default:
        return str(mr.default_row(reg).get("label") or mid)
    m = reg.models.get(mid)
    return m.label if m and m.label else mid


def _variant_of(mid: str, reg: Optional[mr.Registry]) -> Optional[Tuple[str, str]]:
    """(base id, option) when `mid` is a thinking alias of another model: the
    deep alias and the alias-form levels of «Automatico» (also when its
    reasoning goes by parameters, the aliases stay what older sessions stored),
    and the alias-form variants of the registry's models."""
    if reg is None:
        return None
    s = settings()
    cands = [(s.model_default, mr.auto_thinking(reg))]
    cands += [(m.id, dict(m.thinking)) for m in reg.models.values() if m.thinking and m.id != s.model_default]
    for base, th in cands:
        if base == mid or not th or th.get("kwargs"):
            continue
        for name, alias in (th.get("levels") or {}).items():
            if alias == mid:
                return base, name
        if th.get("off") == mid:
            return base, mr.REASONING_OFF
        if th.get("on") == mid:
            return base, th.get("default_level") or mr.REASONING_ON
    opt = mr.local_variant(mid)
    if opt and mid != s.model_default:
        return s.model_default, opt
    env_levels = {v: k for k, v in mr._env_levels().items()}
    if mid in env_levels:
        return s.model_default, env_levels[mid]
    if mid == s.model_deep and mid != s.model_default:
        th = mr.auto_thinking(reg)
        return s.model_default, (th.get("default_level") or mr.REASONING_ON) if th else mr.REASONING_ON
    return None


def describe(mid: Optional[str], reg: Optional[mr.Registry] = None) -> Optional[Dict[str, Any]]:
    """What the clients show for a stored model id: {id, model (base), label,
    reasoning (option or None), paid, cloud}. None for no id."""
    if not mid:
        return None
    reg = reg if reg is not None else _reg()
    base, option = mid, None
    if SEP in mid:
        base, option = mid.split(SEP, 1)
    else:
        v = _variant_of(mid, reg)
        if v:
            base, option = v
        else:
            caps = options(mid, reg)
            # a base id used as is: what a turn without `thinking` does (§123)
            option = caps.get("default_reasoning")
    m = reg.models.get(base) if reg is not None else None
    paid = bool(m and m.paid)
    return {"id": mid, "model": base, "label": _label(base, reg), "reasoning": option,
            "paid": paid, "cloud": paid}


def default_option(mid: str, prefs: Dict[str, Any], reg: Optional[mr.Registry] = None, person: str = "") -> Optional[str]:
    """The option a new choice starts from: the person's chat default (§37.3:
    `reasoning_default` on → `reasoning_level`, else the model's default level),
    else the model's own default (§123); None = the model has no reasoning.
    The chat's new default «reasoning on» (SPEC §831) is for the chat: ERI Code follows `reasoning_default`
    only when the person SAVED it (yes or no), so a Code session of a person who never chose still starts as before."""
    caps = options(mid, reg)
    opts = caps.get("reasoning_options") or []
    if not opts:
        return None
    from .. import chat_prefs
    if prefs.get("reasoning_default") and (not person or chat_prefs.reasoning_explicit(person)):
        level = mr.clamp_option(prefs.get("reasoning_level"), opts, caps.get("default_reasoning_option"))
        if level and level != mr.REASONING_OFF:
            return level
        dl = caps.get("default_reasoning_level")
        if dl in opts:
            return dl
        on = [o for o in opts if o != mr.REASONING_OFF]
        if on:
            return on[0]
    return caps.get("default_reasoning")


def _auto_alias(mid: str, option: str) -> Optional[str]:
    """«Automatico» switched by parameters may still have its LiteLLM aliases
    (ASSIST_MODEL = off, ASSIST_MODEL_DEEP = on, ASSIST_REASONING_LEVELS): an
    alias is preferred to `<id>@<option>` — it is what a Code LiteLLM key that
    lists only the aliases can call, and the same parameters server side."""
    s = settings()
    if mid != s.model_default:
        return None
    if option == mr.REASONING_OFF:
        return s.model_default
    levels = mr._env_levels()
    if option in levels:
        return levels[option]
    if option == mr.REASONING_ON and s.model_deep != s.model_default:
        return s.model_deep
    return None


def entry(m: mr.Model, option: Optional[str], reg: Optional[mr.Registry] = None) -> Dict[str, Any]:
    """The runner's model entry for a base model + option. RegistryError when
    the option is not one of the model's."""
    reg = reg if reg is not None else _reg()
    row: Dict[str, Any] = {"id": m.upstream or m.id, "context_window": m.context_window,
                           "max_tokens": m.max_tokens, "vision": m.vision}
    if m.paid:
        row["cloud"] = True        # SPEC §372: a paid API's window is real: the runner applies no local margin
    th = _thinking(m.id, reg)
    opts = mr.caps(th).get("reasoning_options") or []
    if option is None or not opts:
        return row
    if option not in opts:
        option = mr.clamp_option(option, opts, mr.caps(th).get("default_reasoning_option"))   # unknown -> default
        if option is None:
            raise mr.RegistryError(f"model {m.id!r}: reasoning must be one of {', '.join(opts)}")
    thinking = option != mr.REASONING_OFF
    level = option if option not in (mr.REASONING_OFF, mr.REASONING_ON) else None
    if thinking:
        row["max_tokens"] = max(m.max_tokens, THINK_MAX_TOKENS)
    alias = _auto_alias(m.id, option) if th.get("kwargs") else None
    if alias:
        row["id"] = alias
        return row
    if th.get("kwargs"):
        row["id"] = f"{m.id}{SEP}{option}"
        row["upstream"] = th.get("on") or m.upstream or m.id
        kw = mr.resolve_thinking_kwargs(th, thinking, level)
        if kw:
            row["chat_template_kwargs"] = kw
        return row
    alias = mr.resolve_thinking(th, thinking, level)
    if alias:
        row["id"] = alias
    return row


def with_sampling(row: Dict[str, Any], m: mr.Model, option: Optional[str], person: str) -> Dict[str, Any]:
    """SPEC §199: the person's ERI Code sampling profile on a LOCAL model's entry — the egress proxy
    sends it with every request of the session (Pi sends none of its own). API models: untouched."""
    if m.paid:
        return row
    from .. import chat_prefs, local_models, sampling
    thinking = bool(option) and option != mr.REASONING_OFF
    prof = sampling.explicit(chat_prefs.get(person) if person else None, "code")
    # the person's own style wins; else the owner's ERI Code setting for this model (Settings, «Local models»)
    row["sampling"] = sampling.params(prof, thinking) if prof else local_models.sampling_for("code", m.id, thinking)
    return row


def by_base(usage_by_model: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Usage per registry model: the `<base>@<option>` ids of one model summed
    under the base (paid spend and project budgets price the base)."""
    out: Dict[str, Dict[str, Any]] = {}
    for mid, u in (usage_by_model or {}).items():
        if not isinstance(u, dict):
            continue
        b = base_id(mid)
        if b == mid and b not in out:
            out[b] = dict(u)
            continue
        acc = out.setdefault(b, {})
        for k, v in u.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                acc[k] = acc.get(k, 0) + v
    return out


def code_rows(rows: list, person: str, reg: Optional[mr.Registry] = None) -> list:
    """The Code rows of `GET /v1/code/models`, named and with reasoning (SPEC §125):
    every row gets the chat caps of its model (§123) and `start_reasoning` (the
    option a new choice of it starts from: the person's chat default); the base
    model takes the chat's name (ASSIST_MODEL_LABEL); a thinking alias of a listed
    model (the deep alias, a level alias) says so with `variant_of` + `variant_reasoning`
    and carries the base's name — new clients fold it into the base, older ones
    still see it as a row."""
    from .. import chat_prefs
    reg = reg if reg is not None else _reg()
    prefs = chat_prefs.get(person) if person else dict(chat_prefs.DEFAULTS)
    ids = {r.get("id") for r in rows}
    out = []
    for r in rows:
        mid = str(r.get("id") or "")
        row = dict(r)
        v = _variant_of(mid, reg)
        if v and v[0] in ids:
            row["variant_of"], row["variant_reasoning"] = v
            row["label"] = _label(v[0], reg)
            row.update(mr.caps({}))
            row["start_reasoning"] = None
        else:
            row["label"] = _label(mid, reg)
            row.update(options(mid, reg))
            row["start_reasoning"] = default_option(mid, prefs, reg, person)
        out.append(row)
    return out
