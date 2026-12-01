# SPDX-License-Identifier: AGPL-3.0-only
"""Credential hand-off: the cryptography and the origin rules (SPEC §232).

Pure functions, no browser, no network: the protocol of
`docs/design/2026-11-16-credential-handoff.md` §3.2 in one place, so the agent,
the reference client and the tests share ONE definition.

Primitives (all from `cryptography`, a vetted library, pinned in the lock;
nothing is home-made):

- HPKE, RFC 9180, base mode: DHKEM(X25519, HKDF-SHA256) + HKDF-SHA256 +
  AES-128-GCM (ids 0x0020 / 0x0001 / 0x0001), from `cryptography.hazmat
  .primitives.hpke` (cryptography >= 47). The API has no AAD: everything the
  envelope must be bound to goes in `info` (the hash of the signed request).
- The agent's long-lived identity: Ed25519.
- The person's device key: ECDSA P-256 / SHA-256, DER signatures (what an
  Android Keystore or a Secure Enclave key produces).

Every signature and MAC starts with a domain-separation tag, and everything is
signed as the EXACT BYTES that were sent (never a re-serialised JSON).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives import hpke
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, x25519

REQ_TAG = b"eri-cred-req-v1\0"
ENV_TAG = b"eri-cred-env-v1\0"
PAIR_TAG = b"eri-cred-pair-v1\0"
INFO_TAG = b"eri-cred-hpke-v1\0"
SUITE_NAME = "hpke-x25519-sha256-aes128gcm"
MAX_TTL_S = 120
MAX_PLAINTEXT = 2048
RESULTS = ("logged_in", "failed", "needs_2fa", "blocked_origin")
FIELDS = ("username", "password", "totp")
# The shapes an envelope may carry (one login step each, design §5.7)
ALLOWED_SHAPES = (frozenset({"username", "password"}), frozenset({"username"}), frozenset({"password"}),
                  frozenset({"totp"}))


class CredError(Exception):
    """A refusal. `code` is a short fixed token; the message never carries data."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def suite() -> "hpke.Suite":
    return hpke.Suite(hpke.KEM.X25519, hpke.KDF.HKDF_SHA256, hpke.AEAD.AES_128_GCM)


def b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def b64d(text: str, max_len: int = 8192) -> bytes:
    if not isinstance(text, str) or not text or len(text) > max_len or not re.fullmatch(r"[A-Za-z0-9_-]+", text):
        raise CredError("encoding")
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except ValueError:
        raise CredError("encoding") from None


def kid_of(raw_public: bytes) -> str:
    return hashlib.sha256(raw_public).hexdigest()[:16]


def wipe(buf: Any) -> None:
    """Overwrite a bytearray. Best effort: see SPEC §232 (what Python cannot do)."""
    if isinstance(buf, bytearray):
        buf[:] = bytes(len(buf))


# ── origin rules (design §5) ────────────────────────────────────────────────

# A host that names money. Refused even if the owner listed it: the owner's
# allowlist is for sites, banks and payments never go through this door. A
# heuristic on the NAME (documented): the allowlist stays the real control.
SENSITIVE_HOST_RX = re.compile(
    r"(bank|banca|banco|banque|bancaire|paypal|stripe|payment|pagament|checkout|wallet|visa|mastercard|"
    r"amex|creditcard|postepay|poste\.it|revolut|wise\.com|satispay|nexi|crypto|binance|coinbase|kraken|"
    r"broker|trading|fineco|unicredit|intesasanpaolo|mps\.it|hype\.it|n26|boursorama|credit-?agricole|"
    r"(^|[.-])pay([.-]|$)|(^|[.-])pago([.-]|$))", re.I)
_HOST_RX = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$")


def normalize_host(host: str) -> str:
    """The ASCII (punycode) lower-case host, or CredError. No trailing dot, no
    IP literal, no single label: lookalikes are compared as ASCII strings."""
    h = str(host or "").strip().lower()
    if not h or h.endswith(".") or len(h) > 253:
        raise CredError("host")
    try:
        h = h.encode("idna").decode("ascii")
    except UnicodeError:
        raise CredError("host") from None
    if not _HOST_RX.match(h) or re.fullmatch(r"[0-9.]+", h):
        raise CredError("host")
    return h


def origin_of(url: str, *, allow_loopback_http: bool = False) -> str:
    """`https://host[:port]` of a URL, exact. Anything else raises CredError:
    http (except the loopback test literal), userinfo, IP literals, odd ports."""
    try:
        u = urlsplit(str(url or "").strip())
        port = u.port
    except ValueError:
        raise CredError("url") from None
    scheme = (u.scheme or "").lower()
    if u.username is not None or u.password is not None:
        raise CredError("userinfo")
    host = (u.hostname or "").lower()
    if allow_loopback_http and scheme == "http" and host == "127.0.0.1":
        return f"http://127.0.0.1:{port}" if port else "http://127.0.0.1"
    if scheme != "https":
        raise CredError("scheme")
    host = normalize_host(host)
    if port in (None, 443):
        return f"https://{host}"
    if not 1 <= port <= 65535:
        raise CredError("port")
    return f"https://{host}:{port}"


