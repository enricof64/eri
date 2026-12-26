# SPDX-License-Identifier: MPL-2.0
"""Runner side of the egress MCP guard (mcp_guard.py): tells the proxy which tool calls the approval gate let
through. Best effort and silent when the guard is off; a failure never blocks a session (the proxy then refuses
the call, which is the safe side)."""
from __future__ import annotations

import logging
from typing import Any, Optional, Tuple

import httpx

from . import mcp_guard
from .config import Settings

log = logging.getLogger("code-runner.mcp-ctl")

TRANSPORT: Optional[httpx.AsyncBaseTransport] = None   # tests inject a MockTransport


def active(s: Settings) -> bool:
    return s.mcp_guard != "off" and len(s.mcp_proof_key) >= 32 and bool(s.egress_url)


async def _post(s: Settings, msg: Tuple[bytes, str]) -> bool:
    base = s.egress_url[:-3] if s.egress_url.endswith("/v1") else s.egress_url
    try:
        async with httpx.AsyncClient(transport=TRANSPORT, timeout=5) as c:
            r = await c.post(f"{base}/internal/mcp-ctl", content=msg[0], headers={"X-Eri-Sig": msg[1]})
        return r.status_code == 200 and bool(r.json().get("ok"))
    except (httpx.HTTPError, ValueError) as e:
        log.warning("mcp guard control call failed (%s)", type(e).__name__)
        return False


def call_of(policy: Any, tool: str, args: Any) -> Optional[Tuple[str, str, Any]]:
    """(server, upstream tool name, arguments) of an MCP call to the owner's servers; None for anything else."""
    a = args if isinstance(args, dict) else {}
    if not policy._is_mcp(tool):
        return None
    server = policy._mcp_server(tool, a)
    if server not in ("eri-brain", "eri-coding"):
        return None
    part = policy._mcp_tool_part(tool)
    if part is not None:
        return server, part, a
    name = str(a.get("tool") or "")
    for pref in (server + "_", server.replace("-", "_") + "_"):
        if name.startswith(pref):
            name = name[len(pref):]
    return (server, name, a.get("args")) if name else None


async def grant(s: Settings, sid: str, policy: Any, tool: str, args: Any) -> bool:
    if not active(s) or not sid:
        return False
    c = call_of(policy, tool, args)
    if c is None:
        return False
    return await _post(s, mcp_guard.make_grant(s.mcp_proof_key, sid, c[0], c[1], c[2]))


async def revoke(s: Settings, sid: str) -> bool:
    if not active(s) or not sid:
        return False
    return await _post(s, mcp_guard.make_revoke(s.mcp_proof_key, sid))
