# SPDX-License-Identifier: MPL-2.0
"""Dedicated MCP credentials, end to end through the real app, the real front door and the real actor resolver
(docs/dev/mcp-token-scoping.md): a preset token behaves exactly like today's service token on the routes of its MCP, and gets
403 `token.preset` on everything else (administration, minting, erase/export, grants, connectors, other internal routes)."""
import hashlib
import time

import pytest

import conftest
from conftest import ADMIN_TOKEN, ALICE_MAIL, CALLERS, T_SERVICE, bearer, srv

T_BRAIN = "sbmcp_test_mcp_brain_a"       # gitleaks:allow
T_CODING = "sbmcp_test_mcp_coding_a"     # gitleaks:allow
BARE = "ab" * 24                     # the bare-hex BRAIN_REST_TOKEN the MCPs hold today
PRESET = {T_BRAIN: ("mcp-brain-a", "brain"), T_CODING: ("mcp-coding-a", "coding")}


@pytest.fixture(autouse=True)
def _presets(_world):
    import rest_auth
    from brain_core.auth import deps as auth_deps
    from brain_core.auth.actor import ActorResolver, AuthConfig

    def verify(token):
        if token in PRESET:
            return {"valid": True, "name": PRESET[token][0], "user_scope": "all", "allowed_scopes": ["all"],
                    "primary": "alice"}
        return conftest._verify(token)

    auth_deps.set_resolver(ActorResolver(
        srv.registry, AuthConfig(admin_token=ADMIN_TOKEN, rest_token=BARE, trust_identity_header=True, allow_anonymous=False),
        mcp_verifier=verify))
    now = time.time()
    rest_auth._cache[hashlib.sha256(BARE.encode()).hexdigest()] = (time.time() + 3600, "all")
    for tok, (_n, preset) in PRESET.items():
        h = hashlib.sha256(tok.encode()).hexdigest()
        rest_auth._cache[h] = (now + 3600, "all")
        rest_auth._presets[h] = preset
    yield
    for tok in PRESET:
        rest_auth._presets.pop(hashlib.sha256(tok.encode()).hexdigest(), None)


def _same_as_service(client, method, path, tok, **kw):
    a = client.request(method, path, headers=bearer(tok), **kw)
    b = client.request(method, path, headers=bearer(BARE), **kw)
    assert a.status_code == b.status_code, (path, a.status_code, b.status_code, a.text[:200])
    return a, b


def test_the_brain_preset_is_the_service_identity_on_the_routes_the_brain_mcp_uses(client):
    # the full registry (a plain MCP token would get a scoped one) and the OIDC lookup (a plain MCP token gets 403)
    a, b = _same_as_service(client, "GET", "/v1/users/?active=true", T_BRAIN)
    assert a.status_code == 200 and a.json()["scoped"] is False and a.json() == b.json()
    a, b = _same_as_service(client, "GET", f"/v1/users/by-email/{ALICE_MAIL}", T_BRAIN)
    assert a.status_code == 200 and a.json() == b.json()
    for path in ("/v1/memories/?user_id=alice", "/v1/journal/?user_id=alice", "/v1/location/current?user_id=alice"):
        _same_as_service(client, "GET", path, T_BRAIN)


def test_the_coding_preset_is_the_service_identity_on_the_internal_space_reads(client):
    r, _ = _same_as_service(client, "GET", "/v1/internal/spaces/sp1/context?as_user=alice", T_CODING)
    assert r.headers.get("X-Error-Code") != "token.preset"          # the front door let it through
    _same_as_service(client, "GET", "/v1/internal/spaces/sp1/projects?as_user=alice", T_CODING)
    _same_as_service(client, "GET", f"/v1/users/by-email/{ALICE_MAIL}", T_CODING)


FORBIDDEN = [
    ("POST", "/v1/mcp-tokens/", {"json": {"name": "x1"}}), ("GET", "/v1/mcp-tokens/", {}), ("DELETE", "/v1/mcp-tokens/1", {}),
    ("GET", "/v1/admin/instance", {}), ("PATCH", "/v1/admin/instance", {"json": {}}), ("POST", "/v1/admin/erase", {"json": {}}),
    ("GET", "/v1/admin/export/user/alice", {}), ("GET", "/v1/me/export", {}),
    ("POST", "/v1/memory-access/grants", {"json": {}}), ("POST", "/v1/users/alice/grants", {"json": {}}),
    ("POST", "/v1/users/", {"json": {}}), ("POST", "/v1/users/alice/google/connect", {"json": {}}),
    ("GET", "/v1/internal/groups/family/members", {}), ("GET", "/v1/internal/erased-users", {}), ("GET", "/v1/internal/forgotten-docs", {}),
    ("GET", "/v1/internal/notes/abc", {}), ("POST", "/v1/internal/spaces/sp1/projects?as_user=alice", {"json": {}}),
]


@pytest.mark.parametrize("tok", [T_BRAIN, T_CODING])
@pytest.mark.parametrize("method,path,kw", FORBIDDEN)
def test_forbidden_routes_answer_403_token_preset(client, tok, method, path, kw):
    r = client.request(method, path, headers=bearer(tok), **kw)
    assert r.status_code == 403 and r.headers.get("X-Error-Code") == "token.preset", (path, r.status_code, r.text[:200])


def test_the_bare_service_token_is_not_narrowed(client):
    for method, path, kw in FORBIDDEN:
        r = client.request(method, path, headers=bearer(BARE), **kw)
        assert r.headers.get("X-Error-Code") != "token.preset", path


def test_the_public_minting_route_refuses_the_reserved_names(client):
    for name in ("mcp-brain-a", "mcp-coding-b", "mcp-combined-a"):
        r = client.post("/v1/mcp-tokens/", headers=CALLERS["admin-token"], json={"name": name, "user_scope": "all"})
        assert r.status_code == 422 and r.headers.get("X-Error-Code") == "token.reserved_name", name
    ok = client.post("/v1/mcp-tokens/", headers=CALLERS["admin-token"], json={"name": "mcp-brain", "user_scope": "all"})
    assert ok.status_code != 422 or ok.headers.get("X-Error-Code") != "token.reserved_name"


def test_a_personal_token_with_a_reserved_name_is_not_a_service_actor():
    """The Actor rule needs scope `all` and no space: a person's token never turns into the service identity."""
    from brain_core.auth.actor import ActorResolver, AuthConfig
    reg = srv.registry

    def verify(token):
        return {"valid": True, "name": "mcp-brain-a", "user_scope": "bob+family", "allowed_scopes": ["bob", "family"],
                "primary": "bob"}
    res = ActorResolver(reg, AuthConfig(rest_token=""), mcp_verifier=verify)
    act = res.resolve_headers({"authorization": "Bearer sbmcp_whatever"}, "/v1/memories/")
    assert act.via == "mcp-token" and not act.service
    res2 = ActorResolver(reg, AuthConfig(rest_token=""), mcp_verifier=lambda t: {
        "valid": True, "name": "mcp-brain-a", "user_scope": "all", "allowed_scopes": ["all"], "primary": "alice",
        "capabilities": ["code.capture"]})
    act2 = res2.resolve_headers({"authorization": "Bearer sbmcp_whatever"}, "/v1/memories/")
    assert not act2.service and act2.via == "mcp-token"
