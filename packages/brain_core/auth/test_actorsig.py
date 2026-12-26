# SPDX-License-Identifier: MPL-2.0
"""The signed actor and the shadow digest (`brain_core.auth.actorsig`), and its vectors.

`gen.py --check` proves `shared/authz-golden/actorsig.jsonl` is what the code writes today; the named
tests below do not read the expectation from that file, so a regenerated but wrong vector still fails.
"""
from __future__ import annotations

import dataclasses
import hashlib
import hmac
import json
import sys
from pathlib import Path

import pytest

from brain_core.auth import actorsig as S
from brain_core.auth.actor import Actor
from brain_core.scopes.spaces import SpaceContext

GOLDEN = Path(__file__).resolve().parents[3] / "shared" / "authz-golden"
sys.path.insert(0, str(GOLDEN))
import actorsig_gen as G  # noqa: E402

SECRET = "example-secret-example-secret-example-secret"
NOW = 1_796_083_200
B64 = S.b64_encode(S.actor_bytes(Actor(user_id="alice", scopes=["alice"])))


def test_the_committed_vectors_are_what_the_code_writes():
    assert (GOLDEN / "actorsig.jsonl").read_text(encoding="utf-8") == G.render()


def test_every_actor_field_is_in_the_canonical_form():
    """A field added to Actor that the canonical form forgets would be invisible to the shadow."""
    got = set(S.actor_fields(Actor(user_id="a")))
    assert got == {f.name for f in dataclasses.fields(Actor)}
    space = SpaceContext(id="s", kind="work", scope_id="w", role="member")
    assert set(S.actor_fields(Actor(user_id="a", space=space))["space"]) == {f.name for f in dataclasses.fields(SpaceContext)}


def test_the_minimal_actor_has_this_exact_text():
    a = Actor(user_id="alice", scopes=["alice", "family"])
    assert S.actor_bytes(a).decode() == (
        '{"bound_project":"","bound_space":"","capabilities":null,"deny":[],"email":"","imp_session":"",'
        '"impersonator":"","is_admin":false,"read_only":false,"scopes":["alice","family"],"service":false,'
        '"space":null,"user_id":"alice","via":"","write_scopes":null}')


def test_set_order_does_not_matter_but_scope_order_does():
    a = Actor(user_id="a", scopes=["x", "y"], deny=frozenset({"q", "p"}), capabilities=frozenset({"b", "a"}))
    b = dataclasses.replace(a, deny=frozenset({"p", "q"}))
    assert S.actor_bytes(a) == S.actor_bytes(b)
    assert S.actor_bytes(a) != S.actor_bytes(dataclasses.replace(a, scopes=["y", "x"]))
    assert b'"deny":["p","q"]' in S.actor_bytes(a) and b'"capabilities":["a","b"]' in S.actor_bytes(a)


def test_no_capabilities_is_not_empty_capabilities():
    a = Actor(user_id="a")
    assert S.actor_bytes(a) != S.actor_bytes(dataclasses.replace(a, capabilities=frozenset()))
    assert S.actor_bytes(a) != S.actor_bytes(dataclasses.replace(a, write_scopes=[]))


@pytest.mark.parametrize("field,value", [("is_admin", True), ("service", True), ("read_only", True), ("via", "lan"),
                                         ("impersonator", "bob"), ("imp_session", "i"), ("bound_space", "s"),
                                         ("bound_project", "p"), ("email", "a@example.org"), ("user_id", "bob")])
def test_every_field_changes_the_digest(field, value):
    a = Actor(user_id="alice")
    assert S.digest_header(a) != S.digest_header(dataclasses.replace(a, **{field: value}))


def test_a_float_is_refused_and_text_keeps_its_characters():
    with pytest.raises(S.SigError):
        S.canonical_bytes({"a": 1.5})
    assert S.canonical_bytes({"a": "\u00e9\U0001f600\u2028"}) == '{"a":"\u00e9\U0001f600\u2028"}'.encode()
    assert S.canonical_bytes({"a": "\x1f\x7f"}) == b'{"a":"\\u001f\x7f"}'


def test_integers_are_limited_to_what_both_languages_hold():
    for ok_ in (-(2 ** 63), 2 ** 64 - 1, 0, True):
        S.canonical_bytes({"a": ok_})
    for bad in (-(2 ** 63) - 1, 2 ** 64):
        with pytest.raises(S.SigError):
            S.canonical_bytes({"a": bad})


def test_digest_states_are_three_and_distinct():
    a = Actor(user_id="alice")
    assert S.digest_header() is None
    d, r = S.digest_header(a), S.digest_header(refusal=(403, None))
    assert d.startswith("actor:") and r.startswith("refusal:") and d != r
    assert S.digest_header(refusal=(403, None)) != S.digest_header(refusal=(403, "scope_denied"))
    assert S.parse_digest(d) == ("actor", d[6:]) and S.parse_digest("actor:xyz") is None
    assert d[6:] == hashlib.sha256(S.actor_bytes(a)).hexdigest()


def test_the_whole_actor_header_family_is_stripped():
    assert all(S.must_strip(n) for n in ("X-ERI-Actor", "x-eri-actor-digest", "X-ERI-Actor-Sig", "X-ERI-ACTOR-TS"))
    assert not any(S.must_strip(n) for n in ("X-ERI-Peer", "X-Request-Id", "Authorization", ""))


