# SPDX-License-Identifier: AGPL-3.0-only
"""OAuth for remote MCP servers (SPEC §247): the MCP authorization flow against
an in-process fake provider (tests/fake_oauth.py). No socket, no real vendor.
Fictional people: alice (owner, web session), bob, carol."""
import asyncio
import json
import logging
import sqlite3
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

import fake_oauth as fo
from conftest import bearer

from assist.mcp_client import crypto, netguard, oauth, protocol, registry, store

SECRET = "s" * 40
KEY = "k" * 40
PUBLIC = "93.184.216.34"
WEB = {"alice": {"X-Brain-Proxy-Secret": SECRET, "X-Forwarded-Email": "alice@example.org"},
       "bob": {"X-Brain-Proxy-Secret": SECRET, "X-Forwarded-Email": "bob@example.org"},
       "carol": {"X-Brain-Proxy-Secret": SECRET, "X-Forwarded-Email": "carol@example.org"}}
EMAILS = {"alice@example.org": "alice", "bob@example.org": "bob", "carol@example.org": "carol"}
RESOLVE = {fo.MCP_HOST: PUBLIC, fo.AS_HOST: PUBLIC, "internal.example.test": "172.16.0.5",
           "meta.example.test": "169.254.169.254", "loop.example.test": "127.0.0.1"}


@pytest.fixture
def env(fake, monkeypatch, tmp_path):
    fake.users = [{"user_id": u, "display_name": u.capitalize(), "kind": "human", "memberships": []}
                  for u in ("alice", "bob", "carol")]
    for u in ("alice", "bob", "carol"):
        fake.add_token(f"sbmcp_{u}", u, [u], name=f"app-{u}")

    def by_email(req):
        from urllib.parse import unquote
        uid = EMAILS.get(unquote(req.url.path.rsplit("/", 1)[-1]))
        return httpx.Response(200, json={"user_id": uid, "scopes": [uid] if uid else []})
    for e in EMAILS:
        fake.routes[f"GET mem0/v1/users/by-email/{e}"] = by_email
    monkeypatch.setenv("MCP_STORE", str(tmp_path / "mcp.sqlite"))
    monkeypatch.setenv("MCP_OWNERS", "alice,bob")
    monkeypatch.setenv("MAIL_OWNERS", "alice")
    monkeypatch.setenv("MCP_SECRET_KEY", KEY)
    monkeypatch.setenv("ASSIST_PROXY_SECRET", SECRET)
    monkeypatch.setenv("WEB_PUBLIC_URL", "https://brain.example.org")
    monkeypatch.setenv("OPS_APPROVALS_STORE", str(tmp_path / "approvals.sqlite"))
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "")
    monkeypatch.delenv("MCP_ALLOWED_NETWORKS", raising=False)
    monkeypatch.delenv("MCP_ALLOWED_HOSTS", raising=False)
    monkeypatch.delenv("MCP_OAUTH_ALLOW_HTTP", raising=False)
    monkeypatch.setattr(netguard, "RESOLVER", lambda host, port: [RESOLVE[host]] if host in RESOLVE else [])
    from assist import brain
    brain.reset_cache()
    f = fo.FakeOAuth()
    protocol.reset(f.transport())
    oauth.reset()
    sent = []

    async def fake_notify(user, payload, *a, **k):
        sent.append((user, payload))
    monkeypatch.setattr("assist.notify.notify", fake_notify)
    # the background tool discovery runs on another loop in tests: tests call registry.refresh themselves
    monkeypatch.setattr(registry, "_refresh_later", lambda sid: None)
    yield {"fo": f, "sent": sent, "tmp": tmp_path, "fake": fake}
    protocol.reset()
    oauth.reset()


def CODE(r):
    return r.json()["error"]["code"]


def add(client, who="alice", **kw):
    body = {"name": "Vendor", "url": fo.MCP_URL, "auth_type": "oauth", **kw}
    r = client.post("/v1/mcp/servers", json=body, headers=WEB[who])
    assert r.status_code == 201, r.text
    return r.json()


def connect(client, env, sid, who="alice"):
    r = client.post(f"/v1/mcp/servers/{sid}/oauth/start", headers=WEB[who])
    assert r.status_code == 200, r.text
    code, state, iss = env["fo"].authorize(r.json()["url"])
    body = {"state": state, "code": code}
    if iss:
        body["iss"] = iss
    return client.post("/v1/mcp/oauth/callback", json=body, headers=WEB[who])


def connected(client, env, **kw):
    s = add(client, **kw)
    r = connect(client, env, s["id"])
    assert r.status_code == 200, r.text
    return s["id"]


def dump_db(env):
    return b"".join(open(p, "rb").read() for p in env["tmp"].glob("mcp.sqlite*"))


