# SPDX-License-Identifier: MPL-2.0
"""ERI Code forge connections (GitHub, Forgejo): store, API rules, push/PR and
repo creation through the phone approval (assist/code/forges.py).

Fictional people only: alice (the Code owner), bob. Fake GitHub and Forgejo
APIs are httpx MockTransport routes; code-runner is the FakeRunner of
test_code.py. The tokens are made up; every test checks they never come back.
"""
import asyncio
import json
import sqlite3
import time

import httpx
import pytest

from assist import model_registry, notify
from assist.code import forges
from assist.code import service as svc

from conftest import bearer
from test_code import FakeNotify, FakeRunner

SECRET = "s" * 40
GH_TOKEN = "github_pat_FAKE0000000000000000000000000000"
FJ_TOKEN = "fjtok_FAKE_0123456789abcdef0123456789"
EMAILS = {"alice@example.org": {"user_id": "alice", "scopes": ["alice", "home"]},
          "bob@example.org": {"user_id": "bob", "scopes": ["bob", "home"]}}
ALICE = {"X-Brain-Proxy-Secret": SECRET, "X-Forwarded-Email": "alice@example.org"}
BOB = {"X-Brain-Proxy-Secret": SECRET, "X-Forwarded-Email": "bob@example.org"}
PHONE = bearer("sbmcp_alice_phone")


@pytest.fixture
def env(fake, tmp_path, monkeypatch):
    kf = tmp_path / "approval.key"
    kf.write_text(bytes(range(32)).hex())
    import os
    os.chmod(kf, 0o600)
    for k, v in {"CODE_RUNNER_URL": "http://runner", "CODE_RUNNER_TOKEN": "rt", "CODE_OWNERS": "alice",
                 "CODE_STORE": str(tmp_path / "code.sqlite"), "CODE_WATCH": "0",
                 "OPS_APPROVER_TOKENS": "app-alice-phone",
                 "OPS_APPROVALS_STORE": str(tmp_path / "approvals.sqlite"),
                 "OPS_APPROVAL_KEY_FILE": str(kf), "MODEL_REGISTRY_FILE": "",
                 "ASSIST_PROXY_SECRET": SECRET, "MCP_SECRET_KEY": "k" * 40,
                 "CODE_FORGE_HOSTS": "forge.internal", "CODE_GITHUB_API": "https://api.github.test",
                 "CODE_GITHUB_WEB": "https://github.test"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("MCP_SECRET_KEY_FILE", raising=False)
    model_registry.reset()
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human"},
                  {"user_id": "bob", "display_name": "Bob", "kind": "human"},
                  {"user_id": "home", "display_name": "Home", "kind": "shared"}]
    fake.add_token("sbmcp_alice_phone", "alice+home", ["alice", "home"], name="app-alice-phone")
    fake.add_token("sbmcp_all", "all", ["all"], name="app-all")

    def by_email(req):
        from urllib.parse import unquote
        return httpx.Response(200, json=EMAILS.get(unquote(req.url.path.rsplit("/", 1)[-1]),
                                                   {"user_id": None, "scopes": []}))
    for e in EMAILS:
        fake.routes[f"GET mem0/v1/users/by-email/{e}"] = by_email
    seen = []

    def gh_user(req):
        seen.append(req)
        if req.headers.get("authorization") != f"Bearer {GH_TOKEN}":
            return httpx.Response(401, json={"message": "Bad credentials"})
        return httpx.Response(200, json={"login": "alice-gh"},
                              headers={"github-authentication-token-expiration": "2027-01-01 00:00:00 UTC"})

    def fj_user(req):
        seen.append(req)
        if req.headers.get("authorization") != f"token {FJ_TOKEN}":
            return httpx.Response(401, json={"message": "token is required"})
        return httpx.Response(200, json={"login": "alice", "id": 1})

    fake.routes["GET api.github.test/user"] = gh_user
    fake.routes["GET forge.internal/api/v1/user"] = fj_user
    fn = FakeNotify()
    monkeypatch.setattr(notify, "notify", fn)
    yield {"runner": FakeRunner(fake), "notify": fn, "seen": seen, "fake": fake}
    model_registry.reset()


def add(client, provider="forgejo", token=FJ_TOKEN, headers=ALICE, **kw):
    body = {"provider": provider, "token": token, **kw}
    if provider == "forgejo":
        body.setdefault("base_url", "http://forge.internal:3000")
        body.setdefault("public_url", "https://git.example.org")
    return client.post("/v1/code/connections", json=body, headers=headers)


