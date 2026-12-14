# SPDX-License-Identifier: MPL-2.0
"""ERI Finance raw ledger (SPEC §925, phase R2): the payload cryptography, the redaction and `account_ref`.

Why this exists. The payload is the bank's original object: counterparty names, account numbers, free text. It is
encrypted with AES-256-GCM under a per-person data key; the data key is wrapped by a host key file
(`FINANCE_RAW_KEY_FILE`), created by the operator, kept in the backup set, never in the repository, the database, a log
or an image. Without the file the raw ledger is UNAVAILABLE (`RawLedgerUnavailable`, raised lazily when something
tries to use it) and nothing else is: no plaintext fallback, and no other part of ERI or of Finance depends on it.
Losing the file makes the payloads unreadable; the neutral columns, the dedup and `account_ref` keep working,
because none of them is derived from the key (the salt of `account_ref` lives in the database).

Pure library: no network, no database. The key file is read only when something needs it, never when the flag is off.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import sys
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

KEY_FILE_ENV = "FINANCE_RAW_KEY_FILE"
ENABLED_ENV = "FINANCE_RAW_ENABLED"
FORMAT_V1 = b"\x01"
_TRUE = ("1", "true", "yes", "on")


class RawLedgerUnavailable(Exception):
    """The raw ledger cannot be used (flag on, key file missing or unusable, store down). It stops the raw ledger and the
    native Finance module that needs it, and nothing else. `code` is stable; `str(e)` says what to do and never contains
    a key, a path outside the variable name, a row or a payload."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def raw_enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    """Needs the native mode too: the ledger is the native mode's own store."""
    env = os.environ if env is None else env
    return ((env.get("FINANCE_RAW_ENABLED") or "").strip().lower() in _TRUE
            and (env.get("FINANCE_NATIVE_ENABLED") or "").strip().lower() in _TRUE)


