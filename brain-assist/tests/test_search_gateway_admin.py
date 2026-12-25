# SPDX-License-Identifier: MPL-2.0
"""The ERI Search settings page backend: off unless configured, administrator from the dashboard only, a faithful forward of a
fixed set of calls, and no secret ever coming back. The gateway is answered by httpx.MockTransport; people and keys are invented."""
import httpx
import pytest

SECRET = "s" * 40
ADMIN_TOKEN = "adm-invented-token-0001"
EMAILS = {"alice@example.org": {"user_id": "alice", "scopes": ["alice"]}, "bob@example.org": {"user_id": "bob", "scopes": ["bob"]}}
ALICE = {"X-Brain-Proxy-Secret": SECRET, "X-Forwarded-Email": "alice@example.org"}
BOB = {"X-Brain-Proxy-Secret": SECRET, "X-Forwarded-Email": "bob@example.org"}
VIEW = {"effective": {"policy": "api_first", "providers": [{"name": "brave", "key_env": "BRAVE_API_KEY", "key_present": True}]},
        "saved": {}, "can_save": True, "restart_required": False}


@pytest.fixture
def env(fake, monkeypatch):
    monkeypatch.setenv("ASSIST_PROXY_SECRET", SECRET)
    monkeypatch.setenv("ERI_SEARCH_URL", "http://gw:8811")
    monkeypatch.setenv("ERI_SEARCH_ADMIN_TOKEN", ADMIN_TOKEN)
    from assist import config
    config.reset()
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True},
                  {"user_id": "bob", "display_name": "Bob", "kind": "human"}]
    for e in EMAILS:
        fake.routes[f"GET mem0/v1/users/by-email/{e}"] = (lambda e: lambda req: httpx.Response(200, json=EMAILS[e]))(e)
    return fake


def test_off_when_not_configured(client, fake, monkeypatch):
    monkeypatch.setenv("ASSIST_PROXY_SECRET", SECRET)
    monkeypatch.delenv("ERI_SEARCH_URL", raising=False)
    monkeypatch.delenv("ERI_SEARCH_ADMIN_TOKEN", raising=False)
    from assist import config
    config.reset()
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True}]
    fake.routes["GET mem0/v1/users/by-email/alice@example.org"] = lambda r: httpx.Response(200, json=EMAILS["alice@example.org"])
    r = client.get("/v1/app/search/gateway", headers=ALICE)
    assert r.status_code == 404 and r.json()["error"]["code"] == "search_gateway.off"


def test_only_an_administrator(client, env):
    r = client.get("/v1/app/search/gateway", headers=BOB)
    assert r.status_code == 403 and "admin_only" in r.text


def test_get_forwards_with_the_admin_token_and_shows_no_secret(client, env):
    seen = []
    env.routes["GET gw/v1/admin/settings"] = lambda req: (seen.append(req), httpx.Response(200, json=VIEW))[1]
    r = client.get("/v1/app/search/gateway", headers=ALICE)
    assert r.status_code == 200 and r.json()["effective"]["providers"][0]["key_env"] == "BRAVE_API_KEY"
    assert seen[0].headers["authorization"] == f"Bearer {ADMIN_TOKEN}"
    assert ADMIN_TOKEN not in r.text


def test_put_forwards_the_body_and_a_refusal_keeps_the_gateways_words(client, env):
    got = []
    env.routes["PUT gw/v1/admin/settings"] = lambda req: (got.append(req.content), httpx.Response(200, json={"saved": True, "restart_required": True}))[1]
    r = client.put("/v1/app/search/gateway", json={"providers": {"brave": {"daily_cap": 5}}}, headers=ALICE)
    assert r.status_code == 200 and r.json()["restart_required"] is True and b"daily_cap" in got[0]
    env.routes["PUT gw/v1/admin/settings"] = lambda req: httpx.Response(
        400, json={"error": "bad_request", "message": "providers.brave.key_env: a secret name"})
    r = client.put("/v1/app/search/gateway", json={"providers": {"brave": {"key_env": "x"}}}, headers=ALICE)
    assert r.status_code == 400 and "key_env" in r.text


def test_gateway_down_or_refusing_is_a_clean_502(client, env):
    env.routes["GET gw/v1/admin/usage"] = lambda req: httpx.Response(401, json={})
    assert client.get("/v1/app/search/gateway/usage", headers=ALICE).status_code == 502
    def boom(req):
        raise httpx.ConnectError("down")
    env.routes["GET gw/v1/admin/tokens"] = boom
    r = client.get("/v1/app/search/gateway/tokens", headers=ALICE)
    assert r.status_code == 502 and ADMIN_TOKEN not in r.text


def test_token_routes_validate_the_name(client, env):
    env.routes["DELETE gw/v1/admin/tokens/ext-chat"] = lambda req: httpx.Response(200, json={"revoked": "ext-chat"})
    assert client.delete("/v1/app/search/gateway/tokens/ext-chat", headers=ALICE).status_code == 200
    assert client.delete("/v1/app/search/gateway/tokens/Bad%20Name", headers=ALICE).status_code == 400
