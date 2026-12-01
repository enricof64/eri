# SPDX-License-Identifier: AGPL-3.0-only
"""Identity providers the apps and the CLI sign in with (SPEC §94, ADR 0007).

A provider is configuration, not code: `ERI_AUTH_PROVIDERS` (a JSON list) or
`ERI_AUTH_PROVIDERS_FILE` (a file with the same JSON). Without either, the
deployment's Pocket ID is the default: `ERI_APP_OIDC_CLIENT_ID` plus
`ERI_APP_OIDC_ISSUER` make one provider that maps `sub` through the same
`OIDC_SUB_MAP` the MCP servers read.

This module only answers two questions, both fail-closed:

  * is this `id_token` really from that provider, for our client, fresh and
    unused? (`verify`: JWS against the provider's JWKS, `iss`, `aud`/`azp`,
    `exp`/`nbf`/`iat`, `nonce`, single use);
  * which ONE registered ERI user is it? (`map_user`: an explicit `sub` map,
    or — opt-in — a verified e-mail through the user registry). Nothing
    matches -> nobody, never a default user.

Signatures are checked with `cryptography` (already in the image for Web
Push): RS256/384/512, ES256/384, EdDSA. `none` and HMAC are never accepted —
an HMAC "key" would be the public JWKS. A non-OIDC sign-in plugs in with
`register_type()` from a module named in `ERI_AUTH_PLUGINS`.
"""
from __future__ import annotations

import base64
import hashlib
import importlib
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote

import httpx

from . import http
from .config import settings
from .errors import ApiError

log = logging.getLogger("brain-assist.auth_providers")

ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
DEFAULT_ALGS = ("RS256", "RS384", "RS512", "ES256", "ES384", "EdDSA")
DEFAULT_SCOPES = ("openid", "profile", "email")
FLOWS = ("device", "pkce")
LEEWAY_S = 60
DISCOVERY_TTL = 3600.0
JWKS_TTL = 3600.0
JWKS_MIN_REFRESH = 60.0
MAX_TOKEN_LEN = 16384

_INVALID = "auth.idp_token_invalid"


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    type: str = "oidc"
    icon: Optional[str] = None
    issuer: str = ""
    client_id: str = ""
    audiences: Tuple[str, ...] = ()
    scopes: Tuple[str, ...] = DEFAULT_SCOPES
    flows: Tuple[str, ...] = FLOWS
    algorithms: Tuple[str, ...] = DEFAULT_ALGS
    max_age_s: int = 600
    map: Dict[str, Any] = field(default_factory=lambda: {"claim": "sub", "env": "OIDC_SUB_MAP"})
    require_groups: Tuple[str, ...] = ()
    raw: Dict[str, Any] = field(default_factory=dict)

    def public(self) -> Dict[str, Any]:
        """What a client may see: no mapping, no secret (there is none)."""
        out: Dict[str, Any] = {"id": self.id, "name": self.name, "icon": self.icon, "type": self.type,
                               "flows": list(self.flows)}
        if self.type == "oidc":
            out.update({"issuer": self.issuer, "client_id": self.client_id, "scopes": list(self.scopes)})
        return out


# ── configuration ───────────────────────────────────────────────────────────

def _tuple(v, default) -> Tuple[str, ...]:
    if v is None:
        return tuple(default)
    if isinstance(v, str):
        v = [v]
    return tuple(str(x).strip() for x in v if str(x).strip())


