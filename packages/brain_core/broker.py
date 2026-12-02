# SPDX-License-Identifier: AGPL-3.0-only
"""Verify what Second Brain's broker sends to a tool server (SPEC §32).

For tool servers built for Second Brain (OpenAPI or MCP). On every call
brain-assist adds:

    X-Brain-User         the caller's user id (unsigned, informational)
    X-Brain-Identity     compact JWS, EdDSA (Ed25519), typ "sb-broker+jwt":
                         {iss, sub, aud, iat, exp, jti, conns, cred?}
    X-Brain-Connectors   base64url(JSON {connector: config}) — the caller's own
                         credentials of the connectors this server may receive

A server declares what it needs — OpenAPI: `"x-second-brain": {"connectors":
["email"]}` at the root of its document; MCP: the same object in
`capabilities.experimental["second-brain"]` of its `initialize` result — and
the operator decides whether to trust it (MCP_BROKER_TRUSTED /
MCP_USER_CONNECTORS on brain-assist).

    from brain_core.broker import Jwks, verify, BrokerError

    keys = Jwks("http://brain-assist:8000/v1/broker/jwks")   # cached, refetched on unknown kid
    caller = verify(request.headers, audience="http://my-agent:8000", keys=keys)
    caller.user                  # "bob"
    caller.instances("email")    # {"personale": {"address": ..., "password": ...}, ...}
    caller.connector("mealie")   # {"token": ..., "url": ...} or {}

`verify` checks signature, issuer, audience (the base URL brain-assist has for
the server, trailing slash ignored), lifetime (with `leeway`), that
`X-Brain-User` matches `sub`, and that the credentials header is exactly the one
signed (`cred` = SHA-256 of the header value). Optional replay protection:
pass a `ReplayGuard`. Standard library + `cryptography`. Never log the headers.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import heapq
import json
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, Mapping, Optional, Union

ISSUER = "second-brain"
TYP = "sb-broker+jwt"
H_USER = "x-brain-user"
H_IDENTITY = "x-brain-identity"
H_BUNDLE = "x-brain-connectors"


class BrokerError(Exception):
    """The request does not carry a valid broker identity. `code` is stable."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


def _unb64(s: str) -> bytes:
    s = (s or "").strip()
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def decode_bundle(value: str) -> Dict[str, Any]:
    """`X-Brain-Connectors` → {connector: config}. Raises BrokerError."""
    if not value:
        return {}
    try:
        d = json.loads(_unb64(value))
    except (ValueError, TypeError) as e:
        raise BrokerError("broker.bundle", "credentials header is not valid") from e
    if not isinstance(d, dict):
        raise BrokerError("broker.bundle", "credentials header is not an object")
    return d


@dataclass
class Caller:
    user: str
    connectors: Dict[str, Any] = field(default_factory=dict, repr=False)
    claims: Dict[str, Any] = field(default_factory=dict, repr=False)

    def connector(self, name: str) -> Dict[str, Any]:
        """Config of a single-account connector of the caller, {} if absent."""
        c = self.connectors.get(name) or {}
        return dict(c) if isinstance(c, dict) and "instances" not in c else {}

    def instances(self, name: str) -> Dict[str, Dict[str, Any]]:
        """{instance id: config} of a multi-account connector (e.g. `email`)."""
        c = self.connectors.get(name) or {}
        inst = c.get("instances") if isinstance(c, dict) else None
        return {k: dict(v) for k, v in (inst or {}).items() if isinstance(v, dict)}


MAX_JWKS_BYTES = 256 * 1024


