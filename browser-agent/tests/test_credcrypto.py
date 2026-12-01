# SPDX-License-Identifier: AGPL-3.0-only
"""Credential hand-off cryptography and origin rules (SPEC §232), no browser."""
import json
import os
import time

import pytest

from browser_agent import credcrypto as cc
from browser_agent import credential_refclient as ref


# ── origin ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("url,want", [
    ("https://login.example.org/a?b=c#d", "https://login.example.org"),
    ("https://Login.Example.org:443/", "https://login.example.org"),
    ("https://login.example.org:8443/x", "https://login.example.org:8443"),
    ("https://bücher.example/x", "https://xn--bcher-kva.example"),
])
def test_origin_exact_ascii(url, want):
    assert cc.origin_of(url) == want


@pytest.mark.parametrize("url", [
    "http://login.example.org/", "https://user:pw@login.example.org/", "https://login.example.org./",
    "https://203.0.113.9/", "https://localhost/", "ftp://x.example/", "https://", "javascript:alert(1)",
    "https://login.example.org:99999/", "http://127.0.0.1:8080/", "https://exa mple.org/"])
def test_origin_refuses(url):
    with pytest.raises(cc.CredError):
        cc.origin_of(url)


def test_loopback_http_only_for_the_test_literal():
    assert cc.origin_of("http://127.0.0.1:8080/x", allow_loopback_http=True) == "http://127.0.0.1:8080"
    with pytest.raises(cc.CredError):
        cc.origin_of("http://localhost:8080/x", allow_loopback_http=True)
    with pytest.raises(cc.CredError):
        cc.origin_of("http://10.0.0.1/x", allow_loopback_http=True)


def test_lookalikes_are_different_origins():
    base = cc.origin_of("https://accounts.example.org/")
    for other in ("https://accounts.example.org.evil.test/", "https://accounts-example.org/",
                  "https://accounts.example.org:444/", "https://sub.accounts.example.org/",
                  "https://accounts.examp1e.org/", "https://xn--ccounts-6ve.example.org/"):
        assert cc.origin_of(other) != base


def test_allowlist_exact_never_wildcard_never_money():
    ok, bad = cc.parse_allowlist("accounts.example.org, https://app.example.net:8443, *.example.com, "
                                 "http://insecure.example.org, mybank.example, www.paypal.com, pay.example.org, "
                                 "checkout.shop.example, 203.0.113.4")
    assert ok == ["https://accounts.example.org", "https://app.example.net:8443"]
    assert len(bad) == 7


# ── the protocol ────────────────────────────────────────────────────────────

def _pair(tmp_path, owner="alice"):
    d = str(tmp_path)
    ph = ref.Phone()
    reply = ph.pair(cc.pair_start(d, owner))
    cc.pair_finish(d, reply)
    return d, ph


def test_identity_is_created_once_and_private(tmp_path):
    a = cc.load_identity(str(tmp_path))
    b = cc.load_identity(str(tmp_path))
    assert cc.identity_public(a) == cc.identity_public(b)
    assert oct(os.stat(tmp_path / "identity.pem").st_mode & 0o777) == "0o600"
    with pytest.raises(cc.CredError):
        cc.load_identity(str(tmp_path / "other"), create=False)


def test_request_signature_and_swap(tmp_path):
    d, ph = _pair(tmp_path)
    ident = cc.load_identity(d)
    fields, blob, sig, eph = cc.new_request(ident, "https://login.example.org")
    assert fields["expires"] - time.time() <= cc.MAX_TTL_S + 1 and len(eph) == 32
    req = {"blob": cc.b64e(blob), "sig": sig}
    assert ph.inspect(req)["origin"] == "https://login.example.org"
    # the relay swaps the ephemeral key or the origin: the signature no longer matches
    for key, val in (("eph_pub", cc.b64e(os.urandom(32))), ("origin", "https://evil.example")):
        f = dict(fields)
        f[key] = val
        bad = json.dumps(f, sort_keys=True, separators=(",", ":")).encode()
        with pytest.raises(cc.CredError):
            ph.inspect({"blob": cc.b64e(bad), "sig": sig})
    # a re-serialised (same JSON, different bytes) blob does not verify either
    with pytest.raises(cc.CredError):
        ph.inspect({"blob": cc.b64e(json.dumps(fields, indent=1).encode()), "sig": sig})


