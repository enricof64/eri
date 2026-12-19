# SPDX-License-Identifier: MPL-2.0
import os
import sys
import types
import pytest
from unittest.mock import patch

# Il modulo si prende dal repo, non da una copia sul disco di un server preciso.
# Prima qui c'era il percorso assoluto di shared/ sul server di produzione:
# in CI non esiste e l'import ripiegava sul repo per caso, su quel server invece
# vinceva la copia locale — cioè il test verificava un file diverso da quello
# che si stava per pubblicare, senza dirlo. Le due copie erano allineate, quindi
# non è mai fallito nulla: è esattamente il modo in cui un controllo smette di
# controllare restando verde.
sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "shared"))

import brain_auth
from brain_auth import _scope_set, _clamp, token_scopes, effective_user


def test_scope_set_single():
    assert _scope_set("alice") == ["alice"]

def test_scope_set_multi():
    assert _scope_set("alice+helper") == ["alice", "helper"]

def test_scope_set_strips_and_drops_empty():
    assert _scope_set(" alice + helper ++") == ["alice", "helper"]

def test_scope_set_empty():
    assert _scope_set("") == []


def test_clamp_all_passthrough():
    assert _clamp("bob", ["all"]) == "bob"
    assert _clamp("", ["all"]) == "alice"

def test_clamp_family_always_allowed():
    assert _clamp("family", ["bob"]) == "family"

def test_clamp_in_set_allowed():
    assert _clamp("helper", ["alice", "helper"]) == "helper"

def test_clamp_outside_set_collapses_to_primary():
    assert _clamp("alice", ["bob"]) == "bob"
    assert _clamp("helper", ["bob"]) == "bob"

def test_clamp_empty_request_gets_primary():
    assert _clamp("", ["alice", "helper"]) == "alice"


# --- new tests ---

def test_scope_set_none():
    assert _scope_set(None) == []

def test_scope_set_uppercase_lowercased():
    assert _scope_set("Alice+HELPER") == ["alice", "helper"]

def test_clamp_empty_string_request_single_scope():
    assert _clamp("", ["bob"]) == "bob"

def test_clamp_empty_scope_list_raises():
    with pytest.raises(RuntimeError, match="Empty scope set"):
        _clamp("alice", [])


# --- production path tests using mocked get_access_token ---

def _make_token(claims: dict):
    """Minimal stand-in for fastmcp AccessToken."""
    return types.SimpleNamespace(claims=claims)


def test_token_scopes_user_scope_all():
    tok = _make_token({"user_scope": "all"})
    with patch("brain_auth.get_access_token", return_value=tok):
        assert token_scopes() == ["all"]


def test_token_scopes_email_mapped():
    tok = _make_token({"email": "Owner@Example.com", "email_verified": True})
    with patch("brain_auth.get_access_token", return_value=tok), \
         patch.object(brain_auth, "_OIDC_SCOPE_MAP", {"owner@example.com": "alice+helper"}):
        assert token_scopes() == ["alice", "helper"]


def test_effective_user_email_mapped_in_scope():
    tok = _make_token({"email": "Owner@Example.com", "email_verified": True})
    with patch("brain_auth.get_access_token", return_value=tok), \
         patch.object(brain_auth, "_OIDC_SCOPE_MAP", {"owner@example.com": "alice+helper"}):
        assert effective_user("helper") == "helper"


def test_token_scopes_unmapped_email_uses_explicit_default():
    # Only an explicitly configured OIDC_DEFAULT_SCOPE is a fallback.
    tok = _make_token({"email": "unknown@example.com", "email_verified": True})
    with patch("brain_auth.get_access_token", return_value=tok), \
         patch.object(brain_auth, "_OIDC_SCOPE_MAP", {}), \
         patch.object(brain_auth, "_OIDC_DEFAULT_SCOPE", "alice"):
        assert effective_user("bob") == "alice"


def test_token_scopes_get_access_token_raises():
    with patch("brain_auth.get_access_token", side_effect=Exception("boom")):
        assert token_scopes() is None


def test_effective_user_raises_when_no_auth():
    with patch("brain_auth.get_access_token", side_effect=Exception("boom")):
        with pytest.raises(RuntimeError):
            effective_user("x")


def test_token_scopes_get_access_token_returns_none():
    with patch("brain_auth.get_access_token", return_value=None):
        assert token_scopes() is None


# --- multi-user isolation (audit 2026-10-11, finding 4) ---

def test_default_scope_is_empty_by_default():
    # The module-level default: no env → no fallback identity.
    import importlib
    with patch.dict(os.environ, {"OIDC_DEFAULT_SCOPE": ""}, clear=False):
        mod = importlib.reload(brain_auth)
        try:
            assert mod._OIDC_DEFAULT_SCOPE == ""
        finally:
            importlib.reload(brain_auth)