# ── the happy path ──────────────────────────────────────────────────────────

def test_full_flow_with_dcr_pkce_resource_and_a_tool_call(client, env, caplog):
    f = env["fo"]
    s = add(client)
    assert s["auth_type"] == "oauth" and s["oauth"]["status"] == "pending" and s["tools_count"] == 0
    sid = s["id"]
    r = client.post(f"/v1/mcp/servers/{sid}/oauth/start", headers=WEB["alice"])
    assert r.status_code == 200
    q = parse_qs(urlsplit(r.json()["url"]).query)
    assert q["code_challenge_method"] == ["S256"] and q["resource"] == [fo.MCP_URL]
    assert q["redirect_uri"] == [fo.REDIRECT] and q["state"][0].startswith("mo1.")
    assert q["scope"] == ["read offline_access"]            # the challenge's scope, no more
    reg = f.registered
    assert reg["redirect_uris"] == [fo.REDIRECT] and reg["application_type"] == "web"
    assert reg["token_endpoint_auth_method"] == "none"
    code, state, iss = f.authorize(r.json()["url"])
    r = client.post("/v1/mcp/oauth/callback", json={"state": state, "code": code, "iss": iss}, headers=WEB["alice"])
    assert r.status_code == 200 and r.json()["oauth"]["status"] == "connected"
    tokreq = [x for x in f.log if x[2] == "/token"][0][3]
    assert tokreq["resource"] == fo.MCP_URL and tokreq["code_verifier"] and tokreq["redirect_uri"] == fo.REDIRECT
    # the tool list is discovered with the token, a call carries it
    asyncio.run(registry.refresh(sid))
    ok, text = asyncio.run(registry._call(store.get(sid), "ping", {}))
    assert ok and "pong" in text
    pub = client.get(f"/v1/mcp/servers/{sid}", headers=WEB["alice"]).json()
    assert pub["tools_count"] == 1 and pub["oauth"]["connected"] and pub["auth"]["configured"] is False


def test_account_label_comes_from_the_id_token(client, env):
    import base64
    claims = base64.urlsafe_b64encode(json.dumps({"email": "pat@vendor.example"}).encode()).decode().rstrip("=")
    env["fo"].id_token = f"x.{claims}.y"
    sid = connected(client, env)
    assert client.get(f"/v1/mcp/servers/{sid}", headers=WEB["alice"]).json()["oauth"]["account"] == "pat@vendor.example"


def test_manual_client_when_dcr_is_absent_and_a_secret_is_used(client, env):
    f = env["fo"]
    f.dcr = False
    f.add_client("my-client", "my-secret")
    s = add(client)
    r = client.post(f"/v1/mcp/servers/{s['id']}/oauth/start", headers=WEB["alice"])
    assert r.status_code == 409 and CODE(r) == "mcp_oauth.client_required"
    r = client.patch(f"/v1/mcp/servers/{s['id']}", headers=WEB["alice"],
                     json={"oauth": {"client_id": "my-client", "client_secret": "my-secret"}})
    assert r.status_code == 200 and r.json()["oauth"]["client_source"] == "manual"
    assert connect(client, env, s["id"]).status_code == 200
    assert "my-secret" not in json.dumps(client.get(f"/v1/mcp/servers/{s['id']}", headers=WEB["alice"]).json())


# ── state, redirect, replay ─────────────────────────────────────────────────

def test_state_replay_expiry_other_person_and_garbage(client, env, monkeypatch):
    f = env["fo"]
    s = add(client)
    sid = s["id"]
    url = client.post(f"/v1/mcp/servers/{sid}/oauth/start", headers=WEB["alice"]).json()["url"]
    code, state, iss = f.authorize(url)
    # somebody else's session cannot spend it
    r = client.post("/v1/mcp/oauth/callback", json={"state": state, "code": code, "iss": iss}, headers=WEB["bob"])
    assert r.status_code == 403
    # a made-up state
    assert client.post("/v1/mcp/oauth/callback", json={"state": "mo1.nope", "code": code, "iss": iss},
                       headers=WEB["alice"]).status_code == 403
    # a bearer token (an agent) is not a dashboard session
    assert client.post("/v1/mcp/oauth/callback", json={"state": state, "code": code, "iss": iss},
                       headers=bearer("sbmcp_alice")).status_code == 403
    ok = client.post("/v1/mcp/oauth/callback", json={"state": state, "code": code, "iss": iss}, headers=WEB["alice"])
    assert ok.status_code == 200
    again = client.post("/v1/mcp/oauth/callback", json={"state": state, "code": code, "iss": iss}, headers=WEB["alice"])
    assert again.status_code == 403                                           # single use
    # expiry
    url = client.post(f"/v1/mcp/servers/{sid}/oauth/start", headers=WEB["alice"]).json()["url"]
    code, state, iss = f.authorize(url)
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + oauth.STATE_TTL_S + 5)
    assert client.post("/v1/mcp/oauth/callback", json={"state": state, "code": code, "iss": iss},
                       headers=WEB["alice"]).status_code == 403


