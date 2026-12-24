# SPDX-License-Identifier: MPL-2.0
"""The pass-through to the web-search gateway's admin API: administrators only, a fixed list of paths, the token never leaves."""
import httpx
import pytest

from conftest import bearer

A, B = bearer("sbmcp_alice"), bearer("sbmcp_bob")
TOKEN = "gateway-admin-token-0123456789"


@pytest.fixture
def adm(fake, monkeypatch):
    fake.users = [
        {"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True, "memberships": ["family"]},
        {"user_id": "bob", "display_name": "Bob", "kind": "human", "memberships": ["family"]},
    ]
    fake.add_token("sbmcp_alice", "alice", ["alice"])
    fake.add_token("sbmcp_bob", "bob", ["bob"])
    monkeypatch.setenv("SEARCH_ADMIN_URL", "http://search-admin:8812")
    monkeypatch.setenv("SEARCH_ADMIN_TOKEN", TOKEN)
    monkeypatch.delenv("SEARCH_ADMIN_TOKEN_FILE", raising=False)
    from assist import brain
    brain.reset_cache()
    return fake


def test_it_needs_a_login_and_an_administrator(client, adm):
    assert client.get("/v1/app/search-admin/state").status_code == 401
    assert client.get("/v1/app/search-admin/state", headers=B).status_code == 403
    assert adm.paths().count("GET search-admin/admin/v1/state") == 0


def test_it_forwards_with_the_admin_token_and_nothing_else(client, adm):
    seen = {}

    def h(req: httpx.Request):
        seen["auth"], seen["cookie"] = req.headers.get("authorization"), req.headers.get("cookie")
        return httpx.Response(200, json={"config_version": 3})
    adm.routes["GET search-admin/admin/v1/state"] = h
    r = client.get("/v1/app/search-admin/state", headers={**A, "Cookie": "session=secret"})
    assert r.status_code == 200 and r.json() == {"config_version": 3}
    assert seen == {"auth": f"Bearer {TOKEN}", "cookie": None}
    assert TOKEN not in r.text and "authorization" not in {k.lower() for k in r.headers}


def test_put_and_status_codes_pass_through(client, adm):
    adm.routes["PUT search-admin/admin/v1/config"] = lambda req: httpx.Response(
        422, json={"error": "invalid_config", "message": "routing.policy: use free_first or api_first"})
    r = client.put("/v1/app/search-admin/config", headers=A, json={"overlay": {"routing": {"policy": "x"}}})
    assert r.status_code == 422 and r.json()["error"] == "invalid_config"
    assert client.put("/v1/app/search-admin/config", headers=A, content=b"not json").status_code == 400


def test_only_the_gateways_admin_paths_exist(client, adm):
    for bad in ("metrics", "admin/v1/state", "tokens/Bad_Name", "config/versions/1"):
        assert client.get(f"/v1/app/search-admin/{bad}", headers=A).status_code in (404, 405), bad
    assert not any("search-admin" in p for p in adm.paths())


def test_it_says_when_it_is_not_set_up_or_down(client, adm, monkeypatch):
    adm.routes["GET search-admin/admin/v1/usage"] = lambda req: (_ for _ in ()).throw(httpx.ConnectError("boom"))
    r = client.get("/v1/app/search-admin/usage", headers=A)
    assert r.status_code == 502 and "search-admin" not in r.text
    monkeypatch.delenv("SEARCH_ADMIN_URL")
    r = client.get("/v1/app/search-admin/usage", headers=A)
    assert r.status_code == 503 and r.json()["error"]["code"] == "not_configured"


def test_a_refused_admin_token_is_not_a_session_problem(client, adm):
    adm.routes["GET search-admin/admin/v1/state"] = lambda req: httpx.Response(401, json={"error": "unauthorized"})
    r = client.get("/v1/app/search-admin/state", headers=A)
    assert r.status_code == 502 and r.json()["error"]["code"] == "gateway_auth"
