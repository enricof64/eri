# SPDX-License-Identifier: AGPL-3.0-only
"""Encryption at rest of MCP auth secrets.

The auth header value of an MCP server (a bearer token, an API key) is stored
encrypted with Fernet (AES-128-CBC + HMAC-SHA256, from `cryptography`, already
a dependency for Web Push). The key comes from the environment:

- `MCP_SECRET_KEY_FILE`: a file holding the key (preferred: Docker secret,
  mode 600), or
- `MCP_SECRET_KEY`: the key itself.

The key is either a Fernet key (44 url-safe base64 characters, as printed by
`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`)
or any passphrase of at least 32 characters (its SHA-256 becomes the key).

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


def _fernet():
    raw = _raw_key()
    if not raw:
        return None
    try:
        from cryptography.fernet import Fernet
    except ImportError:          # pragma: no cover - cryptography is in requirements
        return None
    try:
        if len(raw) == 44:
            return Fernet(raw.encode())
    except (ValueError, TypeError):
        pass
    if len(raw) < 32:
        log.error("MCP_SECRET_KEY too short (at least 32 characters or a Fernet key)")
        return None
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(raw.encode()).digest()))


def available() -> bool:
    return _fernet() is not None


def encrypt(value: str) -> str:
    f = _fernet()
    if f is None:
        raise SecretError("no encryption key configured (MCP_SECRET_KEY / MCP_SECRET_KEY_FILE)")
    return f.encrypt(value.encode("utf-8")).decode("ascii")


def decrypt(token: Optional[str]) -> Optional[str]:
    if not token:
        return None
    f = _fernet()
    if f is None:
        raise SecretError("no encryption key configured (MCP_SECRET_KEY / MCP_SECRET_KEY_FILE)")
    try:
        return f.decrypt(token.encode("ascii")).decode("utf-8")
    except Exception:  # noqa: BLE001 - InvalidToken: key rotated or data damaged
        raise SecretError("stored secret cannot be decrypted with the current key")


# ── values bound to their owner (SPEC §247) ─────────────────────────────────
# Fernet has no associated data: the binding is part of the plaintext and is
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
