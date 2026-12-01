# SPDX-License-Identifier: AGPL-3.0-only
"""OAuth for remote MCP servers (SPEC §247).

The MCP authorization flow (specification 2026-07-28, read together with
2025-11-25 on 2026-11-16): OAuth 2.1 authorization-code + PKCE (S256),
protected-resource metadata (RFC 9728), authorization-server metadata
(RFC 8414 / OpenID Connect discovery), pre-registered client or Dynamic Client
Registration (RFC 7591), the `resource` parameter (RFC 8707), `iss` checking
(RFC 9207), refresh tokens with rotation, revocation (RFC 7009).
Client ID Metadata Documents are NOT implemented: the document would have to be
served by this installation at a public HTTPS address that the provider can
fetch, which sits behind the dashboard's login.

The browser leg happens on the person's device: `start` returns the
provider's authorization URL, the provider redirects the browser to a page of
the dashboard (`WEB_PUBLIC_URL/`), and that page POSTs `code`/`state` to
`/v1/mcp/oauth/callback` with the person's own web session. There is no
unauthenticated callback route.

Security rules kept here (each one has a test):

- every request goes through `netguard` (pinned address, no redirects, size
  and time caps). When the MCP server resolves to a PUBLIC address, every URL
  it makes us fetch (metadata, token, registration, revocation) is vetted
  WITHOUT the private-network allowlist: a hostile provider cannot aim us at
  the Docker network. Only an allowlisted private server may use the allowlist;
- HTTPS only (plain http only for loopback with `MCP_OAUTH_ALLOW_HTTP=1`);
- `issuer` must equal the issuer used to build the metadata URL; S256 must be
  advertised; client credentials are bound to the issuer that issued them;
- `state` is random, single use, 10 minutes, stored as a hash and bound to
  person, server, space, issuer, client, redirect URI and the PKCE verifier;
- tokens are encrypted bound to their server; they are never logged, never
  returned, never sent anywhere but the MCP server they were issued for;
  provider response bodies are never copied into errors.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import secrets
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

import httpx

from . import crypto, netguard, protocol, store

log = logging.getLogger("brain-assist.mcp")

STATE_PREFIX = "mo1."            # tells the dashboard's return page which flow came back
STATE_TTL_S = 600.0
MAX_BODY = 262_144
SKEW_S = 60.0                     # refresh this long before the token expires
BACKOFF_S = 30.0                  # after a transient refresh failure: no new attempt for this long
CLIENT_NAME = "ERI"
ERRORS_OK = frozenset({"invalid_request", "invalid_client", "invalid_grant", "unauthorized_client",
                       "unsupported_grant_type", "invalid_scope", "access_denied", "server_error",
                       "temporarily_unavailable", "invalid_target", "unsupported_response_type"})
STATUSES = ("pending", "connected", "needs_reauth")

_LOCKS: Dict[str, Tuple[Any, asyncio.Lock]] = {}
_BACKOFF: Dict[str, float] = {}


def reset() -> None:
    _LOCKS.clear()
    _BACKOFF.clear()


def _lock(sid: str) -> asyncio.Lock:
    """One lock per server and event loop (a lock cannot cross loops)."""
    loop = asyncio.get_running_loop()
    hit = _LOCKS.get(sid)
    if hit is None or hit[0] is not loop:
        hit = (loop, asyncio.Lock())
        _LOCKS[sid] = hit
    return hit[1]


def _err(code: str, message: str) -> protocol.McpError:
    return protocol.McpError(f"mcp_oauth.{code}", message)


# ── configuration ───────────────────────────────────────────────────────────

def _allow_http() -> bool:
    return os.getenv("MCP_OAUTH_ALLOW_HTTP", "").strip() == "1"


def _loopback(host: str) -> bool:
    return host in ("localhost", "::1") or host.startswith("127.")


def _https_only(url: str) -> Tuple[str, str, int]:
    """Syntax + scheme check of any URL the provider side hands us."""
    try:
        scheme, host, port = netguard.parse(url)
    except netguard.BlockedURL as e:
        raise _err("blocked", f"unusable address: {e}")
    if scheme != "https" and not (scheme == "http" and _allow_http() and _loopback(host)):
        raise _err("insecure", "only HTTPS addresses are accepted")
    return scheme, host, port


def redirect_uri() -> str:
    """The fixed return page of the dashboard, on this installation's own
    public address (the same setting «Connect GitHub» relies on)."""
    w = os.getenv("WEB_PUBLIC_URL", "").strip().rstrip("/")
    if not w:
        raise _err("no_public_url", "WEB_PUBLIC_URL is not configured: the provider cannot send the browser back")
    scheme, host, _ = _https_only(w)
    if urlsplit(w).path not in ("", "/"):
        raise _err("no_public_url", "WEB_PUBLIC_URL must be the bare address of the dashboard")
    return w + "/"


# ── HTTP: every request vetted, pinned, capped ─────────────────────────────

async def _allow_for(server_url: str) -> bool:
    """May discovered URLs use the private-network allowlist? Only when the MCP
    server itself is reachable thanks to it (it is private, and operator-allowed)."""
    try:
        await netguard.vet(server_url, allowlist=False)
        return False
    except netguard.BlockedURL:
        pass
    try:
        await netguard.vet(server_url, allowlist=True)
    except netguard.BlockedURL as e:
        raise _err("blocked", str(e))
    return True


async def _http(method: str, url: str, allow: bool, *, form: Optional[Dict[str, str]] = None,
                body: Optional[Any] = None, headers: Optional[Dict[str, str]] = None,
                timeout: float = 10.0) -> Tuple[int, httpx.Headers, bytes]:
    _https_only(url)
    try:
        target = await netguard.vet(url, allowlist=allow)
    except netguard.BlockedURL as e:
        raise _err("blocked", f"address refused: {e}")
    u, extra, ext = target.pinned()
    hdrs = {"Accept": "application/json", **(headers or {}), **extra}
    content = None
    if form is not None:
        content = urlencode(form).encode()
        hdrs["Content-Type"] = "application/x-www-form-urlencoded"
    elif body is not None:
        content = json.dumps(body).encode()
        hdrs["Content-Type"] = "application/json"
    req = protocol.client().build_request(method, u, headers=hdrs, content=content, extensions=ext,
                                          timeout=httpx.Timeout(timeout, connect=min(timeout, 5.0)))
    try:
        resp = await protocol.client().send(req, stream=True)
    except httpx.TimeoutException:
        raise _err("timeout", "the authorization server did not answer in time")
    except httpx.HTTPError as e:
        raise _err("unreachable", type(e).__name__)
    try:
        chunks, n = [], 0
        async for chunk in resp.aiter_bytes():
            n += len(chunk)
            if n > MAX_BODY:
                raise _err("too_large", "response too large")
            chunks.append(chunk)
        data = b"".join(chunks)
    finally:
        await resp.aclose()
    if 300 <= resp.status_code < 400:
        raise _err("redirect", "redirects are not followed")
    return resp.status_code, resp.headers, data


def _json(data: bytes) -> Dict[str, Any]:
    try:
        d = json.loads(data)
    except ValueError:
        raise _err("bad_response", "the answer is not JSON")
    if not isinstance(d, dict):
        raise _err("bad_response", "the answer is not a JSON object")
    return d


def _oauth_error(data: bytes) -> str:
    """The RFC 6749 `error` code of a failed answer, ONLY if it is a known one:
    the rest of the body (description, URI) is never copied anywhere."""
    try:
        d = json.loads(data)
        e = str(d.get("error") or "") if isinstance(d, dict) else ""
    except ValueError:
        return "error"
    return e if e in ERRORS_OK else "error"


def _canon(url: str) -> str:
    return url.strip().rstrip("/")


# ── discovery ───────────────────────────────────────────────────────────────

_PARAM = re.compile(r'([A-Za-z_][A-Za-z0-9_-]*)\s*=\s*(?:"([^"\\]*(?:\\.[^"\\]*)*)"|([^\s,]*))')


def parse_challenge(header: str) -> Dict[str, str]:
    """`resource_metadata` / `scope` / `error` of a Bearer `WWW-Authenticate`."""
    h = header or ""
    i = h.lower().find("bearer")
    if i < 0:
        return {}
    out: Dict[str, str] = {}
    for m in _PARAM.finditer(h[i + 6:]):
        out[m.group(1).lower()] = (m.group(2) if m.group(2) is not None else m.group(3)).replace('\\"', '"')
    return out


async def _prm(server_url: str, allow: bool) -> Tuple[Dict[str, Any], str, Optional[str]]:
    """(protected-resource metadata, its URL, scope from the challenge)."""
    s_scheme, s_host, s_port = _https_only(server_url)
    www_scope: Optional[str] = None
    candidates: List[str] = []
    try:
        status, hdrs, _ = await _http("POST", server_url, allow, body={
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": protocol.PROTOCOL_VERSION, "capabilities": {},
                       "clientInfo": protocol.CLIENT_INFO}},
            headers={"Accept": "application/json, text/event-stream"})
        if status == 401:
            ch = parse_challenge(hdrs.get("www-authenticate", ""))
            www_scope = ch.get("scope") or None
            if ch.get("resource_metadata"):
                candidates.append(ch["resource_metadata"])
    except protocol.McpError as e:
        if e.code in ("mcp_oauth.blocked", "mcp_oauth.insecure"):
            raise
    u = urlsplit(server_url)
    root = f"{u.scheme}://{u.netloc}/.well-known/oauth-protected-resource"
    if u.path not in ("", "/"):
        candidates.append(root + u.path.rstrip("/"))
    candidates.append(root)
    for c in dict.fromkeys(candidates):
        # the metadata lives with the resource: same origin, never elsewhere
        try:
            if netguard.parse(c) != (s_scheme, s_host, s_port):
                continue
        except netguard.BlockedURL:
            continue
        try:
            status, _, data = await _http("GET", c, allow)
        except protocol.McpError as e:
            if e.code in ("mcp_oauth.blocked", "mcp_oauth.insecure"):
                raise
            continue
        if status != 200:
            continue
        try:
            return _json(data), c, www_scope
        except protocol.McpError:
            continue
    raise _err("no_metadata", "the server does not publish protected-resource metadata (is it OAuth at all?)")


def _resource_for(server_url: str, prm: Dict[str, Any]) -> str:
    """The RFC 8707 resource identifier: the one the server declares, if it is
    this server (same origin and a path prefix of the URL); else refuse."""
    mine = _canon(server_url)
    declared = prm.get("resource")
    if not declared:
        return mine
    if not isinstance(declared, str):
        raise _err("resource_mismatch", "the declared resource is not a string")
    try:
        d_scheme, d_host, d_port = netguard.parse(declared)
        m_scheme, m_host, m_port = netguard.parse(mine)
    except netguard.BlockedURL:
        raise _err("resource_mismatch", "the declared resource is not a valid address")
    d_path, m_path = urlsplit(declared).path.rstrip("/"), urlsplit(mine).path.rstrip("/")
    if (d_scheme, d_host, d_port) != (m_scheme, m_host, m_port) or not (m_path == d_path or m_path.startswith(d_path + "/")):
        raise _err("resource_mismatch", "the protected-resource metadata is about another resource")
    return _canon(declared)


def _as_urls(issuer: str) -> List[str]:
    u = urlsplit(issuer)
    base = f"{u.scheme}://{u.netloc}"
    path = u.path.rstrip("/")
    if path:
        return [f"{base}/.well-known/oauth-authorization-server{path}",
                f"{base}/.well-known/openid-configuration{path}",
                f"{base}{path}/.well-known/openid-configuration"]
    return [f"{base}/.well-known/oauth-authorization-server", f"{base}/.well-known/openid-configuration"]


def _need_url(meta: Dict[str, Any], key: str, optional: bool = False) -> Optional[str]:
    v = meta.get(key)
    if v is None and optional:
        return None
    if not isinstance(v, str) or not v:
        raise _err("bad_metadata", f"the authorization server metadata lacks {key}")
    _https_only(v)
    return v


async def _as_meta(issuer: str, allow: bool) -> Dict[str, Any]:
    _https_only(issuer)
    if urlsplit(issuer).query or urlsplit(issuer).fragment:
        raise _err("bad_issuer", "unusable issuer")
    for url in _as_urls(issuer):
        try:
            status, _, data = await _http("GET", url, allow)
        except protocol.McpError as e:
            if e.code in ("mcp_oauth.blocked", "mcp_oauth.insecure"):
                raise
            continue
        if status != 200:
            continue
        try:
            meta = _json(data)
        except protocol.McpError:
            continue
        if meta.get("issuer") != issuer:        # exact: the metadata of another issuer is unusable
            raise _err("issuer_mismatch", "the authorization server names a different issuer than the one it was found at")
        break
    else:
        raise _err("no_as_metadata", "the authorization server metadata could not be read")
    _need_url(meta, "authorization_endpoint")
    _need_url(meta, "token_endpoint")
    _need_url(meta, "registration_endpoint", optional=True)
    _need_url(meta, "revocation_endpoint", optional=True)
    methods = meta.get("code_challenge_methods_supported")
    if not isinstance(methods, list) or "S256" not in methods:
        raise _err("no_pkce", "the authorization server does not advertise PKCE S256: refusing to continue")
    for key, need in (("response_types_supported", "code"), ("grant_types_supported", "authorization_code")):
        if key in meta and (not isinstance(meta[key], list) or need not in meta[key]):
            raise _err("bad_metadata", f"the authorization server does not support {need}")
    # fail early where the server-side leg would be refused anyway
    for key in ("token_endpoint", "registration_endpoint", "revocation_endpoint"):
        if meta.get(key):
            try:
                await netguard.vet(meta[key], allowlist=allow)
            except netguard.BlockedURL as e:
                raise _err("blocked", f"{key} refused: {e}")
    return meta


def _clean_scopes(raw: Any) -> List[str]:
    out: List[str] = []
    items = raw.split() if isinstance(raw, str) else (raw if isinstance(raw, list) else [])
    for x in items:
        x = str(x).strip()
        if x and len(x) <= 128 and re.fullmatch(r"[\x21\x23-\x5b\x5d-\x7e]+", x) and x not in out:
            out.append(x)
    return out[:30]


async def discover(server_url: str) -> Dict[str, Any]:
    """Everything needed to authorize: issuer, AS metadata, resource, scopes
    hint. Network only towards what the guard lets through."""
    allow = await _allow_for(server_url)
    prm, prm_url, www_scope = await _prm(server_url, allow)
    resource = _resource_for(server_url, prm)
    servers = prm.get("authorization_servers")
    if not isinstance(servers, list) or not servers:
        raise _err("no_as", "the resource metadata names no authorization server")
    last: Optional[protocol.McpError] = None
    for issuer in [x for x in servers if isinstance(x, str)][:4]:
        try:
            meta = await _as_meta(issuer, allow)
        except protocol.McpError as e:
            last = e
            continue
        scopes_supported = _clean_scopes(meta.get("scopes_supported"))
        return {"issuer": issuer, "meta": meta, "resource": resource, "allow": allow,
                "scopes_hint": _clean_scopes(www_scope) or _clean_scopes(prm.get("scopes_supported")),
                "offline": "offline_access" in scopes_supported,
                "dcr": bool(meta.get("registration_endpoint")),
                "iss_supported": meta.get("authorization_response_iss_parameter_supported") is True}
    raise last or _err("no_as", "no usable authorization server")


async def summary(server_url: str) -> Dict[str, Any]:
    """What the person can be told before connecting (nothing stored)."""
    d = await discover(server_url)
    return {"issuer_host": urlsplit(d["issuer"]).hostname, "dcr": d["dcr"], "scopes": d["scopes_hint"],
            "needs_client": not d["dcr"]}


# ── client (pre-registered or dynamically registered) ───────────────────────

def _aad(server: Dict[str, Any], field: str) -> str:
    return f"{server['id']}|{server.get('owner')}|{server.get('space_id') or ''}|{field}"


def _secret(server: Dict[str, Any], enc: Optional[str]) -> Optional[str]:
    try:
        return crypto.decrypt_bound(enc, _aad(server, "client_secret"))
    except crypto.SecretError:
        raise _err("secret", "stored client secret cannot be read")


def _auth(row: Dict[str, Any], server: Dict[str, Any],
          form: Dict[str, str]) -> Tuple[Dict[str, str], Dict[str, str]]:
    """Client authentication of a token/revocation request: `client_id` in the
    body, plus the secret in the body or Basic, as the client was issued."""
    form = {**form, "client_id": row["client_id"]}
    headers: Dict[str, str] = {}
    sec = _secret(server, row.get("client_secret_enc"))
    if sec:
        if row.get("auth_method") == "client_secret_basic":
            raw = f"{quote(row['client_id'], safe='')}:{quote(sec, safe='')}".encode()
            headers["Authorization"] = "Basic " + base64.b64encode(raw).decode()
        else:
            form["client_secret"] = sec
    return form, headers


def set_manual_client(server: Dict[str, Any], client_id: str, client_secret: Optional[str],
                      scopes: Optional[List[str]] = None) -> None:
    """The person's own pre-registered client. Bound to whichever issuer the
    server turns out to use on the first connect (see `start`)."""
    f: Dict[str, Any] = {"client_id": client_id.strip(), "client_source": "manual", "client_issuer": None,
                         "status": "pending", "access_enc": None, "refresh_enc": None, "expires_at": None}
    f["client_secret_enc"] = (crypto.encrypt_bound(client_secret.strip(), _aad(server, "client_secret"))
                              if client_secret and client_secret.strip() else None)
    f["auth_method"] = "client_secret_basic" if f["client_secret_enc"] else "none"
    if scopes is not None:
        f["scopes"] = scopes
    store.oauth_put(server["id"], f)


async def _register(disc: Dict[str, Any], server: Dict[str, Any], ru: str, scopes: List[str]) -> Dict[str, Any]:
    ep = disc["meta"].get("registration_endpoint")
    if not ep:
        raise _err("client_required", "this authorization server does not allow automatic registration: "
                                      "enter a client ID (and secret) registered with the provider")
    body: Dict[str, Any] = {"client_name": CLIENT_NAME, "redirect_uris": [ru], "response_types": ["code"],
                            "grant_types": ["authorization_code", "refresh_token"],
                            "token_endpoint_auth_method": "none", "application_type": "web"}
    if scopes:
        body["scope"] = " ".join(scopes)
    status, _, data = await _http("POST", ep, disc["allow"], body=body)
    if status not in (200, 201):
        raise _err("registration_failed", f"registration refused ({_oauth_error(data)})")
    d = _json(data)
    cid = d.get("client_id")
    if not isinstance(cid, str) or not cid or len(cid) > 512:
        raise _err("registration_failed", "registration returned no client ID")
    uris = d.get("redirect_uris")
    if uris is not None and (not isinstance(uris, list) or ru not in uris):
        raise _err("registration_failed", "registration did not keep our redirect address")
    sec = d.get("client_secret")
    method = d.get("token_endpoint_auth_method")
    if sec is not None and (not isinstance(sec, str) or len(sec) > 2048):
        raise _err("registration_failed", "unusable client secret")
    if method not in (None, "none", "client_secret_basic", "client_secret_post"):
        raise _err("registration_failed", "unsupported client authentication method")
    return {"client_id": cid, "client_source": "dcr", "client_issuer": disc["issuer"], "redirect_uri": ru,
            "client_secret_enc": crypto.encrypt_bound(sec, _aad(server, "client_secret")) if sec else None,
            "auth_method": method or ("client_secret_basic" if sec else "none")}


# ── start / callback ────────────────────────────────────────────────────────

def _scopes_for(row: Optional[Dict[str, Any]], disc: Dict[str, Any]) -> List[str]:
    chosen = list((row or {}).get("scopes") or []) or list(disc["scopes_hint"])
    if chosen and disc["offline"] and "offline_access" not in chosen:
        chosen.append("offline_access")
    return chosen


async def start(server: Dict[str, Any], person: str) -> Dict[str, Any]:
    """The provider's authorization URL for `person` to open on their device."""
    if not crypto.available():
        raise _err("no_key", "no encryption key on the server (MCP_SECRET_KEY): tokens cannot be stored")
    ru = redirect_uri()
    disc = await discover(server["url"])
    row = store.oauth_get(server["id"]) or {}
    # client credentials belong to ONE issuer (spec: authorization server binding)
    if row.get("client_id") and row.get("client_source") == "manual" and not row.get("client_issuer"):
        store.oauth_put(server["id"], {"client_issuer": disc["issuer"]})
        row["client_issuer"] = disc["issuer"]
    if row.get("client_id") and row.get("client_issuer") != disc["issuer"]:
        if row.get("client_source") == "manual":
            raise _err("issuer_changed", "the server now uses another authorization server: enter a client ID for it")
        row = {}                     # a dynamic registration is simply redone
    if row.get("client_id") and row.get("client_source") == "dcr" and row.get("redirect_uri") != ru:
        row = {}
    scopes = _scopes_for(row, disc)
    if not row.get("client_id"):
        reg = await _register(disc, server, ru, scopes)
        store.oauth_put(server["id"], reg)
        row = store.oauth_get(server["id"]) or {}
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    state = STATE_PREFIX + secrets.token_urlsafe(32)
    meta = disc["meta"]
    store.state_put({
        "state_hash": hashlib.sha256(state.encode()).hexdigest(), "server_id": server["id"], "person": person,
        "space_id": server.get("space_id"),
        "verifier_enc": crypto.encrypt_bound(verifier, _aad(server, "verifier")), "issuer": disc["issuer"],
        "client_id": row["client_id"], "redirect_uri": ru, "resource": disc["resource"],
        "scopes": " ".join(scopes), "iss_supported": 1 if disc["iss_supported"] else 0,
        "token_endpoint": meta["token_endpoint"], "revocation_endpoint": meta.get("revocation_endpoint"),
        "auth_method": row.get("auth_method") or "none", "created_at": time.time()}, STATE_TTL_S)
    params = {"response_type": "code", "client_id": row["client_id"], "redirect_uri": ru, "state": state,
              "code_challenge": challenge, "code_challenge_method": "S256", "resource": disc["resource"]}
    if scopes:
        params["scope"] = " ".join(scopes)
    u = urlsplit(meta["authorization_endpoint"])
    q = urlencode(parse_qsl(u.query, keep_blank_values=True) + list(params.items()))
    return {"url": urlunsplit((u.scheme, u.netloc, u.path, q, "")), "expires_in": int(STATE_TTL_S),
            "redirect_uri": ru}