def test_state_is_stored_hashed_and_a_new_start_replaces_the_old_one(client, env):
    s = add(client)
    u1 = client.post(f"/v1/mcp/servers/{s['id']}/oauth/start", headers=WEB["alice"]).json()["url"]
    state1 = parse_qs(urlsplit(u1).query)["state"][0]
    assert state1.encode() not in dump_db(env)
    client.post(f"/v1/mcp/servers/{s['id']}/oauth/start", headers=WEB["alice"])
    code, st, iss = env["fo"].authorize(u1)
    assert client.post("/v1/mcp/oauth/callback", json={"state": st, "code": code, "iss": iss},
                       headers=WEB["alice"]).status_code == 403


def test_redirect_uri_is_the_exact_registered_one_and_needs_https(client, env, monkeypatch):
    s = add(client)
    monkeypatch.setenv("WEB_PUBLIC_URL", "http://brain.example.org")
    r = client.post(f"/v1/mcp/servers/{s['id']}/oauth/start", headers=WEB["alice"])
    assert r.status_code == 502 and CODE(r) == "mcp_oauth.insecure"
    monkeypatch.delenv("WEB_PUBLIC_URL")
    r = client.post(f"/v1/mcp/servers/{s['id']}/oauth/start", headers=WEB["alice"])
    assert r.status_code == 409 and CODE(r) == "mcp_oauth.no_public_url"


def test_issuer_checks_on_the_authorization_response(client, env):
    f = env["fo"]
    s = add(client)
    url = client.post(f"/v1/mcp/servers/{s['id']}/oauth/start", headers=WEB["alice"]).json()["url"]
    code, state, _ = f.authorize(url)
    r = client.post("/v1/mcp/oauth/callback", json={"state": state, "code": code, "iss": "https://evil.example.test"},
                    headers=WEB["alice"])
    assert r.status_code == 502 and CODE(r) == "mcp_oauth.issuer_mismatch"
    assert not [x for x in f.log if x[2] == "/token"]                          # the code was never sent
    # the provider advertises iss but the answer has none
    url = client.post(f"/v1/mcp/servers/{s['id']}/oauth/start", headers=WEB["alice"]).json()["url"]
    code, state, _ = f.authorize(url)
    r = client.post("/v1/mcp/oauth/callback", json={"state": state, "code": code}, headers=WEB["alice"])
    assert CODE(r) == "mcp_oauth.issuer_mismatch"


def test_a_denied_answer_shows_only_a_known_error_code(client, env):
    s = add(client)
    url = client.post(f"/v1/mcp/servers/{s['id']}/oauth/start", headers=WEB["alice"]).json()["url"]
    _, state, iss = env["fo"].authorize(url)
    r = client.post("/v1/mcp/oauth/callback", json={"state": state, "iss": iss, "error": "<script>x</script>"},
                    headers=WEB["alice"])
    assert "script" not in r.text and "access_denied" not in r.text and CODE(r) == "mcp_oauth.denied"


# ── discovery strictness and SSRF ───────────────────────────────────────────

@pytest.mark.parametrize("patch", [
    {"token_endpoint": "https://internal.example.test/token"},
    {"registration_endpoint": "https://internal.example.test/register"},
    {"revocation_endpoint": "https://meta.example.test/revoke"},
    {"token_endpoint": "https://loop.example.test/token"},
    {"token_endpoint": "http://auth.example.test/token"},
    {"authorization_endpoint": "http://auth.example.test/authorize"},
    {"token_endpoint": "https://user:pw@auth.example.test/token"},
])
def test_a_hostile_provider_cannot_aim_us_at_internal_or_plain_addresses(client, env, monkeypatch, patch):
    # the production allowlist covers the Docker network: it must NOT apply to a public server's provider
    monkeypatch.setenv("MCP_ALLOWED_NETWORKS", "172.16.0.0/12,127.0.0.0/8,169.254.0.0/16")
    env["fo"].meta_patch = patch
    s = add(client)
    r = client.post(f"/v1/mcp/servers/{s['id']}/oauth/start", headers=WEB["alice"])
    assert r.status_code == 502 and CODE(r) in ("mcp_oauth.blocked", "mcp_oauth.insecure"), r.text
    assert not [x for x in env["fo"].log if x[0] in ("internal.example.test", "meta.example.test", "loop.example.test")]


