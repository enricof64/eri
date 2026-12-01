# SPDX-License-Identifier: AGPL-3.0-only
"""The install's GitHub App, opt-in scaffold (SPEC §72).

* off by default (404); administrators only;
* the manifest: least permissions, the tracker events, private; the state is
  single-use and the person's own;
* the conversion stores the App's key and secrets encrypted and never shows
  them;
* the App's JWT is RS256 over iat/exp/iss and verifies with its public key;
* installation tokens are minted once and reused until 5 minutes before they
  expire;
* a tracker with ``connection_id: app:<id>`` syncs with an installation token.
Fictional people and organisations only."""
import asyncio
import base64
import json
import sqlite3
import time

import httpx
import pytest

from conftest import bearer

from assist.code import forges
from assist.code import github_app as ga
from assist.tickets import providers
from assist.tickets.sync import engine

API = "api.github.test"


def _key():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                          serialization.NoEncryption()).decode()
    return k, pem


@pytest.fixture
def world(fake, monkeypatch, tmp_path):
    for k, v in {"GITHUB_APP_ENABLED": "1", "GITHUB_APP_STORE": str(tmp_path / "app.sqlite"),
                 "MCP_SECRET_KEY": "k" * 40, "CODE_GITHUB_API": "https://api.github.test",
                 "CODE_GITHUB_WEB": "https://github.com", "SPACES_ENABLED": "1",
                 "TICKETS_SYNC_ENABLED": "1", "CODE_STORE": str(tmp_path / "code.sqlite")}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("MCP_SECRET_KEY_FILE", raising=False)
    ga.reset()
    providers.reset_cache()
    engine.reset()
    fake.users = [{"user_id": u, "display_name": u.capitalize(), "kind": "human", "is_admin": u == "alice"}
                  for u in ("alice", "bob")]
    for u in ("alice", "bob"):
        fake.add_token(f"sbmcp_{u}", u, [u], name=f"app-{u}")
    key, pem = _key()
    box = {"key": key, "pem": pem, "minted": []}

    def convert(req):
        return httpx.Response(201, json={"id": 4242, "slug": "second-brain-acme", "client_id": "Iv1.abc",
                                         "html_url": "https://github.com/apps/second-brain-acme",
                                         "owner": {"login": "acme-care"}, "pem": pem,
                                         "webhook_secret": "whsec-1", "client_secret": "csec-1"})
    fake.routes[f"POST {API}/app-manifests/code123/conversions"] = convert

    def mint(req):
        box["minted"].append(req.headers.get("authorization"))
        return httpx.Response(201, json={"token": f"ghs_inst{len(box['minted'])}",
                                         "expires_at": time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                                                     time.gmtime(time.time() + 3600))})
    fake.routes[f"POST {API}/app/installations/77/access_tokens"] = mint
    fake.routes[f"GET {API}/app/installations"] = lambda r: httpx.Response(200, json=[
        {"id": 77, "account": {"login": "acme-care"}, "repository_selection": "selected"}])
    return box


HA, HB = bearer("sbmcp_alice"), bearer("sbmcp_bob")


def _setup(client):
    d = client.post("/v1/code/github-app/manifest", headers=HA,
                    json={"redirect_url": "https://brain.example.org/settings/github-app", "org": "acme-care"}).json()
    r = client.post("/v1/code/github-app/convert", headers=HA, json={"state": d["state"], "code": "code123"})
    assert r.status_code == 200, r.text
    return d, r.json()


def test_off_by_default_and_admin_only(client, world, monkeypatch):
    assert client.get("/v1/code/github-app", headers=HB).status_code == 403
    monkeypatch.setenv("GITHUB_APP_ENABLED", "0")
    assert client.get("/v1/code/github-app", headers=HA).status_code == 404


