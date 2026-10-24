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

Credentials come from mem0-api's connector registry
(`GET /v1/internal/connections/<connector>`, service token): the person's row
first; the legacy environment variable only for the primary user (mem0-api's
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
    """The registry could not be read (mem0-api down): nothing is called."""


def reset() -> None:
    _CACHE.clear()


def _base(url: str) -> Optional[Tuple[Tuple[str, str, int], str]]:
    try:
        origin = netguard.parse(url)
    except netguard.BlockedURL:
        return None
    path = urlsplit(url.strip()).path.rstrip("/")
    return origin, path


def rules() -> List[Tuple[str, str]]:
    """(connector, base URL) pairs from `MCP_USER_CONNECTORS`
    (`connector=url`, comma separated; malformed entries are ignored)."""
    out = []
    for item in os.getenv(ENV, "").split(","):
        conn, sep, url = item.strip().partition("=")
        conn, url = conn.strip().lower(), url.strip()
        parts = [c.strip() for c in conn.split("+")]
        if sep and all(CONNECTOR_RX.match(c) for c in parts) and _base(url) is not None:
            out.append(("+".join(parts), url))
    return out


def connector_for(server_url: str) -> Optional[str]:
    """The connector whose credentials a server at `server_url` receives, or
    None. Same origin and the configured path is a prefix (by segments)."""
    got = _base(server_url or "")
    if got is None:
        return None
    for conn, url in rules():
        want = _base(url)
        if want is None or want[0] != got[0]:
            continue
        if got[1] == want[1] or got[1].startswith(want[1] + "/"):
            return conn
    return None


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
    """{user_id: config in clear} of one per-user connector, from mem0-api's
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
