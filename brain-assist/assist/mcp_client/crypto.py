# SPDX-License-Identifier: AGPL-3.0-only
"""Encryption at rest of MCP auth secrets.

New values are sealed with AES-256-GCM. A sealed value is

    eri.v1.<base64url(nonce[12] || ciphertext || tag)>

where `eri.v1` names the algorithm (AES-256-GCM, key = HKDF-SHA256 of the
configured key with a fixed `info`), so a future scheme can be told apart and
migrated without guessing. Values written before 2026-12 are Fernet tokens
(AES-128-CBC + HMAC-SHA256); they are still read (they start with `gAAAA`) and
are re-sealed in the new format the next time they are written. `cryptography`
is already a dependency for Web Push.

The key comes from the environment:

- `MCP_SECRET_KEY_FILE`: a file holding the key (preferred: Docker secret,
  mode 600), or
- `MCP_SECRET_KEY`: the key itself.

The key is either a Fernet key (44 url-safe base64 characters, as printed by
`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`)
or any passphrase of at least 32 characters (its SHA-256 becomes the key).
Either way the key material is 32 bytes and is never used directly.

Without a key (or without `cryptography`) servers that need a secret cannot
be saved: secrets are never stored in clear. The API never returns a secret,
only whether one is configured.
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


PREFIX = "eri.v1."                 # algorithm id of the current envelope: AES-256-GCM
_INFO = b"eri-secret-seal/aes-256-gcm/v1"
_AAD = b"eri-secret-seal/v1"       # the envelope version is authenticated too


def _key_material() -> Optional[bytes]:
    """32 bytes from the configured key, or None. Same derivation the Fernet era used."""
    raw = _raw_key()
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


def _aead():
    k = _key_material()
    if k is None:
        return None
    try:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    except ImportError:          # pragma: no cover - cryptography is in requirements
        return None
    return AESGCM(HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_INFO).derive(k))


def _legacy_fernet():
    """Reads old tokens only; nothing is written with it any more."""
    k = _key_material()
    if k is None:
        return None
    try:
        from cryptography.fernet import Fernet
    except ImportError:          # pragma: no cover
        return None
    return Fernet(base64.urlsafe_b64encode(k))


def available() -> bool:
    return _aead() is not None


def encrypt(value: str) -> str:
    a = _aead()
    if a is None:
        raise SecretError("no encryption key configured (MCP_SECRET_KEY / MCP_SECRET_KEY_FILE)")
    nonce = os.urandom(12)
    ct = a.encrypt(nonce, value.encode("utf-8"), _AAD)
    return PREFIX + base64.urlsafe_b64encode(nonce + ct).decode("ascii")


def decrypt(token: Optional[str]) -> Optional[str]:
    if not token:
        return None
    a = _aead()
    if a is None:
        raise SecretError("no encryption key configured (MCP_SECRET_KEY / MCP_SECRET_KEY_FILE)")
    try:
        if token.startswith(PREFIX):
            raw = base64.urlsafe_b64decode(token[len(PREFIX):].encode("ascii"))
            return a.decrypt(raw[:12], raw[12:], _AAD).decode("utf-8")
        return _legacy_fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except Exception:  # noqa: BLE001 - InvalidTag/InvalidToken: key rotated or data damaged
        raise SecretError("stored secret cannot be decrypted with the current key")


def is_current(token: Optional[str]) -> bool:
    """True when the value is in the current envelope (False for legacy Fernet tokens)."""
    return bool(token) and token.startswith(PREFIX)


# ── values bound to their owner (SPEC §247) ─────────────────────────────────
# The binding is part of the plaintext (it works for every envelope, legacy included) and is
# compared on decryption, so a ciphertext copied to another server's row (or
# another field) is refused instead of being used.

def encrypt_bound(value: str, aad: str) -> str:
    return encrypt(json.dumps({"a": aad, "v": value}, separators=(",", ":")))


def decrypt_bound(token: Optional[str], aad: str) -> Optional[str]:
    raw = decrypt(token)
    if raw is None:
        return None
    try:
        d = json.loads(raw)
        ok = isinstance(d, dict) and hmac.compare_digest(str(d.get("a")), aad)
        v = d.get("v") if ok else None
    except ValueError:
        ok, v = False, None
    if not ok or not isinstance(v, str):
        raise SecretError("stored secret is not bound to this record")
    return v
