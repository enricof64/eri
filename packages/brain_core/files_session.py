# SPDX-License-Identifier: MPL-2.0
"""The short-lived ERI Files session token (docs/dev/eri-files-identity-and-invites.md).

brain-assist mints it (`POST /v1/files/session`) from the person's ERI app token and signs it with the broker's Ed25519 key
(`brain_assist.mcp_client.broker`, published at `/v1/broker/jwks`). The Files server verifies it OFFLINE against the cached JWKS. This
module is the Python reference of that verification: `shared/authz-golden/files-session.jsonl` is written from it and the Rust server
replays it, so the two cannot drift.

The same key also signs the broker identity (`X-Brain-Identity`) that EVERY registered tool server receives. A Files session must
therefore never be confusable with it, and the other way round. Three independent separations, each with its own test:

* `typ` is exactly :data:`TYP` (a broker token has `sb-broker+jwt`);
* `aud` is exactly :data:`AUDIENCE`, a fixed string that is not a URL, so it can never equal a tool server's base URL;
* the Files-only claims `rd` and `wr` (readable and writable scopes) and `dev` must be there; a broker identity has none of them.

No function here reads the clock, the environment or the network: every input is an argument.
"""
from __future__ import annotations

import base64
import json
from typing import Any, Dict, List, Mapping, Optional

ISSUER = "second-brain"
TYP = "eri-files-session+jwt"
AUDIENCE = "eri-files"
#: What a Files server accepts at most between `iat` and `exp`, whatever the signer says.
MAX_TTL_S = 900
LEEWAY_S = 30
MAX_SCOPES = 64


class SessionError(Exception):
    """The token is not a valid Files session. `code` is stable (and is what the golden file holds)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _ed25519_ok(pub: bytes, data: bytes, sig: bytes) -> bool:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:
        Ed25519PublicKey.from_public_bytes(pub).verify(sig, data)
        return True
    except (InvalidSignature, ValueError):
        return False


def _scopes(v: Any) -> Optional[List[str]]:
    if not isinstance(v, list) or len(v) > MAX_SCOPES:
        return None
    out = []
    for s in v:
        # lower-case and trimmed; never `all`: a session speaks for one person, the owner credential is not a person
        if not isinstance(s, str) or not s or len(s) > 64 or s != s.strip().lower() or s == "all":
            return None
        out.append(s)
    return out


def verify(token: str, *, keys: Mapping[str, bytes], audience: str = AUDIENCE, now: float,
           leeway: float = LEEWAY_S, max_ttl: float = MAX_TTL_S) -> Dict[str, Any]:
    """The claims of a valid session token, or SessionError. `keys`: kid -> raw 32-byte Ed25519 public key."""
    if not isinstance(token, str) or len(token) > 4096:
        raise SessionError("malformed")
    parts = token.split(".")
    if len(parts) != 3:
        raise SessionError("malformed")
    try:
        head = json.loads(_unb64(parts[0]))
        claims = json.loads(_unb64(parts[1]))
        sig = _unb64(parts[2])
    except (ValueError, TypeError):
        raise SessionError("malformed") from None
    if not isinstance(head, dict) or not isinstance(claims, dict):
        raise SessionError("malformed")
    if head.get("alg") != "EdDSA" or head.get("typ") != TYP:
        raise SessionError("typ")
    pub = keys.get(str(head.get("kid") or ""))
    if pub is None:
        raise SessionError("kid")
    if not _ed25519_ok(pub, f"{parts[0]}.{parts[1]}".encode(), sig):
        raise SessionError("signature")
    if claims.get("iss") != ISSUER:
        raise SessionError("issuer")
    if claims.get("aud") != audience:
        raise SessionError("audience")
    # whole seconds, as JSON integers: not a string, not a boolean, not a fraction (the Rust verifier is as strict)
    if not all(isinstance(claims.get(k), int) and not isinstance(claims.get(k), bool) for k in ("iat", "nbf", "exp")):
        raise SessionError("malformed")
    iat, nbf, exp = claims["iat"], claims["nbf"], claims["exp"]
    if exp < now - leeway:
        raise SessionError("expired")
    if nbf > now + leeway or iat > now + leeway:
        raise SessionError("not_yet")
    if exp - iat > max_ttl or exp <= iat:
        raise SessionError("lifetime")
    sub, dev, jti = claims.get("sub"), claims.get("dev"), claims.get("jti")
    rd, wr = _scopes(claims.get("rd")), _scopes(claims.get("wr"))
    if not (isinstance(sub, str) and sub and isinstance(dev, str) and dev and isinstance(jti, str) and jti):
        raise SessionError("claims")
    if not rd or wr is None or any(s not in rd for s in wr):
        raise SessionError("claims")
    return claims