def no_secret(text):
    assert GH_TOKEN not in text and FJ_TOKEN not in text
    assert GH_TOKEN[:20] not in text and FJ_TOKEN[:20] not in text


# ── store and API rules ─────────────────────────────────────────────────────

def test_add_test_list_remove(client, env):
    r = add(client)
    assert r.status_code == 200, r.text
    c = r.json()
    no_secret(r.text)
    assert c["provider"] == "forgejo" and c["login"] == "alice" and c["check"]["ok"]
    assert c["web_url"] == "https://git.example.org" and c["token_hint"].endswith("…")
    g = add(client, "github", GH_TOKEN, label="personal")
    assert g.status_code == 200, g.text
    gd = g.json()
    assert gd["login"] == "alice-gh" and gd["check"]["kind"] == "fine_grained"
    assert gd["check"]["expires"].startswith("2027")
    lst = client.get("/v1/code/connections", headers=ALICE)
    no_secret(lst.text)
    assert {x["provider"] for x in lst.json()["connections"]} == {"github", "forgejo"}
    assert lst.json()["can_manage"] is True
    t = client.post(f"/v1/code/connections/{c['id']}/test", headers=PHONE)     # testing is not a write
    assert t.status_code == 200 and t.json()["check"]["ok"]
    no_secret(t.text)
    cap = client.get("/v1/code/capabilities", headers=PHONE).json()
    assert cap["providers"]["forgejo"]["pr"] and cap["providers"]["forgejo"]["pr_kind"] == "wip"
    assert cap["providers"]["github"]["create_repo"] and cap["can_manage"] is False
    assert client.delete(f"/v1/code/connections/{c['id']}", headers=ALICE).json() == {"deleted": True}
    assert [x["provider"] for x in client.get("/v1/code/connections", headers=ALICE).json()["connections"]] == \
        ["github"]


def test_token_encrypted_at_rest(client, env, tmp_path):
    add(client)
    add(client, "github", GH_TOKEN)
    raw = (tmp_path / "code.sqlite").read_bytes()
    assert FJ_TOKEN.encode() not in raw and GH_TOKEN.encode() not in raw
    with sqlite3.connect(tmp_path / "code.sqlite") as c:
        encs = [r[0] for r in c.execute("SELECT token_enc FROM code_connections")]
    assert all(e.startswith("eri.v2.") for e in encs)       # AES-256-GCM envelope


def test_writes_only_from_the_dashboard(client, env):
    r = add(client, headers=PHONE)
    assert r.status_code == 403 and r.json()["error"]["code"] == "code.web_only"
    c = add(client).json()
    r = client.delete(f"/v1/code/connections/{c['id']}", headers=PHONE)
    assert r.status_code == 403 and r.json()["error"]["code"] == "code.web_only"
    assert client.get("/v1/code/connections", headers=PHONE).json()["can_manage"] is False


def test_owner_only(client, env):
    assert add(client, headers=BOB).status_code == 403
    assert client.get("/v1/code/connections", headers=BOB).status_code == 403
    assert client.get("/v1/code/capabilities", headers=bearer("sbmcp_all")).status_code == 403
    c = add(client).json()
    # bob cannot even see that the id exists
    assert client.post(f"/v1/code/connections/{c['id']}/test", headers=BOB).status_code == 403


def test_bad_token_not_saved(client, env):
    r = add(client, token="fjtok_WRONG_000000000000")
    assert r.status_code == 422 and r.json()["error"]["code"] == "code.connection_test_failed"
    assert "WRONG" not in r.text
    assert client.get("/v1/code/connections", headers=ALICE).json()["connections"] == []


def test_needs_an_encryption_key(client, env, monkeypatch):
    monkeypatch.delenv("MCP_SECRET_KEY")
    r = add(client)
    assert r.status_code == 503 and r.json()["error"]["code"] == "code.connection_secret"