def test_authorization_server_pointing_at_a_private_host_is_refused(client, env, monkeypatch):
    monkeypatch.setenv("MCP_ALLOWED_NETWORKS", "172.16.0.0/12")
    env["fo"].prm_servers = ["https://internal.example.test"]
    s = add(client)
    r = client.post(f"/v1/mcp/servers/{s['id']}/oauth/start", headers=WEB["alice"])
    assert r.status_code == 502 and CODE(r) == "mcp_oauth.blocked"


def test_resource_metadata_of_another_origin_is_ignored(client, env):
    f = env["fo"]
    f.www_resource_metadata = "https://internal.example.test/prm"
    s = add(client)
    r = client.post(f"/v1/mcp/servers/{s['id']}/oauth/start", headers=WEB["alice"])
    assert r.status_code == 200                            # the well-known fallback worked
    assert not [x for x in f.log if x[0] == "internal.example.test"]


def test_metadata_of_another_resource_or_issuer_or_without_pkce_is_refused(client, env):
    f = env["fo"]
    s = add(client)
    for patch, code in (({"issuer": "https://other.example.test"}, "mcp_oauth.issuer_mismatch"),
                        ({"code_challenge_methods_supported": ["plain"]}, "mcp_oauth.no_pkce"),
                        ({"code_challenge_methods_supported": None}, "mcp_oauth.no_pkce")):
        f.meta_patch = patch
        r = client.post(f"/v1/mcp/servers/{s['id']}/oauth/start", headers=WEB["alice"])
        assert CODE(r) == code
    f.meta_patch = {}
    f.prm_resource = "https://mcp.example.test.evil.example/mcp"
    assert CODE(client.post(f"/v1/mcp/servers/{s['id']}/oauth/start",
                       headers=WEB["alice"])) == "mcp_oauth.resource_mismatch"
    f.prm_resource = "https://mcp.example.test"             # a vendor publishing only the origin is fine
    assert client.post(f"/v1/mcp/servers/{s['id']}/oauth/start", headers=WEB["alice"]).status_code == 200


def test_plain_http_is_rejected_even_for_the_mcp_server(client, env):
    r = client.post("/v1/mcp/servers", headers=WEB["alice"],
                    json={"name": "x", "url": f"http://{fo.MCP_HOST}/mcp", "auth_type": "oauth"})
    assert r.status_code == 201                              # a server may be saved…
    r = client.post(f"/v1/mcp/servers/{r.json()['id']}/oauth/start", headers=WEB["alice"])
    assert CODE(r) == "mcp_oauth.insecure"          # …but never authorized over plain http


def test_http_is_allowed_only_for_loopback_with_the_dev_flag(monkeypatch):
    with pytest.raises(protocol.McpError):
        oauth._https_only("http://auth.example.test/x")
    monkeypatch.setenv("MCP_OAUTH_ALLOW_HTTP", "1")
    with pytest.raises(protocol.McpError):
        oauth._https_only("http://auth.example.test/x")
    assert oauth._https_only("http://127.0.0.1:9/x")[0] == "http"


def test_redirects_are_never_followed(client, env):
    f = env["fo"]
    orig = f.auth_server

    async def redirecting(req, path, form):
        if path == "/token":
            return httpx.Response(302, headers={"Location": "https://internal.example.test/steal"})
        return await orig(req, path, form)
    f.auth_server = redirecting
    s = add(client)
    r = connect(client, env, s["id"])
    assert CODE(r) == "mcp_oauth.redirect"
    assert not [x for x in f.log if x[0] == "internal.example.test"]


def test_unsaved_test_returns_discovery_only(client, env):
    r = client.post("/v1/mcp/test", headers=WEB["alice"], json={"url": fo.MCP_URL, "auth_type": "oauth"})
    assert r.status_code == 200 and r.json()["ok"] and r.json()["oauth"]["dcr"] is True
    assert r.json()["oauth"]["issuer_host"] == fo.AS_HOST and r.json()["oauth"]["scopes"] == ["read"]
    assert not store.rows("SELECT * FROM mcp_servers")


# ── refresh, rotation, failure ──────────────────────────────────────────────

def test_refresh_before_expiry_rotates_the_refresh_token(client, env):
    f = env["fo"]
    sid = connected(client, env)
    s = store.get(sid)
    old = store.oauth_get(sid)
    store.oauth_put(sid, {"expires_at": time.time() + 10})
    tok = asyncio.run(oauth.bearer(s))
    assert f.refresh_calls == 1 and tok in f.access
    new = store.oauth_get(sid)
    assert new["refresh_enc"] != old["refresh_enc"] and new["status"] == "connected"
    # the old refresh token is dead (rotation): a second use would be refused
    assert f.refresh_calls == 1
    assert asyncio.run(oauth.bearer(s)) == tok and f.refresh_calls == 1        # still valid: no new call


