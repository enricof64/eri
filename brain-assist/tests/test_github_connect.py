# SPDX-License-Identifier: MPL-2.0
"""«Connetti GitHub» for every person (SPEC §89, assist/code/github_users.py).

* the operator's App from env (no manifest, no «create an App»);
* the sign-in: a state bound to the person, single use, finished only from
  their dashboard session; tokens encrypted at rest, never returned or logged;
* refresh of the 8-hour user token, a broken connection asks to reconnect;
* «Disconnetti» revokes the grant on GitHub and forgets everything here;
* ERI Code: a personal session pushes with the person's own token; a work
  session only through an installation linked to ITS space;
* a work space links an installation only by an owner/admin who reaches it;
* the App's webhook: signed, deduplicated, keeps the links in step;
* ERI Chat's GitHub tools: offered only to who can use them, read only.

Fictional people (alice, bob) and organisations (acme-care) only."""
import asyncio
import base64
import hashlib
import hmac
import json
import sqlite3
import time

import httpx
import pytest

from conftest import bearer

from assist.code import forges
from assist.code import github_app as ga
from assist.code import github_users as gu
from assist.tickets import providers
from assist.tickets.sync import engine, hooks

API, WEB = "api.github.test", "github.test"
SECRET = "s" * 40
WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
SC = "space_acme"
ALICE = {"X-Brain-Proxy-Secret": SECRET, "X-Forwarded-Email": "alice@example.org"}
BOB = {"X-Brain-Proxy-Secret": SECRET, "X-Forwarded-Email": "bob@example.org"}
EMAILS = {"alice@example.org": "alice", "bob@example.org": "bob"}
HA = bearer("sbmcp_alice")
RUNNER = {"Authorization": "Bearer rt-secret"}
UTOK, RTOK = "ghu_alice_user_token_0001", "ghr_alice_refresh_token_0001"


def _pem():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                           serialization.NoEncryption()).decode()


def _ctx(user):
    if user not in ("alice", "bob"):
        return httpx.Response(404, json={"detail": "x"}, headers={"X-Error-Code": "space.not_found"})
    return httpx.Response(200, json={
        "personal": False, "role": "owner" if user == "alice" else "member", "project_scope": "all",
        "projects": [], "space": {"id": WS, "kind": "work", "scope_id": SC, "name": "Acme Care",
                                  "status": "active"}, "readable": [SC], "writable": [SC]})


