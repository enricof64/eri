# SPDX-License-Identifier: MPL-2.0
"""Connector credential broker (SPEC §32): tool servers learn WHO is calling
and, when trusted, get THAT person's connector credentials, per request.

Every agent built for Second Brain (ERI Chef, a media agent, an e-mail manager…)
works on the caller's own accounts, configured once in Settings → Connected
modules and never per agent. brain-assist is the broker: on each call to a
registered tool server (OpenAPI or MCP) it adds

- `X-Brain-User: <user_id>` — who is talking (unsigned, kept for #115 servers);
- `X-Brain-Identity: <JWS>` — the same, SIGNED (Ed25519, `alg: EdDSA`) and
  short-lived: `{iss, sub, aud, iat, exp, jti, conns, cred}` where `aud` is the
  server's base URL (a token captured by one server is useless at another),
  `exp` = `iat` + `MCP_BROKER_TTL_S` (120 s), `conns` the connectors whose
  credentials travel with the call and `cred` the SHA-256 (base64url) of the
  `X-Brain-Connectors` value (binds credentials and identity). Public keys:
  `GET /v1/broker/jwks` (no auth: they are public). A server verifies with
  `brain_core.broker.verify()` (packages/brain_core/broker.py);
- `X-Brain-Connectors: base64url(JSON {connector: config})` — the caller's own
  configuration of each connector the server may receive (all fields, secrets
  in clear; a multi-account connector such as `email` as
  `{"instances": {id: config}}`). A connector the caller has not linked is
  simply absent: which operation needs which service is the server's business;
- for #115 compatibility, a server under a single-connector rule of
  `MCP_USER_CONNECTORS` (`mealie=http://chef-agent:8000`) still gets
  `X-Connector-Token`/`X-Connector-Url`, and the call is refused before
  reaching it when the caller has no such connector — unless the TOOL declares
  `x-second-brain: {"connector": "optional"}` (OpenAPI operation; MCP tool
  `_meta["second-brain"]`): then it is called with the identity only
  (SPEC §32.7, `tool_connector_optional`).

Which connectors a server receives — the DECLARATION narrows, the OPERATOR grants:

- the server declares what it needs: OpenAPI `x-second-brain: {"connectors":
  ["email"]}` at the document root, MCP `capabilities.experimental
  ["second-brain"]` in the `initialize` result (same object). Stored at
  discovery in `server_info.broker`;
- the operator trusts the server's base URL, either with an explicit set
  (`MCP_USER_CONNECTORS=email+mealie=http://x:8000`) or for whatever it
  declares (`MCP_BROKER_TRUSTED=http://email-manager:8000,...`);
- effective = declared ∩ granted (granted alone if the server declares
  nothing). Without operator trust a server gets the identity only: a URL any
  member can register must never be able to collect other people's secrets
  (§30.6).

Identity policy `MCP_BROKER_IDENTITY`: `all` (default: every registered server,
also those that declare nothing), `trusted` (only operator-trusted servers),
`off`. Header names are reserved (an operation cannot declare them as
parameters) and never logged; nothing about anybody but the caller leaves
brain-assist.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from . import userconn

log = logging.getLogger("brain-assist.mcp")

# SPEC §53: the work space of the turn making the call, as additive claims of
# the signed identity (`spc` space id, `srl` role). Set by the orchestrator
# around a tool call; servers that ignore the claims keep working.
from contextvars import ContextVar  # noqa: E402
SPACE: ContextVar[Optional[Dict[str, str]]] = ContextVar("broker_space", default=None)

HEADER_IDENTITY = userconn.HEADER_IDENTITY
HEADER_BUNDLE = userconn.HEADER_BUNDLE
BUNDLE_MAX = 12000
ISSUER = "second-brain"
TYP = "sb-broker+jwt"
MAX_DECLARED = 12

_KEY: Dict[str, Any] = {}


def reset() -> None:
    _KEY.clear()


# ── signing key (Ed25519) ───────────────────────────────────────────────────

def _key_path() -> str:
    p = os.getenv("MCP_BROKER_KEY_FILE", "").strip()
    if p:
        return p
    store = os.getenv("MCP_STORE", "/data/mcp.sqlite")
    return os.path.join(os.path.dirname(store) or ".", "broker_ed25519.pem")


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _load():
    """The private key, created on first use (0600 next to the MCP store).
    Raises RuntimeError without `cryptography`."""
    if _KEY.get("priv") is not None:
        return _KEY["priv"]
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    except ImportError as e:                  # pragma: no cover - in requirements.txt
        raise RuntimeError("broker: `cryptography` missing") from e
    path = _key_path()
    priv = None
    try:
        with open(path, "rb") as f:
            priv = serialization.load_pem_private_key(f.read(), password=None)
    except FileNotFoundError:
        pass
    if priv is None:
        priv = Ed25519PrivateKey.generate()
        pem = priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                 serialization.NoEncryption())
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(pem)
        try:
            os.link(tmp, path)               # never overwrite a key another worker just wrote
        except FileExistsError:
            with open(path, "rb") as f:
                priv = serialization.load_pem_private_key(f.read(), password=None)
        finally:
            os.unlink(tmp)
    pub = priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    _KEY.update({"priv": priv, "pub": pub, "kid": hashlib.sha256(pub).hexdigest()[:16]})
    return priv


def jwks() -> Dict[str, Any]:
    _load()
    return {"keys": [{"kty": "OKP", "crv": "Ed25519", "x": _b64(_KEY["pub"]), "kid": _KEY["kid"],
                      "use": "sig", "alg": "EdDSA"}]}


def sign(claims: Dict[str, Any], typ: str = TYP) -> str:
    """Sign `claims` with the broker key. `typ` is part of the signed header: a token of one kind is never accepted as another."""
    priv = _load()
    head = {"alg": "EdDSA", "typ": typ, "kid": _KEY["kid"]}
    seg = (_b64(json.dumps(head, separators=(",", ":")).encode()) + "." +
           _b64(json.dumps(claims, separators=(",", ":"), sort_keys=True).encode()))
    return seg + "." + _b64(priv.sign(seg.encode()))


def ttl_s() -> int:
    try:
        return max(10, min(int(os.getenv("MCP_BROKER_TTL_S", "120")), 900))
    except ValueError:
        return 120


# ── declaration and trust ───────────────────────────────────────────────────

def parse_declaration(raw: Any) -> Dict[str, Any]:
    """`x-second-brain` → {"connectors": [...]} (sanitised; {} if absent)."""
    if not isinstance(raw, dict):
        return {}
    conns = []
    for c in raw.get("connectors") or []:
        c = str(c or "").strip().lower()
        if userconn.CONNECTOR_RX.match(c) and c not in conns:
            conns.append(c)
    return {"connectors": conns[:MAX_DECLARED]}


def tool_connector_optional(raw: Any) -> bool:
    """Per-tool declaration (SPEC §32.7): the tool works WITHOUT the caller's
    connector credentials (knowledge, arithmetic), so a caller who has not
    linked the connector still reaches it, with the identity only. OpenAPI:
    `"x-second-brain": {"connector": "optional"}` on the operation; MCP: the
    same object in the tool's `_meta["second-brain"]`. It can only make the
    broker send LESS (never credentials it would not send anyway)."""
    if not isinstance(raw, dict):
        return False
    decl = raw.get("x-second-brain")
    if not isinstance(decl, dict):
        meta = raw.get("_meta")
        decl = meta.get("second-brain") if isinstance(meta, dict) else None
    return isinstance(decl, dict) and str(decl.get("connector") or "").strip().lower() == "optional"


def declared(server: Dict[str, Any]) -> List[str]:
    info = server.get("server_info") or {}
    return list(((info.get("broker") or {}).get("connectors")) or [])


def _trusted_urls() -> List[str]:
    return [u.strip() for u in os.getenv("MCP_BROKER_TRUSTED", "").split(",") if u.strip()]


def _matches(server_url: str, base: str) -> bool:
    got, want = userconn._base(server_url or ""), userconn._base(base)
    if got is None or want is None or got[0] != want[0]:
        return False
    return got[1] == want[1] or got[1].startswith(want[1] + "/")


def _rules() -> List[Tuple[List[str], str]]:
    """(connectors, base URL) of MCP_USER_CONNECTORS (`+` joins several
    connectors for one server, §31.4)."""
    return [(conn.split("+"), url) for conn, url in userconn.rules()]


def plan(server: Dict[str, Any]) -> Dict[str, Any]:
    """What this server receives: {"trusted": bool, "connectors": [...],
    "legacy": "<single connector of a #115 rule>" | ""}."""
    url = str(server.get("url") or "")
    granted: List[str] = []
    legacy = ""
    trusted = False
    for parts, base in _rules():
        if _matches(url, base):
            trusted = True
            granted += [c for c in parts if c not in granted]
            if len(parts) == 1 and not legacy:
                legacy = parts[0]
            break
    decl = declared(server)
    if any(_matches(url, b) for b in _trusted_urls()):
        trusted = True
        granted += [c for c in decl if c not in granted]
    conns = [c for c in decl if c in granted] if decl else granted
    return {"trusted": trusted, "connectors": conns, "legacy": legacy}


def identity_policy() -> str:
    v = os.getenv("MCP_BROKER_IDENTITY", "all").strip().lower()
    return v if v in ("all", "trusted", "off") else "all"


# ── per-call headers ────────────────────────────────────────────────────────

def _clean_cfg(cfg: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for k, v in (cfg or {}).items():
        if isinstance(v, dict):
            sub = _clean_cfg(v)
            if sub:
                out[str(k)[:64]] = sub
        elif isinstance(v, bool):
            out[str(k)[:64]] = v
        elif v not in (None, ""):
            out[str(k)[:64]] = userconn._clean(v) if not isinstance(v, int) else v
    return out


async def _bundle(conns: List[str], user: str) -> Tuple[str, List[str]]:
    mine: Dict[str, Any] = {}
    for c in conns:
        cfg = _clean_cfg((await userconn.connections(c)).get(user) or {})
        if cfg:
            mine[c] = cfg
    if not mine:
        return "", []
    raw = json.dumps(mine, separators=(",", ":"), sort_keys=True).encode()
    enc = _b64(raw)
    if len(enc) > BUNDLE_MAX:
        raise userconn.Unavailable("connector credentials too large for one request")
    return enc, sorted(mine)


async def headers_for(server: Dict[str, Any], user_id: Optional[str],
                      connector_optional: bool = False) -> Dict[str, str]:
    """All broker headers for one call to `server` on behalf of `user_id`.
    Raises userconn.MissingConnection (a #115 single-connector server and a
    caller without it) or userconn.Unavailable: the caller must not call.
    `connector_optional` (the tool declared it, §32.7): instead of refusing,
    a caller without the connector (or with the registry down) is sent the
    identity only — never somebody else's credentials, never a partial set."""
    p = plan(server)
    user = (user_id or "").strip().lower()
    decl = declared(server)
    out: Dict[str, str] = {}
    rule = userconn.connector_for(str(server.get("url") or ""))
    degraded = False
    if rule:
        try:
            if "+" in rule:
                # §31.4 bundle, unchanged for servers that declare nothing; a server
                # that declares gets the narrowed bundle built below.
                use_rule = not decl
            else:
                # §30.6 token path, unless the caller's rows are multi-account ones
                # (`email=http://x`), which have no single token.
                users = await userconn.connections(rule) if userconn.USER_RX.match(user) else {}
                mine = users.get(user)
                use_rule = not (isinstance(mine, dict) and "instances" in mine)
            if use_rule:
                out.update(await userconn.headers_for(server, user))
        except (userconn.MissingConnection, userconn.Unavailable):
            if not (connector_optional and userconn.USER_RX.match(user)):
                raise
            out, degraded = {}, True
    if not userconn.USER_RX.match(user):
        return out
    if degraded:
        return _identity_only(server, p, user)
    return await _with_bundle(server, p, decl, user, out, connector_optional)


