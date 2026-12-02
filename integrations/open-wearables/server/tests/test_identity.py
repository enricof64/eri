# SPDX-License-Identifier: AGPL-3.0-only
"""Signed broker identity (SPEC §32): when HEALTH_BROKER_JWKS is set, the
person and the credentials come only from a verified token."""
import base64
import hashlib
import json
import time
import uuid

import pytest

from conftest import ALICE, bundle, OW_URL

from health_agent import app as appmod


def test_unsigned_identity_refused_without_jwks(client, monkeypatch):
    # Without HEALTH_BROKER_JWKS set, unsigned headers should be refused (503)
    # unless HEALTH_ALLOW_UNSIGNED_IDENTITY is explicitly enabled (for local development).
    monkeypatch.delenv("HEALTH_BROKER_JWKS", raising=False)
    monkeypatch.delenv("HEALTH_ALLOW_UNSIGNED_IDENTITY", raising=False)
    appmod.reset_caches()

    # Without the opt-in, should refuse with 503
    assert client.get("/esami", headers=ALICE).status_code == 503

    # With the opt-in enabled, should NOT refuse
    monkeypatch.setenv("HEALTH_ALLOW_UNSIGNED_IDENTITY", "1")
    appmod.reset_caches()
    assert client.get("/esami", headers=ALICE).status_code != 503


def test_signed_broker_identity(client, monkeypatch):
    crypto = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.ed25519")
    from cryptography.hazmat.primitives import serialization
    priv = crypto.Ed25519PrivateKey.generate()
    pub = priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    b64 = lambda b: base64.urlsafe_b64encode(b).decode().rstrip("=")  # noqa: E731
    monkeypatch.setenv("HEALTH_BROKER_JWKS", json.dumps(
        {"keys": [{"kty": "OKP", "crv": "Ed25519", "x": b64(pub), "kid": "k1"}]}))
    monkeypatch.setenv("HEALTH_BROKER_AUDIENCE", "http://health-agent:8000")
    appmod.reset_caches()
    bnd = ALICE["X-Brain-Connectors"]

    def token(sub="alice", aud="http://health-agent:8000", cred=None):
        now = int(time.time())
        claims = {"iss": "second-brain", "sub": sub, "aud": aud, "iat": now, "exp": now + 120,
                  "jti": uuid.uuid4().hex, "conns": ["wearables"],
                  "cred": cred or b64(hashlib.sha256(bnd.encode()).digest())}
        head = {"alg": "EdDSA", "typ": "sb-broker+jwt", "kid": "k1"}
        seg = b64(json.dumps(head).encode()) + "." + b64(json.dumps(claims).encode())
        return seg + "." + b64(priv.sign(seg.encode()))

    ok = dict(ALICE, **{"X-Brain-Identity": token()})
    assert client.get("/salute/stato", headers=ok).status_code == 200
    assert client.get("/esami").status_code == 401                          # unsigned: refused
    assert client.get("/esami", headers=dict(ALICE, **{"X-Brain-Identity": token(aud="http://x:1")})
                      ).status_code == 401
    spoof = dict(ALICE, **{"X-Brain-Identity": token(), "X-Brain-User": "bob"})
    assert client.get("/esami", headers=spoof).status_code == 401
    swapped = dict(ok, **{"X-Brain-Connectors": bundle({"wearables": {"url": OW_URL, "token": "tok-bob",
                                                                       "user_id": "ow-bob"}})})
    assert client.get("/salute/stato", headers=swapped).status_code == 401
    appmod.reset_caches()


def test_identity_token_is_good_for_one_request(client, monkeypatch):
    """V3-H2: the broker's `jti` is one-time. A captured X-Brain-Identity (it
    travels in clear on the Docker network) cannot be replayed within its TTL."""
    crypto = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.ed25519")
    from cryptography.hazmat.primitives import serialization
    priv = crypto.Ed25519PrivateKey.generate()
    pub = priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    b64 = lambda b: base64.urlsafe_b64encode(b).decode().rstrip("=")  # noqa: E731
    monkeypatch.setenv("HEALTH_BROKER_JWKS", json.dumps(
        {"keys": [{"kty": "OKP", "crv": "Ed25519", "x": b64(pub), "kid": "k1"}]}))
    monkeypatch.setenv("HEALTH_BROKER_AUDIENCE", "http://health-agent:8000")
    appmod.reset_caches()
    bnd = ALICE["X-Brain-Connectors"]

    def token():
        now = int(time.time())
        claims = {"iss": "second-brain", "sub": "alice", "aud": "http://health-agent:8000", "iat": now,
                  "exp": now + 120, "jti": uuid.uuid4().hex, "conns": ["wearables"],
                  "cred": b64(hashlib.sha256(bnd.encode()).digest())}
        head = {"alg": "EdDSA", "typ": "sb-broker+jwt", "kid": "k1"}
        seg = b64(json.dumps(head).encode()) + "." + b64(json.dumps(claims).encode())
        return seg + "." + b64(priv.sign(seg.encode()))

    h = dict(ALICE, **{"X-Brain-Identity": token()})
    assert client.get("/salute/stato", headers=h).status_code == 200
    r = client.get("/salute/stato", headers=h)                    # the same token again
    assert r.status_code == 401 and "replay" in r.json()["detail"]
    # a fresh token (what brain-assist mints per call) is accepted, several in a row
    for _ in range(3):
        assert client.get("/salute/stato", headers=dict(ALICE, **{"X-Brain-Identity": token()})).status_code == 200
    appmod.reset_caches()