def parse_allowlist(raw: str) -> Tuple[List[str], List[str]]:
    """(origins, rejected entries). An entry is a host or an `https://host[:port]`
    origin, EXACT: no wildcard, no scheme other than https. Sensitive names are
    dropped even if listed."""
    ok: List[str] = []
    bad: List[str] = []
    for item in re.split(r"[,\s]+", raw or ""):
        item = item.strip()
        if not item:
            continue
        try:
            if "*" in item:
                raise CredError("wildcard")
            o = origin_of(item if "://" in item else "https://" + item)
            if SENSITIVE_HOST_RX.search(urlsplit(o).hostname or ""):
                raise CredError("sensitive")
        except CredError:
            bad.append(item[:80])
            continue
        if o not in ok:
            ok.append(o)
    return ok, bad


def parse_allow_paths(raw: str) -> Dict[str, List[str]]:
    """Entries of the allowlist that name a PATH (`https://host/login`): the page must then be exactly
    that path on that origin (D1). An origin with no path entry accepts any path, but the person sees
    the path on the card and the form is pinned (see `credentials`)."""
    out: Dict[str, List[str]] = {}
    for item in re.split(r"[,\s]+", raw or ""):
        if "://" not in item:
            continue
        try:
            o = origin_of(item)
            path = urlsplit(item).path
        except CredError:
            continue
        if path and path != "/":
            out.setdefault(o, [])
            if path not in out[o]:
                out[o].append(path)
    return out


def page_of(url: str, *, allow_loopback_http: bool = False) -> str:
    """origin + path of the page, no query, no fragment: what the person sees in full."""
    o = origin_of(url, allow_loopback_http=allow_loopback_http)
    path = urlsplit(url).path or "/"
    return o + (path if len(path) <= 200 else path[:200])


def sensitive_host(origin: str) -> bool:
    return bool(SENSITIVE_HOST_RX.search(urlsplit(origin).hostname or ""))


# ── the agent's request (agent → relay → person's device) ───────────────────

def new_request(identity: ed25519.Ed25519PrivateKey, origin: str, *, page: str = "", form_fp: str = "",
                now: Optional[float] = None, ttl_s: int = MAX_TTL_S) -> Tuple[Dict[str, Any], bytes, str, bytearray]:
    """(fields, blob bytes, signature b64, ephemeral private key bytes).

    The blob is JSON, UTF-8, and is signed as sent: `Ed25519(REQ_TAG || blob)`."""
    now = time.time() if now is None else now
    eph = x25519.X25519PrivateKey.generate()
    priv = bytearray(eph.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                       serialization.NoEncryption()))
    pub = eph.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    ident = identity.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    fields = {"v": 1, "typ": "eri.credential.request", "request_id": os.urandom(16).hex(),
              "nonce": b64e(os.urandom(16)), "origin": origin,
              "page": page or origin + "/", "form_fp": form_fp, "eph_pub": b64e(pub), "suite": SUITE_NAME,
              "agent_kid": kid_of(ident), "expires": int(now) + max(1, min(MAX_TTL_S, int(ttl_s)))}
    blob = json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()
    sig = identity.sign(REQ_TAG + blob)
    return fields, blob, b64e(sig), priv


def verify_request(agent_public_raw: bytes, blob: bytes, sig: bytes) -> Dict[str, Any]:
    """What the person's device does first: check the agent signature, THEN parse."""
    try:
        ed25519.Ed25519PublicKey.from_public_bytes(agent_public_raw).verify(sig, REQ_TAG + blob)
    except (InvalidSignature, ValueError):
        raise CredError("bad_request_signature") from None
    try:
        d = json.loads(blob)
    except ValueError:
        raise CredError("bad_request") from None
    if not isinstance(d, dict) or d.get("v") != 1 or d.get("typ") != "eri.credential.request":
        raise CredError("bad_request")
    return d


def _lp(text: str) -> bytes:
    raw = text.encode()
    return len(raw).to_bytes(4, "big") + raw


def _bound(blob: bytes) -> bytes:
    """origin, page (origin + path) and request id, length-prefixed, as the signed blob says."""
    f = json.loads(blob)
    return _lp(str(f["origin"])) + _lp(str(f["page"])) + _lp(str(f["request_id"]))


def hpke_info(blob: bytes) -> bytes:
    return INFO_TAG + _bound(blob) + hashlib.sha256(blob).digest()


