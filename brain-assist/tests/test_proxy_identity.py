# SPDX-License-Identifier: AGPL-3.0-only
"""Trusted-proxy identity (web chat in the dashboard, auth.principal_from_headers).

Fictional users only: alice (human), bob (human), home (shared group of both).
"""
import json
import os

import httpx
import pytest

from assist import auth, config

SECRET = "s" * 40

USERS = [
    {"user_id": "alice", "display_name": "Alice", "kind": "human", "memberships": ["home"]},
    {"user_id": "bob", "display_name": "Bob", "kind": "human", "memberships": ["home"]},
    {"user_id": "home", "display_name": "Home", "kind": "shared"},
    {"user_id": "helper", "display_name": "Helper", "kind": "agent"},
]
EMAILS = {
    "alice@example.org": {"user_id": "alice", "scopes": ["alice", "home", "helper"], "kind": "human"},
    "bob@example.org": {"user_id": "bob", "scopes": ["bob", "home"], "kind": "human"},
}


@pytest.fixture
def proxied(fake, monkeypatch):
    monkeypatch.setenv("ASSIST_PROXY_SECRET", SECRET)
    fake.users = USERS
    seen = []

    def by_email(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        email = req.url.path.rsplit("/", 1)[-1]
        from urllib.parse import unquote
        return httpx.Response(200, json=EMAILS.get(unquote(email), {"user_id": None, "scopes": []}))

    for e in list(EMAILS) + ["eve@example.org"]:
        fake.routes[f"GET mem0/v1/users/by-email/{e}"] = by_email
    fake.by_email_calls = seen
    return fake


def hdr(email=None, secret=SECRET):
    h = {}
    if secret is not None:
        h["X-Brain-Proxy-Secret"] = secret
    if email is not None:
        h["X-Forwarded-Email"] = email
    return h


def test_proxy_identity_resolves_user_and_scope(client, proxied):
    r = client.get("/v1/me", headers=hdr("Alice@Example.org"))
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["user_id"] == "alice"
    assert d["scope"] == ["alice", "home", "helper"]
    assert d["declared_scope"] == "alice+home"          # agents are not "declared"
    assert d["token_name"] == "web:alice"
    # service token towards mem0-api, never the e-mail as a credential
    call = proxied.by_email_calls[0]
    assert call.headers["authorization"] == "Bearer svc"
    # cached: a second request does not ask the registry again
    client.get("/v1/me", headers=hdr("alice@example.org"))
    assert len(proxied.by_email_calls) == 1


def test_email_without_secret_is_ignored(client, proxied):
    r = client.get("/v1/me", headers=hdr("alice@example.org", secret=None))
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "auth.missing"
    assert not proxied.by_email_calls


def test_wrong_secret_is_ignored(client, proxied):
    r = client.get("/v1/me", headers=hdr("alice@example.org", secret="x" * 40))
    assert r.status_code == 401
    assert not proxied.by_email_calls


def test_feature_off_without_secret_configured(client, proxied, monkeypatch):
    monkeypatch.delenv("ASSIST_PROXY_SECRET")
    r = client.get("/v1/me", headers=hdr("alice@example.org"))
    assert r.status_code == 401
    assert not proxied.by_email_calls


def test_short_secret_disables_feature(client, proxied, monkeypatch):
    monkeypatch.setenv("ASSIST_PROXY_SECRET", "short")
    r = client.get("/v1/me", headers=hdr("alice@example.org", secret="short"))
    assert r.status_code == 401
    assert not proxied.by_email_calls


def test_proxy_without_identity_401(client, proxied):
    r = client.get("/v1/me", headers=hdr(None))
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "auth.identity_missing"


def test_unknown_identity_401(client, proxied):
    r = client.get("/v1/me", headers=hdr("eve@example.org"))
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "auth.identity_unknown"


def test_bearer_wins_over_proxy_identity(client, proxied):
    proxied.add_token("sbmcp_bob", "bob+home", ["bob", "home"])
    r = client.get("/v1/me", headers={**hdr("alice@example.org"), "Authorization": "Bearer sbmcp_bob"})
    assert r.json()["user_id"] == "bob"


def test_history_is_per_user_with_shared_group(client, proxied):
    """bob sees his own and the group's conversations, never alice's own."""
    a = client.post("/v1/history/conversations", json={"title": "alice only"},
                    headers=hdr("alice@example.org")).json()
    rg = client.post("/v1/history/conversations", json={"title": "for home", "owner": "home"},
                     headers=hdr("alice@example.org"))
    assert rg.status_code == 201, rg.text
    g = rg.json()
    b = client.post("/v1/history/conversations", json={"title": "bob only"},
                    headers=hdr("bob@example.org")).json()
    seen = {c["id"] for c in client.get("/v1/history/conversations?category=chat",
                                         headers=hdr("bob@example.org")).json()["results"]}
    assert seen == {g["id"], b["id"]}
    assert client.get(f"/v1/history/conversations/{a['id']}",
                      headers=hdr("bob@example.org")).status_code == 404


def test_assistant_name_in_me(client, proxied, monkeypatch):
    monkeypatch.delenv("ASSISTANT_NAME", raising=False)
    config.reset()
    assert client.get("/v1/me", headers=hdr("alice@example.org")).json()["assistant_name"] == "ERI"
    monkeypatch.setenv("ASSISTANT_NAME", "Ada")
    config.reset()
    assert client.get("/v1/me", headers=hdr("alice@example.org")).json()["assistant_name"] == "Ada"


def test_websocket_accepts_proxy_identity(client, proxied):
    with client.websocket_connect("/v1/assist/ws", headers=hdr("bob@example.org")) as ws:
        ws.send_text(json.dumps({"type": "hello", "client": "chat", "tts": False}))
        ready = json.loads(ws.receive_text())
        assert ready["type"] == "ready"
        assert ready["profile"]["user_id"] == "bob"


def test_websocket_email_without_secret_needs_token(client, proxied):
    with client.websocket_connect("/v1/assist/ws", headers=hdr("bob@example.org", secret=None)) as ws:
        ws.send_text(json.dumps({"type": "hello", "client": "chat"}))
        msg = json.loads(ws.receive_text())
        assert msg["type"] == "error" and msg["code"] == "auth.missing"


def test_env_not_leaked(proxied):
    assert os.environ["ASSIST_PROXY_SECRET"] == SECRET
    auth.reset_cache()


def test_registry_refuses_lookup_explicit_map_is_used(client, fake, monkeypatch):
    """A BRAIN_REST_TOKEN that is not a service token: by-email answers 403,
    and only ASSIST_PROXY_IDENTITIES can name the person (never a guess)."""
    monkeypatch.setenv("ASSIST_PROXY_SECRET", SECRET)
    fake.users = USERS
    fake.routes["GET mem0/v1/users/by-email/bob@example.org"] = \
        lambda req: httpx.Response(403, json={"detail": "internal route"})
    fake.routes["GET mem0/v1/users/by-email/carol@example.org"] = \
        lambda req: httpx.Response(403, json={"detail": "internal route"})
    monkeypatch.setenv("ASSIST_PROXY_IDENTITIES", "alice@example.org=alice+home; Bob@Example.org = bob+home")
    d = client.get("/v1/me", headers=hdr("bob@example.org")).json()
    assert d["user_id"] == "bob" and d["scope"] == ["bob", "home"]
    r = client.get("/v1/me", headers=hdr("carol@example.org"))
    assert r.status_code == 401 and r.json()["error"]["code"] == "auth.identity_unknown"


def test_registry_down_is_503_not_a_fallback(client, fake, monkeypatch):
    monkeypatch.setenv("ASSIST_PROXY_SECRET", SECRET)
    monkeypatch.setenv("ASSIST_PROXY_IDENTITIES", "bob@example.org=bob")
    fake.routes["GET mem0/v1/users/by-email/bob@example.org"] = lambda req: httpx.Response(500)
    r = client.get("/v1/me", headers=hdr("bob@example.org"))
    assert r.status_code == 503