class Jwks:
    """Public keys of the broker: a static JWKS dict, or a URL fetched lazily
    (cached `ttl_s`; an unknown `kid` forces one refetch at most every 30 s)."""

    def __init__(self, source: Union[str, Mapping[str, Any]], ttl_s: float = 3600.0):
        self._url = source if isinstance(source, str) else ""
        self._keys: Dict[str, bytes] = {} if self._url else self._parse(source)
        self._at = 0.0 if self._url else float("inf")
        self._ttl = ttl_s
        self._last_miss = 0.0
        self._failed_at = 0.0
        self._neg: Dict[str, float] = {}
        self._lock = threading.Lock()
        self._fetch_lock = threading.Lock()

    @staticmethod
    def _parse(doc: Mapping[str, Any]) -> Dict[str, bytes]:
        out = {}
        for k in (doc or {}).get("keys") or []:
            if k.get("kty") == "OKP" and k.get("crv") == "Ed25519" and k.get("kid") and k.get("x"):
                out[str(k["kid"])] = _unb64(k["x"])
        return out

    def _fetch(self) -> None:
        with urllib.request.urlopen(self._url, timeout=5) as r:      # noqa: S310 - operator URL
            raw = r.read(MAX_JWKS_BYTES + 1)                          # a key set is a few hundred bytes
        if len(raw) > MAX_JWKS_BYTES:
            raise OSError("JWKS answer too large")
        keys = self._parse(json.loads(raw.decode()))
        with self._lock:
            self._keys = keys
            self._at = time.time()

    # The network fetch never runs under `_lock` (which only guards the in-memory tables), and at most ONE
    # fetch is in flight (`_fetch_lock`): concurrent callers wait for it and re-read, they do not each fetch.
    # An unknown `kid` is remembered for NEG_TTL_S, so a caller sending fresh kids cannot make this process
    # fetch more than about once per NEG_TTL_S; a failed fetch is not retried for RETRY_S.
    NEG_TTL_S = 30.0
    RETRY_S = 10.0

    def _lookup(self, kid: str) -> tuple:
        """(key or None, must_fetch) from memory only."""
        now = time.time()
        with self._lock:
            k = self._keys.get(kid)
            if not self._url:
                return k, False
            if now - self._at > self._ttl and now - self._failed_at > self.RETRY_S:
                return k, True                                    # the key set is stale: refresh
            if k is None and self._neg.get(kid, 0.0) <= now and now - self._last_miss > self.NEG_TTL_S:
                return None, True                                 # unknown kid: one refetch per window
            return k, False

    def _refresh(self) -> None:
        with self._fetch_lock:
            now = time.time()
            with self._lock:
                if now - self._at <= 1.0 and self._at != 0.0:
                    return                                        # another caller just fetched: use it
                self._last_miss = now
            try:
                self._fetch()
            except (OSError, ValueError):
                with self._lock:
                    self._failed_at = time.time()

    def get(self, kid: str) -> Optional[bytes]:
        k, must_fetch = self._lookup(kid)
        if must_fetch:
            self._refresh()
            k = self._keys.get(kid)
        if k is None and self._url:
            with self._lock:
                self._neg[kid] = time.time() + self.NEG_TTL_S
                while len(self._neg) > 256:
                    self._neg.pop(next(iter(self._neg)), None)
        return k

    async def aget(self, kid: str) -> Optional[bytes]:
        """`get` for `async def` code: answered from memory when it can be, otherwise the fetch runs in a thread."""
        k, must_fetch = self._lookup(kid)
        if not must_fetch:
            return k
        return await asyncio.to_thread(self.get, kid)


class ReplayGuard:
    """Remembers seen `jti` until they expire (bounded, and never forgets a token that is still valid).

    Entries leave only by EXPIRY, soonest `exp` first (a heap: tokens do not expire in the order they were
    seen). If the table is full of tokens that are all still valid, the new one is REFUSED (fail closed):
    evicting a live `jti` to make room would let that still-valid token be replayed."""

    def __init__(self, size: int = 50000):
        self._seen: dict = {}
        self._heap: list = []                 # (exp, jti)
        self._size = size
        self._lock = threading.Lock()

    def __len__(self) -> int:
        return len(self._seen)

    def check(self, jti: str, exp: float) -> None:
        now = time.time()
        with self._lock:
            while self._heap and self._heap[0][0] < now:
                e, j = heapq.heappop(self._heap)
                if self._seen.get(j) == e:
                    del self._seen[j]
            if jti in self._seen:
                raise BrokerError("broker.replay", "identity token already used")
            if len(self._seen) >= self._size:
                raise BrokerError("broker.replay_capacity", "too many identity tokens in flight: try again shortly")
            self._seen[jti] = exp
            heapq.heappush(self._heap, (exp, jti))