def _provider(d: Dict[str, Any]) -> Provider:
    if not isinstance(d, dict):
        raise ValueError("a provider must be an object")
    pid = str(d.get("id") or "").strip().lower()
    if not ID_RE.match(pid):
        raise ValueError(f"provider id {pid!r}: [a-z0-9][a-z0-9_-]{{0,31}}")
    typ = str(d.get("type") or "oidc").strip().lower()
    issuer = str(d.get("issuer") or "").strip().rstrip("/")
    client_id = str(d.get("client_id") or "").strip()
    if typ == "oidc":
        if not issuer.startswith("https://") and not _insecure_ok():
            raise ValueError(f"provider {pid}: issuer must be https")
        if not client_id:
            raise ValueError(f"provider {pid}: client_id is required")
    flows = tuple(f for f in _tuple(d.get("flows"), FLOWS) if f)
    algs = _tuple(d.get("algorithms"), DEFAULT_ALGS)
    bad = [a for a in algs if a not in DEFAULT_ALGS]
    if bad:
        raise ValueError(f"provider {pid}: unsupported algorithms {bad}")
    m = d.get("map") or {"claim": "sub", "env": "OIDC_SUB_MAP"}
    if not isinstance(m, dict) or str(m.get("claim") or "") not in ("sub", "email"):
        raise ValueError(f"provider {pid}: map.claim must be 'sub' or 'email'")
    if m["claim"] == "email" and not m.get("registry"):
        raise ValueError(f"provider {pid}: an e-mail mapping needs \"registry\": true")
    if m["claim"] == "sub" and not (m.get("env") or isinstance(m.get("users"), dict)):
        raise ValueError(f"provider {pid}: a sub mapping needs \"env\" or \"users\"")
    icon = str(d.get("icon") or "").strip() or None
    if icon and not icon.startswith("https://"):
        raise ValueError(f"provider {pid}: icon must be an https URL")
    return Provider(
        id=pid, name=str(d.get("name") or pid).strip()[:60], type=typ, icon=icon,
        issuer=issuer, client_id=client_id,
        audiences=_tuple(d.get("audiences"), [client_id] if client_id else []),
        scopes=_tuple(d.get("scopes"), DEFAULT_SCOPES), flows=flows, algorithms=algs,
        max_age_s=int(d.get("max_age_s") or 600), map=dict(m),
        require_groups=_tuple(d.get("require_groups"), ()), raw=dict(d))


def _insecure_ok() -> bool:
    # tests and a LAN lab only: a plain-http issuer would let anyone on the
    # path swap the JWKS.
    return (os.environ.get("ERI_AUTH_ALLOW_HTTP_ISSUER") or "") == "1"


def _default_list() -> List[Dict[str, Any]]:
    cid = (os.environ.get("ERI_APP_OIDC_CLIENT_ID") or "").strip()
    iss = (os.environ.get("ERI_APP_OIDC_ISSUER") or "").strip()
    if not (cid and iss):
        return []
    return [{"id": "pocket-id", "name": os.environ.get("ERI_APP_OIDC_NAME") or "Pocket ID",
             "icon": os.environ.get("ERI_APP_OIDC_ICON") or None,
             "issuer": iss, "client_id": cid}]


_CONF: Dict[str, Any] = {"key": None, "providers": ()}


def providers() -> Tuple[Provider, ...]:
    """The configured providers (re-read when the environment changes).
    A broken configuration is logged and yields NO provider: a typo must not
    open sign-in to an issuer nobody meant."""
    raw = os.environ.get("ERI_AUTH_PROVIDERS") or ""
    path = os.environ.get("ERI_AUTH_PROVIDERS_FILE") or ""
    key = (raw, path, os.environ.get("ERI_APP_OIDC_CLIENT_ID"), os.environ.get("ERI_APP_OIDC_ISSUER"),
           os.environ.get("ERI_APP_OIDC_NAME"), os.environ.get("ERI_APP_OIDC_ICON"))
    if _CONF["key"] == key:
        return _CONF["providers"]
    out: Tuple[Provider, ...] = ()
    try:
        if path and not raw:
            with open(path, encoding="utf-8") as f:
                raw = f.read()
        items = json.loads(raw) if raw.strip() else _default_list()
        if isinstance(items, dict):
            items = items.get("providers") or []
        ps = [_provider(d) for d in items]
        if len({p.id for p in ps}) != len(ps):
            raise ValueError("duplicate provider id")
        unknown = [p.type for p in ps if p.type not in _TYPES]
        if unknown:
            raise ValueError(f"unknown provider type(s) {unknown} (ERI_AUTH_PLUGINS?)")
        out = tuple(ps)
    except (OSError, ValueError) as e:
        log.error("ERI_AUTH_PROVIDERS ignored, sign-in with a provider is OFF: %s", e)
        out = ()
    _CONF.update(key=key, providers=out)
    return out