def _label(tok: Dict[str, Any]) -> Optional[str]:
    """A display label from an `id_token` received DIRECTLY from the token
    endpoint over TLS (OIDC allows skipping the signature check there). Shown
    only, never used for a decision."""
    raw = tok.get("id_token")
    if not isinstance(raw, str) or raw.count(".") != 2:
        return None
    try:
        part = raw.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (ValueError, TypeError):
        return None
    if not isinstance(claims, dict):
        return None
    for k in ("email", "preferred_username", "name"):
        v = claims.get(k)
        if isinstance(v, str) and v.strip():
            return re.sub(r"[\x00-\x1f\x7f]", "", v).strip()[:80]
    return None


def _parse_tokens(data: bytes) -> Dict[str, Any]:
    d = _json(data)
    at = d.get("access_token")
    if not isinstance(at, str) or not at or len(at) > 16384:
        raise _err("bad_token", "the token answer carries no usable access token")
    if str(d.get("token_type") or "").lower() != "bearer":
        raise _err("bad_token", "only Bearer tokens are supported")
    rt = d.get("refresh_token")
    if rt is not None and (not isinstance(rt, str) or not rt or len(rt) > 16384):
        raise _err("bad_token", "unusable refresh token")
    try:
        exp = float(d.get("expires_in")) if d.get("expires_in") is not None else 3600.0
    except (TypeError, ValueError):
        exp = 3600.0
    d["_exp"] = min(max(exp, 30.0), 30 * 86400.0)
    return d


