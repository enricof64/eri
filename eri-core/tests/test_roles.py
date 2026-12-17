# SPDX-License-Identifier: MPL-2.0
"""Role selection (ERI_ROLES) and what each role is given."""
import pytest

from eri_core import roles
from eri_core.__main__ import main, selected


def test_default_and_all_are_the_four_services_without_the_gate():
    assert roles.parse_roles(None) == ["rag", "api", "mcp", "dashboard"]
    assert roles.parse_roles("") == roles.parse_roles("all") == roles.parse_roles("  ")
    assert "auth" not in roles.parse_roles("all")


def test_a_subset_keeps_start_order_whatever_the_order_written():
    assert roles.parse_roles("mcp") == ["mcp"]
    assert roles.parse_roles("dashboard, api ; rag") == ["rag", "api", "dashboard"]
    assert roles.parse_roles("all,auth") == ["rag", "api", "mcp", "dashboard", "auth"]
    assert roles.parse_roles("API,Api") == ["api"]


def test_an_unknown_role_is_refused_not_ignored():
    with pytest.raises(roles.RoleError, match="unknown role 'ingest'"):
        roles.parse_roles("api,ingest")


def test_ingest_is_not_a_role():
    assert "ingest" not in roles.ROLES


def test_auth_is_never_half_configured(monkeypatch, capsys):
    for k in roles.AUTH_NEEDS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("ERI_ROLES", "auth")
    with pytest.raises(roles.RoleError, match="OIDC_ISSUER_URL"):
        selected()
    assert main(["--plan"]) == 2
    assert "never started half configured" in capsys.readouterr().err
    for k in roles.AUTH_NEEDS:
        monkeypatch.setenv(k, "x")
    assert selected() == ["auth"]


def test_plan_lists_roles_and_ports(monkeypatch, capsys):
    monkeypatch.setenv("ERI_ROLES", "mcp,rag")
    assert main(["--plan"]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert [ln.split("\t")[0] for ln in lines] == ["rag", "mcp"]
    assert "8766,8767,8776,8777" in lines[1]


BASE = {"PATH": "/usr/bin", "POSTGRES_PASSWORD": "pw", "BRAIN_REST_TOKEN": "t", "BRAIN_ADMIN_TOKEN": "adm",
        "GOOGLE_OAUTH_CLIENT_SECRET_FILE": "/x", "PAPERLESS_TOKEN": "pl", "OIDC_CLIENT_SECRET": "cs",
        "OIDC_ISSUER_URL": "https://idp.example", "MCP_AUTH_MODE": "", "ERI_MODULES": "memory"}


def test_the_api_gets_the_whole_environment():
    assert roles.api_env(BASE) == BASE


def test_rag_and_mcp_do_not_inherit_the_connector_keys():
    for fn in (roles.rag_env, roles.mcp_env, roles.dashboard_env):
        out = fn(BASE)
        assert "PAPERLESS_TOKEN" not in out and "GOOGLE_OAUTH_CLIENT_SECRET_FILE" not in out, fn.__name__
    assert "POSTGRES_PASSWORD" in roles.rag_env(BASE)
    # the exposed role does not get the database password, nor the dashboard's admin token
    mcp = roles.mcp_env(BASE)
    assert "POSTGRES_PASSWORD" not in mcp and "BRAIN_ADMIN_TOKEN" not in mcp
    assert mcp["BRAIN_REST_TOKEN"] == "t"


def test_mcp_environment_is_what_the_compose_service_would_pass():
    out = roles.mcp_env(BASE)
    assert out["AUTH_MODE"] == "bearer"            # MCP_AUTH_MODE empty -> `${MCP_AUTH_MODE:-bearer}`
    assert out["OIDC_ISSUER"] == "https://idp.example"
    assert out["MCP_ENDPOINTS"] == "brain,coding"  # unset -> compose default
    assert out["MCP_OAUTH"] == "auto" and out["OIDC_REQUIRE_VERIFIED_EMAIL"] == "strict" and out["BRAIN_DEFAULT_USER"] == "owner"
    assert roles.mcp_env({**BASE, "MCP_AUTH_MODE": "oidc", "MCP_ENDPOINTS": "brain"})["AUTH_MODE"] == "oidc"
    assert roles.mcp_env({**BASE, "MCP_ENDPOINTS": "brain"})["MCP_ENDPOINTS"] == "brain"
    # a container that already uses the server's own names (ERI_ROLES=mcp run on its own) keeps them
    assert roles.mcp_env({"AUTH_MODE": "oidc", "OIDC_ISSUER": "https://x"})["AUTH_MODE"] == "oidc"
    assert roles.mcp_env({"AUTH_MODE": "oidc", "OIDC_ISSUER": "https://x"})["OIDC_ISSUER"] == "https://x"


def test_dashboard_gets_what_the_start_script_needs():
    out = roles.dashboard_env({**BASE, "ASSIST_PROXY_SECRET": "s", "MAP_TILE_URL": "u"})
    assert out["BRAIN_ADMIN_TOKEN"] == "adm" and out["ASSIST_PROXY_SECRET"] == "s" and out["MAP_TILE_URL"] == "u"
    assert out["VOICE_URL"].startswith("http://") and "pid /run/eri-web/nginx.pid" in out["NGINX_GLOBALS"] and out["NGINX_ARGS"] == "-e stderr"
    assert "POSTGRES_PASSWORD" not in out


def test_auth_environment_points_at_the_local_identity_port():
    env = {"OIDC_ISSUER_URL": "https://idp.example", "OIDC_CLIENT_ID": "c", "OIDC_CLIENT_SECRET": "s",
           "BRAIN_COOKIE_SECRET": "k", "OIDC_REDIRECT_URL": "https://eri.example/oauth2/callback", "BRAIN_ADMIN_TOKEN": "adm"}
    out = roles.auth_env(env)
    assert out["OAUTH2_PROXY_UPSTREAMS"] == "http://127.0.0.1:8770"
    assert out["OAUTH2_PROXY_EMAIL_DOMAINS"] == "unset.invalid" and out["OAUTH2_PROXY_COOKIE_SECURE"] == "true"
    assert "BRAIN_ADMIN_TOKEN" not in out and out["OAUTH2_PROXY_CLIENT_SECRET"] == "s"
    assert roles.auth_missing(env) == []


def test_every_role_but_the_api_has_an_account_of_its_own():
    users = {n: r.user for n, r in roles.ROLES.items()}
    assert users["api"] is None   # unchanged: it reads the connector key (mode 600), as the API image always has
    others = [u for n, u in users.items() if n != "api"]
    assert all(others) and len(set(others)) == len(others)