def get(pid: str) -> Optional[Provider]:
    pid = (pid or "").strip().lower()
    return next((p for p in providers() if p.id == pid), None)


# ── discovery and JWKS (cached) ─────────────────────────────────────────────

_disc: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_jwks: Dict[str, Tuple[float, float, Dict[str, Any]]] = {}   # uri -> (exp, fetched_at, doc)


async def _get_json(url: str) -> Dict[str, Any]:
    r = await http.client().get(url, timeout=8, headers={"accept": "application/json"})
    r.raise_for_status()
    d = r.json()
    if not isinstance(d, dict):
        raise ValueError("not a JSON object")
    return d


async def discovery(p: Provider) -> Dict[str, Any]:
    """The provider's discovery document, or {} when unreachable (then the
    clients read it themselves; verification fails closed without JWKS)."""
    now = time.time()
    hit = _disc.get(p.issuer)
    if hit and hit[0] > now:
        return hit[1]
    try:
        d = await _get_json(f"{p.issuer}/.well-known/openid-configuration")
        if str(d.get("issuer") or "").rstrip("/") != p.issuer:
            raise ValueError("discovery issuer mismatch")
        _disc[p.issuer] = (now + DISCOVERY_TTL, d)
        return d
    except (httpx.HTTPError, ValueError) as e:
        log.warning("discovery of provider %s failed: %s", p.id, type(e).__name__)
        _disc[p.issuer] = (now + 60, hit[1] if hit else {})
        return hit[1] if hit else {}


async def _jwks_doc(p: Provider, force: bool = False) -> Dict[str, Any]:
    d = await discovery(p)
    uri = str(p.raw.get("jwks_uri") or d.get("jwks_uri") or "")
    if not uri:
        raise ApiError(503, "auth.unavailable", "the identity provider cannot be reached")
    now = time.time()
    hit = _jwks.get(uri)
    if hit and hit[0] > now and not (force and now - hit[1] >= JWKS_MIN_REFRESH):
        return hit[2]
    try:
        doc = await _get_json(uri)
    except (httpx.HTTPError, ValueError):
        if hit:
            return hit[2]
        raise ApiError(503, "auth.unavailable", "the identity provider cannot be reached")
    _jwks[uri] = (now + JWKS_TTL, now, doc)
    return doc


def reset() -> None:
    _disc.clear()
    _jwks.clear()
    _used.clear()
    _CONF.update(key=None, providers=())


# ── JWS ─────────────────────────────────────────────────────────────────────

def _b64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _b64int(s: str) -> int:
    return int.from_bytes(_b64(s), "big")


def _check_sig(alg: str, jwk: Dict[str, Any], signing_input: bytes, sig: bytes) -> bool:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

    kty = jwk.get("kty")
    if jwk.get("alg") and jwk["alg"] != alg:
        return False
    if jwk.get("use") and jwk["use"] != "sig":
        return False
    try:
        if alg.startswith("RS") and kty == "RSA":
            key = rsa.RSAPublicNumbers(_b64int(jwk["e"]), _b64int(jwk["n"])).public_key()
            if key.key_size < 2048:
                return False
            h = {"RS256": hashes.SHA256(), "RS384": hashes.SHA384(), "RS512": hashes.SHA512()}[alg]
            key.verify(sig, signing_input, padding.PKCS1v15(), h)
            return True
        if alg in ("ES256", "ES384") and kty == "EC":
            curve, h, n = ((ec.SECP256R1(), hashes.SHA256(), 32) if alg == "ES256"
                           else (ec.SECP384R1(), hashes.SHA384(), 48))
            if jwk.get("crv") != ("P-256" if alg == "ES256" else "P-384") or len(sig) != 2 * n:
                return False
            key = ec.EllipticCurvePublicNumbers(_b64int(jwk["x"]), _b64int(jwk["y"]), curve).public_key()
            der = encode_dss_signature(int.from_bytes(sig[:n], "big"), int.from_bytes(sig[n:], "big"))
            key.verify(der, signing_input, ec.ECDSA(h))
            return True
        if alg == "EdDSA" and kty == "OKP" and jwk.get("crv") == "Ed25519":
            Ed25519PublicKey.from_public_bytes(_b64(jwk["x"])).verify(sig, signing_input)
            return True
    except (InvalidSignature, KeyError, ValueError, TypeError):
        return False
    return False