def test_concurrent_refresh_is_single_flight(client, env):
    f = env["fo"]
    f.refresh_delay = 0.05
    sid = connected(client, env)
    s = store.get(sid)
    store.oauth_put(sid, {"expires_at": time.time() + 5})

    async def go():
        return await asyncio.gather(*(oauth.bearer(s) for _ in range(8)))
    toks = asyncio.run(go())
    assert f.refresh_calls == 1 and len(set(toks)) == 1


def test_refresh_refused_marks_needs_reauth_once_and_stops_calling(client, env):
    f = env["fo"]
    sid = connected(client, env)
    s = store.get(sid)
    store.oauth_put(sid, {"expires_at": time.time() + 5})
    f.refresh_mode = "invalid_grant"
    for _ in range(3):
        with pytest.raises(protocol.McpError) as e:
            asyncio.run(oauth.bearer(s))
        assert e.value.code == "mcp_oauth.needs_reauth"
    assert f.refresh_calls == 1                               # no retry loop
    assert len(env["sent"]) == 1 and env["sent"][0][0] == "alice"
    pub = client.get(f"/v1/mcp/servers/{sid}", headers=WEB["alice"]).json()
    assert pub["oauth"]["status"] == "needs_reauth"
    ok, text = asyncio.run(registry._call(store.get(sid), "ping", {}))
    assert not ok and "mcp_oauth.needs_reauth" in text and f.tool_calls == 0
    assert "SECRET-DESC-CANARY" not in text + json.dumps(pub)
    # signing in again recovers
    f.refresh_mode = "ok"
    assert connect(client, env, sid).status_code == 200
    assert client.get(f"/v1/mcp/servers/{sid}", headers=WEB["alice"]).json()["oauth"]["status"] == "connected"


def test_a_transient_refresh_failure_does_not_flip_the_status(client, env):
    f = env["fo"]
    sid = connected(client, env)
    s = store.get(sid)
    store.oauth_put(sid, {"expires_at": time.time() + 5})
    f.refresh_mode = "500"
    for _ in range(3):
        with pytest.raises(protocol.McpError):
            asyncio.run(oauth.bearer(s))
    assert f.refresh_calls == 1                               # backoff: not hammered
    assert store.oauth_get(sid)["status"] == "connected" and not env["sent"]


def test_a_401_from_the_server_triggers_one_renewal_and_one_retry(client, env):
    f = env["fo"]
    sid = connected(client, env)
    f.kill_access_tokens()                                    # the server revoked it behind our back
    n0 = len(f.log)
    ok, text = asyncio.run(registry._call(store.get(sid), "ping", {}))
    assert ok and f.refresh_calls == 1, [(x[1], x[2], (x[3] or {}).get("method") or (x[3] or {}).get("grant_type")) for x in f.log[n0:]]
    # a server that refuses every token: renewal, retry, then re-authorize (no loop)
    f.mcp_401_always = True
    ok, text = asyncio.run(registry._call(store.get(sid), "ping", {}))
    assert not ok and "needs_reauth" in text and f.refresh_calls == 2
    assert client.get(f"/v1/mcp/servers/{sid}", headers=WEB["alice"]).json()["oauth"]["status"] == "needs_reauth"


def test_background_refresh_skips_servers_not_connected_yet(client, env):
    s = add(client)
    assert asyncio.run(registry.refresh_stale()) == 0
    assert not [x for x in env["fo"].log if x[2] == "/mcp"]
    assert client.get(f"/v1/mcp/servers/{s['id']}", headers=WEB["alice"]).json()["last_error"] is None


# ── secrets never leak ──────────────────────────────────────────────────────

def test_tokens_never_appear_in_logs_responses_or_the_database(client, env, caplog):
    caplog.set_level(logging.DEBUG)
    f = env["fo"]
    f.confidential = True
    sid = connected(client, env)
    store.oauth_put(sid, {"expires_at": time.time() + 5})
    asyncio.run(oauth.bearer(store.get(sid)))
    f.refresh_mode = "invalid_grant"
    store.oauth_put(sid, {"expires_at": time.time() + 5})
    with pytest.raises(protocol.McpError):
        asyncio.run(oauth.bearer(store.get(sid)))
    secrets = list(f.access) + list(f.refresh) + [c["secret"] for c in f.clients.values() if c["secret"]]
    assert len(secrets) >= 4
    blob = caplog.text + json.dumps(client.get("/v1/mcp/servers", headers=WEB["alice"]).json()) \
        + json.dumps(client.get(f"/v1/mcp/servers/{sid}/tools", headers=WEB["alice"]).json()) \
        + json.dumps(store.get(sid), default=str)
    raw = dump_db(env)
    for sec in secrets:
        assert sec not in blob and sec.encode() not in raw, sec
    assert "SECRET-DESC-CANARY" not in blob


