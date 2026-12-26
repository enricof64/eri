# SPDX-License-Identifier: MPL-2.0
import hashlib
import logging

import pytest

from brain_core import connector_crypto as cc
from brain_core.auth import second_factor as sf

RFC = b"12345678901234567890"
RFC256 = b"12345678901234567890123456789012"
RFC512 = b"1234567890123456789012345678901234567890123456789012345678901234"
VECTORS = [(59, "94287082", "46119246", "90693936"), (1111111109, "07081804", "68084774", "25091201"),
           (1111111111, "14050471", "67062674", "99943326"), (1234567890, "89005924", "91819424", "93441116"),
           (2000000000, "69279037", "90698825", "38618901"), (20000000000, "65353130", "77737706", "47863826")]


@pytest.mark.parametrize("t,s1,s256,s512", VECTORS)
def test_rfc6238_vectors(t, s1, s256, s512):
    assert sf.totp(RFC, t, 8) == s1
    assert sf.totp(RFC256, t, 8, hashlib.sha256) == s256
    assert sf.totp(RFC512, t, 8, hashlib.sha512) == s512


def test_rfc4226_hotp_vectors():
    assert [sf.hotp(RFC, i) for i in range(3)] == ["755224", "287082", "359152"]


def test_drift_window_and_replay():
    now = 1_700_000_000
    code = sf.totp(RFC, now)
    c = sf.counter_at(now)
    assert sf.check_totp(RFC, code, now) == c
    assert sf.check_totp(RFC, code, now + 30) == c            # one step late
    assert sf.check_totp(RFC, code, now - 30) == c            # one step early
    assert sf.check_totp(RFC, code, now + 90) is None         # outside the window
    assert sf.check_totp(RFC, code, now, last_counter=c) is None   # replay
    nxt = sf.totp(RFC, now + 30)
    assert sf.check_totp(RFC, nxt, now, last_counter=c) == c + 1
    for bad in ("", "12345", "abcdef", "1234567", None):
        assert sf.check_totp(RFC, bad, now) is None


def test_otpauth_uri_shape():
    u = sf.otpauth_uri(RFC, "alice@example.com")
    assert u.startswith("otpauth://totp/ERI%3Aalice%40example.com?secret=GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ&")
    assert "period=30" in u and "digits=6" in u


def test_recovery_codes_single_use():
    codes, hashes = sf.new_recovery_codes()
    assert len(codes) == 10 and len(set(codes)) == 10 and codes[0][5] == "-"
    rest = sf.use_recovery_code(codes[3].lower(), hashes)       # case and dash are forgiven
    assert rest is not None and len(rest) == 9
    assert sf.use_recovery_code(codes[3], rest) is None          # gone
    assert sf.use_recovery_code("AAAAA-AAAAA", hashes) is None
    assert all(codes[i].replace("-", "") not in h for i, h in enumerate(hashes))


def test_lockout_backoff():
    fails, until, t = [], 0.0, 1000.0
    for i in range(4):
        fails, until = sf.register_failure(fails, t + i)
        assert until == 0.0
    fails, until = sf.register_failure(fails, t + 4)             # 5th
    assert until == t + 4 + 1
    fails, until = sf.register_failure(fails, t + 6)             # 6th
    assert until == t + 6 + 2
    assert sf.lock_state(fails, t + 6, until)[0] is True
    assert sf.lock_state(fails, until + 1, until)[0] is False
    # old failures are forgotten
    f2, u2 = sf.register_failure(fails, t + 5000)
    assert len(f2) == 1 and u2 == 0.0
    # cap
    f3 = [t + 7000 + i for i in range(40)]
    assert sf.register_failure(f3, t + 7041)[1] - (t + 7041) == 3600


def _ring():
    return cc.parse_keyring(cc.new_key_line("k1"))


def state_for(secret, ring, user="alice"):
    codes, hashes = sf.new_recovery_codes()
    return {"confirmed": True, "totp_secret_sealed": sf.seal_secret(secret, user, ring), "last_counter": -1,
            "recovery_hashes": hashes, "failures": [], "locked_until": 0.0}, codes


def test_sealed_roundtrip_and_binding():
    ring = _ring()
    tok = sf.seal_secret(RFC, "alice", ring)
    assert b"GEZDGNBV" not in tok.encode() and sf.unseal_secret(tok, "alice", ring) == RFC
    with pytest.raises(cc.ConnectorCryptoError):
        sf.unseal_secret(tok, "bob", ring)                        # moved to another user
    with pytest.raises(cc.ConnectorCryptoError):
        sf.seal_secret(RFC, "alice", None)                        # fail closed, never clear


def test_verify_flow_replay_recovery_lockout():
    ring = _ring()
    st, codes = state_for(RFC, ring)
    now = 1_700_000_000.0
    ok, st, why = sf.verify(st, sf.totp(RFC, now), now, ring, "alice")
    assert ok and why == "ok"
    ok, st2, why = sf.verify(st, sf.totp(RFC, now), now, ring, "alice")      # replay
    assert not ok and why == "bad_code"
    ok, st, why = sf.verify(st, codes[0], now, ring, "alice")                # recovery
    assert ok and len(st["recovery_hashes"]) == 9
    ok, st, why = sf.verify(st, codes[0], now, ring, "alice")                # used
    assert not ok
    for i in range(6):
        ok, st, why = sf.verify(st, "000000", now + i, ring, "alice")
    assert st["locked_until"] > now + 5
    t = st["locked_until"] - 0.5
    ok, st, why = sf.verify(st, sf.totp(RFC, t), t, ring, "alice")
    assert not ok and why == "locked"                                         # even a right code waits
    ok, st, why = sf.verify(st, sf.totp(RFC, now + 400), now + 400, ring, "alice")
    assert ok


def test_not_enrolled_and_unconfirmed():
    assert sf.verify({}, "123456", 1.0, None, "a")[2] == "not_enrolled"
    assert sf.verify({"confirmed": False, "totp_secret_sealed": "x"}, "1", 1.0, None, "a")[2] == "not_enrolled"


def test_idp_factor():
    now = 1_700_000_000
    assert sf.idp_factor({}, now) == "unknown"                    # a missing claim is not a pass
    assert sf.idp_factor({"amr": ["pwd"]}, now) == "unknown"
    assert sf.idp_factor({"amr": ["pwd", "hwk"]}, now) == "strong"
    assert sf.idp_factor({"amr": "mfa"}, now) == "strong"
    assert sf.idp_factor({"acr": "urn:x:mfa"}, now, trusted_acr=["urn:x:mfa"]) == "strong"
    assert sf.idp_factor({"amr": ["mfa"], "auth_time": now - 10}, now, max_age_s=300) == "strong"
    assert sf.idp_factor({"amr": ["mfa"], "auth_time": now - 900}, now, max_age_s=300) == "unknown"
    assert sf.idp_factor({"amr": ["mfa"]}, now, max_age_s=300) == "unknown"


def test_policy_requires():
    assert not sf.policy_requires("off", True)
    assert sf.policy_requires("admins", True) and not sf.policy_requires("admins", False)
    assert sf.policy_requires("all", False)


def test_nothing_logged(caplog):
    caplog.set_level(logging.DEBUG)
    ring = _ring()
    st, codes = state_for(RFC, ring)
    sf.verify(st, "000000", 1.0, ring, "alice")
    assert caplog.text == ""
