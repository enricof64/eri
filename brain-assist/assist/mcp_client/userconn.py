# SPDX-License-Identifier: MPL-2.0
"""Per-user connector credentials for OpenAPI tool servers (SPEC §30.6).

Some tool servers act on a per-person account: ERI Chef (chef-agent) works in
Mealie, and Mealie recipes, meal plans and shopping lists belong to the
household of the Mealie user whose token is used. A single service token would
make everybody act as its owner. Instead, for the servers the OPERATOR lists in
`MCP_USER_CONNECTORS`, every call carries the calling person's own credentials
of that connector:

    MCP_USER_CONNECTORS=mealie=http://chef-agent:8000

- `X-Brain-User: <user_id>` — who is talking (for the server's logs/labels);
- `X-Connector-Token: <token>` — that person's token of the connector;
- `X-Connector-Url: <url>` — that person's instance URL, only if they set one.

Credentials come from eri-brain-api's connector registry
(`GET /v1/internal/connections/<connector>`, service token): the person's row
first; the legacy environment variable only for the primary user (eri-brain-api's
rule, the same for every per-user connector). A person without the connector
gets a clear tool error and the server is NOT called.

Why the operator decides and not the server's owner in the UI: a server that
receives people's tokens must be one the deployment trusts. If the setting lived
on the server record, anybody allowed to register a tool server (or a shared
account's member using a server another member registered) could point it at a
URL of their choice and collect the tokens of whoever calls it. The match is on
the base URL (same origin, path prefix), the exact URL the server was saved with.
The headers are reserved: an OpenAPI operation cannot declare them as
model-filled parameters, and they override anything else with the same name.

A server that authenticates with a header of its own (TRIP wants `X-API-Token`)
gets the SAME per-person token under that name, chosen by the operator with a
`;header=<Name>` option on the entry (SPEC §640):

    MCP_USER_CONNECTORS=trip=http://trip:8000;header=X-API-Token

Then the call carries `X-Brain-User` and `<Name>: <the caller's token>` and
NOT `X-Connector-Token` (the secret travels under one name only, the one the
server reads); `X-Connector-Url` is not sent. The name is reserved for that
server like the standard ones: the model cannot set it and it overrides the
stored auth header. Anyone without the connector gets the usual clear error and
the server is not called, so nobody ever acts with somebody else's token (a
shared token in the server's stored auth header would defeat that: leave it
empty). Several `;key=value` options may follow in the future; an unknown
option or a bad header name makes the entry ignored, never half-applied. The
`;` is also valid in a URL path, but a base URL for tool servers has none.

BUNDLES (SPEC §31.4). A server that works over several services, each with a
per-person account (ERI media: Radarr, Sonarr, Jellyfin, SABnzbd...), is listed
once with its connectors joined by `+`:

    MCP_USER_CONNECTORS=mealie=http://chef-agent:8000,radarr+sonarr+jellyfin=http://media-agent:8000

Every call then carries `X-Brain-User` and `X-Brain-Connectors`: base64url of
the JSON `{connector: {field: value}}` with the caller's own configuration of
each connector of the bundle that they have (all fields: URL, key, user,
password — whatever the connector holds). A bundle never fails here for a
missing connector: which tool needs which service is the server's knowledge, so
the server answers "connect your X account" for the tools it cannot serve (and
applies its own fallback for the primary user, whose legacy keys live in its
environment). Nothing about other people ever leaves brain-assist.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from . import netguard

ENV = "MCP_USER_CONNECTORS"
HEADER_USER = "X-Brain-User"
HEADER_TOKEN = "X-Connector-Token"
HEADER_URL = "X-Connector-Url"
HEADER_BUNDLE = "X-Brain-Connectors"
RESERVED = {HEADER_USER.lower(), HEADER_TOKEN.lower(), HEADER_URL.lower(), HEADER_BUNDLE.lower()}
BUNDLE_MAX = 12000          # bytes of the encoded header (uvicorn/h11 accept far more)
HEADER_IDENTITY = "X-Brain-Identity"     # signed identity, SPEC §32 (broker.py)
RESERVED.add(HEADER_IDENTITY.lower())
CONNECTOR_RX = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
USER_RX = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
CACHE_TTL_S = 60.0

_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}


class MissingConnection(Exception):
    """The calling person has not connected the service: nothing is called."""

    def __init__(self, connector: str, user: str):
        super().__init__(connector)
        self.connector = connector
        self.user = user


class Unavailable(Exception):
    """The registry could not be read (eri-brain-api down): nothing is called."""


def reset() -> None:
    _CACHE.clear()


def _base(url: str) -> Optional[Tuple[Tuple[str, str, int], str]]:
    try:
        origin = netguard.parse(url)
    except netguard.BlockedURL:
        return None
    path = urlsplit(url.strip()).path.rstrip("/")
    return origin, path


HEADER_NAME_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,63}$")
# never a credential header: protocol/hop-by-hop names and brain-assist's own
NOT_A_TOKEN_HEADER = {"host", "content-length", "content-type", "accept", "connection", "transfer-encoding",
                      "te", "upgrade", "cookie", "proxy-authorization", "set-cookie"}


def _entries() -> List[Tuple[str, str, Optional[str]]]:
    """(connector, base URL, token header or None) from `MCP_USER_CONNECTORS`
    (`connector=url[;header=Name]`, comma separated; malformed entries are
    ignored)."""
    out = []
    for item in os.getenv(ENV, "").split(","):
        conn, sep, rest = item.strip().partition("=")
        conn = conn.strip().lower()
        url, *opts = [x.strip() for x in rest.split(";")]
        header: Optional[str] = None
        ok = True
        for o in opts:
            k, _, v = o.partition("=")
            if k.strip().lower() == "header" and v.strip() and header is None:
                header = v.strip()
            elif o:
                ok = False                       # unknown or repeated option: ignore the entry
        if header is not None and (not HEADER_NAME_RX.match(header)
                                   or header.lower() in NOT_A_TOKEN_HEADER or header.lower() in RESERVED):
            ok = False
        parts = [c.strip() for c in conn.split("+")]
        if ok and sep and all(CONNECTOR_RX.match(c) for c in parts) and _base(url) is not None \
                and (header is None or len(parts) == 1):
            out.append(("+".join(parts), url, header))
    return out


def rules() -> List[Tuple[str, str]]:
    """(connector, base URL) pairs from `MCP_USER_CONNECTORS`."""
    return [(c, u) for c, u, _h in _entries()]


def _match(server_url: str) -> Optional[Tuple[str, Optional[str]]]:
    got = _base(server_url or "")
    if got is None:
        return None
    for conn, url, header in _entries():
        want = _base(url)
        if want is None or want[0] != got[0]:
            continue
        if got[1] == want[1] or got[1].startswith(want[1] + "/"):
            return conn, header
    return None


def connector_for(server_url: str) -> Optional[str]:
    """The connector whose credentials a server at `server_url` receives, or
    None. Same origin and the configured path is a prefix (by segments)."""
    m = _match(server_url)
    return m[0] if m else None


def token_header_for(server_url: str) -> Optional[str]:
    """The header name this server reads the caller's token from when the
    operator mapped one (`;header=X-API-Token`), else None (the standard
    `X-Connector-Token`)."""
    m = _match(server_url)
    return m[1] if m else None


def overlay(base: Dict[str, str], forced: Optional[Dict[str, str]]) -> Dict[str, str]:
    """`base` with `forced` on top, header names compared case-insensitively
    (a stored `x-api-token` must not travel next to the forced `X-API-Token`)."""
    low = {k.lower() for k in (forced or {})}
    return {**{k: v for k, v in base.items() if k.lower() not in low}, **(forced or {})}


def carries_token(headers: Dict[str, str], server_url: str) -> bool:
    """Do these per-call headers already carry the caller's token for the
    server (under the standard or the mapped name)?"""
    mapped = token_header_for(server_url)
    return HEADER_TOKEN in headers or bool(mapped and mapped in headers)


async def _users(connector: str) -> Dict[str, Any]:
    hit = _CACHE.get(connector)
    if hit and hit[0] > time.time():
        return hit[1]
    from .. import brain
    from ..errors import ApiError
    try:
        d = await brain._req("GET", brain._m(f"/v1/internal/connections/{connector}"), timeout=10)
    except ApiError as e:
        raise Unavailable(f"connector registry unavailable ({e.code})")
    users = {u: c for u, c in ((d or {}).get("users") or {}).items() if isinstance(c, dict)}
    _CACHE[connector] = (time.time() + CACHE_TTL_S, users)
    return users


async def connections(connector: str) -> Dict[str, Dict[str, Any]]:
    """{user_id: config in clear} of one per-user connector, from eri-brain-api's
    registry (60 s cache). Raises Unavailable. Also used by brain-assist's own
    tools that act as the caller (home_state/home_control/camera_look, and the
    mail tools: assist/mailboxes.py). For a multi-account connector the value
    is `{"instances": {id: config}}`."""
    return await _users(connector)


def _clean(v: Any) -> str:
    return re.sub(r"[\r\n\x00]", "", str(v or "")).strip()[:4096]


async def headers_for(server: Dict[str, Any], user_id: Optional[str]) -> Dict[str, str]:
    """The identity/credential headers for one call to `server` on behalf of
    `user_id`; {} for a server not listed in `MCP_USER_CONNECTORS`.
    Raises MissingConnection / Unavailable: the caller must not call."""
    conn = connector_for(str(server.get("url") or ""))
    if conn is None:
        return {}
    user = (user_id or "").strip().lower()
    if "+" in conn:
        return await _bundle_headers(conn.split("+"), user)
    if not USER_RX.match(user):
        raise MissingConnection(conn, user)
    cfg = (await _users(conn)).get(user) or {}
    token = _clean(cfg.get("token"))
    if not token:
        raise MissingConnection(conn, user)
    mapped = token_header_for(str(server.get("url") or ""))
    if mapped:
        # the server reads its own header: the secret goes under that name only
        return {HEADER_USER: user, mapped: token}
    out = {HEADER_USER: user, HEADER_TOKEN: token}
    url = _clean(cfg.get("url"))
    if url:
        out[HEADER_URL] = url
    return out


async def _bundle_headers(conns: List[str], user: str) -> Dict[str, str]:
    if not USER_RX.match(user):
        raise MissingConnection("+".join(conns), user)
    regs = await asyncio.gather(*(_users(c) for c in conns))
    mine: Dict[str, Dict[str, str]] = {}
    for conn, users in zip(conns, regs):
        cfg = {str(k)[:64]: _clean(v) for k, v in ((users or {}).get(user) or {}).items()}
        cfg = {k: v for k, v in cfg.items() if v}
        if cfg:
            mine[conn] = cfg
    raw = json.dumps(mine, separators=(",", ":"), sort_keys=True).encode()
    enc = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    if len(enc) > BUNDLE_MAX:
        raise Unavailable("connector credentials too large for one request")
    return {HEADER_USER: user, HEADER_BUNDLE: enc}


def missing_text(e: MissingConnection) -> str:
    label = e.connector.capitalize()
    return (f"{label} is not connected for this user ({e.user or '?'}): they can link their own "
            f"{label} account in Settings → Connected modules (Impostazioni → Moduli collegati). "
            "Nothing was executed; tell the user in one sentence.")