def envelope_message(blob: bytes, sealed: bytes) -> bytes:
    """What the person's key signs: tag || origin || page || request id || SHA-256(blob) || enc||ct.
    The origin, the page and the request id are signed EXPLICITLY (not only through the blob hash), and
    the hash adds the ephemeral key, nonce, form fingerprint and expiry."""
    return ENV_TAG + _bound(blob) + hashlib.sha256(blob).digest() + sealed


def seal(blob: bytes, values: Dict[str, str], phone_private: ec.EllipticCurvePrivateKey) -> Dict[str, Any]:
    """The reference phone's side: seal `values` to the request's ephemeral key
    and sign. Verifies nothing about the agent: callers verify first (`verify_request`)."""
    fields = json.loads(blob)
    pub = x25519.X25519PublicKey.from_public_bytes(b64d(fields["eph_pub"]))
    plain = json.dumps({k: v for k, v in values.items() if k in FIELDS}, ensure_ascii=False,
                       separators=(",", ":")).encode()
    sealed = suite().encrypt(plain, pub, info=hpke_info(blob))
    sig = phone_private.sign(envelope_message(blob, sealed), ec.ECDSA(hashes.SHA256()))
    kid = kid_of(public_der(phone_private.public_key()))
    return {"v": 1, "request_id": fields["request_id"], "kid": kid, "sealed": b64e(sealed), "sig": b64e(sig)}


def public_der(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)


def verify_envelope(phone_der: bytes, blob: bytes, sealed: bytes, sig: bytes) -> None:
    try:
        key = serialization.load_der_public_key(phone_der)
        if not isinstance(key, ec.EllipticCurvePublicKey) or key.curve.name != "secp256r1":
            raise CredError("bad_key")
        key.verify(sig, envelope_message(blob, sealed), ec.ECDSA(hashes.SHA256()))
    except InvalidSignature:
        raise CredError("bad_envelope_signature") from None
    except (ValueError, TypeError):
        raise CredError("bad_key") from None


def open_sealed(blob: bytes, sealed: bytes, eph_private_raw: bytearray) -> bytearray:
    """Decrypt with the ephemeral key. Returns the plaintext JSON in a bytearray the
    caller must wipe. (The immutable `bytes` that `decrypt` returns and the key object
    built from the raw bytes cannot be wiped: SPEC §232.)"""
    if len(sealed) < 32 + 16 or len(sealed) > MAX_PLAINTEXT + 64:
        raise CredError("size")
    key = x25519.X25519PrivateKey.from_private_bytes(bytes(eph_private_raw))
    try:
        plain = suite().decrypt(sealed, key, info=hpke_info(blob))
    except Exception:  # noqa: BLE001 - InvalidTag and friends: one opaque refusal
        raise CredError("open") from None
    out = bytearray(plain)
    return out


def parse_plain(buf: bytearray) -> Dict[str, str]:
    """The decrypted values, strictly: a JSON object with only known string fields,
    of an allowed shape, within size."""
    try:
        d = json.loads(bytes(buf))
    except ValueError:
        raise CredError("plain") from None
    if (not isinstance(d, dict) or frozenset(d) not in ALLOWED_SHAPES
            or any(not isinstance(v, str) or not v or len(v) > 512 or "\x00" in v for v in d.values())):
        raise CredError("plain")
    return d


# ── pairing (design §8.1): files written by the host command, read by the server ─

def cred_dir() -> str:
    return os.getenv("CREDENTIAL_DIR", "").strip() or os.path.join(
        os.getenv("BROWSER_PROFILES_DIR", "/data/profiles").rsplit("/", 1)[0] or "/data", "credentials")


def _write_private(path: str, data: bytes) -> None:
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load_identity(directory: str, create: bool = True) -> ed25519.Ed25519PrivateKey:
    """The agent's identity key. Created at first use with O_EXCL (the server and the
    pairing command are different processes; whoever runs first wins and the other
    reads it), 0600, PEM."""
    path = os.path.join(directory, "identity.pem")
    os.makedirs(directory, mode=0o700, exist_ok=True)
    for _ in range(3):
        try:
            with open(path, "rb") as f:
                k = serialization.load_pem_private_key(f.read(), password=None)
            if not isinstance(k, ed25519.Ed25519PrivateKey):
                raise CredError("identity")
            return k
        except FileNotFoundError:
            if not create:
                raise CredError("no_identity") from None
        k = ed25519.Ed25519PrivateKey.generate()
        pem = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                              serialization.NoEncryption())
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            continue
        with os.fdopen(fd, "wb") as f:
            f.write(pem)
        return k
    raise CredError("identity")


def identity_public(k: ed25519.Ed25519PrivateKey) -> bytes:
    return k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def _load_json(path: str) -> Dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (FileNotFoundError, ValueError):
        return {}


