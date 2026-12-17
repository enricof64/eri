# SPDX-License-Identifier: MPL-2.0
"""Which listeners this process runs, and with which auth. Pure functions of the environment.

Four listeners exist; their container ports and the host ports compose publishes for them are fixed, so no
MCP client, connector or OAuth resource URL changes when the two old containers become one:

    listener       container port   host port (compose)           auth
    brain          8766             SB_BRAIN_MCP_PORT   (8767)    AUTH_MODE, default bearer
    coding         8767             SB_CODING_MCP_PORT  (8768)    AUTH_MODE, default bearer
    brain-oauth    8776             SB_BRAIN_MCP_OAUTH_PORT (8777)  MCP_OAUTH_MODE, default oidc
    coding-oauth   8777             SB_CODING_MCP_OAUTH_PORT (8778) MCP_OAUTH_MODE, default oidc

`MCP_ENDPOINTS` (comma-separated, default `brain,coding`) names the servers this process holds. The OAuth
front of a server starts with it when it is configured (OIDC_ISSUER, OIDC_CLIENT_ID and the server's public
URL are all set) and `MCP_OAUTH` is not `off`; a half-configured front is skipped with a log line, never half
started. A server that is not named is never imported: its code, its subprocess runner and its volumes stay out
of the process (see docs/operate/modular-core.md, "One MCP image, split exposure").
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import List, Mapping, Optional

ENDPOINTS = ("brain", "coding")
DEFAULT_ENDPOINTS = "brain,coding"
_FALSE = ("0", "false", "no", "off")


@dataclass(frozen=True)
class Listener:
    id: str            # brain | coding | brain-oauth | coding-oauth
    endpoint: str      # brain | coding
    port: int          # container port
    mode: str          # bearer | oidc | oidc-direct
    public_url: str    # only for the OAuth fronts
    name: str          # MCP_SERVER_NAME of this listener


_PORTS = {"brain": 8766, "coding": 8767, "brain-oauth": 8776, "coding-oauth": 8777}
_PUBLIC_URL_ENV = {"brain": "BRAIN_MCP_PUBLIC_URL", "coding": "CODING_MCP_PUBLIC_URL"}
_NAME_ENV = {"brain": "BRAIN_MCP_SERVER_NAME", "coding": "CODING_MCP_SERVER_NAME"}
_NAME_DEFAULT = {"brain": "second-brain", "coding": "eri-coding"}


def _env(name: str, e: Mapping[str, str]) -> str:
    """One variable, empty when unset (the literal first argument is what scripts/env-audit.py looks for)."""
    return e.get(name) or ""


def endpoints(env: Optional[Mapping[str, str]] = None) -> List[str]:
    e = os.environ if env is None else env
    raw = ((_env("MCP_ENDPOINTS", e) or "").strip() or DEFAULT_ENDPOINTS).replace(";", ",").replace(" ", ",")
    out: List[str] = []
    for w in raw.split(","):
        w = w.strip().lower()
        if not w:
            continue
        if w not in ENDPOINTS:
            raise ValueError(f"MCP_ENDPOINTS: unknown endpoint {w!r} (known: {', '.join(ENDPOINTS)})")
        if w not in out:
            out.append(w)
    if not out:
        raise ValueError("MCP_ENDPOINTS names no endpoint")
    return out


def server_name(endpoint: str, env: Optional[Mapping[str, str]] = None) -> str:
    """The name clients show as the tools' prefix. `BRAIN_MCP_SERVER_NAME` / `CODING_MCP_SERVER_NAME` first;
    the old `MCP_SERVER_NAME` (one variable that two containers read with different defaults) only applies when
    exactly one server runs here, which is how it was used: a merged process cannot give two servers one name."""
    e = os.environ if env is None else env
    specific = (e.get(_NAME_ENV[endpoint]) or "").strip()
    if specific:
        return specific
    legacy = (_env("MCP_SERVER_NAME", e) or "").strip()
    if legacy and len(endpoints(env)) == 1:
        return legacy
    return _NAME_DEFAULT[endpoint]


def oauth_state(endpoint: str, env: Optional[Mapping[str, str]] = None) -> tuple[bool, str]:
    """(start it?, why not). The front needs the issuer, the client id and its public URL."""
    e = os.environ if env is None else env
    if (_env("MCP_OAUTH", e) or "auto").strip().lower() in _FALSE:
        return False, "MCP_OAUTH=off"
    have = {k: bool((e.get(k) or "").strip()) for k in ("OIDC_ISSUER", "OIDC_CLIENT_ID", _PUBLIC_URL_ENV[endpoint])}
    if all(have.values()):
        return True, ""
    if not any(have.values()):
        return False, "not configured"
    return False, "incomplete: missing " + ", ".join(k for k, v in have.items() if not v)


def listeners(env: Optional[Mapping[str, str]] = None) -> tuple[List[Listener], List[str]]:
    """(listeners to start, log lines about the ones skipped)."""
    e = os.environ if env is None else env
    out: List[Listener] = []
    notes: List[str] = []
    bearer_mode = (_env("AUTH_MODE", e) or "bearer").strip()
    oauth_mode = (_env("MCP_OAUTH_MODE", e) or "oidc").strip()
    for ep in endpoints(e):
        out.append(Listener(ep, ep, _PORTS[ep], bearer_mode,
                            (_env("PUBLIC_BASE_URL", e) or "").strip(),   # only an AUTH_MODE other than bearer reads it
                            server_name(ep, e)))
    for ep in endpoints(e):
        ok, why = oauth_state(ep, e)
        if ok:
            out.append(Listener(f"{ep}-oauth", ep, _PORTS[f"{ep}-oauth"], oauth_mode,
                                e[_PUBLIC_URL_ENV[ep]].strip(), server_name(ep, e)))
        elif why not in ("not configured", "MCP_OAUTH=off"):
            notes.append(f"{ep}-oauth listener not started: {why}")
    return out, notes
