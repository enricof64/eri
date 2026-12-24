# SPDX-License-Identifier: MPL-2.0
"""The door to `eri-finance-engine`, op `tax_estimate` (docs/dev/eri-finance-engine.md): `POST {FINANCE_ENGINE_URL}/v1/run` over loopback.

There is no Python port of the tax maths on purpose (docs 27.5), so with no engine configured, down or refusing, the answer is «not available» with a reason: never a
computed figure. A refusal the engine means (`no_pack`, a bad input) is not a failure of the door and is passed through under its own state. Nothing leaves this host:
a non-local URL is ignored. A log line carries the kind of failure and never the URL, the request or a value."""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional
from urllib.parse import urlparse

log = logging.getLogger("finance-agent.tax")
SCHEMA = "eri.finance.engine/1"


@dataclass(frozen=True)
class Answer:
    state: str                              # ok | no_pack | refused | unavailable
    result: Optional[Dict[str, Any]] = None
    code: str = ""                          # the engine's stable error code, or the reason of `unavailable`
    path: str = ""


def engine_url(env: Optional[Mapping[str, str]] = None) -> str:
    """`FINANCE_ENGINE_URL` when it is a loopback or an internal host name; else empty (a non-local URL is ignored, like `FINANCE_MATCH_URL`)."""
    e = os.environ if env is None else env
    url = (e.get("FINANCE_ENGINE_URL") or "").strip()
    host = (urlparse(url).hostname or "").lower()
    if not url or (host not in ("127.0.0.1", "localhost", "::1") and not host.endswith(".internal") and "." in host):
        return ""
    return url.rstrip("/")


async def tax_estimate(params: Dict[str, Any], *, env: Optional[Mapping[str, str]] = None, transport: Any = None) -> Answer:
    url = engine_url(env)
    if not url:
        return Answer("unavailable", code="engine_not_configured")
    import httpx
    try:
        async with httpx.AsyncClient(timeout=15.0, transport=transport) as c:
            r = await c.post(url + "/v1/run", json={"schema": SCHEMA, "op": "tax_estimate", "params": params})
        doc = r.json()
    except Exception as e:  # noqa: BLE001 - never echo the URL or the body
        log.warning("tax engine unreachable (%s)", type(e).__name__)
        return Answer("unavailable", code="engine_unreachable")
    if not isinstance(doc, dict):
        return Answer("unavailable", code="engine_bad_answer")
    if doc.get("ok") is True and isinstance(doc.get("result"), dict) and doc["result"].get("estimate") is True:
        return Answer("ok", result=doc["result"])
    err = doc.get("error") if isinstance(doc.get("error"), dict) else {}
    code = str(err.get("code") or "")[:40]
    if code == "no_pack":
        return Answer("no_pack", code=code)
    if code in ("busy", "timeout", "internal") or not code:
        log.warning("tax engine could not answer (%s)", code or "no_code")
        return Answer("unavailable", code="engine_" + (code or "bad_answer"))
    log.warning("tax engine refused the request (%s)", code)
    return Answer("refused", code=code, path=str(err.get("path") or "")[:80])
