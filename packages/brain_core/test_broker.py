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


# ── audit hardening: the replay table never evicts a live token; the JWKS fetch is capped ────────────────────

def test_replay_guard_keeps_live_tokens_and_fails_closed_when_full(monkeypatch):
    import time as _t
    g = ReplayGuard(size=5)
    now = _t.time()
    for i in range(5):
        g.check(f"live{i}", now + 600)
    with pytest.raises(BrokerError) as e:                     # full of live entries: refuse, do not evict
        g.check("new", now + 600)
    assert e.value.code == "broker.replay_capacity"
    for i in range(5):                                        # none of the live ones was forgotten
        with pytest.raises(BrokerError) as r:
            g.check(f"live{i}", now + 600)
        assert r.value.code == "broker.replay"


def test_replay_guard_evicts_expired_entries_whatever_the_insertion_order():
    import time as _t
    g = ReplayGuard(size=3)
    now = _t.time()
    g.check("late", now + 600)                                # inserted first, expires LAST
    g.check("soon1", now - 1)
    g.check("soon2", now - 2)
    g.check("fresh", now + 600)                               # the two expired ones make room
    assert len(g) == 2
    with pytest.raises(BrokerError):
        g.check("late", now + 600)


def test_jwks_answer_is_size_capped(monkeypatch):
    import io
    from brain_core import broker

    class R(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): return False

    seen = {}

    def fake_open(url, timeout=0):
        r = R(b"x" * (broker.MAX_JWKS_BYTES * 4))
        orig = r.read
        r.read = lambda n=-1: seen.setdefault("asked", n) and orig(n)
        return r
    monkeypatch.setattr(broker.urllib.request, "urlopen", fake_open)
    j = Jwks("http://jwks.invalid/")
    assert j.get("kid") is None                               # the oversized answer is dropped, not parsed
    assert seen["asked"] == broker.MAX_JWKS_BYTES + 1


# ── V4-M2: no fetch under the lock, single flight, negative cache, async path ────────────────────────────────

def _jwks_with_counter(monkeypatch, doc, delay=0.0):
    import io, time as _t, json as _j
    from brain_core import broker
    n = {"fetch": 0}

    class R(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake_open(url, timeout=0):
        n["fetch"] += 1
        _t.sleep(delay)
        return R(_j.dumps(doc).encode())
    monkeypatch.setattr(broker.urllib.request, "urlopen", fake_open)
    return Jwks("http://jwks.invalid/"), n


def test_unknown_kids_are_negative_cached_and_fetch_at_most_once_per_window(monkeypatch):
    j, n = _jwks_with_counter(monkeypatch, {"keys": []})
    for i in range(20):
        assert j.get(f"kid{i}") is None
    assert n["fetch"] == 1                                    # first (stale set) fetch; later misses are throttled
    assert j.get("kid0") is None and n["fetch"] == 1


def test_concurrent_callers_share_one_fetch(monkeypatch):
    import threading
    j, n = _jwks_with_counter(monkeypatch, {"keys": []}, delay=0.2)
    out = []
    ts = [threading.Thread(target=lambda: out.append(j.get("k"))) for _ in range(8)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert n["fetch"] == 1 and out == [None] * 8


def test_async_get_does_not_block_the_loop(monkeypatch):
    import asyncio, time as _t
    j, n = _jwks_with_counter(monkeypatch, {"keys": []}, delay=0.3)

    async def main():
        ticks = []

        async def ticker():
            for _ in range(10):
                ticks.append(_t.perf_counter()); await asyncio.sleep(0.02)
        await asyncio.gather(j.aget("zzz"), ticker())
        return max(b - a for a, b in zip(ticks, ticks[1:]))
    assert asyncio.run(main()) < 0.15                         # the 0.3 s fetch ran in a thread