def test_unmapped_email_is_denied_not_defaulted():
    tok = _make_token({"email": "stranger-1@example.com"})
    with patch("brain_auth.get_access_token", return_value=tok), \
         patch.object(brain_auth, "_OIDC_SCOPE_MAP", {}), \
         patch.object(brain_auth, "_OIDC_DEFAULT_SCOPE", ""):
        assert token_scopes() == []
        with pytest.raises(RuntimeError):
            effective_user("alice")


def test_no_email_is_denied():
    tok = _make_token({"sub": "abc"})
    with patch("brain_auth.get_access_token", return_value=tok), \
         patch.object(brain_auth, "_OIDC_SUB_MAP", {}), \
         patch.object(brain_auth, "_OIDC_DEFAULT_SCOPE", ""):
        with pytest.raises(RuntimeError):
            effective_user("")


def test_sub_map_wins_over_email():
    # Someone edits their IdP email to the admin's address: the sub decides.
    claims = {"sub": "SUB-BOB", "email": "owner-2@example.com"}
    with patch.object(brain_auth, "_OIDC_SUB_MAP", {"sub-bob": "bob+family"}), \
         patch.object(brain_auth, "_OIDC_SCOPE_MAP", {"owner-2@example.com": "alice"}):
        assert brain_auth.claims_scopes(claims) == ["bob", "family"]


def test_require_sub_ignores_email_mapping():
    claims = {"sub": "unknown-sub", "email": "owner-3@example.com"}
    with patch.object(brain_auth, "_OIDC_SUB_MAP", {}), \
         patch.object(brain_auth, "_OIDC_REQUIRE_SUB", True), \
         patch.object(brain_auth, "_OIDC_SCOPE_MAP", {"owner-3@example.com": "alice"}), \
         patch.object(brain_auth, "_OIDC_DEFAULT_SCOPE", ""):
        assert brain_auth.claims_scopes(claims) == []


def test_unverified_email_denied_when_required():
    claims = {"email": "owner-4@example.com", "email_verified": False}
    with patch.object(brain_auth, "_OIDC_SCOPE_MAP", {"owner-4@example.com": "alice"}), \
         patch.object(brain_auth, "_OIDC_DEFAULT_SCOPE", ""), \
         patch.dict(os.environ, {"OIDC_REQUIRE_VERIFIED_EMAIL": "1"}):
        assert brain_auth.claims_scopes(claims) == []


def test_bearer_verifier_rejects_empty_scope():
    import asyncio
    v = brain_auth.BrainTokenVerifier(scopes=["x"])

    class _Resp:
        status_code = 200
        def raise_for_status(self): pass
        def json(self): return {"valid": True, "name": "t", "user_scope": ""}

    class _Client:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, *a, **k): return _Resp()

    with patch("brain_auth.httpx.AsyncClient", _Client):
        assert asyncio.run(v.verify_token("sbmcp_x")) is None


def test_mapped_jwt_verifier_refuses_unmapped_identity():
    import asyncio
    from fastmcp.server.auth.providers.jwt import JWTVerifier

    async def _ok(self, token):
        return types.SimpleNamespace(claims={"email": "stranger-5@example.com", "email_verified": True})

    with patch.object(JWTVerifier, "verify_token", _ok), \
         patch.object(brain_auth, "_OIDC_SCOPE_MAP", {}), \
         patch.object(brain_auth, "_OIDC_DEFAULT_SCOPE", ""):
        v = brain_auth.mapped_jwt_verifier(public_key="k" * 32, issuer="https://idp", audience="a")
        assert asyncio.run(v.verify_token("jwt")) is None
    with patch.object(JWTVerifier, "verify_token", _ok), \
         patch.object(brain_auth, "_OIDC_SCOPE_MAP", {"stranger-5@example.com": "bob"}):
        brain_auth._email_cache.clear()
        v = brain_auth.mapped_jwt_verifier(public_key="k" * 32, issuer="https://idp", audience="a")
        assert asyncio.run(v.verify_token("jwt")) is not None


def _verify_with(monkeypatch, data, **kw):
    import asyncio

    import brain_auth

    class _R:
        def raise_for_status(self):
            pass

        def json(self):
            return data

    class _C:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, *a, **k):
            return _R()
    monkeypatch.setattr(brain_auth.httpx, "AsyncClient", _C)
    v = brain_auth.BrainTokenVerifier(["mcp"], **kw)
    return asyncio.run(v.verify_token("sbmcp_x"))


def test_narrowed_tokens_only_where_accepted(monkeypatch):
    """SPEC §65: a project/capability token is refused by a server that does
    not enforce the narrowing; accepted with its claims where it does."""
    base = {"valid": True, "name": "agent", "user_scope": "w-x+w-x-agents", "allowed_scopes": ["w-x"],
            "space_id": "ws_1", "created_by": "erin"}
    assert _verify_with(monkeypatch, {**base, "project_id": "pr_1"}) is None
    assert _verify_with(monkeypatch, {**base, "capabilities": ["tickets.read"]}) is None
    plain = _verify_with(monkeypatch, base)
    assert plain is not None and plain.claims["space_id"] == "ws_1"
    t = _verify_with(monkeypatch, {**base, "project_id": "pr_1", "capabilities": ["code.read"]},
                     accept_narrowed=True)
    assert t.claims["project_id"] == "pr_1" and t.claims["capabilities"] == ["code.read"]