def _bad(msg: str) -> ApiError:
    return ApiError(401, _INVALID, msg)


async def verify_jwt(p: Provider, token: str, *, nonce: str = "", now: Optional[float] = None) -> Dict[str, Any]:
    """The claims of `token` if it is a valid, fresh id_token of `p`; else 401."""
    if not token or len(token) > MAX_TOKEN_LEN or token.count(".") != 2:
        raise _bad("malformed token")
    h64, p64, s64 = token.split(".")
    try:
        header = json.loads(_b64(h64))
        claims = json.loads(_b64(p64))
        sig = _b64(s64)
    except (ValueError, TypeError):
        raise _bad("malformed token")
    if not isinstance(header, dict) or not isinstance(claims, dict):
        raise _bad("malformed token")
    alg = str(header.get("alg") or "")
    if alg not in p.algorithms or header.get("crit"):
        raise _bad("signature algorithm not accepted")
    kid = header.get("kid")
    signing_input = f"{h64}.{p64}".encode()

    def candidates(doc):
        keys = [k for k in (doc.get("keys") or []) if isinstance(k, dict)]
        return [k for k in keys if k.get("kid") == kid] if kid else keys

    doc = await _jwks_doc(p)
    keys = candidates(doc)
    if not keys:
        keys = candidates(await _jwks_doc(p, force=True))   # key rotation
    if not any(_check_sig(alg, k, signing_input, sig) for k in keys):
        raise _bad("bad signature")
    t = time.time() if now is None else now
    if str(claims.get("iss") or "").rstrip("/") != p.issuer:
        raise _bad("wrong issuer")
    aud = claims.get("aud")
    auds = [aud] if isinstance(aud, str) else [a for a in (aud or []) if isinstance(a, str)]
    if not set(auds) & set(p.audiences):
        raise _bad("wrong audience")
    if len(auds) > 1 and claims.get("azp") not in (None, p.client_id):
        raise _bad("wrong authorized party")
    try:
        exp = float(claims["exp"])
        iat = float(claims.get("iat", t))
        nbf = float(claims.get("nbf", 0))
    except (KeyError, TypeError, ValueError):
        raise _bad("missing expiry")
    if exp + LEEWAY_S < t or nbf - LEEWAY_S > t or iat - LEEWAY_S > t:
        raise _bad("token expired or not yet valid")
    if t - iat > p.max_age_s:
        raise _bad("token too old: sign in again")
    if nonce and claims.get("nonce") != nonce:
        raise _bad("nonce mismatch")
    if not str(claims.get("sub") or "").strip():
        raise _bad("no subject")
    return claims


# ── single use ──────────────────────────────────────────────────────────────

_used: Dict[str, float] = {}


def burn(token: str, exp: float) -> bool:
    """True the first time a token is seen (until its expiry), False after:
    a leaked id_token cannot be exchanged twice."""
    now = time.time()
    if len(_used) > 5000:
        for k in [k for k, v in _used.items() if v < now]:
            _used.pop(k, None)
    h = hashlib.sha256(token.encode()).hexdigest()
    if _used.get(h, 0) > now:
        return False
    _used[h] = max(exp + LEEWAY_S, now + 60)
    return True


# ── provider types (OIDC built in, others by plugin) ────────────────────────

Verifier = Callable[[Provider, Dict[str, Any]], Awaitable[Dict[str, Any]]]