@pytest.fixture
def gh(fake, monkeypatch, tmp_path):
    pem = tmp_path / "app.pem"
    pem.write_text(_pem())
    for k, v in {"GITHUB_APP_ID": "4242", "GITHUB_APP_SLUG": "eri-brain-test",
                 "GITHUB_APP_CLIENT_ID": "Iv23.client", "GITHUB_APP_CLIENT_SECRET": "csec-env",
                 "GITHUB_APP_WEBHOOK_SECRET": "whsec-env", "GITHUB_APP_PRIVATE_KEY_FILE": str(pem),
                 "GITHUB_APP_CALLBACK_URL": "https://brain.example.org/",
                 "GITHUB_APP_STORE": str(tmp_path / "app.sqlite"), "MCP_SECRET_KEY": "k" * 40,
                 "CODE_GITHUB_API": f"https://{API}", "CODE_GITHUB_WEB": f"https://{WEB}",
                 "CODE_STORE": str(tmp_path / "code.sqlite"), "CODE_RUNNER_URL": "http://runner",
                 "CODE_RUNNER_TOKEN": "rt-secret", "CODE_OWNERS": "alice,bob", "CODE_WATCH": "0",
                 "ASSIST_PROXY_SECRET": SECRET, "SPACES_ENABLED": "1", "TICKETS_SYNC_ENABLED": "1",
                 "TICKETS_WEBHOOK_BASE_URL": "https://hooks.example.org"}.items():
        monkeypatch.setenv(k, v)
    for k in ("GITHUB_APP_ENABLED", "MCP_SECRET_KEY_FILE", "GITHUB_APP_PRIVATE_KEY"):
        monkeypatch.delenv(k, raising=False)
    ga.reset()
    hooks.reset()
    providers.reset_cache()
    engine.reset()
    from assist import spaces
    spaces._cache.clear()
    fake.users = [{"user_id": u, "display_name": u.capitalize(), "kind": "human", "is_admin": u == "alice"}
                  for u in ("alice", "bob")]
    for u in ("alice", "bob"):
        fake.add_token(f"sbmcp_{u}", u, [u], name=f"app-{u}")

    def by_email(req):
        from urllib.parse import unquote
        uid = EMAILS.get(unquote(req.url.path.rsplit("/", 1)[-1]))
        return httpx.Response(200, json={"user_id": uid, "scopes": [uid] if uid else []})
    for e in EMAILS:
        fake.routes[f"GET mem0/v1/users/by-email/{e}"] = by_email
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/context"] = lambda r: _ctx(r.url.params.get("as_user"))
    fake.routes[f"POST mem0/v1/internal/spaces/{WS}/audit"] = lambda r: httpx.Response(200, json={})
    box = {"oauth": [], "revoked": [], "minted": [], "installs": [
        {"id": 77, "app_id": 4242, "account": {"login": "acme-care", "type": "Organization"},
         "repository_selection": "selected",
         "html_url": "https://github.test/organizations/acme-care/settings/installations/77"}]}

    def token(req):
        from urllib.parse import parse_qs
        f = {k: v[0] for k, v in parse_qs(req.content.decode()).items()}
        box["oauth"].append(f)
        assert f["client_id"] == "Iv23.client" and f["client_secret"] == "csec-env"
        if f.get("grant_type") == "refresh_token":
            if f.get("refresh_token") != RTOK:
                return httpx.Response(200, json={"error": "bad_refresh_token"})
            return httpx.Response(200, json={"access_token": "ghu_alice_refreshed_0002", "expires_in": 28800,
                                             "refresh_token": "ghr_alice_refresh_0002",
                                             "refresh_token_expires_in": 15897600})
        if f.get("code") != "good-code":
            return httpx.Response(200, json={"error": "bad_verification_code"})
        return httpx.Response(200, json={"access_token": UTOK, "expires_in": 28800, "refresh_token": RTOK,
                                         "refresh_token_expires_in": 15897600, "token_type": "bearer"})
    fake.routes[f"POST {WEB}/login/oauth/access_token"] = token

    def me(req):
        if not str(req.headers.get("authorization") or "").startswith("Bearer ghu_"):
            return httpx.Response(401, json={})
        return httpx.Response(200, json={"login": "alice-gh", "id": 9001})
    fake.routes[f"GET {API}/user"] = me
    fake.routes[f"GET {API}/user/installations"] = lambda r: httpx.Response(
        200, json={"total_count": len(box["installs"]), "installations": box["installs"]})

    def revoke(req):
        box["revoked"].append((req.headers.get("authorization"), json.loads(req.content)))
        return httpx.Response(204)
    fake.routes[f"DELETE {API}/applications/Iv23.client/grant"] = revoke
    fake.routes[f"GET {API}/repos/acme-care/app/installation"] = lambda r: httpx.Response(200, json={"id": 77})

    def mint(req):
        box["minted"].append(json.loads(req.content or b"{}"))
        return httpx.Response(201, json={"token": f"ghs_inst{len(box['minted'])}",
                                         "expires_at": "2030-01-01T00:00:00Z"})
    fake.routes[f"POST {API}/app/installations/77/access_tokens"] = mint
    return box


def _connect(client, headers=ALICE):
    d = client.post("/v1/github/connect", headers=headers).json()
    return d, client.post("/v1/github/callback", headers=headers, json={"state": d["state"], "code": "good-code"})