def test_the_signature_is_the_documented_hmac():
    """Recomputed here with the standard library from the documented framing, not with `sign`."""
    text = "\n".join(["eri-actor-v1", "GET", "/v1/search", str(NOW), "req-0001", B64])
    want = "v1=" + hmac.new(SECRET.encode(), text.encode(), hashlib.sha256).hexdigest()
    assert S.sign(SECRET, "GET", "/v1/search", NOW, "req-0001", B64) == want


def ok(**kw):
    a = dict(secret=SECRET, method="GET", raw_path="/v1/search", request_id="req-0001", actor_b64=B64, ts=NOW, now=NOW)
    a.update(kw)
    sig = a.pop("sig", None) or S.sign(a["secret"] if len(a["secret"].encode()) >= 32 else SECRET, a["method"], a["raw_path"],
                                       int(a["ts"]), a["request_id"], a["actor_b64"])
    return S.verify(a["secret"], a["method"], a["raw_path"], a["request_id"], a["actor_b64"], str(a["ts"]), sig, a["now"])


def test_verify_accepts_the_window_and_nothing_beyond():
    assert ok()[0] == S.OK
    assert ok(ts=NOW + 30)[0] == S.OK and ok(ts=NOW - 30)[0] == S.OK
    assert ok(ts=NOW + 31)[0] == S.EXPIRED and ok(ts=NOW - 31)[0] == S.EXPIRED


def test_verify_returns_the_canonical_bytes_it_checked():
    code, raw = ok()
    assert code == S.OK and raw == S.b64_decode(B64)


def test_empty_secret_is_off_and_a_short_one_is_refused():
    assert ok(secret="")[0] == S.DISABLED
    assert ok(secret="s" * 31)[0] == S.SECRET_TOO_SHORT
    with pytest.raises(S.SigError):
        S.sign("s" * 31, "GET", "/", 1, "r", B64)


@pytest.mark.parametrize("change", [dict(method="POST"), dict(raw_path="/v1/other"), dict(request_id="req-0002"),
                                    dict(ts=NOW + 1), dict(actor_b64=S.b64_encode(b'{"is_admin":true}'))])
def test_any_signed_part_that_changes_breaks_the_signature(change):
    sig = S.sign(SECRET, "GET", "/v1/search", NOW, "req-0001", B64)
    assert ok(sig=sig, **change)[0] == S.BAD_SIGNATURE


def test_a_decoded_path_is_not_the_raw_path():
    assert S.sign(SECRET, "GET", "/a%2Fb", NOW, "r", B64) != S.sign(SECRET, "GET", "/a/b", NOW, "r", B64)


def test_framing_characters_are_refused_not_escaped():
    for path in ("/a\nb", "/a b", "/a?b=1", "a", "/\u00e9"):
        with pytest.raises(S.SigError):
            S.signing_input("GET", path, NOW, "r", B64)
    for rid in ("a\nb", "", "x" * 129, "a b"):
        with pytest.raises(S.SigError):
            S.signing_input("GET", "/", NOW, rid, B64)


@pytest.mark.parametrize("raw", [b'{"b":1,"a":2}', b'{"a": 1}', b"[]", b"1", b'{"a":1.0}', b"\xff", b"", b'{"a":1,"a":2}'])
def test_a_signed_actor_that_is_not_canonical_is_refused(raw):
    ab = S.b64_encode(raw)
    assert ok(actor_b64=ab, sig=S.sign(SECRET, "GET", "/v1/search", NOW, "req-0001", ab))[0] == S.BAD_ACTOR


@pytest.mark.parametrize("ts", ["", "-1", "+5", " 5", "007", "1.5", "1e3", "\u0661", "9" * 13])
def test_a_timestamp_has_one_spelling(ts):
    sig = S.sign(SECRET, "GET", "/v1/search", NOW, "req-0001", B64)
    assert S.verify(SECRET, "GET", "/v1/search", "req-0001", B64, ts, sig, NOW)[0] == S.MALFORMED


def test_base64url_is_strict():
    for bad in ("A", "AB==", "A+B/", "AB\n", " AB", "AAB", "QR"):
        assert S.b64_decode(bad) is None, bad
    assert S.b64_decode("") == b""
    assert S.b64_decode(S.b64_encode(bytes(range(256)))) == bytes(range(256))
    assert "=" not in S.b64_encode(b"a")


def test_headers_for_gives_the_four_headers_and_they_verify():
    h = S.headers_for(SECRET, "GET", "/v1/search", "req-0009", Actor(user_id="alice", email="\u00e9@example.org"), NOW)
    assert set(h) == {S.H_ACTOR, S.H_TS, S.H_SIG, S.H_REQUEST_ID}
    assert all(v.isascii() for v in h.values())
    code, raw = S.verify(SECRET, "GET", "/v1/search", h[S.H_REQUEST_ID], h[S.H_ACTOR], h[S.H_TS], h[S.H_SIG], NOW)
    assert code == S.OK and json.loads(raw)["email"] == "\u00e9@example.org"
