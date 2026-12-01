# SPDX-License-Identifier: AGPL-3.0-only
"""brain_core.broker.verify: what a tool server accepts from the broker."""

import base64
import hashlib
import json
import sys
import time
from pathlib import Path

import pytest

_PACKAGES = Path(__file__).resolve().parents[1]
if str(_PACKAGES) not in sys.path:
    sys.path.insert(0, str(_PACKAGES))

ed = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.ed25519")
from cryptography.hazmat.primitives import serialization  # noqa: E402

from brain_core.broker import BrokerError, Jwks, ReplayGuard, decode_bundle, verify  # noqa: E402

AUD = "http://agent:8000"


def b64(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


class Signer:
    def __init__(self, kid="k1"):
        self.priv = ed.Ed25519PrivateKey.generate()
        self.kid = kid
        pub = self.priv.public_key().public_bytes(serialization.Encoding.Raw,
                                                  serialization.PublicFormat.Raw)
        self.jwks = {"keys": [{"kty": "OKP", "crv": "Ed25519", "x": b64(pub), "kid": kid,
                               "alg": "EdDSA", "use": "sig"}]}

    def token(self, head=None, **claims):
        h = {"alg": "EdDSA", "typ": "sb-broker+jwt", "kid": self.kid, **(head or {})}
        seg = b64(json.dumps(h).encode()) + "." + b64(json.dumps(claims).encode())
        return seg + "." + b64(self.priv.sign(seg.encode()))


def bundle(d):
    return b64(json.dumps(d).encode())


def claims(**kw):
    now = int(time.time())
    out = {"iss": "second-brain", "sub": "bob", "aud": AUD, "iat": now, "exp": now + 120,
           "jti": "j1", "conns": []}
    out.update(kw)
    return out


def headers(s, bundle_value="", **kw):
    c = claims(**kw)
    if bundle_value:
        c.setdefault("cred", b64(hashlib.sha256(bundle_value.encode()).digest()))
    h = {"X-Brain-Identity": s.token(**c), "X-Brain-User": c["sub"]}
    if bundle_value:
        h["X-Brain-Connectors"] = bundle_value
    return h


def test_happy_path_with_credentials():
    s = Signer()
    bv = bundle({"email": {"instances": {"personale": {"address": "c@x.it", "password": "p"}}},
                 "mealie": {"token": "t"}})
    c = verify(headers(s, bv, conns=["email", "mealie"]), audience=AUD + "/", keys=s.jwks)
    assert c.user == "bob"
    assert c.instances("email")["personale"]["password"] == "p"
    assert c.connector("mealie") == {"token": "t"}
    assert c.connector("email") == {} and c.instances("mealie") == {}


def test_identity_only():
    s = Signer()
    c = verify(headers(s), audience=AUD, keys=s.jwks)
    assert c.user == "bob" and c.connectors == {}


@pytest.mark.parametrize("mutate,code", [
    (lambda s, h: h.pop("X-Brain-Identity"), "broker.missing"),
    (lambda s, h: h.update({"X-Brain-Identity": "a.b"}), "broker.malformed"),
    (lambda s, h: h.update({"X-Brain-Identity": Signer().token(**claims())}), "broker.signature"),
    (lambda s, h: h.update({"X-Brain-Identity": s.token(head={"kid": "zz"}, **claims())}), "broker.kid"),
    (lambda s, h: h.update({"X-Brain-Identity": s.token(head={"alg": "none"}, **claims())}), "broker.alg"),
    (lambda s, h: h.update({"X-Brain-Identity": s.token(**claims(aud="http://other:1"))}), "broker.audience"),
    (lambda s, h: h.update({"X-Brain-Identity": s.token(**claims(iss="x"))}), "broker.issuer"),
    (lambda s, h: h.update({"X-Brain-Identity": s.token(**claims(exp=int(time.time()) - 100))}),
     "broker.expired"),
    (lambda s, h: h.update({"X-Brain-Identity": s.token(**claims(exp=int(time.time()) + 5000))}),
     "broker.lifetime"),
    (lambda s, h: h.update({"X-Brain-User": "alice"}), "broker.user_mismatch"),
    # credentials added by somebody else than the signer
    (lambda s, h: h.update({"X-Brain-Connectors": bundle({"email": {"instances": {}}})}),
     "broker.cred_mismatch"),
])
def test_rejections(mutate, code):
    s = Signer()
    h = headers(s)
    mutate(s, h)
    with pytest.raises(BrokerError) as e:
        verify(h, audience=AUD, keys=s.jwks)
    assert e.value.code == code


def test_swapped_credentials_or_unsigned_connector_rejected():
    s = Signer()
    bv = bundle({"email": {"instances": {}}})
    h = headers(s, bv, conns=["email"])
    h["X-Brain-Connectors"] = bundle({"email": {"instances": {"x": {"password": "evil"}}}})
    with pytest.raises(BrokerError) as e:
        verify(h, audience=AUD, keys=s.jwks)
    assert e.value.code == "broker.cred_mismatch"
    h = headers(s, bv, conns=[])             # signed, but outside the signed list
    with pytest.raises(BrokerError):
        verify(h, audience=AUD, keys=s.jwks)


def test_replay_guard():
    s = Signer()
    g = ReplayGuard()
    h = headers(s)
    verify(h, audience=AUD, keys=s.jwks, replay=g)
    with pytest.raises(BrokerError) as e:
        verify(h, audience=AUD, keys=s.jwks, replay=g)
    assert e.value.code == "broker.replay"


def test_jwks_object_and_bundle_decode():
    s = Signer()
    assert Jwks(s.jwks).get("k1") is not None and Jwks(s.jwks).get("nope") is None
    assert decode_bundle("") == {}
    with pytest.raises(BrokerError):
        decode_bundle("!!!")