def _header(headers: Mapping[str, str], name: str) -> str:
    v = headers.get(name)
    if v is None:
        v = next((val for k, val in headers.items() if str(k).lower() == name), None)
    return str(v or "")


def _ed25519_ok(pub: bytes, data: bytes, sig: bytes) -> bool:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:
        Ed25519PublicKey.from_public_bytes(pub).verify(sig, data)
        return True
    except (InvalidSignature, ValueError):
        return False


def verify(headers: Mapping[str, str], *, audience: Union[str, Iterable[str]],
           keys: Union[Jwks, Mapping[str, Any]], now: Optional[float] = None,
           leeway: float = 30.0, max_ttl: float = 900.0,
           replay: Optional[ReplayGuard] = None) -> Caller:
    """The verified caller of this request, or BrokerError."""
    tok = _header(headers, H_IDENTITY)
    if not tok:
        raise BrokerError("broker.missing", "no broker identity on this request")
    parts = tok.split(".")
    if len(parts) != 3:
        raise BrokerError("broker.malformed", "identity token is malformed")
    try:
        head = json.loads(_unb64(parts[0]))
        claims = json.loads(_unb64(parts[1]))
        sig = _unb64(parts[2])
    except (ValueError, TypeError) as e:
        raise BrokerError("broker.malformed", "identity token is malformed") from e
    if not isinstance(head, dict) or not isinstance(claims, dict):
        raise BrokerError("broker.malformed", "identity token is malformed")
    if head.get("alg") != "EdDSA" or head.get("typ") != TYP:
        raise BrokerError("broker.alg", "unexpected token type or algorithm")
    jwks = keys if isinstance(keys, Jwks) else Jwks(keys)
    pub = jwks.get(str(head.get("kid") or ""))
    if pub is None:
        raise BrokerError("broker.kid", "unknown signing key")
    if not _ed25519_ok(pub, f"{parts[0]}.{parts[1]}".encode(), sig):
        raise BrokerError("broker.signature", "bad signature")
    t = time.time() if now is None else now
    if claims.get("iss") != ISSUER:
        raise BrokerError("broker.issuer", "unexpected issuer")
    auds = [audience] if isinstance(audience, str) else list(audience)
    if str(claims.get("aud") or "").rstrip("/") not in {a.rstrip("/") for a in auds}:
        raise BrokerError("broker.audience", "token issued for another server")
    try:
        iat, exp = float(claims["iat"]), float(claims["exp"])
    except (KeyError, TypeError, ValueError) as e:
        raise BrokerError("broker.malformed", "missing iat/exp") from e
    if exp < t - leeway:
        raise BrokerError("broker.expired", "identity token expired")
    if iat > t + leeway or exp - iat > max_ttl:
        raise BrokerError("broker.lifetime", "identity token lifetime not acceptable")
    user = str(claims.get("sub") or "")
    if not user:
        raise BrokerError("broker.malformed", "no subject")
    plain = _header(headers, H_USER)
    if plain and plain.strip().lower() != user:
        raise BrokerError("broker.user_mismatch", "X-Brain-User does not match the identity")
    bundle = _header(headers, H_BUNDLE)
    if bundle or claims.get("cred"):
        want = _b64(hashlib.sha256(bundle.encode()).digest())
        if claims.get("cred") != want:
            raise BrokerError("broker.cred_mismatch", "credentials not bound to this identity")
    conns = decode_bundle(bundle)
    if set(conns) - set(claims.get("conns") or []):
        raise BrokerError("broker.cred_mismatch", "credentials outside the signed list")
    if replay is not None:
        replay.check(str(claims.get("jti") or ""), exp)
    return Caller(user=user, connectors=conns, claims=claims)


async def averify(headers: Mapping[str, str], **kw) -> Caller:
    """`verify` for `async def` handlers: same arguments, same result, but a JWKS fetch (or any other
    blocking step) never runs on the event loop. `await averify(request.headers, audience=..., keys=..., replay=...)`."""
    return await asyncio.to_thread(verify, headers, **kw)