async def complete(server: Dict[str, Any], person: str, state: str, *, code: str = "", iss: Optional[str] = None,
                   error: Optional[str] = None) -> Dict[str, Any]:
    """Finish the flow from the dashboard's return page. The caller has
    already checked who may manage the server (`can_manage`, membership)."""
    if not state.startswith(STATE_PREFIX) or len(state) > 200:
        raise _err("bad_state", "this sign-in is not yours or has expired: start again")
    st = store.state_take(hashlib.sha256(state.encode()).hexdigest(), STATE_TTL_S)
    if st is None or st["server_id"] != server["id"] or st["person"] != person \
            or (st.get("space_id") or None) != (server.get("space_id") or None):
        raise _err("bad_state", "this sign-in is not yours or has expired: start again")
    # RFC 9207, before anything else: a mismatch means the answer is not from
    # the server we sent the person to (and its error text is not shown).
    if iss is not None and iss != st["issuer"]:
        raise _err("issuer_mismatch", "the answer comes from another authorization server")
    if iss is None and st["iss_supported"]:
        raise _err("issuer_mismatch", "the authorization server did not identify itself")
    if error:
        e = error if error in ERRORS_OK else "error"
        raise _err("denied", f"the provider did not authorize ({e})")
    if not code or len(code) > 4096:
        raise _err("bad_code", "no authorization code")
    row = store.oauth_get(server["id"]) or {}
    # the connection must still be what the request recorded
    if row.get("client_id") != st["client_id"] or (row.get("client_issuer") not in (None, st["issuer"])):
        raise _err("bad_state", "the connection changed since it was started: start again")
    try:
        verifier = crypto.decrypt_bound(st["verifier_enc"], _aad(server, "verifier"))
    except crypto.SecretError:
        raise _err("bad_state", "the request cannot be read: start again")
    allow = await _allow_for(server["url"])
    form, headers = _auth({**row, "auth_method": st["auth_method"]}, server, {
        "grant_type": "authorization_code", "code": code, "redirect_uri": st["redirect_uri"],
        "code_verifier": verifier or "", "resource": st["resource"]})
    status, _, data = await _http("POST", st["token_endpoint"], allow, form=form, headers=headers)
    if status != 200:
        raise _err("token_failed", f"the provider refused the code ({_oauth_error(data)})")
    tok = _parse_tokens(data)
    now = time.time()
    store.oauth_put(server["id"], {
        "status": "connected", "issuer": st["issuer"], "client_issuer": st["issuer"], "resource": st["resource"],
        "redirect_uri": st["redirect_uri"], "token_endpoint": st["token_endpoint"],
        "revocation_endpoint": st["revocation_endpoint"], "auth_method": st["auth_method"],
        "access_enc": crypto.encrypt_bound(tok["access_token"], _aad(server, "access")),
        "refresh_enc": (crypto.encrypt_bound(tok["refresh_token"], _aad(server, "refresh"))
                        if tok.get("refresh_token") else None),
        "expires_at": now + tok["_exp"], "granted_scope": str(tok.get("scope") or st["scopes"])[:1000],
        "account": _label(tok), "connected_by": person, "connected_at": now, "last_error": None, "notified": 0})
    _BACKOFF.pop(server["id"], None)
    protocol.forget_session(server["id"])
    return status_of(server["id"])


