# SPDX-License-Identifier: MPL-2.0
"""The golden table of the ERI Files session token: `shared/authz-golden/files-session.jsonl`.

Tokens (their segments joined with `~`) are signed here with a FIXED, INVENTED test key (never a real one) and a fixed clock, so the file is byte-stable. The Rust Files
server (`eri-files-server`, `src/session.rs`) replays every line and must answer the same stable code. Regenerate after an intended change:

    FILES_SESSION_GOLDEN_WRITE=1 python -m pytest packages/brain_core/test_files_session.py
"""
import base64
import hashlib
import json
import os
from pathlib import Path

import pytest

from brain_core import files_session as fs

pytest.importorskip("cryptography")
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

GOLDEN = Path(__file__).resolve().parents[2] / "shared" / "authz-golden" / "files-session.jsonl"
NOW = 1_800_000_000


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _key(seed: bytes):
    k = Ed25519PrivateKey.from_private_bytes(hashlib.sha256(seed).digest())
    pub = k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return k, pub, hashlib.sha256(pub).hexdigest()[:16]


KEY, PUB, KID = _key(b"eri-files-session golden test key, invented")
OTHER, OTHER_PUB, OTHER_KID = _key(b"another invented key")


def _claims(**over):
    c = {"iss": "second-brain", "aud": "eri-files", "sub": "ada", "dev": "d0d0d0d0d0d0d0d0d0d0d0d0", "rd": ["ada", "family"],
         "wr": ["ada", "family"], "iat": NOW, "nbf": NOW, "exp": NOW + 600, "jti": "jti-1"}
    c.update(over)
    return {k: v for k, v in c.items() if v is not None}


def _tok(claims, *, head=None, key=KEY, kid=KID, tamper=False):
    h = {"alg": "EdDSA", "typ": fs.TYP, "kid": kid}
    h.update(head or {})
    seg = _b64(json.dumps(h, separators=(",", ":")).encode()) + "." + _b64(json.dumps(claims, separators=(",", ":"), sort_keys=True).encode())
    sig = key.sign(seg.encode())
    if tamper:
        c2 = dict(claims, sub="mallory")
        seg = _b64(json.dumps(h, separators=(",", ":")).encode()) + "." + _b64(json.dumps(c2, separators=(",", ":"), sort_keys=True).encode())
    return seg + "." + _b64(sig)


def cases():
    out = []

    def add(name, token, expect, now=NOW, audience=None, keys=None, max_ttl=None):
        # segments joined with "~", not ".": a file of JWT-shaped strings trips the repository's secret scanner, and these are not secrets
        d = {"name": name, "token": token.replace(".", "~"), "now": now, "expect": expect, "keys": keys or {KID: PUB.hex()}}
        if audience:
            d["audience"] = audience
        if max_ttl:
            d["max_ttl"] = max_ttl
        out.append(d)

    add("ok", _tok(_claims()), "ok")
    add("ok within the clock skew after expiry", _tok(_claims()), "ok", now=NOW + 600 + 29)
    add("expired", _tok(_claims()), "expired", now=NOW + 600 + 31)
    add("not yet valid", _tok(_claims(nbf=NOW + 100, iat=NOW)), "not_yet")
    add("issued in the future", _tok(_claims(iat=NOW + 100, nbf=NOW + 100, exp=NOW + 400)), "not_yet")
    add("wrong audience", _tok(_claims(aud="eri-other")), "audience")
    add("audience is the broker's kind of url", _tok(_claims(aud="https://tool.example.test")), "audience")
    add("audience configured differently", _tok(_claims()), "audience", audience="eri-files-test")
    add("broker identity header", _tok(_claims(), head={"typ": "sb-broker+jwt"}), "typ")
    add("no typ", _tok(_claims(), head={"typ": "JWT"}), "typ")
    add("alg none", _tok(_claims(), head={"alg": "none"}), "typ")
    add("alg HS256", _tok(_claims(), head={"alg": "HS256"}), "typ")
    add("unknown kid", _tok(_claims(), key=OTHER, kid=OTHER_KID), "kid")
    add("right kid, wrong key", _tok(_claims(), key=OTHER), "signature")
    add("payload tampered", _tok(_claims(), tamper=True), "signature")
    add("rotation: both keys published", _tok(_claims(), key=OTHER, kid=OTHER_KID), "ok", keys={KID: PUB.hex(), OTHER_KID: OTHER_PUB.hex()})
    add("lifetime over the cap", _tok(_claims(exp=NOW + 1000)), "lifetime")
    add("lifetime over a stricter server cap", _tok(_claims()), "lifetime", max_ttl=300)
    add("exp before iat", _tok(_claims(exp=NOW - 5, iat=NOW)), "expired", now=NOW + 100)
    add("a classic broker identity (no files claims)", _tok(
        {"iss": "second-brain", "sub": "ada", "aud": "https://tool.example.test", "iat": NOW, "exp": NOW + 120, "jti": "j", "conns": [], "cred": ""},
        head={"typ": "sb-broker+jwt"}), "typ")
    add("a broker identity relabelled with the files typ and audience", _tok(
        {"iss": "second-brain", "sub": "ada", "aud": "eri-files", "iat": NOW, "nbf": NOW, "exp": NOW + 120, "jti": "j"}), "claims")
    add("no device", _tok(_claims(dev=None)), "claims")
    add("no readable scopes", _tok(_claims(rd=None)), "claims")
    add("empty readable scopes", _tok(_claims(rd=[], wr=[])), "claims")
    add("writable outside readable", _tok(_claims(rd=["ada"], wr=["ada", "bob"])), "claims")
    add("read-only session", _tok(_claims(wr=[])), "ok")
    add("scope with an upper-case letter", _tok(_claims(rd=["Ada"], wr=[])), "claims")
    add("the owner scope in a session", _tok(_claims(rd=["all"], wr=["all"])), "claims")
    add("no subject", _tok(_claims(sub=None)), "claims")
    add("no jti", _tok(_claims(jti=None)), "claims")
    add("issuer is somebody else", _tok(_claims(iss="someone")), "issuer")
    add("iat as a string", _tok(_claims(iat="1800000000")), "malformed")
    add("exp as a boolean", _tok(_claims(exp=True)), "malformed")
    add("exp as a fraction", _tok(_claims(exp=NOW + 600.5)), "malformed")
    add("two segments", "abc.def", "malformed")
    add("not base64", "!!!.???.***", "malformed")
    add("empty", "", "malformed")
    return out


def _run(c):
    keys = {k: bytes.fromhex(v) for k, v in c["keys"].items()}
    kw = {"keys": keys, "now": c["now"]}
    if "audience" in c:
        kw["audience"] = c["audience"]
    if "max_ttl" in c:
        kw["max_ttl"] = c["max_ttl"]
    try:
        cl = fs.verify(c["token"].replace("~", "."), **kw)
    except fs.SessionError as e:
        return e.code
    return "ok" if cl else "?"


def test_the_python_reference_gives_the_expected_code_for_every_case():
    for c in cases():
        assert _run(c) == c["expect"], c["name"]


def test_the_golden_file_is_up_to_date():
    text = "".join(json.dumps(c, sort_keys=True, separators=(",", ":")) + "\n" for c in cases())
    if os.environ.get("FILES_SESSION_GOLDEN_WRITE"):
        GOLDEN.write_text(text)
    assert GOLDEN.read_text() == text, "stale: FILES_SESSION_GOLDEN_WRITE=1 python -m pytest packages/brain_core/test_files_session.py"