async def _verify_oidc(p: Provider, body: Dict[str, Any]) -> Dict[str, Any]:
    token = str(body.get("id_token") or "")
    claims = await verify_jwt(p, token, nonce=str(body.get("nonce") or ""))
    if not burn(token, float(claims["exp"])):
        raise _bad("token already used")
    return claims


_TYPES: Dict[str, Verifier] = {"oidc": _verify_oidc}


def register_type(name: str, factory: Callable[[Provider], Any]) -> None:
    """Extension point for a non-OIDC sign-in (SPEC §94.5). `factory(provider)`
    returns an object with `async verify(body) -> claims`; the claims then go
    through the same mapping (`sub` or verified `email`)."""
    async def _v(p: Provider, body: Dict[str, Any]) -> Dict[str, Any]:
        return await factory(p).verify(body)
    _TYPES[name.strip().lower()] = _v
    _CONF.update(key=None)


def load_plugins() -> None:
    for mod in (os.environ.get("ERI_AUTH_PLUGINS") or "").split(","):
        mod = mod.strip()
        if mod:
            try:
                importlib.import_module(mod)
            except Exception as e:   # a broken plugin must not take the server down
                log.error("ERI_AUTH_PLUGINS: %s not loaded: %s", mod, type(e).__name__)


async def verify(p: Provider, body: Dict[str, Any]) -> Dict[str, Any]:
    v = _TYPES.get(p.type)
    if v is None:
        raise ApiError(404, "auth.provider_unknown", "unknown provider")
    return await v(p, body)


# ── identity -> ERI user (fail closed) ──────────────────────────────────────

def _env_map(name: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for pair in (os.environ.get(name) or "").split(","):
        k, _, v = pair.partition("=")
        if k.strip() and v.strip():
            out[k.strip().lower()] = v.strip().lower()
    return out


def _first(scope: str) -> str:
    return next((s.strip().lower() for s in (scope or "").split("+") if s.strip()), "")


async def map_user(p: Provider, claims: Dict[str, Any]) -> str:
    """The ERI user id of this identity, or 403. Exactly one source per
    provider, no fallback between them and no default user."""
    if p.require_groups:
        groups = claims.get("groups") or []
        groups = [groups] if isinstance(groups, str) else groups
        if not set(map(str, groups)) & set(p.require_groups):
            raise ApiError(403, "auth.group_denied", "this account is not allowed to sign in to ERI")
    m = p.map
    uid = ""
    if m.get("claim") == "sub":
        sub = str(claims.get("sub") or "").strip().lower()
        table = ({str(k).strip().lower(): str(v) for k, v in m["users"].items()}
                 if isinstance(m.get("users"), dict) else _env_map(str(m.get("env"))))
        uid = _first(table.get(sub, "")) if sub else ""
    elif m.get("claim") == "email" and m.get("registry"):
        email = str(claims.get("email") or "").strip().lower()
        if email and "@" in email and claims.get("email_verified") is True:
            uid = await _by_email(email)
    if not uid:
        raise ApiError(403, "auth.identity_unknown", "this account is not linked to an ERI user")
    return uid


async def _by_email(email: str) -> str:
    try:
        r = await http.client().get(
            f"{settings().mem0_api}/v1/users/by-email/{quote(email, safe='')}",
            headers={"Authorization": f"Bearer {settings().brain_rest_token}"}, timeout=5)
    except httpx.HTTPError:
        raise ApiError(503, "auth.unavailable", "identity lookup unavailable")
    if r.status_code == 404:
        return ""
    if r.status_code >= 400:
        raise ApiError(503, "auth.unavailable", "identity lookup unavailable")
    try:
        return str((r.json() or {}).get("user_id") or "").strip().lower()
    except ValueError:
        return ""


def sub_tag(claims: Dict[str, Any]) -> str:
    """A short, non-reversible tag of the subject for the log."""
    return hashlib.sha256(str(claims.get("sub") or "").encode()).hexdigest()[:10]