# ── using the token ─────────────────────────────────────────────────────────

def status_of(sid: str) -> Dict[str, Any]:
    """What a client may be told: never a token."""
    r = store.oauth_get(sid) or {}
    return {"status": r.get("status") or "pending", "connected": r.get("status") == "connected",
            "account": r.get("account"), "expires_at": r.get("expires_at"),
            "scope": (r.get("granted_scope") or ""), "scopes": r.get("scopes") or [],
            "issuer_host": urlsplit(r["issuer"]).hostname if r.get("issuer") else None,
            "client_source": r.get("client_source"), "client_configured": bool(r.get("client_id")),
            "connected_at": r.get("connected_at"), "last_error": r.get("last_error")}


def _read(server: Dict[str, Any], row: Dict[str, Any], field: str) -> Optional[str]:
    try:
        return crypto.decrypt_bound(row.get(f"{field}_enc"), _aad(server, field))
    except crypto.SecretError:
        raise _err("secret", "stored token cannot be read: connect again")


async def _needs_reauth(server: Dict[str, Any], why: str) -> None:
    row = store.oauth_get(server["id"]) or {}
    first = row.get("status") != "needs_reauth" and not row.get("notified")
    store.oauth_put(server["id"], {"status": "needs_reauth", "access_enc": None, "last_error": why[:200],
                                   "notified": 1})
    protocol.forget_session(server["id"])
    if first:
        await _notify_reauth(server, row.get("connected_by"))