async def _with_bundle(server: Dict[str, Any], p: Dict[str, Any], decl: List[str], user: str,
                       out: Dict[str, str], connector_optional: bool) -> Dict[str, str]:
    bundle, sent = out.get(HEADER_BUNDLE, ""), []
    if bundle:
        try:
            sent = sorted(json.loads(base64.urlsafe_b64decode(bundle + "=" * (-len(bundle) % 4))))
        except ValueError:
            sent = []
    # A #115 server that declares nothing already has its token headers: the
    # same secret is not sent twice.
    legacy_only = bool(userconn.carries_token(out, str(server.get("url") or "")) and not decl)
    if p["connectors"] and not bundle and not legacy_only:
        try:
            bundle, sent = await _bundle(p["connectors"], user)
        except userconn.Unavailable:
            if not connector_optional:
                raise
            return _identity_only(server, p, user)
        if bundle:
            out[HEADER_BUNDLE] = bundle
    out.update(_identity(server, p, user, bundle, sent))
    return out


def _identity(server: Dict[str, Any], p: Dict[str, Any], user: str, bundle: str,
              sent: List[str]) -> Dict[str, str]:
    """`X-Brain-User` + the signed `X-Brain-Identity`, per the identity policy."""
    out: Dict[str, str] = {}
    pol = identity_policy()
    if pol == "all" or (pol == "trusted" and p["trusted"]):
        now = int(time.time())
        claims = {"iss": ISSUER, "sub": user, "aud": str(server.get("url") or "").rstrip("/"),
                  "iat": now, "exp": now + ttl_s(), "jti": uuid.uuid4().hex, "conns": sent}
        if bundle:
            claims["cred"] = _b64(hashlib.sha256(bundle.encode()).digest())
        space = SPACE.get()
        if space:
            claims["spc"], claims["srl"] = space.get("id", ""), space.get("role", "")
        try:
            out[HEADER_IDENTITY] = sign(claims)
        except RuntimeError as e:
            log.warning("broker: identity not signed (%s)", e)
        out[userconn.HEADER_USER] = user
    elif bundle:
        out[userconn.HEADER_USER] = user
    return out


def _identity_only(server: Dict[str, Any], p: Dict[str, Any], user: str) -> Dict[str, str]:
    """§32.7 degraded call: who is calling, nothing else. `X-Brain-User` is
    sent whatever the identity policy: the tool asked for the person."""
    return {**_identity(server, p, user, "", []), userconn.HEADER_USER: user}