def test_the_operators_app_from_env(client, gh, tmp_path):
    assert ga.enabled() and ga.app_row()["source"] == "env" and ga.app_row()["app_id"] == 4242
    st = client.get("/v1/code/github-app", headers=HA).json()
    assert st["configured"] is True and st["app"]["source"] == "env"
    assert "csec" not in json.dumps(st) and "PRIVATE" not in json.dumps(st)
    r = client.post("/v1/code/github-app/manifest", headers=HA, json={"redirect_url": "https://brain.example.org/"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "github_app.exists"
    assert client.delete("/v1/code/github-app", headers=HA).json()["error"]["code"] == "github_app.env"
    assert ga.app_jwt().count(".") == 2


def test_unavailable_without_the_oauth_half(client, gh, monkeypatch):
    monkeypatch.delenv("GITHUB_APP_CALLBACK_URL")
    # the client id alone still offers the device flow (SPEC §996) ...
    st = client.get("/v1/github", headers=ALICE).json()
    assert st["available"] is True and st["methods"] == {"web": False, "device": True}
    # ... and without it nothing is offered
    monkeypatch.delenv("GITHUB_APP_CLIENT_ID")
    assert client.get("/v1/github", headers=ALICE).json()["available"] is False
    r = client.post("/v1/github/connect", headers=ALICE)
    assert r.status_code == 409 and r.json()["error"]["code"] == "github.unavailable"


def test_connect_for_every_person_and_the_callback(client, gh, tmp_path, caplog):
    import logging
    caplog.set_level(logging.DEBUG)
    st = client.get("/v1/github", headers=BOB).json()      # bob is not an administrator
    assert st["available"] is True and st["connected"] is False and st["app"] == "eri-brain-test"
    d = client.post("/v1/github/connect", headers=BOB).json()
    assert d["state"].startswith(gu.STATE_PREFIX)
    assert d["url"].startswith("https://github.test/login/oauth/authorize?client_id=Iv23.client&")
    assert "redirect_uri=https%3A%2F%2Fbrain.example.org%2F" in d["url"]
    assert d["install_url"] == "https://github.test/apps/eri-brain-test/installations/new"
    # alice cannot bring back bob's state
    r = client.post("/v1/github/callback", headers=ALICE, json={"state": d["state"], "code": "good-code"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "github.bad_state"
    _, r = _connect(client)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["connected"] is True and out["login"] == "alice-gh" and "next" not in out
    assert out["installations"] == [{"id": 77, "account": "acme-care", "account_type": "Organization",
                                     "repository_selection": "selected",
                                     "manage_url": "https://github.test/organizations/acme-care/settings/installations/77"}]
    blob = json.dumps(out) + json.dumps(client.get("/v1/github", headers=ALICE).json()) + caplog.text
    assert "ghu_" not in blob and "ghr_" not in blob and "good-code" not in blob
    raw = json.dumps([list(x) for x in sqlite3.connect(str(tmp_path / "app.sqlite")).execute("SELECT * FROM gh_users")])
    assert UTOK not in raw and RTOK not in raw and "alice-gh" in raw
    # one ERI Code connection, with no token copied into it
    row = gu._conn_row("alice")
    assert row["kind"] == "app_user" and row["token_enc"] == "" and row["login"] == "alice-gh"
    assert forges.token_of(row) == UTOK
    assert forges.forge_for(row, "acme-care", "app")["username"] == "x-access-token"
    # bob is still not connected: per person
    assert client.get("/v1/github", headers=BOB).json()["connected"] is False
    # uninstalled on GitHub: the next read forgets it
    gh["installs"].clear()
    assert client.post("/v1/github/sync", headers=ALICE).json()["installations"] == []
    assert gu.installations_of("alice") == []


def test_callback_rules(client, gh):
    d = client.post("/v1/github/connect", headers=ALICE).json()
    # a bearer token of alice's cannot finish it (an agent could link an account of its choosing)
    r = client.post("/v1/github/callback", headers=HA, json={"state": d["state"], "code": "good-code"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "github.web_only"
    r = client.post("/v1/github/callback", headers=ALICE, json={"state": d["state"], "code": "bad-code"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "github.oauth"
    # single use
    r = client.post("/v1/github/callback", headers=ALICE, json={"state": d["state"], "code": "good-code"})
    assert r.status_code == 403
    # expired
    d = client.post("/v1/github/connect", headers=ALICE).json()
    gu._q("UPDATE gh_states SET created=? WHERE state=?", (time.time() - 3600, d["state"]))
    assert client.post("/v1/github/callback", headers=ALICE,
                       json={"state": d["state"], "code": "good-code"}).status_code == 403
    # no installation yet: where to pick the repositories
    gh["installs"].clear()
    _, r = _connect(client)
    assert r.json()["next"] == "https://github.test/apps/eri-brain-test/installations/new"


def test_refresh_and_broken_connection(client, gh):
    _connect(client)
    gu._q("UPDATE gh_users SET access_exp=? WHERE user_id='alice'", (time.time() + 30,))
    tok, exp, login = asyncio.run(gu.user_token("alice"))
    assert tok == "ghu_alice_refreshed_0002" and login == "alice-gh" and exp > time.time() + 3600
    assert gh["oauth"][-1]["grant_type"] == "refresh_token"
    # the refresh token was used: a second refresh with the old one is refused → reconnect
    gu._q("UPDATE gh_users SET access_exp=?, refresh_enc=? WHERE user_id='alice'",
          (time.time() - 1, gu.crypto.encrypt("ghr_stale")))
    assert asyncio.run(gu.user_token("alice")) is None
    st = client.get("/v1/github", headers=ALICE).json()
    assert st["connected"] is False and st["broken"] == "refresh_refused"
    with pytest.raises(Exception) as e:
        asyncio.run(forges.ready(gu._conn_row("alice")))
    assert getattr(e.value, "code", "") == "github.reconnect"


def test_disconnect_revokes_and_forgets(client, gh):
    _connect(client)
    cid = gu._conn_row("alice")["id"]
    # her ERI Code connection cannot be removed as a pasted token
    r = client.delete(f"/v1/code/connections/{cid}", headers=ALICE)
    assert r.status_code == 409 and r.json()["error"]["code"] == "code.connection_app"
    r = client.delete("/v1/github", headers=ALICE)
    assert r.json() == {"connected": False, "revoked": True}
    auth, body = gh["revoked"][0]
    assert auth == "Basic " + base64.b64encode(b"Iv23.client:csec-env").decode() and body == {"access_token": UTOK}
    assert gu.user_row("alice") is None and gu._conn_row("alice") is None and not gu.installations_of("alice")


# ── ERI Code ─────────────────────────────────────────────────────────────────

@pytest.fixture
def sessions(gh):
    from assist.code import service as svc
    now = time.time()
    for sid, owner, space in (("s" * 32, "alice", None), ("b" * 32, "bob", None), ("w" * 32, "alice", WS)):
        svc._q("INSERT INTO code_sessions (id, owner, principal, mode, status, created, updated, space_id) "
               "VALUES (?,?,?,?,?,?,?,?)", (sid, owner, owner, "worktree", "running", now, now, space))


def _ask(client, sid, repo="app"):
    return client.post("/v1/code/github-app/token", headers=RUNNER,
                       json={"session_id": sid, "owner": "acme-care", "repo": repo})


def test_runner_personal_session_pushes_as_the_person(client, gh, sessions):
    _connect(client)
    r = _ask(client, "s" * 32)
    assert r.status_code == 200 and r.json()["token"] == UTOK and r.json()["login"] == "alice-gh"
    assert not gh["minted"]                                   # no App token for a person's push
    # SPEC: brain-assist tells code-runner who to commit as — her own GitHub
    # identity, a noreply address since she connected through the App
    assert r.json()["author"] == {"name": "alice-gh", "email": "9001+alice-gh@users.noreply.github.com"}
    # bob did not connect and is not an administrator
    assert _ask(client, "b" * 32).json()["error"]["code"] == "github_app.not_for_owner"


def test_runner_token_omits_author_when_not_connected(client, gh, sessions):
    """Alice did not use «Connetti GitHub»: her personal session still pushes
    through the install's App (she is an administrator), but with no `author`
    to offer — never fabricated."""
    r = _ask(client, "s" * 32)
    assert r.status_code == 200 and r.json()["token"].startswith("ghs_")
    assert "author" not in r.json()


def test_runner_work_session_only_through_the_spaces_installation(client, gh, sessions):
    _connect(client)                                         # alice's own connection is NOT used in a space
    r = _ask(client, "w" * 32)
    assert r.status_code == 403 and r.json()["error"]["code"] == "github_app.space_session"
    assert client.post(f"/v1/github/spaces/{WS}/installations", headers=ALICE,
                       json={"installation_id": 77}).status_code == 201
    r = _ask(client, "w" * 32)
    assert r.status_code == 200 and r.json()["token"].startswith("ghs_") and r.json()["login"] == "eri-brain-test[bot]"
    assert gh["minted"][-1] == {"repositories": ["app"], "permissions": ga.CODE_PERMISSIONS}


def test_linking_an_installation_to_a_space(client, gh):
    url = f"/v1/github/spaces/{WS}/installations"
    # not connected: alice reaches no installation yet
    assert client.post(url, headers=ALICE, json={"installation_id": 77}).json()["error"]["code"] == \
        "github.not_your_installation"
    _connect(client)
    assert client.post(url, headers=ALICE, json={"installation_id": 78}).status_code == 403   # not hers
    assert client.post(url, headers=HA, json={"installation_id": 77}).status_code == 403      # not the dashboard
    # bob is a member, not an owner/admin
    assert client.post(url, headers=BOB, json={"installation_id": 77}).json()["error"]["code"] == "github.space_role"
    r = client.post(url, headers=ALICE, json={"installation_id": 77})
    assert r.status_code == 201 and r.json()["installation_id"] == 77 and r.json()["login"] == "eri-brain-test[bot]"
    assert client.post(url, headers=ALICE, json={"installation_id": 77}).status_code == 409
    st = client.get(f"/v1/github/spaces/{WS}", headers=ALICE).json()
    assert [i["installation_id"] for i in st["installations"]] == [77] and st["available"] == []
    # the space's connections now include it; ERI Code's work sessions push through it
    row = forges.space_rows(WS)[0]
    assert row["kind"] == "app_installation" and row["token_enc"] == ""
    asyncio.run(forges.ready(row))
    assert forges.token_of(row).startswith("ghs_")
    assert client.delete(f"{url}/77", headers=BOB).status_code == 403
    assert client.delete(f"{url}/77", headers=ALICE).json() == {"deleted": True}
    assert gu.space_installations(WS) == set()


def test_tracker_through_an_installation_needs_the_link(client, gh):
    tr = {"project_id": "pr_1", "ref": "https://github.test/acme-care/app", "space_id": WS,
          "project_status": "active", "primary": "https://github.test/acme-care/app", "mirrors": [],
          "meta": {"provider": "github", "connection_id": "app:77"}, "state": {}}
    with pytest.raises(engine.SyncError) as e:
        asyncio.run(engine.resolve_async(tr))
    assert e.value.code == "app_not_linked"                   # another space's installation: never
    _connect(client)
    client.post(f"/v1/github/spaces/{WS}/installations", headers=ALICE, json={"installation_id": 77})
    prov, repo, cred = asyncio.run(engine.resolve_async(tr))
    assert cred.token.startswith("ghs_") and (repo.owner, repo.name) == ("acme-care", "app")
    # the same installation named by its connection id
    tr["meta"]["connection_id"] = forges.space_rows(WS)[0]["id"]
    prov, repo, cred = asyncio.run(engine.resolve_async(tr))
    assert cred.token.startswith("ghs_")


# ── the App's webhook ────────────────────────────────────────────────────────

def _deliver(event, payload, secret=b"whsec-env", delivery=None):
    from fastapi.testclient import TestClient
    body = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()
    with TestClient(hooks.hooks_app) as c:
        return c.post("/hooks/github/app", content=body, headers={
            "X-Hub-Signature-256": sig, "X-GitHub-Event": event, "Content-Type": "application/json",
            "X-GitHub-Delivery": delivery or f"d-{time.time_ns()}"})


def test_app_webhook(client, gh):
    _connect(client)
    client.post(f"/v1/github/spaces/{WS}/installations", headers=ALICE, json={"installation_id": 77})
    assert _deliver("installation", {"action": "deleted", "installation": {"id": 77}},
                    secret=b"wrong").status_code == 401
    assert gu.space_installations(WS) == {77}
    assert _deliver("installation", {"action": "deleted", "installation": {"id": 77}},
                    delivery="d-1").status_code == 204
    assert gu.space_installations(WS) == set() and not gu.installations_of("alice")
    assert _deliver("github_app_authorization", {"action": "revoked", "sender": {"id": 9001}},
                    delivery="d-2").status_code == 204
    assert gu.user_row("alice") is None and gu._conn_row("alice") is None
    # a replay does nothing more; off without a webhook secret
    assert _deliver("github_app_authorization", {"action": "revoked", "sender": {"id": 9001}},
                    delivery="d-2").status_code == 204


def test_app_webhook_off_without_a_secret(client, gh, monkeypatch):
    monkeypatch.delenv("GITHUB_APP_WEBHOOK_SECRET")
    assert _deliver("ping", {}).status_code == 404


# ── ERI Chat ─────────────────────────────────────────────────────────────────

def _principal(user):
    from assist.auth import Principal
    return Principal(user_id=user, scopes=(user,), token_name=f"app-{user}", declared_scope=user)


def test_chat_tools_offered_to_who_connected(client, gh, fake):
    from assist.tools import ToolContext
    from assist.tools import github as tools
    assert tools.offer(_principal("alice"), None) == []
    _connect(client)
    assert tools.offer(_principal("alice"), None) == list(tools.NAMES)
    assert tools.offer(_principal("bob"), None) == []
    assert tools.offer(_principal("alice"), ["ask_brain"]) == []          # closed channel profile
    seen = []

    def issues(req):
        seen.append(req.headers.get("authorization"))
        return httpx.Response(200, json=[
            {"number": 12, "title": "Login breaks", "state": "open", "user": {"login": "carol"},
             "updated_at": "2026-10-01T10:00:00Z", "labels": [{"name": "bug"}]},
            {"number": 13, "title": "Fix login", "state": "open", "user": {"login": "dave"},
             "updated_at": "2026-10-02T10:00:00Z", "labels": [], "pull_request": {}}])
    fake.routes[f"GET {API}/repos/acme-care/app/issues"] = issues
    ctx = ToolContext(principal=_principal("alice"))
    out = asyncio.run(tools._issues(ctx, {"repo": "acme-care/app", "type": "issue"}))
    assert "#12 Login breaks — open · @carol" in out and "#13" not in out and "labels: bug" in out
    assert seen == [f"Bearer {UTOK}"]
    assert "owner/name" in asyncio.run(tools._issues(ctx, {"repo": "nope"}))
    ctx_b = ToolContext(principal=_principal("bob"))
    assert "not connected" in asyncio.run(tools._issues(ctx_b, {"repo": "acme-care/app"}))
    # a work space: never alice's personal token, only the space's installation
    import dataclasses
    from types import SimpleNamespace
    work = dataclasses.replace(_principal("alice"), space=SimpleNamespace(id=WS))
    assert tools.offer(work, None) == []
    client.post(f"/v1/github/spaces/{WS}/installations", headers=ALICE, json={"installation_id": 77})
    assert tools.offer(work, None) == list(tools.NAMES)
    seen.clear()
    asyncio.run(tools._issues(ToolContext(principal=work), {"repo": "acme-care/app"}))
    assert seen and seen[0].startswith("Bearer ghs_")