async def _notify_reauth(server: Dict[str, Any], person: Optional[str]) -> None:
    if not person:
        return
    try:
        from .. import notify
        space = None
        if server.get("space_id"):
            space = {"id": server["space_id"], "name": server.get("space_id")}
        await notify.notify(person, {
            "title": f"{server.get('name') or 'Tool source'}: sign in again",
            "body": "The connection expired or was revoked. Open Studio, Tool sources, and press Connect.",
            "type": "mcp_reauth", "category": "system"}, source="mcp:oauth", space=space)
    except Exception as e:  # noqa: BLE001 - a missing push must not hide the status
        log.warning("MCP OAuth: notice for %s not sent (%s)", server.get("slug"), type(e).__name__)


async def _refresh(server: Dict[str, Any], rejected: Optional[str]) -> str:
    """Renew the access token (single flight). `rejected`: the token the
    MCP server just refused, so a renewal done meanwhile is not repeated."""
    async with _lock(server["id"]):
        row = store.oauth_get(server["id"]) or {}
        if row.get("status") != "connected":
            raise _err("needs_reauth" if row.get("status") == "needs_reauth" else "not_connected",
                       "this connection must be authorized again")
        cur = _read(server, row, "access")
        if cur and cur != rejected and (row.get("expires_at") or 0) - time.time() > SKEW_S:
            return cur               # someone refreshed while we waited
        if time.time() < _BACKOFF.get(server["id"], 0):
            raise _err("refresh_backoff", "renewing the token failed a moment ago; waiting before trying again")
        rt = _read(server, row, "refresh")
        if not rt:
            await _needs_reauth(server, "no refresh token")
            raise _err("needs_reauth", "this connection must be authorized again")
        try:
            allow = await _allow_for(server["url"])
            form, headers = _auth(row, server, {"grant_type": "refresh_token", "refresh_token": rt,
                                                "resource": row.get("resource") or server["url"]})
            status, _, data = await _http("POST", row["token_endpoint"], allow, form=form, headers=headers)
        except protocol.McpError as e:
            _BACKOFF[server["id"]] = time.time() + BACKOFF_S
            store.oauth_put(server["id"], {"last_error": e.code})
            raise
        if status == 200:
            tok = _parse_tokens(data)
            now_row = store.oauth_get(server["id"]) or {}
            if now_row.get("status") != "connected" or now_row.get("refresh_enc") != row.get("refresh_enc"):
                # disconnected (or re-connected) while the provider was answering: never write a
                # live token back over that
                raise _err("not_connected", "the connection changed while it was being renewed")
            f: Dict[str, Any] = {
                "access_enc": crypto.encrypt_bound(tok["access_token"], _aad(server, "access")),
                "expires_at": time.time() + tok["_exp"], "last_error": None}
            if tok.get("refresh_token"):        # rotation: the old one is dead now
                f["refresh_enc"] = crypto.encrypt_bound(tok["refresh_token"], _aad(server, "refresh"))
            if tok.get("scope"):
                f["granted_scope"] = str(tok["scope"])[:1000]
            store.oauth_put(server["id"], f)
            _BACKOFF.pop(server["id"], None)
            return tok["access_token"]
        err = _oauth_error(data)
        if 400 <= status < 500 and status != 429:
            # another process may have rotated it meanwhile: look once more
            again = store.oauth_get(server["id"]) or {}
            if again.get("refresh_enc") != row.get("refresh_enc") and again.get("status") == "connected":
                return _read(server, again, "access") or ""
            await _needs_reauth(server, f"refresh refused ({err})")
            raise _err("needs_reauth", "this connection must be authorized again")
        _BACKOFF[server["id"]] = time.time() + BACKOFF_S
        store.oauth_put(server["id"], {"last_error": f"refresh failed (HTTP {status})"})
        raise _err("refresh_failed", "the provider could not renew the token now")


