# SPDX-License-Identifier: AGPL-3.0-only
"""V3-C1: ERI Chef verifies the broker's signed identity like finance/health do.

`X-Brain-User` and `X-Connector-Token` alone prove nothing (anyone on the
Docker network can send them). Synthetic people: alice and bob."""
import base64
import hashlib
import json
import time
import uuid

import pytest

ed = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.ed25519")
from cryptography.hazmat.primitives import serialization  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

AUD = "http://chef-agent:8000"


def b64(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


class Signer:
    def __init__(self, kid="k1"):
        self.priv = ed.Ed25519PrivateKey.generate()
        self.kid = kid
        pub = self.priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.jwks = {"keys": [{"kty": "OKP", "crv": "Ed25519", "x": b64(pub), "kid": kid,
                               "alg": "EdDSA", "use": "sig"}]}

    def headers(self, user="alice", aud=AUD, connectors=None, token="tok", exp_in=120, jti=None):
        now = int(time.time())
        claims = {"iss": "second-brain", "sub": user, "aud": aud, "iat": now, "exp": now + exp_in,
                  "jti": jti or uuid.uuid4().hex, "conns": sorted(connectors or [])}
        h = {"X-Brain-User": user}
        if connectors:
            bundle = b64(json.dumps(connectors).encode())
            claims["cred"] = b64(hashlib.sha256(bundle.encode()).digest())
            h["X-Brain-Connectors"] = bundle
        head = {"alg": "EdDSA", "typ": "sb-broker+jwt", "kid": self.kid}
        seg = b64(json.dumps(head).encode()) + "." + b64(json.dumps(claims).encode())
        h["X-Brain-Identity"] = seg + "." + b64(self.priv.sign(seg.encode()))
        if token:
            h["X-Connector-Token"] = token
        return h


@pytest.fixture
def signer():
    return Signer()


@pytest.fixture
def signed(client, signer, monkeypatch):
    """The same app, now fail-closed: JWKS set, the unsigned escape hatch off."""
    from chef_agent import identity
    monkeypatch.delenv("CHEF_ALLOW_UNSIGNED_IDENTITY", raising=False)
    monkeypatch.setenv("CHEF_BROKER_JWKS", json.dumps(signer.jwks))
    monkeypatch.setenv("CHEF_BROKER_AUDIENCE", AUD)
    identity.reset()
    client.headers.clear()
    return client


def test_fail_closed_without_jwks(client, monkeypatch):
    from chef_agent import identity
    monkeypatch.delenv("CHEF_ALLOW_UNSIGNED_IDENTITY", raising=False)
    monkeypatch.delenv("CHEF_BROKER_JWKS", raising=False)
    identity.reset()
    for method, path in (("get", "/cucina/cottura/tabella"), ("get", "/ricette"), ("post", "/ricette/video")):
        r = client.request(method.upper(), path, headers={"X-Brain-User": "alice", "X-Connector-Token": "tok"},
                           json={"url": "https://youtu.be/x"} if method == "post" else None)
        assert r.status_code == 503, (path, r.status_code)
        assert "CHEF_BROKER_JWKS" in r.json()["detail"]
    assert client.get("/health").status_code == 200          # liveness stays open


def test_unsigned_user_header_is_refused_when_jwks_is_set(signed, fake):
    for path in ("/cucina/cottura/tabella", "/ricette"):
        r = signed.get(path, headers={"X-Brain-User": "alice", "X-Connector-Token": "tok"})
        assert r.status_code == 401, (path, r.status_code)
    assert fake.calls == []


def test_forged_user_header_cannot_override_the_signed_one(signed, signer):
    h = signer.headers("alice")
    h["X-Brain-User"] = "bob"                       # swapped after signing
    assert signed.get("/cucina/cottura/tabella", headers=h).status_code == 401


def test_signed_identity_works_and_user_is_the_verified_one(signed, signer, fake):
    r = signed.get("/ricette", headers=signer.headers("alice"))
    assert r.status_code == 200
    assert fake.calls                               # Mealie reached with the legacy token header


def test_wrong_audience_and_expired_are_refused(signed, signer):
    assert signed.get("/cucina/cottura/tabella", headers=signer.headers(aud="http://other:8000")).status_code == 401
    assert signed.get("/cucina/cottura/tabella", headers=signer.headers(exp_in=-300)).status_code == 401


def test_identity_token_is_good_for_one_request(signed, signer):
    h = signer.headers("alice")
    assert signed.get("/cucina/cottura/tabella", headers=h).status_code == 200
    r = signed.get("/cucina/cottura/tabella", headers=h)
    assert r.status_code == 401 and "replay" in r.json()["detail"]


def test_one_request_verifies_once_even_with_several_dependencies(signed, signer):
    # /ricette uses auth + caller + mealie: must not trip the replay guard on itself
    assert signed.get("/ricette", headers=signer.headers("alice")).status_code == 200


def test_mealie_token_from_the_signed_bundle_wins_over_the_header(signed, signer, fake, made):
    h = signer.headers("bob", connectors={"mealie": {"token": "tok-bob"}}, token="tok")   # header says alice's
    r = signed.get("/ricette", headers=h)
    assert r.status_code == 200
    assert made[-1][2]._client.headers["authorization"] == "Bearer tok-bob"


def test_no_token_anywhere_is_still_refused(signed, signer):
    r = signed.get("/ricette", headers=signer.headers("alice", token=""))
    assert r.status_code == 401 and "Moduli collegati" in r.json()["detail"]


def test_service_key_still_required_when_set(signed, signer, monkeypatch):
    monkeypatch.setenv("CHEF_API_KEY", "k" * 20)
    assert signed.get("/cucina/cottura/tabella", headers=signer.headers("alice")).status_code == 401
    h = dict(signer.headers("alice"), Authorization="Bearer " + "k" * 20)
    assert signed.get("/cucina/cottura/tabella", headers=h).status_code == 200


def test_video_endpoint_needs_a_verified_person(signed, signer):
    # the owner's yt-dlp cookies and STT/vision budget: never for a header-only caller
    r = signed.post("/ricette/video", json={"url": "https://www.youtube.com/watch?v=x"},
                    headers={"X-Brain-User": "alice"})
    assert r.status_code == 401
