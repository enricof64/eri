# SPDX-License-Identifier: MPL-2.0
"""Session tokens for the LLM egress proxy (stateless HMAC).

The sandbox holds NO real credential: only a token that the egress proxy
accepts for one session, a short list of model ids and until an expiry.
Format: `ecs1.<b64url(json claims)>.<b64url(hmac-sha256)>`.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any, Dict, List, Optional

PREFIX = "ecs1"


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def mint(key: str, sid: str, models: List[str], ttl_s: float, now: Optional[float] = None,
         registries: bool = False, mcp: bool = False, brain: bool = False, bind: bool = False,
         scope: Optional[List[str]] = None,
         routes: Optional[Dict[str, Dict[str, Any]]] = None) -> str:
    """`registries`: the session may also use the package-registry routes of
    the egress proxy (Auto mode with CODE_AUTO_REGISTRY_EGRESS, SPEC §25.16).
    `mcp`: the session may reach the owner's MCP servers through the proxy,
    which adds their bearer itself (full access, SPEC §83.3).
    `brain`: the session may use the Brain MCP (personal data); a proxy with CODE_EGRESS_BRAIN_REQUIRES_CLAIM=1
    refuses it without this claim, whatever the session asks.
    `scope`: the project slugs the Coding MCP may be asked about (coding_scope.py); `*` = no restriction.
    `bind`: with the egress MCP guard on, the token is tied to the first peer that uses it (or the one the runner
    names) and dies with the session.
    `routes`: {session model id: {"model": upstream, "kw": chat_template_kwargs}}
    for the ids that name a model + reasoning choice (SPEC §125): the proxy
    sends the upstream model with those parameters, the sandbox cannot change
    them (they are signed with the rest)."""
    if len(key) < 32:
        raise ValueError("egress key must be at least 32 characters")
    claims: Dict[str, Any] = {"sid": sid, "models": list(models), "exp": int((now or time.time()) + ttl_s)}
    if registries:
        claims["reg"] = 1
    if mcp:
        claims["mcp"] = 1
    if brain:
        claims["brain"] = 1     # may use the Brain MCP when the proxy requires the claim
    if scope is not None:
        claims["scope"] = list(scope)    # Coding MCP: the project slugs the session may name (`*` = all)
    if bind:
        claims["bind"] = 1       # MCP guard: the token works from one network peer only
    if routes:
        claims["routes"] = {k: v for k, v in routes.items() if k in claims["models"]}
    body = _b64(json.dumps(claims, separators=(",", ":"), sort_keys=True).encode())
    sig = hmac.new(key.encode(), f"{PREFIX}.{body}".encode(), hashlib.sha256).digest()
    return f"{PREFIX}.{body}.{_b64(sig)}"


def verify(key: str, token: str, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """The claims of a valid, unexpired token; None otherwise."""
    if not key or len(key) < 32 or not token:
        return None
    try:
        prefix, body, sig = token.split(".")
    except ValueError:
        return None
    if prefix != PREFIX:
        return None
    want = hmac.new(key.encode(), f"{PREFIX}.{body}".encode(), hashlib.sha256).digest()
    try:
        if not hmac.compare_digest(want, _unb64(sig)):
            return None
        claims = json.loads(_unb64(body))
    except (ValueError, TypeError):
        return None
    if not isinstance(claims, dict) or int(claims.get("exp", 0)) < int(now or time.time()):
        return None
    return claims