def pair_start(directory: str, owner: str, *, now: Optional[float] = None, ttl_s: int = 300) -> Dict[str, Any]:
    """Host command, step 1: the payload to show to the device (QR/text). The PSK is
    32 random bytes, valid `ttl_s`, single use; it is stored (0600) until step 2."""
    now = time.time() if now is None else now
    ident = load_identity(directory)
    psk = os.urandom(32)
    exp = int(now) + ttl_s
    _write_private(os.path.join(directory, "pairing-pending.json"),
                   json.dumps({"owner": owner, "psk": b64e(psk), "exp": exp}).encode())
    pub = identity_public(ident)
    return {"v": 1, "typ": "eri.credential.pair", "agent_pub": b64e(pub), "agent_kid": kid_of(pub),
            "psk": b64e(psk), "owner": owner, "exp": exp}


def pair_reply_mac(psk: bytes, agent_kid: str, phone_der: bytes, label: str) -> bytes:
    return hmac.new(psk, PAIR_TAG + agent_kid.encode() + b"\0" + phone_der + b"\0" + label.encode(),
                    hashlib.sha256).digest()


def pair_finish(directory: str, reply: Dict[str, Any], *, now: Optional[float] = None) -> Dict[str, Any]:
    """Host command, step 2: the device's reply (pasted by the owner). Pins its key for
    the owner named in step 1 if the MAC under the PSK verifies and the pairing is
    unexpired; consumes the PSK either way."""
    now = time.time() if now is None else now
    pend_path = os.path.join(directory, "pairing-pending.json")
    pend = _load_json(pend_path)
    try:
        os.unlink(pend_path)               # single use, whatever happens next
    except OSError:
        pass
    if not pend or now > float(pend.get("exp") or 0):
        raise CredError("no_pairing")
    ident = load_identity(directory, create=False)
    agent_kid = kid_of(identity_public(ident))
    try:
        if reply.get("v") != 1 or reply.get("typ") != "eri.credential.pair.reply" or reply.get("agent_kid") != agent_kid:
            raise CredError("reply")
        der = b64d(str(reply.get("phone_pub") or ""))
        label = str(reply.get("label") or "")[:40]
        mac = b64d(str(reply.get("mac") or ""))
    except CredError:
        raise CredError("reply") from None
    want = pair_reply_mac(b64d(pend["psk"]), agent_kid, der, label)
    if not hmac.compare_digest(want, mac):
        raise CredError("mac")
    key = serialization.load_der_public_key(der)
    if not isinstance(key, ec.EllipticCurvePublicKey) or key.curve.name != "secp256r1":
        raise CredError("bad_key")
    path = os.path.join(directory, "pairings.json")
    db = _load_json(path)
    kid = kid_of(der)
    db[kid] = {"owner": pend["owner"], "pub": b64e(der), "label": label, "created": int(now),
               # the device's key-attestation chain is stored, NOT verified (SPEC §232)
               "attestation_stored": bool(reply.get("attestation"))}
    _write_private(path, json.dumps(db, indent=1).encode())
    return {"kid": kid, "owner": pend["owner"], "label": label}


def paired_key(directory: str, owner: str, kid: str) -> Optional[bytes]:
    """The DER public key pinned for `kid` AND this owner, else None (read fresh each
    time, so a revocation is immediate)."""
    e = _load_json(os.path.join(directory, "pairings.json")).get(str(kid))
    if not isinstance(e, dict) or e.get("owner") != owner:
        return None
    try:
        return b64d(e["pub"])
    except (CredError, KeyError):
        return None


def revoke(directory: str, kid: str) -> bool:
    path = os.path.join(directory, "pairings.json")
    db = _load_json(path)
    if kid not in db:
        return False
    del db[kid]
    _write_private(path, json.dumps(db, indent=1).encode())
    return True


# ── scrubbing: the same secret in every shape a page or a log may echo it ───

def variants(secret: str) -> List[str]:
    """Raw, JSON-escaped, URL-encoded, and base64 (standard and URL-safe, three
    alignments, padded and not) renderings of a secret."""
    from urllib.parse import quote, quote_plus
    out = {secret, json.dumps(secret)[1:-1], quote(secret, safe=""), quote_plus(secret)}
    raw = secret.encode()
    for pad in range(3):
        chunk = base64.b64encode(b"\0" * pad + raw).decode().rstrip("=")
        core = chunk[{0: 0, 1: 2, 2: 3}[pad]:]       # the leading chars mix in the bytes before the secret
        if (pad + len(raw)) % 3:
            core = core[:-1]                          # the last one mixes in the bytes after it
        if len(core) >= 6:
            out.add(core)
            out.add(core.replace("+", "-").replace("/", "_"))
    return [v for v in out if len(v) >= 4]
