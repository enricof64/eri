# SPDX-License-Identifier: MPL-2.0
"""Sealing of secrets at rest: AES-256-GCM envelope, legacy Fernet still readable."""
import base64
import hashlib

import pytest
from cryptography.fernet import Fernet

from assist.mcp_client import crypto


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.delenv("MCP_SECRET_KEY_FILE", raising=False)
    monkeypatch.setenv("MCP_SECRET_KEY", Fernet.generate_key().decode())


def test_new_values_use_the_versioned_aes256gcm_envelope():
    t = crypto.encrypt("s3cret")
    assert t.startswith("eri.v2.") and crypto.is_current(t)
    assert crypto.decrypt(t) == "s3cret"
    assert crypto.encrypt("s3cret") != t                      # fresh nonce every time


def test_legacy_fernet_tokens_are_still_read(monkeypatch):
    k = Fernet.generate_key().decode()
    monkeypatch.setenv("MCP_SECRET_KEY", k)
    old = Fernet(k.encode()).encrypt(b"old-value").decode()
    assert old.startswith("gAAAA") and not crypto.is_current(old)
    assert crypto.decrypt(old) == "old-value"


def test_passphrase_key_reads_legacy_and_new(monkeypatch):
    phrase = "p" * 40
    monkeypatch.setenv("MCP_SECRET_KEY", phrase)
    old = Fernet(base64.urlsafe_b64encode(hashlib.sha256(phrase.encode()).digest())).encrypt(b"x").decode()
    assert crypto.decrypt(old) == "x"
    assert crypto.decrypt(crypto.encrypt("y")) == "y"


def test_tampered_or_wrong_key_is_refused(monkeypatch):
    t = crypto.encrypt("v")
    i = len(t) - 12                                   # inside the ciphertext, never in base64 padding bits
    flipped = t[:i] + ("A" if t[i] != "A" else "B") + t[i + 1:]
    with pytest.raises(crypto.SecretError):
        crypto.decrypt(flipped)
    monkeypatch.setenv("MCP_SECRET_KEY", Fernet.generate_key().decode())
    with pytest.raises(crypto.SecretError):
        crypto.decrypt(t)


def test_bound_values_still_refuse_another_record():
    t = crypto.encrypt_bound("v", "a|b")
    assert crypto.decrypt_bound(t, "a|b") == "v"
    with pytest.raises(crypto.SecretError):
        crypto.decrypt_bound(t, "other")


def test_short_passphrase_and_no_key(monkeypatch):
    monkeypatch.setenv("MCP_SECRET_KEY", "short")
    assert not crypto.available()
    monkeypatch.delenv("MCP_SECRET_KEY")
    with pytest.raises(crypto.SecretError):
        crypto.encrypt("v")


# ── eri.v2: context + key id (audit 2026-12-04, N6) ──────────────────────────

def _v1(plain: str) -> str:
    """A value as the previous release sealed it (eri.v1, constant AAD)."""
    import os
    a = crypto._aesgcm(crypto._key_material(), crypto._INFO_V1)
    nonce = os.urandom(12)
    return crypto.PREFIX_V1 + base64.urlsafe_b64encode(nonce + a.encrypt(nonce, plain.encode(), crypto._AAD_V1)).decode()


def test_eri_v1_values_are_still_read_and_not_current():
    t = _v1("old")
    assert not crypto.is_current(t) and crypto.decrypt(t) == "old"
    assert crypto.decrypt(t, "ignored-context") == "old"       # v1 had no context


def test_context_binds_the_ciphertext():
    t = crypto.encrypt("tok", "mcp-server|abc|auth")
    assert crypto.decrypt(t, "mcp-server|abc|auth") == "tok"
    with pytest.raises(crypto.SecretError):                     # copied into another row
        crypto.decrypt(t, "mcp-server|other|auth")
    with pytest.raises(crypto.SecretError):                     # or sealed without one
        crypto.decrypt(t)


def test_key_id_is_in_the_envelope_and_rotation_keeps_old_values(monkeypatch):
    old_key = Fernet.generate_key().decode()
    monkeypatch.setenv("MCP_SECRET_KEY", old_key)
    sealed = crypto.encrypt("v", "ctx")
    legacy_fernet = Fernet(old_key.encode()).encrypt(b"f").decode()
    old_kid = sealed.split(".")[2]
    assert len(old_kid) == 8
    new_key = Fernet.generate_key().decode()
    monkeypatch.setenv("MCP_SECRET_KEY", new_key)
    with pytest.raises(crypto.SecretError):                     # not in the ring yet
        crypto.decrypt(sealed, "ctx")
    monkeypatch.setenv("MCP_SECRET_KEY_PREVIOUS", old_key)
    assert crypto.decrypt(sealed, "ctx") == "v"
    assert crypto.decrypt(legacy_fernet) == "f"
    fresh = crypto.encrypt("w", "ctx")
    assert fresh.split(".")[2] != old_kid                       # new values use the current key


def test_bound_values_are_v2_and_old_bound_values_still_open():
    t = crypto.encrypt_bound("v", "a|b")
    assert t.startswith("eri.v2.")
    import json
    old = _v1(json.dumps({"a": "a|b", "v": "v"}, separators=(",", ":")))
    assert crypto.decrypt_bound(old, "a|b") == "v"
    with pytest.raises(crypto.SecretError):
        crypto.decrypt_bound(old, "x")


def test_hex_string_key_keeps_its_old_derivation(monkeypatch):
    """A key made with `openssl rand -hex 32` was always hashed with SHA-256: values sealed that way must still open."""
    hexkey = "ab" * 32
    monkeypatch.setenv("MCP_SECRET_KEY", hexkey)
    old = Fernet(base64.urlsafe_b64encode(hashlib.sha256(hexkey.encode()).digest())).encrypt(b"kept").decode()
    assert crypto.decrypt(old) == "kept"
    assert crypto.decrypt(_v1("kept-v1")) == "kept-v1"
    assert crypto.decrypt(crypto.encrypt("v", "c"), "c") == "v"


def test_old_bound_value_with_non_ascii_binding_is_refused_not_a_type_error():
    import json
    old = _v1(json.dumps({"a": "caf\u00e9|b", "v": "v"}, separators=(",", ":")))
    with pytest.raises(crypto.SecretError):
        crypto.decrypt_bound(old, "a|b")