def test_seal_open_round_trip_and_bindings(tmp_path):
    d, ph = _pair(tmp_path)
    ident = cc.load_identity(d)
    fields, blob, sig, eph = cc.new_request(ident, "https://login.example.org")
    env = ph.approve({"blob": cc.b64e(blob), "sig": sig}, {"username": "u-sentinel", "password": "p-sentinel"})
    sealed, esig = cc.b64d(env["sealed"]), cc.b64d(env["sig"])
    cc.verify_envelope(cc.paired_key(d, "alice", env["kid"]), blob, sealed, esig)
    buf = cc.open_sealed(blob, sealed, eph)
    assert cc.parse_plain(buf) == {"username": "u-sentinel", "password": "p-sentinel"}
    # signed for ANOTHER request: refused
    f2, blob2, sig2, eph2 = cc.new_request(ident, "https://login.example.org")
    with pytest.raises(cc.CredError):
        cc.verify_envelope(cc.paired_key(d, "alice", env["kid"]), blob2, sealed, esig)
    # the right signature but sealed under another request's info: cannot be opened
    with pytest.raises(cc.CredError):
        cc.open_sealed(blob2, sealed, eph2)
    # another device's key does not verify
    other = ref.Phone()
    with pytest.raises(cc.CredError):
        cc.verify_envelope(cc.public_der(other.key.public_key()), blob, sealed, esig)
    # tampering: one bit of the ciphertext
    t = bytearray(sealed)
    t[-1] ^= 1
    with pytest.raises(cc.CredError):
        cc.open_sealed(blob, bytes(t), eph)


def test_plaintext_shapes_are_closed():
    ok = [{"username": "a", "password": "b"}, {"username": "a"}, {"password": "b"}, {"totp": "123456"}]
    for d in ok:
        assert cc.parse_plain(bytearray(json.dumps(d).encode())) == d
    for d in ({"password": "b", "totp": "1"}, {"username": "a", "x": "y"}, {}, {"password": ""}, {"password": 5},
              {"password": "a\x00b"}, {"password": "x" * 513}, ["password"]):
        with pytest.raises(cc.CredError):
            cc.parse_plain(bytearray(json.dumps(d).encode()))
    with pytest.raises(cc.CredError):
        cc.parse_plain(bytearray(b"not json"))


def test_wipe_overwrites_in_place():
    b = bytearray(b"secret-material")
    cc.wipe(b)
    assert bytes(b) == bytes(15)


# ── pairing ─────────────────────────────────────────────────────────────────

def test_pairing_is_owner_scoped_single_use_and_expires(tmp_path):
    d, ph = _pair(tmp_path, "alice")
    assert cc.paired_key(d, "alice", ph.kid) and cc.paired_key(d, "bob", ph.kid) is None
    # the pending secret is gone: a second finish with the same reply is refused
    again = ph.pair(cc.pair_start(d, "alice"))
    cc.pair_finish(d, again)
    with pytest.raises(cc.CredError):
        cc.pair_finish(d, again)
    # expired pairing
    pay = cc.pair_start(d, "alice", now=time.time() - 400)
    with pytest.raises(cc.CredError):
        cc.pair_finish(d, ref.Phone().pair(pay))
    # a wrong MAC (a relay trying to substitute its key), and a MAC under another PSK
    pay = cc.pair_start(d, "alice")
    evil = ref.Phone("evil")
    r = evil.pair(pay)
    r["mac"] = cc.b64e(b"\0" * 32)
    with pytest.raises(cc.CredError):
        cc.pair_finish(d, r)
    assert cc.paired_key(d, "alice", evil.kid) is None
    pay2 = cc.pair_start(d, "alice")
    r2 = evil.pair(pay)                    # the OLD psk
    with pytest.raises(cc.CredError):
        cc.pair_finish(d, r2)
    assert pay2["psk"] != pay["psk"]


def test_revocation_is_immediate(tmp_path):
    d, ph = _pair(tmp_path)
    assert cc.revoke(d, ph.kid) and cc.paired_key(d, "alice", ph.kid) is None
    assert not cc.revoke(d, ph.kid)


def test_pairing_files_are_private(tmp_path):
    d, ph = _pair(tmp_path)
    assert oct(os.stat(os.path.join(d, "pairings.json")).st_mode & 0o777) == "0o600"


# ── scrubbing ───────────────────────────────────────────────────────────────

def test_variants_cover_every_rendering():
    import base64
    from urllib.parse import quote, quote_plus
    secret = 'p@ss "w/rd"+&=x'
    v = cc.variants(secret)
    for pre in ("", "a", "ab"):
        for post in ("", "z", "zz"):
            for enc in (base64.b64encode, base64.urlsafe_b64encode):
                assert any(x in enc((pre + secret + post).encode()).decode() for x in v)
    for rendering in (secret, json.dumps(secret)[1:-1], quote(secret, safe=""), quote_plus(secret)):
        assert any(x in rendering for x in v)
