# SPDX-License-Identifier: AGPL-3.0-only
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