@pytest.mark.parametrize("url,code", [
    ("http://example.org", "code.connection_url"),             # http only for allowed hosts
    ("https://10.0.0.5", "code.connection_private"),           # private address
    ("https://169.254.169.254", "code.connection_private"),    # metadata service
    ("https://127.0.0.1:3000", "code.connection_private"),
    ("https://[64:ff9b::a9fe:a9fe]", "code.connection_private"),   # metadata service spelled as NAT64
    ("https://[64:ff9b::7f00:1]", "code.connection_private"),      # loopback spelled as NAT64
    ("https://[::127.0.0.1]", "code.connection_private"),          # IPv4-compatible
    ("https://[::ffff:0:127.0.0.1]", "code.connection_private"),   # SIIT
    ("https://[fec0::1]", "code.connection_private"),              # deprecated site-local
    ("https://[64:ff9b:1::5db8:d70e]", "code.connection_private"),  # local-use NAT64: refused before the change too
    ("https://user:pw@forge.internal", "code.connection_url"),
    ("https://forge.internal/?x=1", "code.connection_url"),
    ("ftp://forge.internal", "code.connection_url"),
    ("https://forge.internal:99999", "code.connection_url"),
])
def test_ssrf_guard(client, env, url, code):
    r = add(client, base_url=url)
    assert r.status_code == 422 and r.json()["error"]["code"] == code
    assert not env["seen"]                                   # nothing was called


def test_public_hostname_resolving_to_private_refused(client, env, monkeypatch):
    monkeypatch.setattr(forges, "_resolve", lambda host: ["192.168.0.20"])
    r = add(client, base_url="https://git.example.org")
    assert r.status_code == 422 and r.json()["error"]["code"] == "code.connection_private"


@pytest.mark.parametrize("answer", ["64:ff9b::a9fe:a9fe", "64:ff9b::7f00:1", "::127.0.0.1", "fec0::1", "64:ff9b:1::5db8:d70e"])
def test_public_hostname_resolving_to_a_disguised_private_address_refused(client, env, monkeypatch, answer):
    monkeypatch.setattr(forges, "_resolve", lambda host: [answer])
    r = add(client, base_url="https://git.example.org")
    assert r.status_code == 422 and r.json()["error"]["code"] == "code.connection_private"
    assert not env["seen"]


def test_public_address_still_accepted(client, env, monkeypatch):
    monkeypatch.setattr(forges, "_resolve", lambda host: ["93.184.215.14", "2606:2800:21f:cb07:6820:80da:af6b:8b2c"])
    assert asyncio.run(forges.validate_base_url("https://git.example.org")) == "https://git.example.org"


def test_redirect_is_not_followed(client, env):
    env["fake"].routes["GET forge.internal/api/v1/user"] = lambda req: httpx.Response(
        302, headers={"location": "http://169.254.169.254/"})
    r = add(client)
    assert r.status_code == 422 and "redirect" in r.json()["error"]["message"]


# ── remotes and targets ─────────────────────────────────────────────────────

@pytest.mark.parametrize("url,want", [
    ("https://github.test/alice/app.git", ("github.test", "alice", "app")),
    ("git@github.test:alice/app.git", ("github.test", "alice", "app")),
    ("ssh://git@git.example.org:222/team/tool.git", ("git.example.org", "team", "tool")),
    ("http://forge.internal:3000/team/tool", ("forge.internal", "team", "tool")),
    ("/srv/git/local.git", None),
])
def test_parse_remote(url, want):
    assert forges.parse_remote(url) == want


def test_targets_match_connections(client, env):
    fj = add(client).json()
    gh = add(client, "github", GH_TOKEN).json()
    remotes = [{"name": "origin", "url": "ssh://git@git.example.org:222/alice/app.git"},
               {"name": "mirror", "url": "https://github.test/alice/app.git"},
               {"name": "other", "url": "https://gitlab.test/x/y.git"}]
    ts = forges.targets("alice", remotes)
    assert [(t["remote"], t["connection_id"]) for t in ts] == [("origin", fj["id"]), ("mirror", gh["id"])]
    assert forges.choose("alice", remotes)["connection_id"] == fj["id"]
    assert forges.choose("alice", remotes, gh["id"])["remote"] == "mirror"
    assert forges.choose("alice", remotes, remote="other") is None


# ── push + PR / publish through the phone approval ──────────────────────────

def _session(client, env, mode="worktree", remotes=None):
    body = {"mode": mode, "task": "Add a clamp() helper", **({"path": "app"} if mode != "new" else {"slug": "demo"})}
    d = client.post("/v1/code/sessions", json=body, headers=PHONE).json()
    live = env["runner"].sessions[d["id"]]
    live.update(mode=mode, path="demo" if mode == "new" else "app", remotes=remotes or [])
    return d["id"]


def _approve(client, aid):
    nonce = client.get(f"/v1/app/approvals/{aid}", headers=PHONE).json()["nonce"]
    return client.post(f"/v1/app/approvals/{aid}", json={"decision": "approve", "nonce": nonce}, headers=PHONE)