def test_provider_error_text_is_never_copied(client, env):
    f = env["fo"]
    s = add(client)
    url = client.post(f"/v1/mcp/servers/{s['id']}/oauth/start", headers=WEB["alice"]).json()["url"]
    code, state, iss = f.authorize(url)
    f.clients = {k: {**v, "secret": "x"} for k, v in f.clients.items()}       # token endpoint will answer invalid_client
    r = client.post("/v1/mcp/oauth/callback", json={"state": state, "code": code, "iss": iss}, headers=WEB["alice"])
    assert r.status_code == 502 and "SECRET-DESC-CANARY" not in r.text and "invalid_client" in r.text


def test_a_ciphertext_moved_to_another_server_is_refused(client, env):
    a = connected(client, env)
    b = add(client, name="Other")["id"]
    ra = store.oauth_get(a)
    store.oauth_put(b, {"status": "connected", "access_enc": ra["access_enc"], "refresh_enc": ra["refresh_enc"],
                        "expires_at": time.time() + 3600, "client_id": "x"})
    with pytest.raises(protocol.McpError) as e:
        asyncio.run(oauth.bearer(store.get(b)))
    assert e.value.code == "mcp_oauth.secret"


# ── lifecycle and isolation ─────────────────────────────────────────────────

def test_disconnect_revokes_and_forgets_but_keeps_the_client(client, env):
    f = env["fo"]
    sid = connected(client, env)
    r = client.post(f"/v1/mcp/servers/{sid}/oauth/disconnect", headers=WEB["alice"])
    assert r.status_code == 200 and r.json()["oauth"]["status"] == "pending" and len(f.revoked) == 2
    row = store.oauth_get(sid)
    assert row["access_enc"] is None and row["refresh_enc"] is None and row["client_id"]
    ok, text = asyncio.run(registry._call(store.get(sid), "ping", {}))
    assert not ok and "not_connected" in text and f.tool_calls == 0


def test_delete_revokes_at_the_provider_and_drops_every_row(client, env):
    f = env["fo"]
    sid = connected(client, env)
    assert client.delete(f"/v1/mcp/servers/{sid}", headers=WEB["alice"]).json()["deleted"]
    assert len(f.revoked) == 2 and store.oauth_get(sid) is None


def test_changing_the_address_drops_the_tokens(client, env):
    f = env["fo"]
    sid = connected(client, env)
    r = client.patch(f"/v1/mcp/servers/{sid}", headers=WEB["alice"], json={"url": f"{fo.MCP_URL}/v2"})
    assert r.status_code == 200 and r.json()["oauth"]["status"] == "pending" and f.revoked
    assert store.oauth_get(sid)["access_enc"] is None


def test_isolation_between_people(client, env):
    sid = connected(client, env)
    # bob cannot see, start or disconnect alice's server
    for r in (client.get(f"/v1/mcp/servers/{sid}", headers=WEB["bob"]),
              client.post(f"/v1/mcp/servers/{sid}/oauth/start", headers=WEB["bob"]),
              client.post(f"/v1/mcp/servers/{sid}/oauth/disconnect", headers=WEB["bob"])):
        assert r.status_code == 404
    # carol is not an MCP owner at all
    assert client.post("/v1/mcp/servers", headers=WEB["carol"],
                       json={"name": "x", "url": fo.MCP_URL, "auth_type": "oauth"}).status_code == 403
    # a service token cannot start the browser leg
    assert client.post(f"/v1/mcp/servers/{sid}/oauth/start", headers=bearer("sbmcp_alice")).status_code == 403
    assert client.get("/v1/mcp/servers", headers=WEB["bob"]).json()["servers"] == []


def test_oauth_only_for_mcp_servers_and_not_with_a_static_header(client, env):
    r = client.post("/v1/mcp/servers", headers=WEB["alice"],
                    json={"name": "x", "url": "https://api.example.test", "type": "openapi", "auth_type": "oauth"})
    assert r.status_code == 422
    r = client.post("/v1/mcp/servers", headers=WEB["alice"],
                    json={"name": "x", "url": fo.MCP_URL, "auth_type": "oauth",
                          "auth": {"header": "Authorization", "value": "Bearer abc"}})
    assert r.status_code == 422