# -- the key file -------------------------------------------------------------------------------------------------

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
    """Read `FINANCE_RAW_KEY_FILE`: one line, the base64 of at least 32 random bytes (`#` comments allowed)."""
    env = os.environ if env is None else env
    path = (env.get("FINANCE_RAW_KEY_FILE") or "").strip()
    if not path:
        raise RawLedgerUnavailable("raw_key_missing", f"the raw ledger needs {KEY_FILE_ENV} (a key file kept in the backup "
                                   "set): it is not set, so nothing is read or stored there")
    try:
        mode = os.stat(path).st_mode
        with open(path, encoding="utf-8") as fh:
            lines = [ln.strip() for ln in fh.read().splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    except OSError:
        raise RawLedgerUnavailable("raw_key_missing", f"the file named by {KEY_FILE_ENV} cannot be read: the raw ledger "
                                   "is stopped (everything else keeps working)") from None
    if mode & stat.S_IRWXO:
        raise RawLedgerUnavailable("raw_key_invalid", f"the file named by {KEY_FILE_ENV} is readable by everybody: "
                                   "make it mode 0600; the raw ledger is stopped until then")
    key = _decode(lines[0]) if lines else b""
    if len(key) < 32:
        raise RawLedgerUnavailable("raw_key_invalid", f"the file named by {KEY_FILE_ENV} does not hold 32 random bytes "
                                   "in base64 (create one with `python -m finance_agent.native.rawcrypto genkey`)")
    wrap = HKDF(algorithm=hashes.SHA256(), length=32, salt=b"eri-finance-raw/v1", info=b"wrap").derive(key)
    kid = hashlib.sha256(b"eri-finance-raw/kid|" + wrap).hexdigest()[:16]
    return MasterKey(wrap, kid)


def genkey(path: str) -> None:
    """Create a key file, mode 0600, refusing to overwrite one: overwriting would orphan every stored payload."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write("# ERI Finance raw ledger key. Keep it in the backup set: without it the payloads cannot be read.\n")
        fh.write(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode() + "\n")


# -- keys and payloads --------------------------------------------------------------------------------------------

def new_person_keys(master: MasterKey, person: str) -> Tuple[bytes, bytes, bytes]:
    """(wrapped data key, plain data key, salt of account_ref) for a person seen for the first time."""
    data, salt = secrets.token_bytes(32), secrets.token_bytes(16)
    nonce = secrets.token_bytes(12)
    wrapped = FORMAT_V1 + nonce + AESGCM(master.wrap_key).encrypt(nonce, data, _aad("wrap", person))
    return wrapped, data, salt


def unwrap(master: MasterKey, person: str, wrapped: bytes, stored_key_id: str) -> bytes:
    if stored_key_id != master.key_id:
        raise RawLedgerUnavailable("raw_key_invalid", f"the file named by {KEY_FILE_ENV} is not the one that protected this "
                                   "ledger: the payloads stay unreadable until the original file is restored")
    try:
        return AESGCM(master.wrap_key).decrypt(wrapped[1:13], wrapped[13:], _aad("wrap", person))
    except (InvalidTag, ValueError):
        raise RawLedgerUnavailable("raw_key_invalid", "the stored data key cannot be opened with this key file") from None


def _aad(*parts: str) -> bytes:
    return b"eri-finance-raw/v1\x1f" + "\x1f".join(parts).encode("utf-8")


def canonical_json(obj: Any) -> bytes:
    """The one serialisation that is hashed: sorted keys, no spaces, UTF-8. Same object, same bytes, whatever the order
    the provider used."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def payload_sha256(payload: Any) -> str:
    """Over the canonical PLAINTEXT (after redaction). A hash of the ciphertext would differ at every encryption (random
    nonce) and the `UNIQUE` of `raw_source` could never recognise a sighting it already has."""
    return hashlib.sha256(canonical_json(payload)).hexdigest()


def encrypt_payload(data_key: bytes, payload: Any, *, person: str, account_ref: str, provider: str, txn_id: str,
                    status: str, sha: str) -> bytes:
    """AES-256-GCM, a fresh nonce each time. The associated data names the sighting: a ciphertext moved to another
    person, account, provider, id, status or payload does not open."""
    nonce = secrets.token_bytes(12)
    aad = _aad("payload", person, account_ref, provider, txn_id, status, sha)
    return FORMAT_V1 + nonce + AESGCM(data_key).encrypt(nonce, canonical_json(payload), aad)


def decrypt_payload(data_key: bytes, blob: bytes, *, person: str, account_ref: str, provider: str, txn_id: str,
                    status: str, sha: str) -> Any:
    aad = _aad("payload", person, account_ref, provider, txn_id, status, sha)
    try:
        return json.loads(AESGCM(data_key).decrypt(blob[1:13], blob[13:], aad))
    except (InvalidTag, ValueError):
        raise RawLedgerUnavailable("raw_payload_unreadable", "a payload cannot be opened (wrong key or altered data)") from None


# -- account_ref and redaction ------------------------------------------------------------------------------------

def normalise_number(number: str) -> str:
    return re.sub(r"[\s-]+", "", number or "").upper()


def account_ref(salt: bytes, full_number: str) -> str:
    """Stable identity of an account across re-links and providers: a salted hash of the FULL account number, computed
    before redaction. Only the hash is kept. The salt is per person and stored in the database, not in the key file."""
    n = normalise_number(full_number)
    if not n:
        raise ValueError("an account number is needed")
    return "ar1_" + hmac.new(salt, n.encode("utf-8"), hashlib.sha256).hexdigest()[:32]


def redact_own_numbers(payload: Any, own_numbers: Iterable[str]) -> Tuple[Any, List[str]]:
    """Cut the person's OWN full account numbers inside a payload to their last four characters. Returns the payload
    (a copy) and the JSON paths that changed (`payload_redacted`). Counterparty identifiers are left alone: rules
    need them. The only transformation a payload ever undergoes, and a visible one."""
    numbers = sorted({normalise_number(n) for n in own_numbers if len(normalise_number(n)) >= 8}, key=len, reverse=True)
    if not numbers:
        return payload, []
    pats = [(re.compile(r"[\s-]?".join(re.escape(c) for c in n), re.IGNORECASE), n[-4:]) for n in numbers]
    paths: List[str] = []

    def walk(node: Any, path: str) -> Any:
        if isinstance(node, str):
            out = node
            for rx, last4 in pats:
                out = rx.sub(last4, out)
            if out != node:
                paths.append(path)
            return out
        if isinstance(node, dict):
            return {k: walk(v, f"{path}.{k}") for k, v in node.items()}
        if isinstance(node, list):
            return [walk(v, f"{path}[{i}]") for i, v in enumerate(node)]
        return node

    return walk(payload, "$"), paths


# -- CLI ----------------------------------------------------------------------------------------------------------

def _main(argv: List[str]) -> int:  # pragma: no cover - thin
    if len(argv) == 3 and argv[0] == "genkey" and argv[1] == "--out":
        try:
            genkey(argv[2])
        except FileExistsError:
            print("refusing to overwrite an existing key file", file=sys.stderr)
            return 1
        print("key file written (mode 0600): put it in the backup set")
        return 0
    print("usage: python -m finance_agent.native.rawcrypto genkey --out PATH", file=sys.stderr)
    return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(_main(sys.argv[1:]))
