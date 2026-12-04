# SPDX-License-Identifier: AGPL-3.0-only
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
    assert t.startswith("eri.v1.") and crypto.is_current(t)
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
    flipped = t[:-2] + ("A" if t[-2] != "A" else "B") + t[-1]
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
