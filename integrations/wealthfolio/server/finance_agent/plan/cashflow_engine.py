# SPDX-License-Identifier: MPL-2.0
"""The door to the cash forecast (docs/dev/eri-finance-cashflow.md 9, 10.1, slice CF6): the `cf_forecast` op of `eri-finance-engine` over localhost when
`FINANCE_ENGINE_URL` is set and answers, with the seeded bands; else the deterministic Python line (`cashflow_forecast`), which says so: `engine: python`,
`paths: 0`, `bands: false`. An older engine that does not know the op (`unknown_op`) is the same case: the answer degrades to the single line, it never
pretends to have bands and it never uses floating-point maths of its own. Nothing leaves this host: a non-local URL is ignored. Nothing here writes."""
from __future__ import annotations

import logging
import os
from typing import Any, Dict, Mapping, Optional
from urllib.parse import urlparse

from . import cashflow_coverage as CV, cashflow_forecast as CF

log = logging.getLogger("finance-agent.plan.cashflow")
SCHEMA = "eri.finance.engine/1"


def _url(env: Optional[Mapping[str, str]] = None) -> str:
    e = os.environ if env is None else env
    url = (e.get("FINANCE_ENGINE_URL") or "").strip()
    host = (urlparse(url).hostname or "").lower()
    if not url or (host not in ("127.0.0.1", "localhost", "::1") and not host.endswith(".internal") and "." in host):
        return ""
    return url.rstrip("/")


async def _post(url: str, params: Dict[str, Any], transport: Any, op: str = "cf_forecast") -> Optional[Dict[str, Any]]:
    import httpx
    try:
        async with httpx.AsyncClient(timeout=30.0, transport=transport) as c:
            r = await c.post(url + "/v1/run", json={"schema": SCHEMA, "op": op, "params": params})
        doc = r.json()
        if doc.get("ok") is True and isinstance(doc.get("result"), dict) and isinstance(doc["result"].get("assumptions"), dict):
            return doc["result"]
        code = (doc.get("error") or {}).get("code", "")
    except Exception as e:  # noqa: BLE001 - never echo the URL or the body
        log.warning("cash engine unavailable (%s): the deterministic Python line answers", type(e).__name__)
        return None
    log.warning("cash engine refused %s (%s): the deterministic Python line answers", op, code[:40])
    return None


async def forecast(params: Mapping[str, Any], *, env: Optional[Mapping[str, str]] = None, transport: Any = None) -> Dict[str, Any]:
    """`cf_forecast` (10.3, 10.9): the answer of the engine with its bands, else the deterministic line. A bad request is a ValueError (the same on both)."""
    p = dict(params)
    CF.compile_(p)                                           # validates the same way as the engine
    url = _url(env)
    if url and p.get("paths", 2000) > 0:
        got = await _post(url, p, transport)
        if got is not None:
            return {**got, "engine": "rust", "bands": True}
    return {**CF.forecast({**p, "paths": 0}), "engine": "python", "bands": False}


async def coverage(params: Mapping[str, Any], *, env: Optional[Mapping[str, str]] = None, transport: Any = None) -> Dict[str, Any]:
    """`cf_coverage` (10.7, 10.9): the year view and the margins of the big expenses. The engine's answer with its percentiles, else the deterministic Python reference
    (`cashflow_coverage`), labelled `engine: python`, `paths: 0`, `bands: false`. A bad request is a ValueError (the same on both)."""
    p = dict(params)
    CV._compile(p)                                           # validates the same way as the engine
    url = _url(env)
    if url and p.get("paths", 1000) > 0:
        got = await _post(url, p, transport, "cf_coverage")
        if got is not None:
            return {**got, "engine": "rust", "bands": True}
    return {**CV.coverage({**p, "paths": 0}), "engine": "python", "bands": False}
