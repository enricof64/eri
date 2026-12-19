# SPDX-License-Identifier: MPL-2.0
"""The MCP OAuth front reads any OIDC provider's endpoints (ADR 0007): env
override > discovery document > Pocket ID's paths (the old hard-coded ones)."""
import pytest

brain_oauth = pytest.importorskip("brain_oauth")

ISS = "https://kc.example.test/realms/acme"
DISC = {"issuer": ISS, "authorization_endpoint": f"{ISS}/protocol/openid-connect/auth",
        "token_endpoint": f"{ISS}/protocol/openid-connect/token",
        "jwks_uri": f"{ISS}/protocol/openid-connect/certs"}


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    brain_oauth._endpoints_cache.clear()
    for v in ("OIDC_AUTHORIZATION_ENDPOINT", "OIDC_TOKEN_ENDPOINT", "OIDC_JWKS_URI"):
        monkeypatch.delenv(v, raising=False)
    yield
    brain_oauth._endpoints_cache.clear()


def test_discovery_wins_over_the_pocket_id_paths():
    ep = brain_oauth.oidc_endpoints(ISS, fetch=lambda u: DISC)
    assert ep == {k: DISC[k] for k in ("authorization_endpoint", "token_endpoint", "jwks_uri")}


def test_env_overrides_discovery(monkeypatch):
    monkeypatch.setenv("OIDC_TOKEN_ENDPOINT", "https://proxy.test/token")
    ep = brain_oauth.oidc_endpoints(ISS, fetch=lambda u: DISC)
    assert ep["token_endpoint"] == "https://proxy.test/token"
    assert ep["jwks_uri"] == DISC["jwks_uri"]


def test_unreachable_or_mismatched_discovery_falls_back_to_pocket_id_paths():
    def boom(u):
        raise OSError("down")
    iss = "https://auth.example.test"
    ep = brain_oauth.oidc_endpoints(iss, fetch=boom)
    assert ep == {"authorization_endpoint": f"{iss}/authorize", "token_endpoint": f"{iss}/api/oidc/token",
                  "jwks_uri": f"{iss}/.well-known/jwks.json"}
    brain_oauth._endpoints_cache.clear()
    ep = brain_oauth.oidc_endpoints(iss, fetch=lambda u: {**DISC, "issuer": "https://evil.test"})
    assert ep["jwks_uri"] == f"{iss}/.well-known/jwks.json"


def _oidc_env(monkeypatch):
    monkeypatch.setenv("OIDC_ISSUER", ISS)
    monkeypatch.setenv("OIDC_CLIENT_ID", "cid")
    monkeypatch.setenv("OIDC_CLIENT_SECRET", "csecret")
    monkeypatch.setenv("OIDC_AUTHORIZATION_ENDPOINT", f"{ISS}/authorize")
    monkeypatch.setenv("OIDC_TOKEN_ENDPOINT", f"{ISS}/token")
    monkeypatch.setenv("OIDC_JWKS_URI", f"{ISS}/jwks")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://mcp.example.test")


def test_forward_resource_off_by_default(monkeypatch):
    pytest.importorskip("fastmcp")
    _oidc_env(monkeypatch)
    monkeypatch.delenv("OIDC_FORWARD_RESOURCE", raising=False)
    assert brain_oauth.build_auth("t", [], mode="oidc")._forward_resource is False


@pytest.mark.parametrize("val", ["1", "true", "TRUE"])
def test_forward_resource_env_on(monkeypatch, val):
    pytest.importorskip("fastmcp")
    _oidc_env(monkeypatch)
    monkeypatch.setenv("OIDC_FORWARD_RESOURCE", val)
    assert brain_oauth.build_auth("t", [], mode="oidc")._forward_resource is True


def test_upstream_authorization_url_has_no_resource(monkeypatch):
    pytest.importorskip("fastmcp")
    _oidc_env(monkeypatch)
    monkeypatch.delenv("OIDC_FORWARD_RESOURCE", raising=False)
    proxy = brain_oauth.build_auth("t", [], mode="oidc")
    from urllib.parse import parse_qs, urlparse
    for forward, expect in ((False, False), (True, True)):
        proxy._forward_resource = forward
        url = proxy._build_upstream_authorize_url(
            "txn1", {"scope": "openid", "resource": "https://mcp.example.test/mcp"})
        assert ("resource" in parse_qs(urlparse(url).query)) is expect


def _token_handler(monkeypatch):
    pytest.importorskip("starlette")
    _oidc_env(monkeypatch)
    routes = {}

    class _Mcp:
        def custom_route(self, path, methods):
            def deco(fn):
                routes[path] = fn
                return fn
            return deco

    brain_oauth.register_oauth_routes(_Mcp(), mode="oidc-direct", public_base_url="https://mcp.example.test")
    return routes["/token"]


def _post(body: bytes, declared=None):
    from starlette.requests import Request
    sent = {"done": False}

    async def receive():
        if sent["done"]:
            return {"type": "http.disconnect"}
        sent["done"] = True
        return {"type": "http.request", "body": body, "more_body": False}

    headers = [(b"content-type", b"application/x-www-form-urlencoded"),
               (b"content-length", str(len(body) if declared is None else declared).encode())]
    return Request({"type": "http", "method": "POST", "path": "/token", "headers": headers,
                    "query_string": b""}, receive)


def test_token_passthrough_refuses_an_oversized_body(monkeypatch):
    import asyncio
    handler = _token_handler(monkeypatch)
    r = asyncio.run(handler(_post(b"x" * (brain_oauth.TOKEN_BODY_MAX + 1))))
    assert r.status_code == 413
    r = asyncio.run(handler(_post(b"grant_type=authorization_code", declared=10 * 1024 * 1024)))
    assert r.status_code == 413
