# SPDX-License-Identifier: MPL-2.0
"""Limits of `estrai_da_documenti` (SPEC §120): web settings first, env as default.

The owner edits them in the web settings (dashboard «Sistema», eri-brain-api
`/v1/settings/extract`, stored in `brain_settings`); brain-assist reads them
through `/v1/internal/settings/extract` with a short cache. When eri-brain-api is
unreachable or the key was never saved, the environment decides
(`EXTRACT_MAX_DOCS`, `EXTRACT_MAX_TOKENS_DOC`), then the built-in defaults.
Every value is clamped here as well: a bad row cannot unbound a job.
"""
from __future__ import annotations

import logging
import os
import time
from typing import Any, Dict

log = logging.getLogger("brain-assist.extract")

DEFAULTS = {"max_docs": 200, "max_tokens_doc": 24_000}
CLAMP = {"max_docs": (1, 500), "max_tokens_doc": (1_000, 100_000)}
ENV = {"max_docs": "EXTRACT_MAX_DOCS", "max_tokens_doc": "EXTRACT_MAX_TOKENS_DOC"}
TTL_S = 60.0

_CACHE: Dict[str, Any] = {"exp": 0.0, "web": {}}


def _clamp(key: str, v: Any) -> int:
    lo, hi = CLAMP[key]
    try:
        n = int(float(v))
    except (TypeError, ValueError):
        n = DEFAULTS[key]
    return max(lo, min(hi, n))


def env_defaults() -> Dict[str, int]:
    out = {}
    for k, name in ENV.items():
        raw = os.getenv(name, "").strip()
        out[k] = _clamp(k, raw) if raw else DEFAULTS[k]
    return out


def merge(web: Dict[str, Any]) -> Dict[str, int]:
    """Web value when set, else env/default; always clamped."""
    out = env_defaults()
    for k in DEFAULTS:
        v = (web or {}).get(k)
        if v not in (None, ""):
            out[k] = _clamp(k, v)
    return out


async def limits() -> Dict[str, int]:
    if _CACHE["exp"] < time.time():
        from . import brain
        from .errors import ApiError
        try:
            d = await brain._req("GET", brain._m("/v1/internal/settings/extract"), timeout=3)
            _CACHE["web"] = d if isinstance(d, dict) else {}
            _CACHE["exp"] = time.time() + TTL_S
        except ApiError as e:
            # eri-brain-api without the route (older image) or unreachable: env decides
            log.debug("extract settings unreadable (%s): env defaults", e.code)
            _CACHE["exp"] = time.time() + 15
    return merge(_CACHE["web"])


def reset_cache() -> None:
    _CACHE.update({"exp": 0.0, "web": {}})