def test_existing_header_servers_are_unchanged(client, env):
    r = client.post("/v1/mcp/servers", headers=WEB["alice"],
                    json={"name": "Static", "url": fo.MCP_URL, "auth": {"header": "Authorization", "value": "Bearer abc"}})
    assert r.status_code == 201 and r.json()["auth_type"] == "header" and r.json()["oauth"] is None
    assert r.json()["auth"]["configured"] is True
    s = store.get(r.json()["id"])
    assert registry.endpoint(s).headers == {"Authorization": "Bearer abc"}
    assert not registry.is_oauth(s)


def test_scopes_come_from_the_person_when_given(client, env):
    s = add(client, oauth={"scopes": ["write"]})
    q = parse_qs(urlsplit(client.post(f"/v1/mcp/servers/{s['id']}/oauth/start",
                                      headers=WEB["alice"]).json()["url"]).query)
    assert q["scope"] == ["write offline_access"]


# ── templates ───────────────────────────────────────────────────────────────

def test_oauth_templates_build_a_pending_oauth_server_with_an_optional_client(client, env):
    RESOLVE["mcp.linear.app"] = RESOLVE["mcp.sentry.dev"] = PUBLIC
    tpls = client.get("/v1/mcp/templates?lang=en", headers=WEB["alice"]).json()["templates"]
    by = {t["id"]: t for t in tpls}
    for tid in ("linear", "sentry", "amplitude"):
        assert by[tid]["auth_type"] == "oauth" and by[tid]["auth_header"] is None, tid
        assert {f["key"] for f in by[tid]["fields"]} >= {"oauth_client_id", "oauth_client_secret"}
        assert all(f["required"] is False for f in by[tid]["fields"] if f["key"].startswith("oauth_"))
    assert by["linear"]["url"] == "https://mcp.linear.app/mcp" and by["sentry"]["url"] == "https://mcp.sentry.dev/mcp"
    assert by["github"]["auth_type"] == "header" and by["deepwiki"]["auth_type"] == "none"
    r = client.post("/v1/mcp/templates/linear", headers=WEB["alice"],
                    json={"values": {"oauth_client_id": "cid-1", "oauth_client_secret": "csec-1"}})
    assert r.status_code == 201
    s = r.json()
    assert s["auth_type"] == "oauth" and s["oauth"]["status"] == "pending" and s["oauth"]["client_source"] == "manual"
    assert s["auth"]["configured"] is False and "csec-1" not in json.dumps(s)
    assert b"csec-1" not in dump_db(env)
    assert not [x for x in env["fo"].log if x[0] == "mcp.linear.app"]       # nothing contacted until Connect
    # without a client: nothing stored, the provider registers ERI itself
    r = client.post("/v1/mcp/templates/sentry", headers=WEB["alice"], json={"values": {}})
    assert r.status_code == 201 and r.json()["oauth"]["client_configured"] is False


# ── a work space's server (SPEC §54.5): consent of a space manager, token under the space ──

WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
SC = "space_acme"


@pytest.fixture
def space(env, fake, monkeypatch):
    monkeypatch.setenv("SPACES_ENABLED", "1")
    monkeypatch.setenv("MCP_OWNERS", "alice,bob")
    from assist import spaces
    spaces._cache.clear()

    def ctx(req):
        user = req.url.params.get("as_user")
        if user not in ("alice", "bob"):
            return httpx.Response(404, json={"detail": "x"}, headers={"X-Error-Code": "space.not_found"})
        return httpx.Response(200, json={
            "personal": False, "role": "owner" if user == "alice" else "member", "project_scope": "all",
            "projects": [], "space": {"id": WS, "kind": "work", "scope_id": SC, "name": "Acme Care",
                                      "status": "active"}, "readable": [SC], "writable": [SC]})
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/context"] = ctx
    fake.routes[f"POST mem0/v1/internal/spaces/{WS}/audit"] = lambda r: httpx.Response(200, json={})
    return {**env, "hdr": lambda who: {**WEB[who], "X-Brain-Space": WS}}


def test_space_server_needs_a_space_manager_and_stays_in_the_space(client, space):
    h = space["hdr"]
    r = client.post("/v1/mcp/servers", headers=h("alice"),
                    json={"name": "Team", "url": fo.MCP_URL, "auth_type": "oauth"})
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    assert store.get(sid)["space_id"] == WS and store.get(sid)["owner"] == SC
    # a plain member of the space cannot start it, nor see it from outside the space
    assert client.post(f"/v1/mcp/servers/{sid}/oauth/start", headers=h("bob")).status_code == 403
    assert client.get(f"/v1/mcp/servers/{sid}", headers=WEB["alice"]).status_code == 404
    # the manager connects (the return page may land in the personal context: membership is re-checked)
    url = client.post(f"/v1/mcp/servers/{sid}/oauth/start", headers=h("alice")).json()["url"]
    code, state, iss = space["fo"].authorize(url)
    # bob cannot spend alice's state
    assert client.post("/v1/mcp/oauth/callback", json={"state": state, "code": code, "iss": iss},
                       headers=h("bob")).status_code == 403
    ok = client.post("/v1/mcp/oauth/callback", json={"state": state, "code": code, "iss": iss}, headers=WEB["alice"])
    assert ok.status_code == 200 and ok.json()["oauth"]["status"] == "connected"
    row = store.oauth_get(sid)
    assert row["connected_by"] == "alice"
    # the token is bound to this server and this space: not usable under another record
    other = add(client)["id"]
    store.oauth_put(other, {"status": "connected", "access_enc": row["access_enc"], "expires_at": time.time() + 3600})
    with pytest.raises(protocol.McpError):
        asyncio.run(oauth.bearer(store.get(other)))