def _wait(pred, timeout=3.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if pred():
            return True
        time.sleep(0.02)
    return False


def _finish_calls(env):
    return [c for c in env["runner"].calls if c[1].endswith("/finish")]


def test_pr_to_forgejo_after_approval(client, env):
    fj = add(client).json()
    sid = _session(client, env, remotes=[{"name": "origin", "url": "https://git.example.org/alice/app.git"}])
    s = client.get(f"/v1/code/sessions/{sid}", headers=PHONE).json()
    assert s["push_targets"][0]["provider"] == "forgejo"
    r = client.post(f"/v1/code/sessions/{sid}/finish", json={"action": "pr"}, headers=PHONE)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["status"] == "approval_pending" and d["target"]["repo"] == "app"
    assert not _finish_calls(env)                                   # nothing before the approval
    push = env["notify"].sent[-1]["payload"]
    assert "forgejo alice/app" in push["body"]
    # the approval payload holds the connection id, never the token
    with sqlite3.connect(svc.cfg()["store"].replace("code.sqlite", "approvals.sqlite")) as c:
        stored = json.dumps([list(x) for x in c.execute("SELECT * FROM approvals")])
    no_secret(stored)
    assert _approve(client, d["approval_id"]).status_code == 200
    assert _wait(lambda: svc.row(sid)["status"] == "finished")
    body = _finish_calls(env)[0][2]
    assert body["action"] == "pr" and body["forge"] == {
        "provider": "forgejo", "api_url": "http://forge.internal:3000/api/v1", "git_url": "http://forge.internal:3000",
        "public_url": "https://git.example.org", "token": FJ_TOKEN, "username": "alice", "owner": "alice",
        "repo": "app", "private": True}
    assert fj["id"]


def test_pr_choose_connection_without_matching_remote(client, env):
    gh = add(client, "github", GH_TOKEN).json()
    sid = _session(client, env, remotes=[{"name": "origin", "url": "https://gitlab.test/x/y.git"}])
    r = client.post(f"/v1/code/sessions/{sid}/finish", json={"action": "pr", "connection_id": gh["id"]},
                    headers=PHONE)
    assert r.status_code == 422 and r.json()["error"]["code"] == "code.no_target"


def test_pr_without_connections_uses_runner_token(client, env):
    sid = _session(client, env, remotes=[{"name": "origin", "url": "https://github.test/alice/app.git"}])
    d = client.post(f"/v1/code/sessions/{sid}/finish", json={"action": "pr"}, headers=PHONE).json()
    assert d["target"] is None
    assert _approve(client, d["approval_id"]).status_code == 200
    assert _wait(lambda: _finish_calls(env))
    assert "forge" not in _finish_calls(env)[0][2]


def test_publish_new_project_on_github(client, env):
    gh = add(client, "github", GH_TOKEN).json()
    sid = _session(client, env, mode="new")
    r = client.post(f"/v1/code/sessions/{sid}/finish", json={"action": "publish"}, headers=PHONE)
    assert r.status_code == 422 and r.json()["error"]["code"] == "code.connection_required"
    r = client.post(f"/v1/code/sessions/{sid}/finish", json={"action": "publish", "connection_id": gh["id"],
                                                              "repo_name": "bad name"}, headers=PHONE)
    assert r.status_code == 422 and r.json()["error"]["code"] == "code.repo_name"
    d = client.post(f"/v1/code/sessions/{sid}/finish", json={"action": "publish", "connection_id": gh["id"]},
                    headers=PHONE).json()
    assert d["target"] == {"connection_id": gh["id"], "provider": "github", "owner": "alice-gh",
                           "repo": "demo", "private": True}
    assert not _finish_calls(env)
    assert _approve(client, d["approval_id"]).status_code == 200
    assert _wait(lambda: _finish_calls(env))
    body = _finish_calls(env)[0][2]
    assert body["action"] == "publish" and body["forge"]["api_url"] == "https://api.github.test"
    assert body["forge"]["repo"] == "demo" and body["forge"]["private"] is True


def test_publish_refused_for_worktree(client, env):
    gh = add(client, "github", GH_TOKEN).json()
    sid = _session(client, env)
    r = client.post(f"/v1/code/sessions/{sid}/finish", json={"action": "publish", "connection_id": gh["id"]},
                    headers=PHONE)
    assert r.status_code == 422 and r.json()["error"]["code"] == "code.publish_mode"


def test_removed_connection_fails_the_approved_push(client, env):
    fj = add(client).json()
    sid = _session(client, env, remotes=[{"name": "origin", "url": "https://git.example.org/alice/app.git"}])
    d = client.post(f"/v1/code/sessions/{sid}/finish", json={"action": "pr"}, headers=PHONE).json()
    client.delete(f"/v1/code/connections/{fj['id']}", headers=ALICE)
    _approve(client, d["approval_id"])
    time.sleep(0.2)
    assert not _finish_calls(env)
    assert svc.row(sid)["status"] != "finished"


def test_pr_through_the_github_app(client, env, monkeypatch, tmp_path):
    """SPEC §88: `connection_id: "app"` — no forge in the approval nor in the
    runner call; the runner asks for the App token at push time."""
    from assist.code import github_app as ga
    add(client, "github", GH_TOKEN)
    sid = _session(client, env, remotes=[{"name": "origin", "url": "https://github.test/alice/app.git"}])
    body = {"action": "pr", "connection_id": "app"}
    r = client.post(f"/v1/code/sessions/{sid}/finish", json=body, headers=PHONE)
    assert r.status_code == 422 and r.json()["error"]["code"] == "code.no_target"      # App off
    monkeypatch.setenv("GITHUB_APP_ENABLED", "1")
    monkeypatch.setenv("GITHUB_APP_STORE", str(tmp_path / "app.sqlite"))
    ga._q("INSERT INTO app (one, app_id, slug, pem_enc, created_by, created) VALUES (1, 1, ?, ?, ?, ?)",
          ("eri-acme", "x", "alice", time.time()))
    d = client.post(f"/v1/code/sessions/{sid}/finish", json=body, headers=PHONE).json()
    assert d["status"] == "approval_pending" and d["target"] is None
    assert _approve(client, d["approval_id"]).status_code == 200
    assert _wait(lambda: _finish_calls(env))
    assert "forge" not in _finish_calls(env)[0][2]


# ── commit author (SPEC: brain-assist tells code-runner who to commit as) ──

def test_check_token_stores_public_identity(client, env):
    """check_token stores the forge's public profile (id, name, email)
    alongside `login`, for :func:`forges.author_of` to use later."""
    env["fake"].routes["GET forge.internal/api/v1/user"] = lambda req: httpx.Response(
        200, json={"login": "alice", "id": 1, "full_name": "Alice Example", "email": "alice@forge.example"})
    c = add(client).json()
    assert c["check"]["name"] == "Alice Example"
    # stored for the runner, never shown on the screens (a space may see the row)
    assert "email" not in c["check"] and "user_id" not in c["check"]
    stored = json.loads(forges.get("alice", c["id"])["check_json"])
    assert stored["user_id"] == 1 and stored["email"] == "alice@forge.example"


def test_check_token_no_identity_fields_when_forge_gives_none(client, env):
    """GitHub's /user here gives no email/name/id: nothing is added, never
    fabricated."""
    g = add(client, "github", GH_TOKEN).json()
    assert "name" not in g["check"] and "email" not in g["check"] and "user_id" not in g["check"]


def test_author_of_github_noreply_synthesised(client, env):
    """No email from GitHub but a numeric id and login: a GitHub noreply
    address, same as GitHub itself would use for that account."""
    g = add(client, "github", GH_TOKEN).json()
    env["fake"].routes["GET api.github.test/user"] = lambda req: httpx.Response(
        200, json={"login": "alice-gh", "id": 555})
    client.post(f"/v1/code/connections/{g['id']}/test", headers=ALICE)
    row = forges.get("alice", g["id"])
    assert forges.author_of(row) == {"name": "alice-gh", "email": "555+alice-gh@users.noreply.github.com"}


def test_author_of_forgejo_real_email(client, env):
    """A Forgejo token that reports an email: used as-is, no synthesis."""
    env["fake"].routes["GET forge.internal/api/v1/user"] = lambda req: httpx.Response(
        200, json={"login": "alice", "id": 1, "full_name": "Alice Example", "email": "alice@forge.example"})
    fj = add(client).json()
    row = forges.get("alice", fj["id"])
    assert forges.author_of(row) == {"name": "Alice Example", "email": "alice@forge.example"}


def test_author_of_none_when_no_email_determinable(client, env):
    """Forgejo gives no email and it is not GitHub (no noreply fallback):
    never fabricate one."""
    fj = add(client).json()
    row = forges.get("alice", fj["id"])
    assert forges.author_of(row) is None


def test_forge_for_carries_author_when_known(client, env):
    """SPEC: `forge_for` adds `author` only when it can be determined."""
    env["fake"].routes["GET forge.internal/api/v1/user"] = lambda req: httpx.Response(
        200, json={"login": "alice", "id": 1, "full_name": "Alice Example", "email": "alice@forge.example"})
    fj = add(client).json()
    row = forges.get("alice", fj["id"])
    out = forges.forge_for(row, "alice", "app")
    assert out["author"] == {"name": "Alice Example", "email": "alice@forge.example"}


def test_forge_for_omits_author_when_unknown(client, env):
    gh = add(client, "github", GH_TOKEN).json()
    row = forges.get("alice", gh["id"])
    out = forges.forge_for(row, "alice", "app")
    assert "author" not in out


# ── DNS rebinding: the vetted address is the one connected to ───────────────

def test_forge_get_pins_the_vetted_ip_when_dns_changes(monkeypatch):
    """Public on the check, loopback on any later lookup: the request must go to the vetted IP, with the
    original Host and SNI, and never trigger a second resolution."""
    import asyncio
    import socket
    from assist import http as ahttp
    calls = {"n": 0}

    def getaddrinfo(host, *a, **k):
        calls["n"] += 1
        ip = "93.184.216.34" if calls["n"] == 1 else "127.0.0.1"          # rebinds after the first answer
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0))]
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    seen = {}

    def handler(req):
        seen.update(host=req.url.host, port=req.url.port, header=req.headers["host"],
                    sni=req.extensions.get("sni_hostname"), auth=req.headers.get("authorization"))
        return httpx.Response(200, json={"login": "x"})
    ahttp.reset(httpx.MockTransport(handler))
    try:
        r = asyncio.run(forges.forge_get("https://git.example.org:8443/api/v1/user",
                                         headers={"Authorization": "token t"}))
    finally:
        ahttp.reset()
    assert r.status_code == 200
    assert seen == {"host": "93.184.216.34", "port": 8443, "header": "git.example.org:8443",
                    "sni": "git.example.org", "auth": "token t"}
    assert calls["n"] == 1                                                # one lookup, no re-resolve at connect