async def bearer(server: Dict[str, Any], rejected: Optional[str] = None, force: bool = False) -> str:
    """The access token to send to `server`, renewed first when it is about to
    expire (or when the server just refused it: `rejected`)."""
    row = store.oauth_get(server["id"])
    if row is None or row.get("status") == "pending":
        raise _err("not_connected", "this server is not connected yet: press Connect")
    if row.get("status") == "needs_reauth":
        raise _err("needs_reauth", "this connection must be authorized again: press Connect")
    tok = _read(server, row, "access")
    if tok and not force and tok != rejected and (row.get("expires_at") or 0) - time.time() > SKEW_S:
        return tok
    return await _refresh(server, rejected or (tok if force else None))


async def mark_refused(server: Dict[str, Any]) -> None:
    """A freshly renewed token was refused too: the person must sign in again."""
    await _needs_reauth(server, "the server refuses the token")


# ── disconnect / delete ─────────────────────────────────────────────────────

async def _revoke(server: Dict[str, Any], row: Dict[str, Any]) -> None:
    ep = row.get("revocation_endpoint")
    if not ep or not row.get("client_id"):
        return
    try:
        allow = await _allow_for(server["url"])
        for field, hint in (("refresh", "refresh_token"), ("access", "access_token")):
            tok = _read(server, row, field)
            if not tok:
                continue
            form, headers = _auth(row, server, {"token": tok, "token_type_hint": hint})
            await _http("POST", ep, allow, form=form, headers=headers, timeout=5.0)
    except protocol.McpError as e:      # best effort: the local copy goes anyway
        log.info("MCP OAuth: revocation for %s not confirmed (%s)", server.get("slug"), e.code)


async def disconnect(server: Dict[str, Any], keep_client: bool = True) -> None:
    """Revoke at the provider (best effort) and forget the tokens; the client
    registration stays unless asked."""
    row = store.oauth_get(server["id"]) or {}
    await _revoke(server, row)
    if keep_client and row.get("client_id"):
        store.oauth_put(server["id"], {"status": "pending", "access_enc": None, "refresh_enc": None,
                                       "expires_at": None, "account": None, "granted_scope": None,
                                       "last_error": None, "notified": 0})
        store.state_clear(server["id"])
    else:
        store.oauth_delete(server["id"])
    _BACKOFF.pop(server["id"], None)
    protocol.forget_session(server["id"])
