# SPDX-License-Identifier: MPL-2.0
"""A model alias the config names but LiteLLM no longer serves (regression, 2026-11-14).

On 2026-11-12 LiteLLM's `qwen3.8-27b` became `locale-1`; `ASSIST_REASONING_PARAMS` kept naming the old one,
so every chat turn with reasoning on «Automatico» asked LiteLLM for a model that did not exist (HTTP 400,
«Scusa, ho avuto un problema»), and 13 stored WhatsApp chats did the same. Nothing said so until a person
hit it. This looks at every alias the settings point at, once at startup and then every few hours, and logs
an ERROR naming each one LiteLLM does not list: the failure is read in the log, not discovered in a chat.
It only reads (`GET /v1/models`); it never changes anything, and an unreachable LiteLLM says nothing."""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Dict, List, Optional

from . import http, model_registry, paid_models
from .config import settings

log = logging.getLogger("brain-assist.aliases")

RECHECK_S = 6 * 3600
_state: Dict[str, object] = {"missing": [], "checked": 0.0, "task": None, "absent_defaults": set()}


def absent_defaults() -> set:
    """Built-in default aliases (text tools) that the endpoint does not serve: callers use another model."""
    return set(_state["absent_defaults"])  # type: ignore[arg-type]


def configured() -> Dict[str, str]:
    """Every LiteLLM alias the settings name, with where (a human-readable origin)."""
    s = settings()
    out: Dict[str, str] = {s.model_default: "ASSIST_MODEL", s.model_deep: "ASSIST_MODEL_DEEP",
                          s.batch_model: "BATCH_MODEL"}
    from . import text_transform
    for mid, origin in text_transform.configured_models().items():
        out.setdefault(mid, origin)
    code = os.getenv("CODE_MODEL", "").strip()
    if code:
        out[code] = "CODE_MODEL"
    for mid in s.models_allowed:
        out[mid] = "ASSIST_MODELS_ALLOWED"
    for name, mid in model_registry._env_levels().items():
        out[mid] = f"ASSIST_REASONING_LEVELS[{name}]"
    try:
        th = model_registry.auto_thinking()
    except Exception:  # noqa: BLE001 - a broken thinking config is reported by its own parser
        th = {}
    for mid in model_registry._variants(th):
        out.setdefault(mid, "ASSIST_REASONING_PARAMS")
    try:
        reg = model_registry.load()
        for m in reg.models.values():
            if not m.paid and reg.providers[m.provider].kind == "litellm":
                out.setdefault(m.upstream or m.id, f"registry model {m.id}")
    except model_registry.RegistryError:
        pass
    return {k: v for k, v in out.items() if k}


async def served() -> Optional[set]:
    """The ids LiteLLM lists, or None when it cannot be asked (never a false alarm)."""
    url, key = paid_models.litellm_admin()
    key = key or settings().litellm_key
    try:
        r = await http.client().get(f"{url}/v1/models", headers={"Authorization": f"Bearer {key}"}, timeout=10)
        if r.status_code != 200:
            return None
        return {str(m.get("id")) for m in (r.json().get("data") or [])}
    except Exception:  # noqa: BLE001
        return None


async def check() -> List[str]:
    """The aliases the settings name that LiteLLM does not serve (logged as ERROR)."""
    have = await served()
    if have is None:
        return []
    missing = sorted(a for a in configured() if a not in have)
    _state["missing"], _state["checked"] = missing, asyncio.get_event_loop().time()
    for a in missing:
        log.error("model alias %r (%s) is not served by LiteLLM: turns that use it fail with HTTP 400",
                  a, configured().get(a))
    # The built-in text-tool aliases are optional: a plain endpoint does not have them, and nothing is wrong.
    # One INFO line, the first time each is seen absent; the feature falls back to the fast model.
    from . import text_transform
    absent = {a for a in text_transform.default_models() if a not in have and a not in configured()}
    for a in sorted(absent - _state["absent_defaults"]):  # type: ignore[operator]
        log.info("model alias %r (default of %s) is not served by this endpoint: the text tools use the fast model instead",
                 a, text_transform.default_models().get(a))
    _state["absent_defaults"] = absent
    # 19/12: the same doctor for ERI Code — a Code model whose LiteLLM model the runner's key does not allow
    try:
        from .code import key_access
        await key_access.check()
    except Exception:  # noqa: BLE001 - the code check never breaks the alias check
        log.exception("ERI Code key check failed")
    return missing


async def _loop() -> None:
    await asyncio.sleep(30)                      # LiteLLM may still be starting
    while True:
        try:
            await check()
        except Exception:  # noqa: BLE001
            log.exception("alias check failed")
        await asyncio.sleep(RECHECK_S)


def start() -> None:
    if _state.get("task") is None:
        _state["task"] = asyncio.get_event_loop().create_task(_loop())


def status() -> Dict[str, object]:
    return {"missing": list(_state["missing"]), "checked": bool(_state["checked"])}