def test_manifest_and_conversion(client, world, tmp_path):
    assert client.post("/v1/code/github-app/manifest", headers=HA,
                       json={"redirect_url": "http://insecure"}).status_code == 422
    d, st = _setup(client)
    assert d["post_url"].startswith("https://github.com/organizations/acme-care/settings/apps/new?state=")
    m = d["manifest"]
    assert m["public"] is False and m["default_permissions"] == ga.PERMISSIONS
    assert m["default_events"] == ga.EVENTS and m["hook_attributes"]["active"] is False
    assert st["configured"] is True and st["app"]["app_id"] == 4242 and st["app"]["slug"] == "second-brain-acme"
    out = json.dumps(st)
    assert "PRIVATE KEY" not in out and "whsec" not in out and "csec" not in out
    raw = json.dumps([list(r) for r in sqlite3.connect(str(tmp_path / "app.sqlite")).execute("SELECT * FROM app")])
    assert "PRIVATE KEY" not in raw and "whsec-1" not in raw and "csec-1" not in raw
    # the state is single use; a second App is refused
    r = client.post("/v1/code/github-app/convert", headers=HA, json={"state": d["state"], "code": "code123"})
    assert r.status_code == 403
    assert client.post("/v1/code/github-app/manifest", headers=HA,
                       json={"redirect_url": "https://brain.example.org/x"}).status_code == 409
    assert client.delete("/v1/code/github-app", headers=HA).json() == {"configured": False}