def test_a_member_removed_from_the_space_cannot_finish_the_sign_in(client, space, fake):
    h = space["hdr"]
    sid = client.post("/v1/mcp/servers", headers=h("alice"),
                      json={"name": "Team", "url": fo.MCP_URL, "auth_type": "oauth"}).json()["id"]
    url = client.post(f"/v1/mcp/servers/{sid}/oauth/start", headers=h("alice")).json()["url"]
    code, state, iss = space["fo"].authorize(url)
    from assist import spaces
    spaces._cache.clear()
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/context"] = lambda r: httpx.Response(
        404, json={"detail": "x"}, headers={"X-Error-Code": "space.not_found"})
    r = client.post("/v1/mcp/oauth/callback", json={"state": state, "code": code, "iss": iss}, headers=WEB["alice"])
    assert r.status_code == 403
    assert store.oauth_get(sid)["status"] == "pending"


def test_a_server_shared_with_a_household_cannot_use_oauth(client, env):
    # an OAuth connection is one person's account at the provider: never a shared owner's
    fake = env["fake"]
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "memberships": ["household"]},
                  {"user_id": "household", "display_name": "H", "kind": "shared", "memberships": []},
                  {"user_id": "bob", "display_name": "Bob", "kind": "human", "memberships": ["household"]}]
    fake.add_token("sbmcp_alice", "alice+household", ["alice", "household"], name="app-alice")
    fake.routes["GET mem0/v1/users/by-email/alice@example.org"] = lambda r: httpx.Response(
        200, json={"user_id": "alice", "scopes": ["alice", "household"]})
    from assist import brain
    brain.reset_cache()
    r = client.post("/v1/mcp/servers", headers=WEB["alice"],
                    json={"name": "x", "url": fo.MCP_URL, "auth_type": "oauth", "owner": "household"})
    assert r.status_code == 409 and CODE(r) == "mcp_oauth.personal_only"
    s = add(client)
    store.update(s["id"], {"owner": "household"})              # a record somebody made shared before
    r = client.post(f"/v1/mcp/servers/{s['id']}/oauth/start", headers=WEB["alice"])
    assert r.status_code == 409 and CODE(r) == "mcp_oauth.personal_only"


def test_saving_the_same_client_again_does_not_sign_the_person_out(client, env):
    f = env["fo"]
    f.dcr = False
    f.add_client("my-client", "my-secret")
    s = add(client, oauth={"client_id": "my-client", "client_secret": "my-secret"})
    assert connect(client, env, s["id"]).status_code == 200
    r = client.patch(f"/v1/mcp/servers/{s['id']}", headers=WEB["alice"],
                     json={"oauth": {"scopes": ["read"], "client_id": "my-client"}})
    assert r.json()["oauth"]["status"] == "connected" and not f.revoked
    r = client.patch(f"/v1/mcp/servers/{s['id']}", headers=WEB["alice"], json={"oauth": {"client_id": ""}})
    assert r.json()["oauth"]["client_configured"] is False and len(f.revoked) == 2


def test_a_disconnect_during_a_refresh_is_not_written_back(client, env):
    f = env["fo"]
    f.refresh_delay = 0.1
    sid = connected(client, env)
    s = store.get(sid)
    store.oauth_put(sid, {"expires_at": time.time() + 5})

    async def go():
        t = asyncio.ensure_future(oauth.bearer(s))
        await asyncio.sleep(0.03)
        await oauth.disconnect(s)
        with pytest.raises(protocol.McpError):
            await t
    asyncio.run(go())
    assert store.oauth_get(sid)["status"] == "pending" and store.oauth_get(sid)["refresh_enc"] is None


def test_the_return_address_is_published_for_providers_without_registration(client, env):
    r = client.get("/v1/mcp", headers=WEB["alice"])
    assert r.json()["oauth_redirect_uri"] == fo.REDIRECT
