# SPDX-License-Identifier: MPL-2.0
"""actorsig.jsonl: the vectors of the signed actor and of the shadow digest (D2/D5 of the Rust plan).

The oracle is `brain_core.auth.actorsig`. The Rust crate `eri-actorsig` replays every line
(`rust/crates/eri-actorsig/tests/vectors.rs`) and must give the same bytes, digests, signatures and
verdicts. Every name, id, e-mail and secret here is invented.

One line is one case: `{"kind": ..., "name": ..., <inputs>, <outputs>}`.

    canonical   an actor (fields as JSON; the set-like ones in a shuffled order) -> canonical text, b64, digest header
    refusal     (status, code) -> digest header
    digest      a header value -> parsed (kind, hex) or null
    b64         bytes (hex) -> text, and the text decoded again
    b64_bad     text that must not decode
    canon_bad   a value that must be refused (a float...)
    sign        the framing inputs -> signing input (text) and signature, or the refused field
    verify      the headers a verifier got -> the verdict code and, when ok, the canonical actor text
    strip       a header name -> whether the proxy removes it
"""
from __future__ import annotations

import copy
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
for _p in (ROOT / "packages", ROOT / "shared"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from brain_core.auth import actorsig as S  # noqa: E402
from brain_core.auth.actor import Actor  # noqa: E402
from brain_core.scopes.spaces import SpaceContext  # noqa: E402

SECRET = "example-secret-example-secret-example-secret"  # 42 bytes
NOW = 1_796_083_200  # 2026-12-01T00:00:00Z


def build_actor(d: dict) -> Actor:
    """The Actor of an input dict (the JSON the Rust test turns into its own Actor)."""
    sp = d.get("space")
    space = None if sp is None else SpaceContext(
        id=sp["id"], kind=sp["kind"], scope_id=sp["scope_id"], role=sp["role"], bound=sp["bound"],
        project_filter=None if sp["project_filter"] is None else frozenset(sp["project_filter"]),
        project_slugs=None if sp["project_slugs"] is None else frozenset(sp["project_slugs"]))
    return Actor(
        user_id=d["user_id"], is_admin=d["is_admin"], via=d["via"], email=d["email"],
        scopes=list(d["scopes"]), write_scopes=None if d["write_scopes"] is None else list(d["write_scopes"]),
        space=space, deny=frozenset(d["deny"]), bound_space=d["bound_space"], bound_project=d["bound_project"],
        capabilities=None if d["capabilities"] is None else frozenset(d["capabilities"]),
        service=d["service"], read_only=d["read_only"], impersonator=d["impersonator"], imp_session=d["imp_session"])


BASE = {"user_id": "alice", "is_admin": False, "via": "oidc", "email": "alice@example.org",
        "scopes": ["alice", "family"], "write_scopes": None, "space": None, "deny": [],
        "bound_space": "", "bound_project": "", "capabilities": None, "service": False,
        "read_only": False, "impersonator": "", "imp_session": ""}
SPACE = {"id": "ws_01JEXAMPLE0000000000000000", "kind": "work", "scope_id": "w-7k2m9q4z", "role": "member",
         "bound": False, "project_filter": None, "project_slugs": None}


def edge_actors() -> list:
    def mk(**kw):
        d = copy.deepcopy(BASE)
        d.update(kw)
        return d
    sp = lambda **kw: {**SPACE, **kw}  # noqa: E731
    return [
        ("minimal", mk()),
        ("admin_token", mk(user_id="alice", is_admin=True, via="admin-token", email="", scopes=["all"],
                           deny=["w-aaaaaaaa-agents", "w-aaaaaaaa", "w-7k2m9q4z"])),
        ("read_only_service", mk(via="mcp-token", email="", scopes=["all"], service=True, read_only=True)),
        ("impersonation", mk(user_id="bob", via="impersonation", impersonator="alice", imp_session="imp-0001",
                             email="", scopes=["bob"])),
        ("space_all", mk(space=sp(), scopes=["w-7k2m9q4z", "w-7k2m9q4z-agents"], bound_space="ws_01JEXAMPLE0000000000000000")),
        ("space_selected", mk(space=sp(role="guest", project_filter=["p-2", "p-10", "p-1"],
                                       project_slugs=["zeta", "alpha", "Beta"]),
                              capabilities=["tickets.read", "docs.read", "tickets.comment"],
                              bound_project="p-1")),
        ("write_scopes_subset", mk(scopes=["alice", "bob", "family"], write_scopes=["alice"])),
        ("write_scopes_empty", mk(scopes=[], write_scopes=[])),
        ("empty_caps", mk(capabilities=[])),
        ("scope_order_kept", mk(scopes=["zed", "alice", "mid"], write_scopes=["mid", "alice"])),
        # code-point order, not UTF-16: U+FFFF sorts before U+10000 in UTF-8 and in a Python str
        ("sort_code_points", mk(deny=["\U00010000", "￿", "z", "a", "é", "Z"])),
        ("separators_and_dotted_i", mk(user_id="al\x1cice", scopes=["a\x1db", "c\x1ed", "e\x1ff", "İstanbul", "i̇"])),
        ("non_ascii_email", mk(email="élève+tést@exämple.org", scopes=["élève"])),
        ("astral_and_controls", mk(email="a\x01b\x1f\x7f  \U0001f600@example.org", user_id="u\U0001f600")),
        ("quotes_and_backslashes", mk(email='a"b\\c/d@example.org', imp_session="s\\n\"")),
        ("escapes", mk(email="line\nfeed\rcr\ttab\x08bs\x0cff\x00nul@example.org")),
    ]


def from_actors_jsonl() -> list:
    out = []
    for line in (HERE / "actors.jsonl").read_text(encoding="utf-8").splitlines():
        c = json.loads(line)
        o = c.get("out")
        if not isinstance(o, dict) or "user_id" not in o or "scopes" not in o:
            continue
        sp = o.get("space")
        d = {**BASE, **{k: o.get(k, BASE[k]) for k in ("user_id", "is_admin", "via", "email", "scopes", "write_scopes", "deny",
                                          "bound_space", "bound_project", "capabilities", "service",
                                          "impersonator", "imp_session")}}
        d["space"] = None if sp is None else {
            "id": sp["id"], "kind": sp["kind"], "scope_id": sp["id"] + "-scope", "role": sp["role"], "bound": sp["bound"],
            "project_filter": sp["projects"], "project_slugs": o.get("space_slugs")}
        out.append((f"golden:{c['name']}", d))
    return out


def shuffled(d: dict, rnd: random.Random) -> dict:
    """The same actor with its set-like lists in another order (`scopes` and `write_scopes` keep theirs)."""
    d = copy.deepcopy(d)
    for k in ("deny", "capabilities"):
        if d[k]:
            rnd.shuffle(d[k])
    if d["space"]:
        for k in ("project_filter", "project_slugs"):
            if d["space"][k]:
                rnd.shuffle(d["space"][k])
    return d


def cases() -> list:
    rnd = random.Random(20261222)
    out = []
    actors = edge_actors() + from_actors_jsonl()
    for name, d in actors:
        a = build_actor(d)
        raw = S.actor_bytes(a)
        out.append({"kind": "canonical", "name": name, "actor": shuffled(d, rnd), "canonical": raw.decode("utf-8"),
                    "b64": S.b64_encode(raw), "digest": S.digest_header(a)})

    for status, code in ((401, None), (403, None), (403, "scope_denied"), (422, "x"), (503, "store_down"), (403, "")):
        out.append({"kind": "refusal", "name": f"{status}/{code}", "status": status, "code": code,
                    "digest": S.digest_header(refusal=(status, code))})
    good = S.digest_header(build_actor(BASE))
    for v in (good, good.replace("actor:", "refusal:"), "actor:" + "0" * 64, "actor:" + "A" * 64, "actor:abc", "other:" + "0" * 64,
              "", "actor", ":" + "0" * 64, good + " ", " " + good, "actor:" + "0" * 63 + "g"):
        out.append({"kind": "digest", "name": v[:24], "value": v, "parsed": S.parse_digest(v)})

    for n in range(0, 9):
        b = bytes((i * 37 + 11) % 256 for i in range(n))
        out.append({"kind": "b64", "name": f"len{n}", "hex": b.hex(), "text": S.b64_encode(b)})
    out.append({"kind": "b64", "name": "all-bytes", "hex": bytes(range(256)).hex(), "text": S.b64_encode(bytes(range(256)))})
    for t in ("A", "AB==", "AB=", "A+B/", "AB\n", " AB", "AB CD", "é", "AAB", "QQ", "QR", "Qf"):
        out.append({"kind": "b64_bad", "name": repr(t), "text": t, "decoded": None if S.b64_decode(t) is None else S.b64_decode(t).hex()})

    for name, v in (("float", {"a": 1.5}), ("float_in_list", [1.0]), ("tuple", (1,)), ("int_key", {1: "a"}), ("bytes", b"x")):
        try:
            S.canonical_bytes(v)
            raise AssertionError(name)
        except S.SigError:
            pass
    out.append({"kind": "canon_bad", "name": "float", "json": '{"a":1.5}'})
    out.append({"kind": "canon_bad", "name": "float_in_list", "json": "[1.0]"})
    out.append({"kind": "canon_bad", "name": "exponent", "json": '{"a":1e3}'})

    abase = S.b64_encode(S.actor_bytes(build_actor(BASE)))
    sign_in = [("GET", "/v1/search", NOW, "req-0001", abase), ("POST", "/v1/search", NOW, "req-0001", abase),
               ("GET", "/a%2Fb", NOW, "req-0001", abase), ("GET", "/a/b", NOW, "req-0001", abase),
               ("GET", "/", 0, "r", abase), ("DELETE", "/v1/documents/42", 999_999_999_999, "a.b_c:d-e", abase),
               ("GET", "/v1/search", NOW, "x" * 128, abase), ("GET", "/v1/search", NOW, "req-0002", ""),
               ("GET", "/v1/search", NOW, "req-0001", S.b64_encode(b"{}"))]
    bad_in = [("get", "/v1/search", NOW, "req-0001", abase, "method"), ("GET", "v1/search", NOW, "req-0001", abase, "raw_path"),
              ("GET", "/v1/search?x=1", NOW, "req-0001", abase, "raw_path"), ("GET", "/a b", NOW, "req-0001", abase, "raw_path"),
              ("GET", "/a\nb", NOW, "req-0001", abase, "raw_path"), ("GET", "/é", NOW, "req-0001", abase, "raw_path"),
              ("GET", "/v1/search", NOW, "req\n0001", abase, "request_id"), ("GET", "/v1/search", NOW, "", abase, "request_id"),
              ("GET", "/v1/search", NOW, "x" * 129, abase, "request_id"), ("GET", "/v1/search", NOW, "req-0001", "a=b", "actor"),
              ("GET", "/v1/search", NOW, "req-0001", "a\nb", "actor")]
    for m, p, ts, rid, ab in sign_in:
        out.append({"kind": "sign", "name": f"{m} {p} {ts}", "secret": SECRET, "method": m, "raw_path": p, "ts": ts,
                    "request_id": rid, "actor_b64": ab,
                    "input": S.signing_input(m, p, ts, rid, ab).decode("ascii"), "sig": S.sign(SECRET, m, p, ts, rid, ab)})
    for m, p, ts, rid, ab, field in bad_in:
        out.append({"kind": "sign", "name": f"refused {field}", "secret": SECRET, "method": m, "raw_path": p, "ts": ts,
                    "request_id": rid, "actor_b64": ab, "error": field})
    out.append({"kind": "sign", "name": "short secret", "secret": "x" * 31, "method": "GET", "raw_path": "/", "ts": 1,
                "request_id": "r", "actor_b64": abase, "error": "secret too short"})
    out.append({"kind": "sign", "name": "secret of 32 bytes", "secret": "k" * 32, "method": "GET", "raw_path": "/", "ts": 1,
                "request_id": "r", "actor_b64": abase, "input": S.signing_input("GET", "/", 1, "r", abase).decode("ascii"),
                "sig": S.sign("k" * 32, "GET", "/", 1, "r", abase)})
    out.append({"kind": "sign", "name": "secret of 32 bytes, non ASCII", "secret": "é" * 16, "method": "GET", "raw_path": "/", "ts": 1,
                "request_id": "r", "actor_b64": abase, "input": S.signing_input("GET", "/", 1, "r", abase).decode("ascii"),
                "sig": S.sign("é" * 16, "GET", "/", 1, "r", abase)})

    # verify: one valid request, then every way to break it
    def v(name, secret=SECRET, method="GET", path="/v1/search", rid="req-0001", ab=abase, ts_text=None, sig=None, now=NOW, ts=NOW):
        ts_text = str(ts) if ts_text is None else ts_text
        if sig is None:
            try:
                sig = S.sign(SECRET, method, path, int(ts_text), rid, ab)
            except (S.SigError, ValueError):
                sig = "v1=" + "0" * 64
        code, raw = S.verify(secret, method, path, rid, ab, ts_text, sig, now)
        out.append({"kind": "verify", "name": name, "secret": secret, "method": method, "raw_path": path, "request_id": rid,
                    "actor_b64": ab, "ts": ts_text, "sig": sig, "now": now, "code": code,
                    "actor": None if raw is None else raw.decode("utf-8")})
    v("valid")
    v("valid 30 s early", ts=NOW + 30)
    v("valid 30 s late", ts=NOW - 30)
    v("31 s early", ts=NOW + 31)
    v("31 s late", ts=NOW - 31)
    v("epoch", ts=0, now=0)
    v("empty secret", secret="")
    v("short secret", secret="s" * 31)
    v("other secret", secret="example-other-secret-example-other-secret")
    v("other method", method="POST", sig=S.sign(SECRET, "GET", "/v1/search", NOW, "req-0001", abase))
    v("other path", path="/v1/other", sig=S.sign(SECRET, "GET", "/v1/search", NOW, "req-0001", abase))
    v("other request id", rid="req-0002", sig=S.sign(SECRET, "GET", "/v1/search", NOW, "req-0001", abase))
    v("other actor", ab=S.b64_encode(S.actor_bytes(build_actor({**BASE, "is_admin": True}))),
      sig=S.sign(SECRET, "GET", "/v1/search", NOW, "req-0001", abase))
    v("other ts", ts_text=str(NOW + 1), sig=S.sign(SECRET, "GET", "/v1/search", NOW, "req-0001", abase))
    good_sig = S.sign(SECRET, "GET", "/v1/search", NOW, "req-0001", abase)
    v("upper case hex", sig=good_sig.upper().replace("V1=", "v1="))
    v("no version", sig=good_sig[3:])
    v("v2", sig="v2=" + good_sig[3:])
    v("short sig", sig=good_sig[:-2])
    v("empty sig", sig="")
    for t in ("", "-1", "+5", " 5", "5 ", "007", "1.5", "1e3", "١٢", "9" * 13):
        v(f"ts {t!r}", ts_text=t, sig=good_sig)
    # a SIGNED actor that is not the canonical bytes of an object
    def signed(raw: bytes):
        ab = S.b64_encode(raw)
        return ab, S.sign(SECRET, "GET", "/v1/search", NOW, "req-0001", ab)
    for name, raw in (("key order", b'{"b":1,"a":2}'), ("spaces", b'{"a": 1}'), ("array", b"[]"), ("scalar", b"1"),
                      ("float", b'{"a":1.0}'), ("not json", b"\xff\xfe"), ("empty", b""), ("duplicate key", b'{"a":1,"a":2}'),
                      ("escaped slash", b'{"a":"\\/"}'), ("ascii escape of text", b'{"a":"\\u00e9"}'), ("trailing", b'{"a":1}x'),
                      ("object ok", b'{"a":1}'),
                      ("int max", b'{"a":18446744073709551615}'), ("int min", b'{"a":-9223372036854775808}'),
                      ("int over max", b'{"a":18446744073709551616}'), ("int under min", b'{"a":-9223372036854775809}'),
                      ("keys by code point", '{"a":1,"\u00e9":2,"\uffff":3,"\U00010000":4}'.encode()),
                      ("keys by utf-16", '{"a":1,"\u00e9":2,"\U00010000":4,"\uffff":3}'.encode())):
        ab, sg = signed(raw)
        v(f"signed {name}", ab=ab, sig=sg)
    for depth in (15, 16, 17, 40):
        ab, sg = signed(('{"a":' * depth + "1" + "}" * depth).encode())
        v(f"signed depth {depth}", ab=ab, sig=sg)
    ab = abase + "="
    v("padded actor", ab=ab, sig=S.sign(SECRET, "GET", "/v1/search", NOW, "req-0001", abase))
    v("bad method", method="get", sig=good_sig)
    v("bad path", path="/v1/search?x", sig=good_sig)
    v("bad request id", rid="a b", sig=good_sig)

    for n in ("X-ERI-Actor", "x-eri-actor-digest", "X-ERI-Actor-Sig", "X-ERI-ACTOR-TS", "X-ERI-Peer", "X-Request-Id",
              "Authorization", "X-ERI-Actors", "x-eri-act", ""):
        out.append({"kind": "strip", "name": n, "header": n, "strip": S.must_strip(n)})
    return out


def render() -> str:
    return "".join(json.dumps(c, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n" for c in cases())


if __name__ == "__main__":
    body = render()
    p = HERE / "actorsig.jsonl"
    if "--check" in sys.argv:
        sys.exit(0 if p.exists() and p.read_text(encoding="utf-8") == body else 1)
    p.write_text(body, encoding="utf-8")
    print(f"wrote {p} ({body.count(chr(10))} cases)")