def test_state_is_the_persons_own(client, world, fake):
    d = client.post("/v1/code/github-app/manifest", headers=HA,
                    json={"redirect_url": "https://brain.example.org/x"}).json()
    fake.users[1]["is_admin"] = True
    from assist import brain
    brain.reset_cache()
    r = client.post("/v1/code/github-app/convert", headers=HB, json={"state": d["state"], "code": "code123"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "github_app.bad_state"


def test_jwt_verifies_with_the_apps_key(client, world):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    _setup(client)
    tok = ga.app_jwt(now=1_800_000_000)
    h, b, s = tok.split(".")
    pad = lambda x: base64.urlsafe_b64decode(x + "=" * (-len(x) % 4))  # noqa: E731
    assert json.loads(pad(h)) == {"alg": "RS256", "typ": "JWT"}
    assert json.loads(pad(b)) == {"iat": 1_800_000_000 - 60, "exp": 1_800_000_000 + 540, "iss": "4242"}
    world["key"].public_key().verify(pad(s), f"{h}.{b}".encode(), padding.PKCS1v15(), hashes.SHA256())


def test_installation_tokens_cached_and_installations_listed(client, world):
    _setup(client)
    t = time.time()
    assert asyncio.run(ga.installation_token(77, now=t)) == "ghs_inst1"
    assert asyncio.run(ga.installation_token(77, now=t + 1000)) == "ghs_inst1"
    assert asyncio.run(ga.installation_token(77, now=t + 3600 - 200)) == "ghs_inst2"   # near expiry
    assert all(a.startswith("Bearer ey") for a in world["minted"])
    d = client.get("/v1/code/github-app/installations", headers=HA).json()
    assert d["installations"] == [{"id": 77, "account": "acme-care", "repository_selection": "selected",
                                   "connection_id": "app:77"}]


def test_tracker_syncs_through_the_app(client, world, fake):
    _setup(client)
    tr = {"project_id": "pr_1", "ref": "https://github.com/acme-care/app", "space_id": "ws_x",
          "project_status": "active", "primary": "https://github.com/acme-care/app", "mirrors": [],
          "meta": {"provider": "github", "connection_id": "app:77"}, "state": {}}
    with pytest.raises(engine.SyncError) as e:
        engine.resolve(tr)                                   # the sync path needs the async one
    assert e.value.code == "app_connection"
    with pytest.raises(engine.SyncError) as e:
        asyncio.run(engine.resolve_async(tr))                # SPEC §89: only once linked to the space
    assert e.value.code == "app_not_linked"
    forges._q("INSERT INTO code_connections (id, owner, provider, token_enc, check_json, created, updated, "
              "space_id, kind, app_installation) VALUES ('l1','sc','github','','{}',0,0,'ws_x','app_installation',77)")
    prov, repo, cred = asyncio.run(engine.resolve_async(tr))
    assert cred.kind == "app" and cred.token == "ghs_inst1" and cred.account == "second-brain-acme[bot]"
    assert repo.key == "github.com/acme-care/app"
    assert ga.parse_connection("app:x") is None and ga.parse_connection("c0nn") is None


# ── ERI Code pushes through the App (SPEC §88) ───────────────────────────────

RUNNER = {"Authorization": "Bearer rt-secret"}


@pytest.fixture
def code(world, fake, monkeypatch, tmp_path):
    from assist.code import service as svc
    for k, v in {"CODE_RUNNER_URL": "http://runner", "CODE_RUNNER_TOKEN": "rt-secret", "CODE_OWNERS": "alice,bob",
                 "CODE_STORE": str(tmp_path / "code.sqlite"), "CODE_WATCH": "0"}.items():
        monkeypatch.setenv(k, v)
    now = time.time()
    for sid, owner, status, space in (("s" * 32, "alice", "running", None), ("b" * 32, "bob", "running", None),
                                      ("c" * 32, "alice", "finished", None), ("w" * 32, "alice", "running", "ws_1")):
        svc._q("INSERT INTO code_sessions (id, owner, principal, mode, status, created, updated, space_id) "
               "VALUES (?,?,?,?,?,?,?,?)", (sid, owner, owner, "worktree", status, now, now, space))
    asked = []

    def which(req):
        return httpx.Response(200, json={"id": 77, "account": {"login": "acme-care"}})
    fake.routes[f"GET {API}/repos/acme-care/app/installation"] = which
    fake.routes[f"GET {API}/repos/acme-care/other/installation"] = lambda r: httpx.Response(404, json={})

    def mint(req):
        asked.append(json.loads(req.content or b"{}"))
        return httpx.Response(201, json={"token": "ghs_repo1", "expires_at": "2030-01-01T00:00:00Z"})
    fake.routes[f"POST {API}/app/installations/77/access_tokens"] = mint
    return asked


def _ask(client, sid="s" * 32, repo="app", headers=RUNNER):
    return client.post("/v1/code/github-app/token", headers=headers,
                       json={"session_id": sid, "owner": "acme-care", "repo": repo})


def test_manifest_asks_what_eri_code_needs(world):
    assert ga.PERMISSIONS["contents"] == "write" and ga.PERMISSIONS["pull_requests"] == "write"
    assert ga.permissions_ok({"contents": "write", "pull_requests": "write", "metadata": "read"})
    assert not ga.permissions_ok({"contents": "read", "pull_requests": "write", "metadata": "read"})
    assert not ga.permissions_ok(None)


def test_runner_gets_a_token_for_one_repository(client, world, code, caplog):
    import logging
    caplog.set_level(logging.DEBUG)
    _setup(client)
    r = _ask(client)
    assert r.status_code == 200, r.text
    assert r.json()["token"] == "ghs_repo1" and r.json()["login"] == "second-brain-acme[bot]"
    # scoped to the one repository, write on contents and PRs only
    assert code == [{"repositories": ["app"],
                     "permissions": {"contents": "write", "pull_requests": "write", "metadata": "read"}}]
    # minted per call, never cached for the next one
    assert _ask(client).status_code == 200 and len(code) == 2
    assert "ghs_repo1" not in caplog.text


def test_runner_token_refusals(client, world, code, fake):
    assert _ask(client).status_code == 409                                     # no App yet
    _setup(client)
    assert _ask(client, headers={}).status_code == 401
    assert _ask(client, headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.post("/v1/code/github-app/token", headers=HA,
                       json={"session_id": "s" * 32, "owner": "acme-care", "repo": "app"}).status_code == 401
    assert _ask(client, sid="x" * 32).status_code == 404                       # unknown session
    assert _ask(client, sid="c" * 32).status_code == 404                       # closed
    assert _ask(client, sid="w" * 32).json()["error"]["code"] == "github_app.space_session"
    assert _ask(client, sid="b" * 32).json()["error"]["code"] == "github_app.not_for_owner"
    r = _ask(client, repo="other")
    assert r.status_code == 404 and r.json()["error"]["code"] == "github_app.not_installed"
    assert client.post("/v1/code/github-app/token", headers=RUNNER,
                       json={"session_id": "s" * 32, "owner": "acme care", "repo": "x"}).status_code == 422
    assert not code


def test_installation_without_the_new_permissions(client, world, code, fake):
    _setup(client)
    fake.routes[f"POST {API}/app/installations/77/access_tokens"] = lambda r: httpx.Response(422, json={})
    r = _ask(client)
    assert r.status_code == 409 and r.json()["error"]["code"] == "github_app.permissions"


def test_status_for_the_card(client, world, fake):
    st = client.get("/v1/code/github-app", headers=HA).json()
    assert st["configured"] is False and st["installations"] == []
    _setup(client)
    fake.routes[f"GET {API}/app"] = lambda r: httpx.Response(200, json={
        "slug": "second-brain-acme", "owner": {"login": "acme-care", "type": "Organization"},
        "permissions": {"contents": "read", "pull_requests": "read", "metadata": "read", "issues": "write"}})
    fake.routes[f"GET {API}/app/installations"] = lambda r: httpx.Response(200, json=[
        {"id": 77, "account": {"login": "acme-care"}, "repository_selection": "selected",
         "html_url": "https://github.com/organizations/acme-care/settings/installations/77",
         "permissions": {"contents": "read", "pull_requests": "read", "metadata": "read"}}])
    fake.routes[f"GET {API}/installation/repositories"] = lambda r: httpx.Response(200, json={"total_count": 3})
    st = client.get("/v1/code/github-app", headers=HA).json()
    assert st["permissions_ok"] is False and st["error"] is None
    assert st["app"]["permissions_url"] == \
        "https://github.com/organizations/acme-care/settings/apps/second-brain-acme/permissions"
    assert st["app"]["install_url"] == "https://github.com/apps/second-brain-acme/installations/new"
    assert st["installations"] == [{"id": 77, "account": "acme-care", "repository_selection": "selected",
                                    "repos": 3, "permissions_ok": False,
                                    "html_url": "https://github.com/organizations/acme-care/settings/installations/77"}]
    assert "ghs_" not in json.dumps(st)
    # GitHub down: the card still draws
    fake.routes[f"GET {API}/app"] = lambda r: httpx.Response(500)
    st = client.get("/v1/code/github-app", headers=HA).json()
    assert st["configured"] is True and st["error"] == "github_app.upstream"


def test_offer_in_eri_codes_choice(client, world, code):
    assert asyncio.run(ga.offer("alice")) is None                              # no App yet
    _setup(client)
    assert asyncio.run(ga.offer("alice")) == {"id": "app", "label": "GitHub App",
                                              "login": "second-brain-acme[bot]", "web_url": "https://github.com"}
    assert asyncio.run(ga.offer("bob")) is None                                # not an administrator
    caps = client.get("/v1/code/capabilities", headers=HA)
    assert caps.status_code == 200, caps.text
    gh = caps.json()["providers"]["github"]
    assert gh["pr"] is True and gh["connections"][-1]["id"] == "app" and gh["create_repo"] is False


# ── Fallback to saved connections (SPEC §55, §88) ───────────────────────────

def test_fallback_personal_github_connection_no_app(client, world, code, fake, tmp_path, monkeypatch):
    """No App + saved GitHub connection for session owner → use the connection."""
    import time
    from assist.code import forges
    from assist.mcp_client import crypto
    # No App setup
    assert ga.app_row() is None
    # Save a GitHub connection for alice
    now = time.time()
    token = "-".join(("fake", "alice", "saved"))   # invented, not a real token
    forges._q("INSERT INTO code_connections (id, owner, provider, label, token_enc, token_hint, login, "
              "check_json, created, updated) VALUES (?,?,?,?,?,?,?,?,?,?)",
              ("gh_alice_1", "alice", "github", "My GitHub", crypto.encrypt(token), "tok-…",
               "alice-gh", '{"ok":true,"login":"alice-gh"}', now, now))
    # Mock the token check
    def user_check(req):
        if str(req.headers.get("authorization") or "").startswith("Bearer tok-"):
            return httpx.Response(200, json={"login": "alice-gh", "id": 9001})
        return httpx.Response(401, json={})
    fake.routes[f"GET https://api.github.com/user"] = user_check
    # Request token for the personal session
    r = _ask(client, sid="s" * 32, repo="app")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["token"] == token
    assert data["login"] == "My GitHub"


def test_fallback_forgejo_only_no_github_connection(client, world, code, fake, tmp_path):
    """No App + only Forgejo connection saved → 409 (no GitHub connection)."""
    import time
    from assist.code import forges
    from assist.mcp_client import crypto
    # No App setup
    assert ga.app_row() is None
    # Save only a Forgejo connection for alice
    now = time.time()
    forges._q("INSERT INTO code_connections (id, owner, provider, label, token_enc, token_hint, login, "
              "check_json, created, updated, base_url, public_url) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
              ("fg_alice_1", "alice", "forgejo", "Work Forgejo", crypto.encrypt("token123"), "token…",
               "alice-fg", '{"ok":true,"login":"alice-fg"}', now, now,
               "https://forgejo.example.org", "https://forgejo.example.org"))
    # Request token for the personal session
    r = _ask(client, sid="s" * 32, repo="app")
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "github_app.not_configured"


def test_fallback_work_session_uses_the_space_connection_only(client, world, code, fake):
    """No App + work session: the SPACE's GitHub connection, never the member's personal one."""
    import time
    from assist.code import forges
    from assist.mcp_client import crypto
    assert ga.app_row() is None
    now = time.time()
    cols = ("INSERT INTO code_connections (id, owner, provider, label, token_enc, token_hint, login, "
            "check_json, created, updated, space_id) VALUES (?,?,?,?,?,?,?,?,?,?,?)")
    forges._q(cols, ("gh_alice_p", "alice", "github", "Personal", crypto.encrypt("tok-alice-personal"),
                     "tok-…", "alice-gh", '{"ok":true}', now, now, None))
    r = _ask(client, sid="w" * 32)
    assert r.status_code == 409 and r.json()["error"]["code"] == "github_app.not_configured"
    forges._q(cols, ("gh_ws_1", "alice", "github", "Space GitHub", crypto.encrypt("tok-space-0001"),
                     "tok-…", "acme-bot", '{"ok":true}', now, now, "ws_1"))
    r = _ask(client, sid="w" * 32)
    assert r.status_code == 200, r.text
    assert r.json()["token"] == "tok-space-0001"


# ── Forgejo token for code-runner (SPEC §97.4) ──────────────────────────────

def _forge_ask(client, sid="s" * 32, remotes=None, headers=RUNNER):
    if remotes is None:
        remotes = [{"name": "origin", "url": "https://forge.example/acme/app.git"}]
    return client.post("/v1/code/internal/forge-token", headers=headers,
                       json={"session_id": sid, "remotes": remotes})


def test_forge_token_personal_session_with_forgejo_connection(client, world, code, fake, tmp_path):
    """Personal session with owner's Forgejo connection matching the remote."""
    import time
    from assist.code import forges
    from assist.mcp_client import crypto
    now = time.time()
    # Save a Forgejo connection for alice
    forges._q("INSERT INTO code_connections (id, owner, provider, label, base_url, public_url, "
              "token_enc, token_hint, login, check_json, created, updated) "
              "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
              ("fg_alice_1", "alice", "forgejo", "Forge", "https://forge.example", "https://forge.example",
               crypto.encrypt("fg-token-123"), "fg-t…", "alice-fg", '{"ok":true,"login":"alice-fg"}', now, now))
    r = _forge_ask(client, sid="s" * 32, remotes=[{"name": "origin", "url": "https://forge.example/acme/app.git"}])
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["forge"]["provider"] == "forgejo"
    assert data["forge"]["owner"] == "acme"
    assert data["forge"]["repo"] == "app"
    assert data["forge"]["api_url"] == "https://forge.example/api/v1"
    assert data["forge"]["token"] == "fg-token-123"


def test_forge_token_wrong_bearer(client, world, code):
    """Wrong or missing bearer token."""
    r = _forge_ask(client, headers={})
    assert r.status_code == 401
    r = _forge_ask(client, headers={"Authorization": "Bearer nope"})
    assert r.status_code == 401


def test_forge_token_unknown_session(client, world, code):
    """Unknown session ID."""
    r = _forge_ask(client, sid="x" * 32)
    assert r.status_code == 404 and r.json()["error"]["code"] == "code.no_session"


def test_forge_token_remote_on_another_host(client, world, code, fake, tmp_path):
    """Remote on a different host than any connection -> 404 no_forge."""
    import time
    from assist.code import forges
    from assist.mcp_client import crypto
    now = time.time()
    # Save a Forgejo connection for alice on forge.example
    forges._q("INSERT INTO code_connections (id, owner, provider, label, base_url, public_url, "
              "token_enc, token_hint, login, check_json, created, updated) "
              "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
              ("fg_alice_1", "alice", "forgejo", "Forge", "https://forge.example", "https://forge.example",
               crypto.encrypt("fg-token-123"), "fg-t…", "alice-fg", '{"ok":true,"login":"alice-fg"}', now, now))
    # Ask for token with a remote on different.host
    r = _forge_ask(client, sid="s" * 32, remotes=[{"name": "origin", "url": "https://different.host/acme/app.git"}])
    assert r.status_code == 404 and r.json()["error"]["code"] == "code.no_forge"


def test_forge_token_github_connection_not_returned(client, world, code, fake, tmp_path):
    """GitHub connection is never returned by forge-token endpoint."""
    import time
    from assist.code import forges
    from assist.mcp_client import crypto
    now = time.time()
    # Save a GitHub connection for alice
    forges._q("INSERT INTO code_connections (id, owner, provider, label, "
              "token_enc, token_hint, login, check_json, created, updated) "
              "VALUES (?,?,?,?,?,?,?,?,?,?)",
              ("gh_alice_1", "alice", "github", "GitHub", crypto.encrypt("gh-token-123"), "gh-t…",
               "alice-gh", '{"ok":true,"login":"alice-gh"}', now, now))
    # Ask for token with a GitHub remote
    r = _forge_ask(client, sid="s" * 32, remotes=[{"name": "origin", "url": "https://github.com/acme/app.git"}])
    assert r.status_code == 404 and r.json()["error"]["code"] == "code.no_forge"


def test_forge_token_finished_session_allowed(client, world, code, fake, tmp_path):
    """A finished session still gets the token (for CI watching)."""
    import time
    from assist.code import forges
    from assist.mcp_client import crypto
    now = time.time()
    # Save a Forgejo connection for alice
    forges._q("INSERT INTO code_connections (id, owner, provider, label, base_url, public_url, "
              "token_enc, token_hint, login, check_json, created, updated) "
              "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
              ("fg_alice_1", "alice", "forgejo", "Forge", "https://forge.example", "https://forge.example",
               crypto.encrypt("fg-token-123"), "fg-t…", "alice-fg", '{"ok":true,"login":"alice-fg"}', now, now))
    # sid "c" * 32 is finished in the code fixture
    r = _forge_ask(client, sid="c" * 32, remotes=[{"name": "origin", "url": "https://forge.example/acme/app.git"}])
    assert r.status_code == 200, r.text


def test_forge_token_discarded_session_rejected(client, world, code, fake, tmp_path):
    """A discarded session is rejected."""
    import time
    from assist.code import forges, service as svc
    from assist.mcp_client import crypto
    now = time.time()
    # Save a Forgejo connection for alice
    forges._q("INSERT INTO code_connections (id, owner, provider, label, base_url, public_url, "
              "token_enc, token_hint, login, check_json, created, updated) "
              "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
              ("fg_alice_1", "alice", "forgejo", "Forge", "https://forge.example", "https://forge.example",
               crypto.encrypt("fg-token-123"), "fg-t…", "alice-fg", '{"ok":true,"login":"alice-fg"}', now, now))
    # Create and discard a session
    sid = "d" * 32
    svc._q("INSERT INTO code_sessions (id, owner, principal, mode, status, created, updated) "
           "VALUES (?,?,?,?,?,?,?)", (sid, "alice", "alice", "worktree", "discarded", now, now))
    r = _forge_ask(client, sid=sid, remotes=[{"name": "origin", "url": "https://forge.example/acme/app.git"}])
    assert r.status_code == 404 and r.json()["error"]["code"] == "code.no_session"


def test_forge_token_work_session_space_connection_only(client, world, code, fake, tmp_path):
    """Work session: uses only the space's connections, never the member's personal one."""
    import time
    from assist.code import forges
    from assist.mcp_client import crypto
    now = time.time()
    cols = ("INSERT INTO code_connections (id, owner, provider, label, base_url, public_url, "
            "token_enc, token_hint, login, check_json, created, updated, space_id) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)")
    # Save alice's personal Forgejo connection
    forges._q(cols, ("fg_alice_p", "alice", "forgejo", "Personal Forge", "https://forge.example",
                     "https://forge.example", crypto.encrypt("tok-alice-personal"), "tok-…", "alice-fg",
                     '{"ok":true}', now, now, None))
    # No space connection yet - should fail (cannot use personal connection for work session)
    r = _forge_ask(client, sid="w" * 32, remotes=[{"name": "origin", "url": "https://forge.example/acme/app.git"}])
    assert r.status_code == 404 and r.json()["error"]["code"] == "code.no_forge"


def test_forge_token_work_session_returns_the_space_connection(client, world, code, monkeypatch):
    """Work session with the project's primary on the forge: the SPACE's Forgejo
    connection, not the member's personal one on the same host; a remote that is
    not the primary gets nothing."""
    from assist.code import forges, work
    from assist.code import service as svc
    from assist.mcp_client import crypto
    now = time.time()
    cols = ("INSERT INTO code_connections (id, owner, provider, label, base_url, public_url, "
            "token_enc, token_hint, login, check_json, created, updated, space_id) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)")
    personal = "-".join(["fake", "personal", "tok"])
    space = "-".join(["fake", "space", "tok"])
    forges._q(cols, ("fg_alice_p2", "alice", "forgejo", "Personal", "https://forge.example", "https://forge.example",
                     crypto.encrypt(personal), "fake-…", "alice", '{"ok":true}', now, now, None))
    forges._q(cols, ("fg_ws_1", "alice", "forgejo", "Space Forgejo", "https://forge.example", "https://forge.example",
                     crypto.encrypt(space), "fake-…", "acme-bot", '{"ok":true}', now, now, "ws_1"))
    svc._q("UPDATE code_sessions SET project_id=? WHERE id=?", ("pr_1", "w" * 32))
    project = {"id": "pr_1", "code_paths": [], "primary": {"key": "forge.example/acme/app"}}

    async def projects(p):
        return [project]
    monkeypatch.setattr(work, "projects", projects)
    monkeypatch.setattr(svc, "principal_of", lambda r: None)
    r = _forge_ask(client, sid="w" * 32)
    assert r.status_code == 200, r.text
    assert r.json()["forge"]["token"] == space and r.json()["forge"]["owner"] == "acme"
    r = _forge_ask(client, sid="w" * 32, remotes=[{"name": "origin", "url": "https://forge.example/acme/mirror.git"}])
    assert r.status_code == 404 and r.json()["error"]["code"] == "code.no_forge"