def test_forge_get_refuses_when_the_host_is_private_at_connect_time(monkeypatch):
    import asyncio
    import socket
    from assist import http as ahttp
    from assist.errors import ApiError
    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda host, *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 0))])
    ahttp.reset(httpx.MockTransport(lambda req: pytest.fail("must not connect")))
    try:
        with pytest.raises(ApiError):
            asyncio.run(forges.forge_get("https://git.example.org/api/v1/user", headers={}))
    finally:
        ahttp.reset()


def test_forge_get_prefers_ipv4_and_falls_back_over_vetted_addresses(monkeypatch):
    import asyncio
    import socket
    from assist import http as ahttp
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: [
        (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2606:2800:220:1::1", 0, 0, 0)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))])
    hosts = []

    def handler(req):
        hosts.append(req.url.host)
        return httpx.Response(200, json={})
    ahttp.reset(httpx.MockTransport(handler))
    try:
        asyncio.run(forges.forge_get("https://git.example.org/x", headers={}))
        assert hosts == ["93.184.216.34"]                                 # IPv4 first
        hosts.clear()

        def v4_down(req):
            hosts.append(req.url.host)
            if "." in req.url.host:
                raise httpx.ConnectError("down")
            return httpx.Response(200, json={})
        ahttp.reset(httpx.MockTransport(v4_down))
        asyncio.run(forges.forge_get("https://git.example.org/x", headers={}))
        assert hosts == ["93.184.216.34", "2606:2800:220:1::1"]           # falls back to the other vetted one
    finally:
        ahttp.reset()


def test_add_connection_rebinding_between_check_and_connect_never_reaches_the_host(client, env, monkeypatch):
    """First lookup (validation) public, second (connection) loopback: the connection is refused, nothing is sent."""
    import socket
    n = {"i": 0}

    def gai(host, *a, **k):
        n["i"] += 1
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34" if n["i"] == 1 else "127.0.0.1", 0))]
    monkeypatch.setattr(socket, "getaddrinfo", gai)
    hits = []
    env["fake"].routes["GET 93.184.216.34/api/v1/user"] = lambda req: (hits.append(req.headers["host"]),
                                                                       httpx.Response(200, json={"login": "a"}))[1]
    r = add(client, base_url="https://git.example.org")
    assert r.status_code >= 400 and r.json()["error"]["code"] == "code.connection_private"   # refused at connect time
    assert hits == [] and not env["seen"]