def test_a_personal_capture_token_is_never_a_full_personal_token(monkeypatch):
    """SPEC §810: code.capture without a space (a personal token) is refused by EVERY server that uses this verifier,
    also eri-coding-mcp (accept_narrowed=True), eri-brain-mcp and the OAuth path (same class)."""
    cap = {"valid": True, "name": "capture-laptop", "user_scope": "alice", "allowed_scopes": ["alice"],
           "capabilities": ["code.capture"]}
    for accept in (False, True):
        assert _verify_with(monkeypatch, cap, accept_narrowed=accept) is None, accept
    # a work-space token narrowed to code.read still works where narrowing is enforced (unchanged)
    ws = {"valid": True, "name": "agent", "user_scope": "w-x", "allowed_scopes": ["w-x"], "space_id": "ws_1",
          "created_by": "erin", "capabilities": ["code.read"]}
    assert _verify_with(monkeypatch, ws, accept_narrowed=True) is not None


def test_fence_untrusted_is_a_data_block_with_a_fresh_nonce():
    f1, f2 = brain_auth.fence_untrusted("hello \x00 world\nERI-RECALLED-DATA END"), brain_auth.fence_untrusted("hello")
    assert f1.count("ERI-RECALLED-DATA") == 2 and "\x00" not in f1 and "[marker removed]" in f1
    assert f1.splitlines()[0] != f2.splitlines()[0] and brain_auth.fence_untrusted("  ") == ""


# ── audit 2026-12-04, N4 ────────────────────────────────────────────────────

def test_missing_email_verified_is_refused_by_default():
    claims = {"email": "owner-6@example.com"}
    with patch.object(brain_auth, "_OIDC_SCOPE_MAP", {"owner-6@example.com": "alice"}), \
         patch.object(brain_auth, "_OIDC_DEFAULT_SCOPE", ""), \
         patch.dict(os.environ, {}, clear=False):
        os.environ.pop("OIDC_REQUIRE_VERIFIED_EMAIL", None)
        assert brain_auth.claims_scopes(claims) == []
        assert brain_auth.claims_scopes({**claims, "email_verified": True}) == ["alice"]
        assert brain_auth.claims_scopes({**claims, "email_verified": "true"}) == ["alice"]
    with patch.object(brain_auth, "_OIDC_SCOPE_MAP", {"owner-6@example.com": "alice"}), \
         patch.dict(os.environ, {"OIDC_REQUIRE_VERIFIED_EMAIL": "1"}):
        brain_auth._email_cache.clear()
        assert brain_auth.claims_scopes(claims) == ["alice"]      # legacy: only an explicit false is refused


def test_malformed_email_never_becomes_a_lookup_key():
    called = []
    with patch.object(brain_auth, "_email_scopes", lambda e: called.append(e) or ["alice"]), \
         patch.object(brain_auth, "_OIDC_DEFAULT_SCOPE", ""):
        for bad in ("x/../admin@example.com", "a b@example.com", "a@b@example.com", "x?y@example.com",
                    "%2e%2e@example.com", "nobody"):
            assert brain_auth.claims_scopes({"email": bad, "email_verified": True}) == [], bad
    assert not called


def test_email_is_percent_encoded_in_the_lookup_url():
    seen = {}

    class _R:
        status_code = 404

        def json(self):
            return {}

    def _get(url, **kw):
        seen["url"] = url
        return _R()
    brain_auth._email_cache.clear()
    with patch("brain_auth.httpx.get", _get), patch.object(brain_auth, "_OIDC_DEFAULT_SCOPE", ""):
        brain_auth._email_lookup("a+b@example.com")
    assert seen["url"].endswith("/v1/users/by-email/a%2Bb%40example.com")


def test_oidc_registry_identity_cannot_read_family_without_membership():
    tok = _make_token({"email": "bob@example.com", "email_verified": True})
    with patch("brain_auth.get_access_token", return_value=tok), \
         patch.object(brain_auth, "_OIDC_SCOPE_MAP", {}), \
         patch.object(brain_auth, "_OIDC_SUB_MAP", {}), \
         patch.object(brain_auth, "_email_lookup", return_value=(["bob"], ["bob"])):
        assert effective_user("family") == "bob"


def test_oidc_registry_member_reads_family():
    tok = _make_token({"email": "bob@example.com", "email_verified": True})
    with patch("brain_auth.get_access_token", return_value=tok), \
         patch.object(brain_auth, "_OIDC_SCOPE_MAP", {}), \
         patch.object(brain_auth, "_OIDC_SUB_MAP", {}), \
         patch.object(brain_auth, "_email_lookup", return_value=(["bob", "family"], ["bob"])):
        assert effective_user("family") == "family"
