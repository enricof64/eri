# SPDX-License-Identifier: MPL-2.0
"""The signed actor between services, and the shadow digest (D2 and D5 of the Rust plan).

PROPOSED CONTRACT. Nothing in a service calls this module yet: it is the reference the Rust crate
`eri-actorsig` is held to, byte for byte, by `shared/authz-golden/actorsig.jsonl`. It does not read
the registry, the clock or the environment: every input is an argument.

Two uses, one canonical form:

* **Digest (D2, shadow).** The front proxy resolves the actor itself and compares it with the one the
  Python service resolved. Python answers with `X-ERI-Actor-Digest`: `actor:<sha256 hex>` of the
  canonical bytes of the actor, `refusal:<sha256 hex>` of the canonical `{"code", "status"}` of the
  refusal, or no header (the route never resolved an actor: not a difference). Python emits it only
  while the shadow is on (a plain SHA-256 of an actor that holds an e-mail is guessable), and the
  proxy removes it from every response and from every inbound request.
* **Signed actor (D5).** The proxy sends `X-ERI-Actor` (base64url of the canonical bytes),
  `X-ERI-Actor-Ts` (whole seconds) and `X-ERI-Actor-Sig` (`v1=` + HMAC-SHA256 hex over
  :func:`signing_input`). An empty secret means off, a secret shorter than 32 bytes is refused.
  The window is +-30 s. **Replay inside the window is the D5 verifier's problem** (a cache of
  signatures seen, or a per-hop nonce): this module does not hide it.

Canonical bytes: `json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)` in
UTF-8. Keys sort by code point (so does UTF-8 byte order). Only strings, booleans, null, integers,
lists and objects with string keys are allowed, at most 16 containers deep: a float is refused (it
has two spellings).
`deny`, `capabilities`, `project_filter` and `project_slugs` are sorted sets; `scopes` and
`write_scopes` keep the order they have (it is the order the grants were read in).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
from typing import Any, Dict, Mapping, Optional, Tuple

VERSION = "v1"
#: The first line of every signing input: a signature for another purpose cannot be reused here.
DOMAIN = "eri-actor-v1"
H_ACTOR = "X-ERI-Actor"
H_TS = "X-ERI-Actor-Ts"
H_SIG = "X-ERI-Actor-Sig"
H_DIGEST = "X-ERI-Actor-Digest"
H_REQUEST_ID = "X-Request-Id"
SECRET_MIN_BYTES = 32
WINDOW_S = 30

_REQUEST_ID = re.compile(r"\A[A-Za-z0-9._:-]{1,128}\Z")
_RAW_PATH = re.compile(r"\A/[\x21-\x3e\x40-\x7e]*\Z")  # printable ASCII, no space, no "?"
_METHOD = re.compile(r"\A[A-Z]{1,16}\Z")
_TS = re.compile(r"\A(0|[1-9][0-9]{0,11})\Z")
_SIG = re.compile(r"\Av1=[0-9a-f]{64}\Z")
_B64URL = re.compile(r"\A[A-Za-z0-9_-]*\Z")
_HEX64 = re.compile(r"\A[0-9a-f]{64}\Z")


class SigError(ValueError):
    """An input the contract refuses (a framing character, a float, a path with a query...)."""


# ── canonical form ───────────────────────────────────────────────────────────────

#: Containers nested deeper than this are refused, so that both languages stop at the same place
#: (a parser's own recursion limit differs: 1000 in Python, 128 in serde_json).
MAX_DEPTH = 16


#: The integers both languages hold exactly (serde_json reads anything else as a float, which is refused).
INT_MIN, INT_MAX = -(2 ** 63), 2 ** 64 - 1


def _check(v: Any, depth: int = 0) -> None:
    if v is None or isinstance(v, (str, bool)):
        return
    if isinstance(v, int):
        if not INT_MIN <= v <= INT_MAX:
            raise SigError("integer out of range")
        return
    if isinstance(v, (list, dict)) and depth >= MAX_DEPTH:
        raise SigError("nested too deep")
    if isinstance(v, list):
        for x in v:
            _check(x, depth + 1)
        return
    if isinstance(v, dict):
        for k, x in v.items():
            if not isinstance(k, str):
                raise SigError("object keys must be strings")
            _check(x, depth + 1)
        return
    raise SigError(f"not canonical: {type(v).__name__}")


def canonical_bytes(obj: Any) -> bytes:
    """The one byte string a value has."""
    _check(obj)
    try:
        return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError as e:  # a lone surrogate: not text
        raise SigError("not UTF-8") from e


def _sorted_or_none(v: Any) -> Optional[list]:
    return None if v is None else sorted(v)


def actor_fields(actor: Any) -> Dict[str, Any]:
    """Every field of the Actor, JSON-shaped. A field added to `Actor` must be added here (a test
    compares the two key sets), or the shadow could not see a difference in it."""
    sp = actor.space
    return {
        "user_id": actor.user_id,
        "is_admin": bool(actor.is_admin),
        "via": actor.via,
        "email": actor.email,
        "scopes": list(actor.scopes),
        "write_scopes": None if actor.write_scopes is None else list(actor.write_scopes),
        "space": None if sp is None else {
            "id": sp.id, "kind": sp.kind, "scope_id": sp.scope_id, "role": sp.role,
            "bound": bool(sp.bound),
            "project_filter": _sorted_or_none(sp.project_filter),
            "project_slugs": _sorted_or_none(sp.project_slugs),
        },
        "deny": sorted(actor.deny),
        "bound_space": actor.bound_space,
        "bound_project": actor.bound_project,
        "capabilities": _sorted_or_none(actor.capabilities),
        "service": bool(actor.service),
        "read_only": bool(actor.read_only),
        "impersonator": actor.impersonator,
        "imp_session": actor.imp_session,
    }


def actor_bytes(actor: Any) -> bytes:
    return canonical_bytes(actor_fields(actor))


# ── digest (D2) ──────────────────────────────────────────────────────────────────

def actor_digest(canonical: bytes) -> str:
    return hashlib.sha256(canonical).hexdigest()


def refusal_bytes(status: int, code: Optional[str]) -> bytes:
    return canonical_bytes({"code": code, "status": int(status)})


def digest_header(actor: Any = None, refusal: Optional[Tuple[int, Optional[str]]] = None) -> Optional[str]:
    """`actor:<hex>`, `refusal:<hex>`, or None (nothing resolved: no header at all)."""
    if actor is not None:
        return "actor:" + actor_digest(actor_bytes(actor))
    if refusal is not None:
        return "refusal:" + hashlib.sha256(refusal_bytes(*refusal)).hexdigest()
    return None


def parse_digest(value: str) -> Optional[Tuple[str, str]]:
    """`(kind, hex)` of a well-formed digest header, else None."""
    kind, sep, h = (value or "").partition(":")
    if sep and kind in ("actor", "refusal") and _HEX64.match(h):
        return kind, h
    return None


def must_strip(header_name: str) -> bool:
    """A header the proxy removes from every inbound request and every response: the whole
    `X-ERI-Actor*` family. A client must never be able to hand the proxy a digest or a signature."""
    return (header_name or "").lower().startswith("x-eri-actor")


# ── base64url ────────────────────────────────────────────────────────────────────

def b64_encode(b: bytes) -> str:
    """base64url without padding: ASGI reads header values as latin-1, so raw JSON with a non-ASCII
    e-mail would not survive the hop."""
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


def b64_decode(s: str) -> Optional[bytes]:
    """Strict: the alphabet, no padding, and the encoding must be the canonical one."""
    if not isinstance(s, str) or not _B64URL.match(s) or len(s) % 4 == 1:
        return None
    try:
        b = base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    except ValueError:
        return None
    return b if b64_encode(b) == s else None


# ── signature (D5) ───────────────────────────────────────────────────────────────

def signing_input(method: str, raw_path: str, ts: int, request_id: str, actor_b64: str) -> bytes:
    """The bytes that are signed: six lines, joined by `\\n`, none of which may hold one.

    `raw_path` is the path as sent on the request line (not decoded, no query): a decoded path
    would let `/a%2Fb` and `/a/b` share a signature. The query is not signed (the actor does not
    depend on it); the body is not signed either: both are D5 decisions.
    """
    if not _METHOD.match(method or ""):
        raise SigError("method")
    if not _RAW_PATH.match(raw_path or ""):
        raise SigError("raw_path")
    if not _REQUEST_ID.match(request_id or ""):
        raise SigError("request_id")
    if not _B64URL.match(actor_b64 or ""):
        raise SigError("actor")
    return "\n".join((DOMAIN, method, raw_path, str(int(ts)), request_id, actor_b64)).encode("ascii")


def _key(secret: str) -> bytes:
    k = secret.encode("utf-8")
    if len(k) < SECRET_MIN_BYTES:
        raise SigError("secret too short")
    return k


def sign(secret: str, method: str, raw_path: str, ts: int, request_id: str, actor_b64: str) -> str:
    mac = hmac.new(_key(secret), signing_input(method, raw_path, ts, request_id, actor_b64), hashlib.sha256)
    return f"{VERSION}=" + mac.hexdigest()


#: What `verify` answers. `ok` is the only success; every other value is a refusal and the reason is
#: for the log, never for the client (the same 403 for all of them).
OK = "ok"
DISABLED = "disabled"          # empty secret: the edge identity is off, the caller resolves for itself
SECRET_TOO_SHORT = "secret_too_short"
MALFORMED = "malformed"        # a header missing or not in its one spelling
BAD_SIGNATURE = "bad_signature"
EXPIRED = "expired"            # outside +-WINDOW_S
BAD_ACTOR = "bad_actor"        # signed, but not the canonical bytes of an object


def verify(secret: str, method: str, raw_path: str, request_id: str, actor_b64: str,
           ts_text: str, sig_text: str, now: int) -> Tuple[str, Optional[bytes]]:
    """`(code, canonical actor bytes or None)`. `now` is whole seconds since the epoch."""
    if not secret:
        return DISABLED, None
    if len(secret.encode("utf-8")) < SECRET_MIN_BYTES:
        return SECRET_TOO_SHORT, None
    if not (_TS.match(ts_text or "") and _SIG.match(sig_text or "")):
        return MALFORMED, None
    ts = int(ts_text)
    try:
        want = sign(secret, method, raw_path, ts, request_id, actor_b64)
    except SigError:
        return MALFORMED, None
    if not hmac.compare_digest(want.encode("ascii"), sig_text.encode("ascii")):
        return BAD_SIGNATURE, None
    if abs(int(now) - ts) > WINDOW_S:
        return EXPIRED, None
    raw = b64_decode(actor_b64)
    if raw is None:
        return BAD_ACTOR, None
    try:
        obj = json.loads(raw.decode("utf-8"))
        if not isinstance(obj, dict) or canonical_bytes(obj) != raw:
            return BAD_ACTOR, None
    except (ValueError, UnicodeDecodeError, RecursionError):
        return BAD_ACTOR, None
    return OK, raw


def headers_for(secret: str, method: str, raw_path: str, request_id: str, actor: Any, ts: int) -> Mapping[str, str]:
    """The four headers a proxy adds (the sender's side, used by the vectors and the tests)."""
    b = b64_encode(actor_bytes(actor))
    return {H_ACTOR: b, H_TS: str(int(ts)), H_SIG: sign(secret, method, raw_path, ts, request_id, b),
            H_REQUEST_ID: request_id}
