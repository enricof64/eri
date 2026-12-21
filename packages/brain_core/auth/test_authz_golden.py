# SPDX-License-Identifier: MPL-2.0
"""The §7.1 matrix of the data-plane plan (shared/authz-golden/), replayed against the CURRENT code.

Two jobs, kept apart on purpose:

* `test_replay`  every committed case is run again through brain_core.auth / shared/rest_auth and must give the
  committed answer. `gen.py --check` proves the files are what the code writes today; this proves the files
  were not edited by hand and that nothing depends on state left by another test.
* the named tests below pin, by hand and in plain words, the answers that matter most (the ones a Rust
  `eri-authz` must not get wrong). They do not read the expected value from the file, so a regenerated but
  wrong vector still fails here.

SOLO parity: nothing in this file changes behaviour. Where two layers (or two services) give different
verdicts for the same input, the test pins BOTH and says so in a `DIVERGENCE` comment (by design, or left to D1).
The incoherences found by the first version of this matrix were fixed in the `fix/authz-coherence` PR.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

GOLDEN = Path(__file__).resolve().parents[3] / "shared" / "authz-golden"
sys.path.insert(0, str(GOLDEN))
import authz_harness as H  # noqa: E402

WORLD = H.load_world(GOLDEN)
CASES = H.load_cases(GOLDEN)
BY_NAME = {(f, c["group"], c["name"]): c for f, cs in CASES.items() for c in cs}

#: A file may lose a case only by a deliberate edit here: the floor stops a quiet shrink of the matrix.
FLOORS = {"credentials.jsonl": 300, "impersonation.jsonl": 240, "members.jsonl": 200, "frontdoor.jsonl": 280}
GROUPS = {
    "credentials.jsonl": {"proxy", "from_env", "lan", "limits", "actor_rules", "capabilities"},
    "impersonation.jsonl": {"check", "gate", "sensitive", "service_kind", "session", "session_own_routes",
                            "session_credentials"},
    "members.jsonl": {"oidc_member", "person_token_member", "bound_token", "service_selects_space", "spaces_off",
                      "member_rules"},
    "frontdoor.jsonl": {"token", "public", "capture_only", "read_only_token", "flood"},
}


def _params():
    for f, cases in CASES.items():
        for i, c in enumerate(cases):
            yield pytest.param(c, id=f"{f.split('.')[0]}:{i}:{c['group']}:{c['name']}"[:120])


@pytest.mark.parametrize("case", list(_params()))
def test_replay(case):
    got = H.run_case(WORLD, case)
    want = {k: case[k] for k in ("out", "error") if k in case}
    assert got == want


def test_matrix_not_shrunk():
    for f, cases in CASES.items():
        assert len(cases) >= FLOORS[f], f
        assert {c["group"] for c in cases} == GROUPS[f], f
    assert len({(f, c["group"], c["name"]) for f, cs in CASES.items() for c in cs}) == sum(map(len, CASES.values()))


def _run(f, group, name):
    return H.run_case(WORLD, BY_NAME[(f, group, name)])


def _actor(f, group, name):
    r = _run(f, group, name)
    assert "out" in r, r
    return r["out"]


def _deny(f, group, name, status, code=None):
    assert _run(f, group, name) == {"error": {"status": status, "code": code}}


# ── the proxy secret ───────────────────────────────────────────────────────────

def test_proxy_secret_gates_the_identity_header():
    a = _actor("credentials.jsonl", "proxy", "secret_ok")
    assert (a["user_id"], a["via"], a["is_admin"], a["email"]) == ("bob", "oidc", False, "bob@example.org")
    assert _actor("credentials.jsonl", "proxy", "secret_ok_admin")["is_admin"] is True
    # padded secret and upper-case address are accepted (both are trimmed / lowered)
    assert _actor("credentials.jsonl", "proxy", "secret_ok_padded")["user_id"] == "bob"
    assert _actor("credentials.jsonl", "proxy", "secret_ok_upper_email")["user_id"] == "bob"
    for n in ("secret_missing", "secret_wrong", "secret_empty", "secret_ok_unknown_email", "secret_ok_deactivated",
              "secret_ok_group_email_none", "secret_missing_service_bearer"):
        _deny("credentials.jsonl", "proxy", n, 403)


def test_unsigned_identity_only_when_allowed_and_never_a_silent_fallthrough():
    assert _actor("credentials.jsonl", "proxy", "unsigned_ok")["via"] == "oidc"
    _deny("credentials.jsonl", "proxy", "unsigned_refused", 403)
    # a refused identity must NOT fall through to the service token that came with it
    _deny("credentials.jsonl", "proxy", "unsigned_refused_with_service", 403)
    _deny("credentials.jsonl", "proxy", "secret_missing_service_bearer", 403)
    # no e-mail header: the secret is not even looked at
    assert _actor("credentials.jsonl", "proxy", "secret_on_no_email_wrong_secret")["via"] == "service-token"
    assert _actor("credentials.jsonl", "proxy", "unsigned_refused_no_email")["via"] == "service-token"


def test_identity_beats_every_token_and_an_untrusted_header_is_refused_not_ignored():
    assert _actor("credentials.jsonl", "proxy", "oidc_over_admin_token")["via"] == "oidc"
    assert _actor("credentials.jsonl", "proxy", "oidc_over_admin_token")["is_admin"] is False
    assert _actor("credentials.jsonl", "proxy", "oidc_admin_over_mcp")["is_admin"] is True
    # An identity header the service does not trust is a configuration error, not "no identity": ignoring it would
    # fall through to the service/admin token the proxy injected next to it (point 1 of the coherence fix).
    for n in ("trust_off_email_service", "trust_off_admin_token_email", "trust_off_secret_set_email_service",
              "trust_off_email_only"):
        _deny("credentials.jsonl", "proxy", n, 403)


def test_token_mechanisms_off_when_not_configured_and_wrong_admin_is_403():
    _deny("credentials.jsonl", "proxy", "admin_token_not_configured", 403)
    _deny("credentials.jsonl", "proxy", "service_token_not_configured", 403)
    _deny("credentials.jsonl", "proxy", "admin_wrong_with_valid_service", 403)   # a wrong admin token is refused, not skipped
    a = _actor("credentials.jsonl", "proxy", "service_token_padded")
    assert (a["via"], a["service"], a["is_admin"], a["scopes"]) == ("service-token", True, False, ["all"])
    a = _actor("credentials.jsonl", "proxy", "anonymous_allowed")
    assert (a["via"], a["is_admin"], a["scopes"]) == ("anonymous", False, ["alice", "family", "helper"])


def test_from_env_secret_length_and_fallbacks():
    def env(n):
        return BY_NAME[("credentials.jsonl", "from_env", n)]["out"]
    assert env("secret_32_kept")["proxy_secret"] == "s" * 32
    assert env("secret_31_dropped")["proxy_secret"] == ""
    assert env("secret_padded")["proxy_secret"] == "s" * 40
    assert env("assist_secret_fallback")["proxy_secret"] == "a" * 40
    assert env("brain_secret_wins")["proxy_secret"] == "b" * 40
    assert env("short_brain_no_fallback")["proxy_secret"] == ""          # a short BRAIN_ value is dropped, not replaced
    assert env("empty") == {"admin_token": "", "allow_anonymous": False, "allow_unsigned_identity": False,
                            "lan_narrow": True, "proxy_secret": "", "rest_token": "",
                            "service_token_names": ["internal-services"], "spaces_enabled": False,
                            "trust_identity_header": False}
    assert env("lan_narrow_blank_is_default_on")["lan_narrow"] is True and env("lan_narrow_off")["lan_narrow"] is False
    assert env("service_names")["service_token_names"] == ["internal-services", "other"]
    assert env("truthy_si_accent")["trust_identity_header"] is True


# ── the LAN port ────────────────────────────────────────────────────────────────

def _lan(cred, origin, narrow=True):
    return _actor("credentials.jsonl", "lan", f"{cred}|origin={origin!r}|narrow={narrow}")


def test_lan_port_narrows_the_injected_credentials_to_the_primary_person():
    for cred in ("admin_token", "service_token", "mcp_service_named", "anonymous"):
        for origin in ("lan", "LAN", " lan "):
            a = _lan(cred, origin)
            assert (a["via"], a["user_id"], a["is_admin"], a["service"], a["scopes"]) == \
                ("lan", "alice", False, False, ["alice", "family", "helper"]), (cred, origin)
        for origin in ("wan", "", None):
            assert _lan(cred, origin)["via"] != "lan", (cred, origin)
    # people's own credentials are never narrowed
    assert _lan("oidc_admin", "lan")["is_admin"] is True
    assert _lan("mcp_bob", "lan")["user_id"] == "bob"
    assert _lan("mcp_personal_all", "lan")["scopes"] == ["all"]
    # BRAIN_LAN_NARROW=0: the old break-glass (the port is the administrator)
    assert _lan("admin_token", "lan", False)["is_admin"] is True
    assert _lan("service_token", "lan", False)["via"] == "service-token"


def test_read_only_service_token_on_the_lan_port_is_narrowed_like_the_full_one():
    # Point 4 of the coherence fix. The read-only service token (`internal-services-ro`, scope `all`, service=False
    # because it is not in BRAIN_SERVICE_TOKEN_NAMES) used to keep scope `all` on the LAN port while the full
    # service token was narrowed to the primary person. Narrowed by exact NAME, so that a person's own `all`
    # token (never narrowed, see above) is untouched.
    for origin in ("lan", "LAN", " lan "):
        a = _lan("mcp_read_only", origin)
        assert (a["via"], a["user_id"], a["is_admin"], a["service"], a["scopes"]) == \
            ("lan", "alice", False, False, ["alice", "family", "helper"]), origin
    for origin in ("wan", "", None):
        a = _lan("mcp_read_only", origin)
        assert (a["via"], a["scopes"], a["service"]) == ("mcp-token", ["all"], False), origin
    a = _lan("mcp_read_only", "lan", False)          # BRAIN_LAN_NARROW=0: the old break-glass, unchanged
    assert (a["via"], a["scopes"]) == ("mcp-token", ["all"])


def test_lan_with_no_primary_registry_falls_back_to_the_default_user():
    a = _actor("credentials.jsonl", "lan", "no_primary_service|lan")
    assert (a["via"], a["user_id"], a["scopes"]) == ("lan", "owner", [])
    a = _actor("credentials.jsonl", "proxy", "anonymous_allowed_no_primary")
    assert (a["user_id"], a["scopes"]) == ("owner", [])


# ── limits of the credential ────────────────────────────────────────────────────

def test_token_length_limit_is_the_same_at_the_front_door_and_the_resolver():
    # Point 2 of the coherence fix: the front door refused a token over 512 characters before hashing while the
    # resolver had no limit, so 513 characters resolved to a person when the front door was `off`/`log`.
    assert _actor("credentials.jsonl", "limits", "len_512")["user_id"] == "bob"
    _deny("credentials.jsonl", "limits", "len_513", 403)
    assert _run("frontdoor.jsonl", "token", "enforce|len_512")["out"]["status"] == 200
    assert _run("frontdoor.jsonl", "token", "enforce|len_513")["out"] == \
        {"status": 401, "code": None, "reached": False, "scope": None}
    assert _run("frontdoor.jsonl", "token", "log|len_513")["out"] == \
        {"status": 200, "code": None, "reached": True, "scope": ""}      # no token: let through, no scope


def test_an_oversized_bearer_is_refused_never_treated_as_no_credential():
    # with allow_anonymous a bearer that "vanished" would become the primary person
    res = H.make_resolver(WORLD, {"registry": "base", "config": {**H.BASE_CFG_FOR_TESTS, "allow_anonymous": True}})
    with pytest.raises(H.HTTPException) as e:
        res.resolve_headers({"Authorization": "Bearer sbmcp_" + "a" * 600})
    assert e.value.status_code == 403
    assert res.resolve_headers({}).via == "anonymous"


def test_non_ascii_token_is_refused_by_both_layers():
    # Point 6 of the coherence fix. Starlette decodes header bytes as latin-1, so a token sent as UTF-8 reached the
    # hash as different text and could never match the hash of its own text, while one sent as latin-1 matched.
    # Every minted token is ASCII: a non-ASCII bearer is refused outright (no re-decoding, no new class of
    # verifiable strings). Front door: same answer as no token (401 in enforce, no scope in log).
    for n in ("non_ascii_sent_as_utf8", "non_ascii_sent_as_latin1"):
        assert _run("frontdoor.jsonl", "token", f"enforce|{n}")["out"] == \
            {"status": 401, "code": None, "reached": False, "scope": None}, n
        assert _run("frontdoor.jsonl", "token", f"log|{n}")["out"] == \
            {"status": 200, "code": None, "reached": True, "scope": ""}, n
    # resolver: 403 whatever the text, even one the verifier would know
    _deny("credentials.jsonl", "limits", "non_ascii_as_text", 403)
    _deny("credentials.jsonl", "limits", "non_ascii_as_utf8_read_as_latin1", 403)


def test_credential_spelling():
    for n in ("scheme_lowercase", "scheme_uppercase"):
        assert _actor("credentials.jsonl", "limits", n)["via"] == "service-token"
    for n in ("scheme_basic", "scheme_missing", "bearer_empty", "mcp_prefix_uppercase", "mcp_prefix_only", "mcp_unknown",
              "service_token_as_mcp_prefix_wrong", "mcp_unverifiable"):
        _deny("credentials.jsonl", "limits", n, 403)
    _deny("credentials.jsonl", "limits", "mcp_verifier_down", 503)             # fail closed on a verifier crash
    _deny("credentials.jsonl", "limits", "mcp_verifier_http_429", 429)         # an HTTPException of the verifier passes through


def test_read_only_token_is_an_ordinary_mcp_token_for_the_resolver():
    a = _actor("credentials.jsonl", "limits", "mcp_read_only_token")
    assert (a["via"], a["scopes"], a["service"], a["is_admin"]) == ("mcp-token", ["all"], False, False)
    assert _actor("credentials.jsonl", "limits", "mcp_service_named")["service"] is True


# ── the Actor's own rules ────────────────────────────────────────────────────────

def _rules(name):
    return _actor("credentials.jsonl", "actor_rules", name)


def test_actor_rules_reader_grant_reads_but_never_writes():
    r = _rules("oidc_bob")
    assert r["alice"] == {"allows": True, "can_write": False, "ensure_scope": "ok",
                          "ensure_write": {"status": 403, "code": "scope.read_only"},
                          "ensure_self_or_admin": {"status": 403, "code": None}}
    assert r["bob"]["can_write"] is True and r["family"]["can_write"] is True
    assert r["ALICE"]["allows"] is True                            # a user id is trimmed and lower-cased
    assert r[""]["ensure_scope"] == {"status": 422, "code": None}
    assert r["ghost"]["ensure_scope"] == {"status": 403, "code": None}
    assert r["ensure_admin"] == {"status": 403, "code": None}


def test_actor_rules_admin_and_service_and_work_space_deny():
    assert _rules("oidc_admin")["ensure_admin"] == "ok"
    # the administrator passes ensure_scope for any person (not for a denied scope), but `allows` (data scope) stays narrow
    assert _rules("oidc_admin")["carol"] == {"allows": False, "can_write": True, "ensure_scope": "ok",
                                              "ensure_write": "ok", "ensure_self_or_admin": "ok"}
    assert _rules("admin_token")["ghost"]["ensure_scope"] == "ok"
    assert _rules("service_token")["ghost"]["can_write"] is True and _rules("service_token")["ensure_admin"] != "ok"
    # work-space scopes are never reachable from the personal space, not even by 'all' or the administrator
    for n in ("admin_token", "service_token", "oidc_admin"):
        assert _rules(n)["w-7k2m9q4z"]["ensure_scope"] == {"status": 403, "code": None}, n
    # inside the space they are
    assert _rules("oidc_bob_in_work_space")["w-7k2m9q4z"]["can_write"] is True
    assert _rules("oidc_bob_in_work_space")["bob"]["allows"] is False
    # an administrator who is not a member does not enter
    assert _run("credentials.jsonl", "actor_rules", "oidc_admin_in_work_space_not_member") == \
        {"error": {"status": 404, "code": "space.not_found"}}


# ── capabilities ─────────────────────────────────────────────────────────────────

def _allows(caps, m, p):
    return BY_NAME[("credentials.jsonl", "capabilities", f"{caps}|{m} {p}")]["out"]


def test_capability_narrowing_is_fail_closed():
    assert _allows(None, "DELETE", "/v1/sessions/1") is True
    assert _allows(["memory.read"], "GET", "/v1/memories") is True
    assert _allows(["memory.read"], "POST", "/v1/memories") is False
    assert _allows(["memory.read"], "POST", "/v1/memories/search") is True          # a POST that only reads
    assert _allows(["memory.read"], "GET", "/v1/users/bob") is False                # unmapped route
    assert _allows(["memory.read"], "GET", "/v1/me") is True and _allows(["memory.read"], "GET", "/healthz") is True
    assert _allows(["code.capture"], "POST", "/v1/capture/session") is True
    # point 5 of the coherence fix: `/v1/capture` alone is NOT a capture route, here as at the front door
    # (segment boundary, "/v1/capture/"); it used to be allowed here and denied there
    assert _allows(["code.capture"], "GET", "/v1/capture") is False
    assert _allows(["code.capture"], "GET", "/v1/capture/") is True
    assert _allows(["code.capture"], "POST", "/v1/capture/x/y") is True
    assert _allows(["code.capture"], "GET", "/v1/captured") is False
    assert _allows(["code.capture"], "POST", "/v1/memories") is False
    assert _run("frontdoor.jsonl", "capture_only", "enforce|sbmcp_fd_capture|/v1/capture")["out"]["status"] == 403


# ── «configura come» ─────────────────────────────────────────────────────────────

def _imp(name):
    return _run("impersonation.jsonl", "session", name)


def test_impersonation_turns_the_admin_into_the_person_never_an_admin():
    a = _imp("oidc_admin|imp_bob")["out"]
    assert (a["user_id"], a["via"], a["is_admin"], a["impersonator"], a["imp_session"], a["email"]) == \
        ("bob", "impersonation", False, "alice", "s-bob", "")
    assert a["scopes"] == ["bob", "family", "bob-agents", "alice"]            # alice's reader grant to bob: read...
    assert a["write_scopes"] == ["bob", "family", "bob-agents"]               # ...never write
    assert _imp("oidc_admin|imp_bob_upper")["out"]["user_id"] == "bob"
    assert _imp("oidc_admin|imp_no_id")["out"]["imp_session"] == ""
    assert _imp("oidc_admin|no_header")["out"]["via"] == "oidc"
    assert _imp("oidc_admin|blank_token_is_no_session")["out"]["via"] == "oidc"


def test_impersonation_refusals_are_403_expired_except_a_crashed_store():
    expired = {"error": {"status": 403, "code": "impersonation.expired"}}
    for n in ("imp_carol", "imp_agent", "imp_family", "imp_self", "imp_ghost", "imp_empty", "imp_other_admin"):
        assert _imp(f"oidc_admin|{n}") == expired, n
    assert _imp("oidc_admin|unknown_token") == expired
    assert _imp("oidc_admin|imp_raises") == {"error": {"status": 503, "code": None}}
    sc = "session_credentials"
    for n in ("oidc_bob_not_admin", "oidc_dave_not_admin", "admin_token", "service_token", "mcp_personal", "mcp_all",
              "anonymous_allowed_not_admin"):
        assert _run("impersonation.jsonl", sc, n) == expired, n
    assert _run("impersonation.jsonl", sc, "anonymous_refused") == {"error": {"status": 403, "code": None}}
    assert _run("impersonation.jsonl", sc, "proxy_secret_missing") == {"error": {"status": 403, "code": None}}


def test_impersonation_ignores_the_space_selector_and_is_not_narrowed_by_lan():
    sc = "session_credentials"
    for n in ("oidc_admin_space_header_ignored", "oidc_admin_personal_space_header", "oidc_admin_bad_space_header_ignored",
              "spaces_off_header_ignored", "oidc_admin_lan_origin", "oidc_admin_plus_admin_token"):
        a = _run("impersonation.jsonl", sc, n)["out"]
        assert (a["user_id"], a["via"], a["space"]) == ("bob", "impersonation", None), n
    assert _run("impersonation.jsonl", sc, "oidc_admin_space_header_without_session") == \
        {"error": {"status": 404, "code": "space.not_found"}}


def test_dead_session_keeps_the_real_admin_only_on_the_session_routes():
    own = "session_own_routes"
    for p in ("/v1/impersonation/status", "/v1/impersonation/end", "/v1/impersonation/end/", "/v1/impersonation/start",
              "/api/v1/impersonation/status?x=1"):
        a = _run("impersonation.jsonl", own, f"oidc_admin|imp_nope|{p}")["out"]
        assert (a["user_id"], a["is_admin"], a["via"]) == ("alice", True, "oidc"), p
    for p in ("/v1/impersonation/statusx", "/v1/impersonation"):
        assert _run("impersonation.jsonl", own, f"oidc_admin|imp_nope|{p}") == \
            {"error": {"status": 403, "code": "impersonation.expired"}}, p
    # a LIVE session on those routes is still the person's actor (the UI sees who she is)
    assert _run("impersonation.jsonl", own, "oidc_admin|imp_bob|/v1/impersonation/status")["out"]["via"] == "impersonation"
    # point 8 of the coherence fix: a CRASHED session store keeps the real administrator on /status and /end too
    # (she must be able to see and end the session, and clear her cookie), but not on /start (the nested-session
    # rule needs a live store) nor on any data route: those stay 503, fail closed.
    for p in ("/v1/impersonation/status", "/v1/impersonation/end", "/v1/impersonation/end/"):
        a = _run("impersonation.jsonl", own, f"oidc_admin|imp_raises|{p}")["out"]
        assert (a["user_id"], a["is_admin"], a["via"]) == ("alice", True, "oidc"), p
    assert _run("impersonation.jsonl", own, "oidc_admin|imp_raises|/v1/impersonation/start") == \
        {"error": {"status": 503, "code": None}}
    assert _imp("oidc_admin|imp_raises") == {"error": {"status": 503, "code": None}}


def _chk(m, p):
    return BY_NAME[("impersonation.jsonl", "check", f"{m} {p}")]["out"]


def test_impersonation_hard_limits():
    assert _chk("GET", "/v1/memories/1") is None and _chk("HEAD", "/v1/memories") is None
    for p in ("/v1/mcp-tokens", "/api/v1/app-pairing/x", "/v1/auth/login", "/v1/passkeys", "/v1/devices", "/v1/secrets",
              "/v1/approvals", "/v1/export", "/v1/exports/1", "/V1/SECRETS", "/api/v1/secrets", "/v1/rag/erase",
              "/v1/projects/x/credentials", "/v1/foo/devices/9"):
        assert _chk("GET", p) == "impersonation.hard_limit.secrets", p
    assert _chk("GET", "/v1/users/bob/services/gmail") == "impersonation.hard_limit.mail"
    assert _chk("GET", "/v1/users/bob/services/imap_work") == "impersonation.hard_limit.mail"
    assert _chk("GET", "/v1/users/bob/services/google") == "impersonation.hard_limit.oauth"
    assert _chk("GET", "/v1/users/bob/services/webdav") is None
    assert _chk("PUT", "/v1/users/bob/services/webdav") is None and _chk("PATCH", "/v1/users/bob/services/webdav") is None
    assert _chk("PUT", "/v1/users/BOB/services/webdav") is None                   # the target is compared lower-cased
    assert _chk("PUT", "/v1/users/dave/services/webdav") == "impersonation.read_only"
    assert _chk("DELETE", "/v1/users/bob/services/webdav") == "impersonation.read_only"   # never DELETE
    assert _chk("PUT", "/v1/users/bob/services/github") == "impersonation.hard_limit.oauth"
    for m, p in (("POST", "/v1/search"), ("POST", "/v1/search/"), ("POST", "/v1/ask/answer"), ("POST", "/v1/knowledge/search"),
                 ("POST", "/v1/memories/search/"), ("POST", "/v1/graph/query"), ("POST", "/v1/documents/query?x=1"),
                 ("PUT", "/v1/tasks/3"), ("POST", "/v1/tasks"), ("PATCH", "/v1/tasks/3/done")):
        assert _chk(m, p) is None, (m, p)
    for m, p in (("POST", "/v1/memories"), ("POST", "/v1/ingest"), ("PUT", "/v1/search"), ("DELETE", "/v1/memories/1"),
                 ("DELETE", "/v1/tasks/3"), ("POST", "/v1/tasksx"), ("trace", "/v1/memories")):
        assert _chk(m, p) == "impersonation.read_only", (m, p)
    assert _chk("", "/v1/memories") is None                      # an empty method is a GET
    assert _chk("POST", "/v1/impersonation/start") == "impersonation.nested"
    assert _chk("GET", "/v1/impersonation/other") == "impersonation.nested"
    assert _chk("DELETE", "/v1/impersonation/end/") is None and _chk("GET", "/api/v1/impersonation/status") is None
    # the secrets rule wins over the safe verbs, the mail rule over a PUT on her own connector
    assert _chk("PUT", "/v1/users/bob/services/gmail") == "impersonation.hard_limit.mail"


def test_impersonation_gate_in_deps_equals_check():
    for (f, g, n), c in BY_NAME.items():
        if g == "gate":
            chk = BY_NAME[(f, "check", n)]["out"]
            want = {"out": None} if chk is None else {"error": {"status": 403, "code": chk}}
            assert {k: c[k] for k in ("out", "error") if k in c} == want, n


def test_service_kind_and_sensitivity():
    sk = {c["name"]: c["out"] for (f, g, n), c in BY_NAME.items() if g == "service_kind" for c in [c]}
    assert sk["'gmail'"] == "mail" and sk["'Mail'"] == "mail" and sk["'icloud:work'"] == "mail"
    assert sk["'google'"] == "oauth" and sk["'Google:Drive'"] == "oauth" and sk["'webdav'"] is None and sk["''"] is None
    assert sk["'xgmail'"] is None and sk["'mailchimp'"] == "mail"       # a prefix match, BY DESIGN (point 7: only used to refuse, so an over-match is the safe side)
    sens = lambda m, p: BY_NAME[("impersonation.jsonl", "sensitive", f"{m} {p}")]["out"]   # noqa: E731
    assert sens("GET", "/v1/memories/1") is False and sens("POST", "/v1/search") is False
    assert sens("POST", "/v1/memories") is True and sens("DELETE", "/v1/tasks/3") is True


# ── work spaces and project-scoped members ─────────────────────────────────────

def _m(group, name):
    return _run("members.jsonl", group, name)


WS, WS_SEL = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0", "ws_01JZZZZZZZZZZZZZZZZZZZZZZ0"
SC, SC_SEL = "w-7k2m9q4z", "w-aaaaaaaa"


def test_whole_space_members_by_role():
    for who, role, w in (("bob", "owner", [SC, SC + "-agents"]), ("ivy", "admin", [SC, SC + "-agents"]),
                         ("dave", "member", [SC, SC + "-agents"]), ("gil", "member", [SC, SC + "-agents"])):
        a = _m("oidc_member", f"{who}|{WS!r}")["out"]
        assert (a["user_id"], a["via"], a["is_admin"], a["space"]["role"], a["scopes"], a["write_scopes"]) == \
            (who, "oidc", False, role, w, w), who
        assert a["space"]["projects"] is None and a["space_slugs"] is None
        assert sorted(a["deny"]) == [SC_SEL, SC_SEL + "-agents"]            # the other work spaces stay shut
    a = _m("oidc_member", f"kim|{WS!r}")["out"]                              # a service member reads, never writes
    assert (a["space"]["role"], a["scopes"], a["write_scopes"]) == ("service", [SC], [])


def test_non_members_expired_and_malformed_memberships_are_404_not_found():
    nf = {"error": {"status": 404, "code": "space.not_found"}}
    for who, sp in (("alice", WS), ("eve", WS), ("hal", WS), ("jon", WS), ("fay", WS), ("fay", WS_SEL), ("dave", WS_SEL),
                    ("gil", WS_SEL), ("ivy", WS_SEL), ("kim", WS_SEL), ("mia", WS), ("mia", WS_SEL), ("zed", WS),
                    ("bob", "ws_01JUNKNOWNUNKNOWNUNKNOWNU0"), ("bob", "garbage"), ("bob", "personal:alice"),
                    ("bob", "WS_01JABCDEFGHJKMNPQRSTVWXYZ0")):
        assert _m("oidc_member", f"{who}|{sp!r}") == nf, (who, sp)
    # surrounding spaces in the header are trimmed
    assert _m("oidc_member", f"bob|{' ' + WS + ' '!r}")["out"]["space"]["id"] == WS


def test_project_scoped_members():
    a = _m("oidc_member", f"bob|{WS_SEL!r}")["out"]
    assert (a["space"]["role"], a["space"]["projects"], a["space_slugs"], a["scopes"], a["write_scopes"]) == \
        ("member", ["pr_01JAAAAAAAAAAAAAAAAAAAAAAA"], ["acme"], [SC_SEL], [SC_SEL])
    a = _m("oidc_member", f"hal|{WS_SEL!r}")["out"]                          # two projects: ids and slugs come sorted
    assert (a["space"]["projects"], a["space_slugs"]) == (["pr_01JAAAAAAAAAAAAAAAAAAAAAAA", "pr_01JBBBBBBBBBBBBBBBBBBBBBBB"],
                                                          ["acme", "beta"])
    a = _m("oidc_member", f"eve|{WS_SEL!r}")["out"]                          # a guest: reads the project, writes nothing
    assert (a["space"]["role"], a["scopes"], a["write_scopes"], a["space_slugs"]) == ("guest", [SC_SEL], [], ["acme"])
    a = _m("oidc_member", f"jon|{WS_SEL!r}")["out"]                          # selected, zero projects: a space with no data
    assert (a["scopes"], a["write_scopes"], a["space"]["projects"], a["space_slugs"]) == ([], [], [], [])


def test_bound_tokens_follow_membership_now():
    for t in ("bound_bob_ws", "bound_dave_ws", "bound_gil_ws", "bound_kim_ws", "bound_ws_caps"):
        a = _m("bound_token", f"{t}|None")["out"]
        assert (a["via"], a["bound_space"], a["is_admin"]) == ("mcp-token", WS, False), t
    assert _m("bound_token", "bound_ws_caps|None")["out"]["capabilities"] == ["memory.read", "tickets.read"]
    for t in ("bound_fay_ws", "bound_bob_pb", "bound_bob_px", "bound_dave_sel", "bound_jon_sel"):
        assert _m("bound_token", f"{t}|None") == {"error": {"status": 403, "code": None}}, t     # the verdict is invalid
    a = _m("bound_token", "bound_hal_pb|None")["out"]                       # guest_readonly in that project
    assert (a["bound_project"], a["write_scopes"], a["space_slugs"]) == ("pr_01JBBBBBBBBBBBBBBBBBBBBBBB", [], ["beta"])
    a = _m("bound_token", "bound_bob_pa|None")["out"]
    assert (a["space"]["projects"], a["write_scopes"], a["space"]["bound"]) == (["pr_01JAAAAAAAAAAAAAAAAAAAAAAA"], [SC_SEL], True)
    # the header may only repeat the token's space; an own personal space is "another space" too
    assert _m("bound_token", f"bound_bob_ws|{WS!r}")["out"]["space"]["id"] == WS
    assert _m("bound_token", f"bound_bob_ws|{WS_SEL!r}") == {"error": {"status": 403, "code": "space.token_bound"}}
    assert _m("bound_token", "bound_bob_ws|'personal:bob'") == {"error": {"status": 403, "code": "space.token_bound"}}
    # SPACES_ENABLED off: a bound token stops working (the verdict is invalid)
    assert _m("bound_token", "bound_bob_ws|spaces_off") == {"error": {"status": 403, "code": None}}
    a = _m("spaces_off", f"bob|{WS}")["out"]                                  # and the header of a person is ignored
    assert (a["space"], a["user_id"]) == (None, "bob")


def test_only_the_service_credential_chooses_a_space_without_membership():
    for n in ("service_token", "mcp_service_named"):
        for sp, sc in ((WS, SC), (WS_SEL, SC_SEL)):
            a = _m("service_selects_space", f"{n}|{sp!r}")["out"]
            assert (a["space"]["role"], a["scopes"], a["is_admin"]) == ("admin", [sc, sc + "-agents"], False)
    for n in ("admin_token", "mcp_personal_all"):
        assert _m("service_selects_space", f"{n}|{WS!r}") == {"error": {"status": 404, "code": "space.not_found"}}


# ── the front door ───────────────────────────────────────────────────────────────

FD = {c["name"]: c["out"] for c in CASES["frontdoor.jsonl"]}


def _fd(name):
    return FD[name]


def _st(x):
    return (x["status"], x["code"], x["reached"], x["scope"])


def test_rest_auth_mode_matrix():
    # off: nothing is checked, no scope is set
    assert _st(_fd("off|no_token")) == (200, None, True, "")
    assert _st(_fd("off|valid_all")) == (200, None, True, "")
    assert _st(_fd("off|unknown")) == (200, None, True, "")
    # log: a token is verified and its scope set, a missing/invalid one is let through (no scope)
    assert _st(_fd("log|valid_scoped")) == (200, None, True, "bob+family")
    assert _st(_fd("log|no_token")) == (200, None, True, "")
    assert _st(_fd("log|unknown")) == (200, None, True, "")
    # enforce: 401 on missing/invalid, an empty-scope row is not a grant
    assert _st(_fd("enforce|valid_scoped")) == (200, None, True, "bob+family")
    for n in ("no_token", "unknown", "empty_scope_row", "scheme_basic", "bearer_blank"):
        assert _st(_fd(f"enforce|{n}")) == (401, None, False, None), n
    assert _st(_fd("enforce|padded"))[0] == 200 and _st(_fd("enforce|scheme_lowercase"))[0] == 200
    # two credentials are refused in log and enforce, never "the first one"
    assert _st(_fd("enforce|two_authorization_headers")) == (400, None, False, None)
    assert _st(_fd("log|two_authorization_headers"))[0] == 400 and _st(_fd("off|two_authorization_headers"))[0] == 200
    # a database failure: closed in enforce, open (without a scope) in log and off
    assert _st(_fd("enforce|db_down_valid_token"))[0] == 401
    assert _st(_fd("log|db_down_valid_token")) == (200, None, True, "")


def test_harness_public_paths_are_the_ones_the_services_install():
    """The vectors hard-code each service's `public_paths`; if a service opens another route this fails instead
    of the vectors silently lying to a second implementation."""
    import re
    root = GOLDEN.parents[1]
    for svc, server in (("brain", "eri-brain-api/server.py"), ("rag", "eri-rag-api/server.py")):
        src = (root / server).read_text(encoding="utf-8")
        m = re.search(r"rest_auth\.install\(app,[^)]*?public_paths=\(([^)]*)\)", src, re.S)
        assert m, server
        assert tuple(re.findall(r'"([^"]+)"', m.group(1))) == H._PUBLIC[svc], server


def test_public_paths_differ_between_the_two_services():
    # DIVERGENCE (flagged, by design): eri-brain-api opens four paths, eri-rag-api one.
    for p in ("/health", "/v1/about", "/v1/mcp-tokens/verify", "/health/deep", "/metrics"):
        assert _fd(f"enforce|brain|{p}")["status"] == 200, p
    assert [p for p in ("/health", "/v1/about", "/v1/mcp-tokens/verify", "/health/deep", "/metrics")
            if _fd(f"enforce|rag|{p}")["status"] == 200] == ["/health", "/v1/about"]
    # exact match: a trailing slash is not public
    assert _fd("enforce|brain|/health/")["status"] == 401 and _fd("enforce|brain|/v1/about/")["status"] == 401
    assert _fd("enforce|options_no_token")["status"] == 200               # preflight never needs a token


def test_read_only_token():
    ro = lambda m, p, mode="enforce": _fd(f"{mode}|{m} {p}")["status"]    # noqa: E731
    assert ro("GET", "/v1/memories/") == 200 and ro("HEAD", "/v1/memories/") == 200
    for p in ("/v1/search", "/v1/search/", "/v1/search?x=1", "//v1/search", "/v1/documents/query", "/v1/ask", "/v1/ask/",
              "/v1/memories/search", "/v1/memories/search/"):
        assert ro("POST", p) == 200, p
    for m, p in (("POST", "/v1/memories/"), ("POST", "/v1/memories/search/x"), ("POST", "/v1/ask/answer"), ("POST", "/v1/Search"),
                 ("PUT", "/v1/search"), ("PATCH", "/v1/memories/1"), ("DELETE", "/v1/memories/1"), ("POST", "/v1/ingest"),
                 ("POST", "/v1/jobs/ingest")):
        assert _fd(f"enforce|{m} {p}") == {"status": 403, "code": "token.read_only", "reached": False, "scope": None}, (m, p)
    # enforced in `log` too (it cannot be a way around the limit), but NOT in `off`
    assert ro("POST", "/v1/memories/", "log") == 403 and ro("POST", "/v1/memories/", "off") == 200
    assert _fd("enforce|full_token_writes_while_ro_configured")["status"] == 200
    # a value equal to BRAIN_REST_TOKEN, a blank one, or none: no read-only token at all
    for n in ("ro_equals_full_ignored_post", "ro_blank_is_unset_post", "ro_unset_post"):
        assert _fd(f"enforce|{n}")["status"] == 200, n
    assert _fd("enforce|ro_env_padded_post")["code"] == "token.read_only"
    assert _fd("enforce|ro_token_in_public_path")["status"] == 200


def test_capture_only_tokens_and_the_floods():
    assert _st(_fd("enforce|sbmcp_fd_capture|/v1/capture/session")) == (200, None, True, "bob")
    for p in ("/v1/capture", "/v1/memories", "/v1/mex", "/healthz", "/v1/spaces"):
        assert _st(_fd(f"enforce|sbmcp_fd_capture|{p}")) == (403, "token.capability", False, None), p
        assert _fd(f"log|sbmcp_fd_capture|{p}")["code"] == "token.capability"
    for p in ("/v1/me", "/v1/me/", "/health/", "/v1/capture/"):
        assert _fd(f"enforce|sbmcp_fd_capture|{p}")["status"] == 200, p
    assert _fd("enforce|sbmcp_fd_capture_mixed|/v1/memories")["code"] == "token.capability"   # any set with capture is capture-only
    assert _fd("enforce|sbmcp_fd_narrow|/v1/memories")["status"] == 200                       # other capabilities: the actor decides
    assert _fd("off|sbmcp_fd_capture|/v1/memories")["status"] == 200
    assert _fd("enforce|fourth_unknown_token_429")["status"] == 429
    assert _fd("log|uncached_valid_token_429")["status"] == 429
    assert _fd("enforce|cached_valid_token_still_200")["status"] == 200
    assert _fd("enforce|under_the_limit")["status"] == 401


def test_front_door_accepts_what_the_resolver_refuses():
    # DIVERGENCE (flagged): the front door checks the row's raw user_scope only. A token of a person deactivated
    # after it was minted, and a capture token whose scope is a work scope, pass (or are only narrowed by path) here
    # and are refused by brain_core.auth.tokens.verdict: two stages, two verdicts.
    assert _fd("enforce|capture_on_work_scope_capture_path") == \
        {"status": 200, "code": None, "reached": True, "scope": "w-7k2m9q4z"}      # on its own route a capture token holds a work scope
    assert _fd("enforce|deactivated_person_scope") == {"status": 200, "code": None, "reached": True, "scope": "carol+family"}
    verdicts = [json.loads(x) for x in (GOLDEN / "verdicts.jsonl").read_text(encoding="utf-8").splitlines()]
    by = {(c["name"], c["registry"], c["spaces_enabled"]): c["out"] for c in verdicts if c["fn"] == "verdict"}
    assert by[("carol_deactivated", "registry", False)]["valid"] is False
    assert by[("capture_work_scope", "registry", False)]["valid"] is False


def test_a_person_who_left_a_space_is_still_seen_alive_by_the_front_door_until_d1():
    """DIVERGENCE (flagged, left to D1 with point 3): `verdict` kills a space token whose issuer is no longer a member;
    the front door reads only the row's raw user_scope, so until the Rust front door asks the registry it still
    admits that token (its work-scope data is then refused by the resolver on every route that asks who is calling)."""
    import hashlib
    verdicts = [json.loads(x) for x in (GOLDEN / "verdicts.jsonl").read_text(encoding="utf-8").splitlines()]
    by = {(c["name"], c["registry"], c["spaces_enabled"]): c["out"] for c in verdicts if c["fn"] == "verdict"}
    assert by[("space_not_member", "registry", True)]["valid"] is False
    import rest_auth
    scope = "w-7k2m9q4z+w-7k2m9q4z-agents"
    h = hashlib.sha256(b"sbmcp_left").hexdigest()
    assert rest_auth._verify_hash(lambda: H._Conn({h: (scope, None)}), h) == scope


def test_read_only_token_name_matches_the_one_eri_brain_api_registers():
    """Point 4 narrows the read-only token by name: if the two spellings drift the narrowing silently stops."""
    import re
    src = (Path(__file__).resolve().parents[3] / "eri-brain-api" / "brain_api" / "tokens.py").read_text(encoding="utf-8")
    from brain_core.auth.actor import READ_ONLY_TOKEN_NAME
    assert re.search(r'READONLY_SERVICE_TOKEN_NAME\s*=\s*"' + re.escape(READ_ONLY_TOKEN_NAME) + '"', src)
