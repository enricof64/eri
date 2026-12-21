# SPDX-License-Identifier: MPL-2.0
"""Encryption at rest of secrets (MCP auth, forge tokens, API keys).

New values are sealed with AES-256-GCM in the `eri.v2` envelope:

    eri.v2.<kid>.<base64url(nonce[12] || ciphertext || tag)>

- `kid` (8 hex) names the key that sealed it, so rotation is not a flag day: the current key
  (`MCP_SECRET_KEY` / `MCP_SECRET_KEY_FILE`) seals, and the PREVIOUS keys
  (`MCP_SECRET_KEY_PREVIOUS`, comma separated, or `MCP_SECRET_KEY_FILE_PREVIOUS`, one per line) still open
  old values until they are re-sealed by their next write.
- the AAD is `version | kid | context`. `context` names what the value belongs to (e.g.
  `mcp-server|<server id>|auth`): a ciphertext copied into another row or field fails to open instead of
  being decrypted and sent to the wrong place. Callers that do not pass a context seal with an empty one.
- `eri.v1.<...>` (AES-256-GCM, constant AAD) and legacy Fernet tokens (`gAAAA...`) are still READ, with
  any key of the ring, and are never written again.

The key is either a Fernet key (44 url-safe base64 characters), 64 hex characters, or a passphrase of at
least 32 characters. A passphrase is only hashed once (SHA-256, no salt or stretching): use random key
material (`openssl rand -hex 32`); a human-chosen passphrase is weak and logs a warning.
Without a key servers that need a secret cannot be saved: secrets are never stored in clear. The API never
returns a secret, only whether one is configured.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
from typing import Optional

log = logging.getLogger("brain-assist.mcp")


class SecretError(RuntimeError):
    pass


def _raw_key() -> str:
    path = os.getenv("MCP_SECRET_KEY_FILE", "").strip()
    if path:
        try:
            with open(path, "r", encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            log.error("MCP_SECRET_KEY_FILE unreadable")
            return ""
    return os.getenv("MCP_SECRET_KEY", "").strip()


PREFIX_V1 = "eri.v1."              # AES-256-GCM, constant AAD: read only
PREFIX = "eri.v2."                 # current envelope: kid + context in the AAD
_INFO_V1 = b"eri-secret-seal/aes-256-gcm/v1"
_INFO = b"eri-secret-seal/aes-256-gcm/v2"
_AAD_V1 = b"eri-secret-seal/v1"


def _material(raw: str) -> Optional[bytes]:
    """32 bytes from one configured key string, or None."""
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        if len(raw) == 44:
            k = base64.urlsafe_b64decode(raw.encode())
            if len(k) == 32:
                return k
    except (ValueError, TypeError):
        pass
    if len(raw) < 32:
        log.error("MCP_SECRET_KEY too short (at least 32 characters or a Fernet key)")
        return None
    return hashlib.sha256(raw.encode()).digest()


def _previous_raw() -> list:
    out = [x for x in os.getenv("MCP_SECRET_KEY_PREVIOUS", "").split(",") if x.strip()]
    path = os.getenv("MCP_SECRET_KEY_FILE_PREVIOUS", "").strip()
    if path:
        try:
            with open(path, "r", encoding="utf-8") as f:
                out += [x for x in f.read().splitlines() if x.strip()]
        except OSError:
            log.error("MCP_SECRET_KEY_FILE_PREVIOUS unreadable")
    return out


def _key_material() -> Optional[bytes]:
    """The CURRENT key (32 bytes), or None. Same derivation the Fernet era used."""
    return _material(_raw_key())


def _ring() -> list:
    """Current key first, then the previous ones."""
    cur = _key_material()
    if cur is None:
        return []
    return [cur] + [m for m in (_material(r) for r in _previous_raw()) if m is not None]


def kid_of(material: bytes) -> str:
    return hashlib.sha256(b"eri-kid\0" + material).hexdigest()[:8]


def _aesgcm(material: bytes, info: bytes):
    try:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    except ImportError:          # pragma: no cover - cryptography is in requirements
        return None
    return AESGCM(HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(material))


def _aad_v2(kid: str, context: str) -> bytes:
    return b"eri-secret-seal/v2\0" + kid.encode("ascii") + b"\0" + (context or "").encode("utf-8")


def available() -> bool:
    k = _key_material()
    return k is not None and _aesgcm(k, _INFO) is not None


def encrypt(value: str, context: str = "") -> str:
    k = _key_material()
    a = _aesgcm(k, _INFO) if k is not None else None
    if a is None:
        raise SecretError("no encryption key configured (MCP_SECRET_KEY / MCP_SECRET_KEY_FILE)")
    kid = kid_of(k)
    nonce = os.urandom(12)
    ct = a.encrypt(nonce, value.encode("utf-8"), _aad_v2(kid, context))
    return f"{PREFIX}{kid}." + base64.urlsafe_b64encode(nonce + ct).decode("ascii")


def decrypt(token: Optional[str], context: str = "") -> Optional[str]:
    if not token:
        return None
    ring = _ring()
    if not ring:
        raise SecretError("no encryption key configured (MCP_SECRET_KEY / MCP_SECRET_KEY_FILE)")
    try:
        if token.startswith(PREFIX):
            kid, _, body = token[len(PREFIX):].partition(".")
            for m in ring:
                if kid_of(m) == kid:
                    raw = base64.urlsafe_b64decode(body.encode("ascii"))
                    return _aesgcm(m, _INFO).decrypt(raw[:12], raw[12:], _aad_v2(kid, context)).decode("utf-8")
            raise ValueError("unknown kid")
        if token.startswith(PREFIX_V1):
            raw = base64.urlsafe_b64decode(token[len(PREFIX_V1):].encode("ascii"))
            for m in ring:
                try:
                    return _aesgcm(m, _INFO_V1).decrypt(raw[:12], raw[12:], _AAD_V1).decode("utf-8")
                except Exception:  # noqa: BLE001 - try the next key of the ring
                    continue
            raise ValueError("no key opens it")
        from cryptography.fernet import Fernet
        for m in ring:
            try:
                return Fernet(base64.urlsafe_b64encode(m)).decrypt(token.encode("ascii")).decode("utf-8")
            except Exception:  # noqa: BLE001
                continue
        raise ValueError("no key opens it")
    except Exception:  # noqa: BLE001 - InvalidTag/InvalidToken/context mismatch: key rotated, moved row, or damaged
        raise SecretError("stored secret cannot be decrypted with the current key")


def is_current(token: Optional[str]) -> bool:
    """True when the value is in the current envelope (False for eri.v1 and legacy Fernet tokens)."""
    return bool(token) and token.startswith(PREFIX)


# ── values bound to their owner (SPEC §247) ─────────────────────────────────
# The binding is part of the plaintext (it works for every envelope, legacy included) and is
# compared on decryption, so a ciphertext copied to another server's row (or
# another field) is refused instead of being used.

def encrypt_bound(value: str, aad: str) -> str:
    """Sealed in eri.v2 with `aad` as the context (authenticated by the cipher itself)."""
    return encrypt(value, aad)


def decrypt_bound(token: Optional[str], aad: str) -> Optional[str]:
    if token and token.startswith(PREFIX):
        return decrypt(token, aad)
    # eri.v1 / Fernet values of the old format: the binding is inside the plaintext
    raw = decrypt(token)
    if raw is None:
        return None
    try:
        d = json.loads(raw)
        ok = isinstance(d, dict) and hmac.compare_digest(str(d.get("a")).encode(), aad.encode())
        v = d.get("v") if ok else None
    except ValueError:
        ok, v = False, None
    if not ok or not isinstance(v, str):
        raise SecretError("stored secret is not bound to this record")
    return v
