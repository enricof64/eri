# SPDX-License-Identifier: MPL-2.0
"""Encryption at rest for the mail store: the key-file pattern of the Finance raw ledger (SPEC §941.3.4, §925.1).

`MAIL_STORE_KEY_FILE` is a host file (one line of base64, at least 32 bytes, mode 0600, part of the backup set).
It never holds data: it WRAPS a random 256-bit data key per mailbox (AES-256-GCM), and the wrapped keys live in the
store (`keys.json`). Without the file the store refuses to start: there is no plaintext fallback. Deleting a
mailbox's wrapped key (crypto-shredding) makes what it protected unreadable.

Stated limits (the same as Finance's): the neutral columns are not encrypted, and the FTS vocabulary is in clear
(a search index over ciphertext cannot work); `search_index=off` removes it.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
import secrets
import stat
from dataclasses import dataclass
from typing import Mapping, Optional

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

KEY_FILE_ENV = "MAIL_STORE_KEY_FILE"
FORMAT_V1 = b"\x01"


class StoreUnavailable(Exception):
    """The store cannot be used. `code` is stable (`mail.store_*`); the text never holds a key, a path outside the
    variable name, a row or a message. `live` keeps working while the store is down."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class MasterKey:
    wrap_key: bytes
    key_id: str            # public fingerprint of the key file: tells «wrong file» from «corrupt data»


def _decode(raw: str) -> bytes:
    raw = raw.strip()
    try:
        return base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    except (ValueError, binascii.Error):
        return b""


def load_master(env: Optional[Mapping[str, str]] = None) -> MasterKey:
    env = os.environ if env is None else env
    path = (env.get(KEY_FILE_ENV) or "").strip()
    if not path:
        raise StoreUnavailable("mail.store_key_missing", f"the mail store needs {KEY_FILE_ENV} (a key file kept in "
                               "the backup set): it is not set, so nothing is stored (live mailboxes keep working)")
    try:
        mode = os.stat(path).st_mode
        with open(path, encoding="utf-8") as fh:
            lines = [ln.strip() for ln in fh.read().splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    except OSError:
        raise StoreUnavailable("mail.store_key_missing", f"the file named by {KEY_FILE_ENV} cannot be read: the mail "
                               "store is stopped (live mailboxes keep working)") from None
    if mode & stat.S_IRWXO:
        raise StoreUnavailable("mail.store_key_invalid", f"the file named by {KEY_FILE_ENV} is readable by everybody: "
                               "make it mode 0600; the mail store is stopped until then")
    key = _decode(lines[0]) if lines else b""
    if len(key) < 32:
        raise StoreUnavailable("mail.store_key_invalid", f"the file named by {KEY_FILE_ENV} does not hold 32 random "
                               "bytes in base64 (create one with `head -c 32 /dev/urandom | base64`)")
    wrap = HKDF(algorithm=hashes.SHA256(), length=32, salt=b"eri-mail-store/v1", info=b"wrap").derive(key)
    kid = hashlib.sha256(b"eri-mail-store/kid|" + wrap).hexdigest()[:16]
    return MasterKey(wrap, kid)


def opaque_name(salt: bytes, kind: str, value: str) -> str:
    """A directory name that names nobody: HMAC of the id under the store's own random salt (no address, no name in
    a path). The salt is NOT derived from the key file, so a wrong key file still finds the store and says so, rather
    than silently starting an empty one next to it."""
    return hmac.new(salt, f"name|{kind}|{value}".encode(), hashlib.sha256).hexdigest()[:32]


def store_salt(base: str) -> bytes:
    """The store's salt (`<base>/store.salt`, mode 0600), created on first use."""
    path = os.path.join(base, "store.salt")
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
        if len(raw) >= 16:
            return raw
    except OSError:
        pass
    raw = secrets.token_bytes(32)
    tmp = f"{path}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(raw)
    os.replace(tmp, path)
    return raw


def _aad(*parts: str) -> bytes:
    return b"eri-mail-store/v1\x1f" + "\x1f".join(parts).encode("utf-8")


def new_data_key(master: MasterKey, mailbox: str) -> "tuple[bytes, bytes]":
    """(wrapped, plain) data key for a mailbox seen for the first time."""
    data, nonce = secrets.token_bytes(32), secrets.token_bytes(12)
    return FORMAT_V1 + nonce + AESGCM(master.wrap_key).encrypt(nonce, data, _aad("wrap", mailbox)), data


def unwrap(master: MasterKey, mailbox: str, wrapped: bytes) -> bytes:
    try:
        return AESGCM(master.wrap_key).decrypt(wrapped[1:13], wrapped[13:], _aad("wrap", mailbox))
    except (InvalidTag, ValueError):
        raise StoreUnavailable("mail.store_key_invalid", "the stored data key cannot be opened with this key file "
                               "(it is not the file that protected this store)") from None


def seal(data_key: bytes, mailbox: str, row: str, plaintext: bytes) -> bytes:
    """AES-256-GCM, associated data = mailbox id + row id: a value copied to another row or mailbox does not open."""
    nonce = secrets.token_bytes(12)
    return FORMAT_V1 + nonce + AESGCM(data_key).encrypt(nonce, plaintext, _aad("row", mailbox, row))


def open_sealed(data_key: bytes, mailbox: str, row: str, blob: bytes) -> bytes:
    try:
        return AESGCM(data_key).decrypt(blob[1:13], blob[13:], _aad("row", mailbox, row))
    except (InvalidTag, ValueError):
        raise StoreUnavailable("mail.store_row_unreadable", "a stored row cannot be decrypted") from None


def mac(data_key: bytes, value: str) -> str:
    """Keyed hash for neutral columns (sender hash, match key): not reversible and not guessable without the key."""
    return hmac.new(data_key, value.strip().lower().encode(), hashlib.sha256).hexdigest()[:24]
