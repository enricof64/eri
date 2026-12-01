# SPDX-License-Identifier: AGPL-3.0-only
"""Push, pull requests and repo creation on GitHub / Forgejo (forges.py).

No network: forge APIs are httpx MockTransports, pushes go to a local bare
repository (file://) or to a local HTTP server that records the request.
The token is fictional; every test checks it never lands on disk.
"""
import asyncio
import base64
import http.server
import json
import os
import subprocess
import threading

import httpx
import pytest

from code_runner import forges, workspace
from code_runner.sessions import Manager

from conftest import make_repo, requires_git, sh

TOKEN = "fake_tok_0123456789abcdef"
MODELS = [{"id": "eri-nothink", "context_window": 1000, "max_tokens": 100}]


def no_token_on_disk(*roots):
    for root in roots:
        for dirpath, _, files in os.walk(root):
            for f in files:
                with open(os.path.join(dirpath, f), "rb") as fh:
                    assert TOKEN.encode() not in fh.read(), os.path.join(dirpath, f)


# ── pure helpers ────────────────────────────────────────────────────────────

def test_clean_url_and_parse_remotes():
    assert forges.clean_url("https://bob:secret@git.example.org:8443/o/r.git") == "https://git.example.org:8443/o/r.git"
    assert forges.clean_url("git@github.com:o/r.git") == "git@github.com:o/r.git"
    rows = forges.parse_remotes("remote.upstream.url https://github.com/a/b.git\n"
                                "remote.origin.url https://x:y@forge.example.org/me/app.git\n")
    assert rows == [{"name": "origin", "url": "https://forge.example.org/me/app.git"},
                    {"name": "upstream", "url": "https://github.com/a/b.git"}]


def test_redact_hides_token_and_basic_forms():
    b = base64.b64encode(f"alice:{TOKEN}".encode()).decode()
    text = f"fatal: {TOKEN} Authorization: Basic {b} x-access {base64.b64encode(f'x-access-token:{TOKEN}'.encode()).decode()}"
    out = forges.redact(text, TOKEN)
    assert TOKEN not in out and b not in out and "***" in out


def test_forge_validation():
    with pytest.raises(forges.ForgeError):
        forges.Forge(provider="gitlab", api_url="https://x", git_url="https://x", token=TOKEN)
    with pytest.raises(forges.ForgeError):
        forges.Forge(provider="github", api_url="ftp://x", git_url="https://x", token=TOKEN)
    with pytest.raises(forges.ForgeError):
        forges.Forge(provider="github", api_url="https://x", git_url="https://x", token=TOKEN, repo="../x")
    f = forges.Forge(provider="forgejo", api_url="http://forge:3000/api/v1/", git_url="http://forge:3000/",
                     token=TOKEN, owner="me", repo="app", public_url="https://forge.example.org")
    assert f.repo_git_url() == "http://forge:3000/me/app.git"
    assert f.repo_public_url() == "https://forge.example.org/me/app.git"
    env = forges.git_auth_env(f)
    assert env["GIT_CONFIG_KEY_1"] == "http.http://forge:3000/.extraheader"
    assert TOKEN not in repr(f)


# ── API calls (fake GitHub / Forgejo) ───────────────────────────────────────

class FakeApi:
    def __init__(self, status=201, body=None):
        self.requests = []
        self.status, self.body = status, body

    def __call__(self, req: httpx.Request):
        self.requests.append(req)
        return httpx.Response(self.status, json=self.body if self.body is not None else {
            "html_url": "https://forge.example.org/me/app/pulls/1", "full_name": "me/app", "private": True})

    def client(self):
        return httpx.AsyncClient(transport=httpx.MockTransport(self))


def gh():
    return forges.Forge(provider="github", api_url="https://api.github.com", git_url="https://github.com",
                        token=TOKEN, username="alice", owner="alice", repo="app")


def fj(owner="alice"):
    return forges.Forge(provider="forgejo", api_url="http://forge:3000/api/v1", git_url="http://forge:3000",
                        token=TOKEN, username="alice", owner=owner, repo="app")


def test_github_draft_pr():
    api = FakeApi()
    url = asyncio.run(forges.open_pr(gh(), "eri/code/x", "main", "Add clamp", "body", api.client()))
    req = api.requests[0]
    assert url.endswith("/pulls/1")
    assert req.url == "https://api.github.com/repos/alice/app/pulls"
    assert req.headers["authorization"] == f"Bearer {TOKEN}"
    body = json.loads(req.content)
    assert body["draft"] is True and body["title"] == "Add clamp" and body["head"] == "eri/code/x"


def test_forgejo_pr_is_wip():
    api = FakeApi()
    asyncio.run(forges.open_pr(fj(), "eri/code/x", "main", "Add clamp", "", api.client()))
    req = api.requests[0]
    assert req.url == "http://forge:3000/api/v1/repos/alice/app/pulls"
    assert req.headers["authorization"] == f"token {TOKEN}"
    body = json.loads(req.content)
    assert body["title"] == "WIP: Add clamp" and "draft" not in body


def test_pr_error_is_redacted():
    api = FakeApi(status=403, body={"message": f"bad credentials {TOKEN}"})
    with pytest.raises(forges.ForgeError) as e:
        asyncio.run(forges.open_pr(gh(), "b", "main", "t", "", api.client()))
    assert TOKEN not in str(e.value) and "HTTP 403" in str(e.value)


def test_github_ready_pr_when_not_draft():
    api = FakeApi()
    asyncio.run(forges.open_pr(gh(), "eri/code/x", "main", "Add clamp", "body", api.client(), draft=False))
    req = api.requests[0]
    body = json.loads(req.content)
    assert body["draft"] is False


def test_forgejo_ready_pr_has_no_wip():
    api = FakeApi()
    asyncio.run(forges.open_pr(fj(), "eri/code/x", "main", "WIP: Add clamp", "", api.client(), draft=False))
    req = api.requests[0]
    body = json.loads(req.content)
    assert body["title"] == "Add clamp"


def test_update_pr_patches_title_and_body():
    api = FakeApi(status=200, body={"html_url": "https://forge.example.org/alice/app/pull/3"})
    url = asyncio.run(forges.update_pr(gh(), 3, "New title", "New body", client=api.client()))
    req = api.requests[0]
    assert req.method == "PATCH"
    assert req.url == "https://api.github.com/repos/alice/app/pulls/3"
    body = json.loads(req.content)
    assert body == {"title": "New title", "body": "New body"}
    assert url.endswith("/pull/3")


def test_update_pr_forgejo_keeps_wip_for_drafts():
    api = FakeApi(status=200, body={"html_url": "https://forge.example.org/alice/app/pulls/3"})
    asyncio.run(forges.update_pr(fj(), 3, "Fix", "b", draft=True, client=api.client()))
    req = api.requests[0]
    body = json.loads(req.content)
    assert body["title"] == "WIP: Fix"

    api = FakeApi(status=200, body={"html_url": "https://forge.example.org/alice/app/pulls/3"})
    asyncio.run(forges.update_pr(fj(), 3, "WIP: Fix", "b", draft=False, client=api.client()))
    req = api.requests[0]
    body = json.loads(req.content)
    assert body["title"] == "Fix"


def test_update_pr_error_is_redacted():
    api = FakeApi(status=422, body={"message": f"nope {TOKEN}"})
    with pytest.raises(forges.ForgeError) as e:
        asyncio.run(forges.update_pr(gh(), 3, "New title", "b", client=api.client()))
    assert TOKEN not in str(e.value) and "HTTP 422" in str(e.value)


@pytest.mark.parametrize("owner,path", [("alice", "/api/v1/user/repos"), ("team", "/api/v1/orgs/team/repos")])
def test_create_repo_user_or_org(owner, path):
    api = FakeApi(body={"full_name": f"{owner}/app", "html_url": f"https://forge.example.org/{owner}/app",
                        "private": True})
    out = asyncio.run(forges.create_repo(fj(owner), "demo", api.client()))
    assert api.requests[0].url.path == path
    assert json.loads(api.requests[0].content)["private"] is True
    assert out["full_name"] == f"{owner}/app"


def test_create_repo_exists():
    api = FakeApi(status=409, body={"message": "The repository with the same name already exists."})
    with pytest.raises(forges.ForgeError, match="already exists"):
        asyncio.run(forges.create_repo(fj(), "", api.client()))


# ── git push with an ephemeral credential ───────────────────────────────────

class _Recorder(http.server.BaseHTTPRequestHandler):
    seen = []

    def do_GET(self):  # noqa: N802
        _Recorder.seen.append(self.headers.get("Authorization"))
        self.send_response(403)
        self.end_headers()

    def log_message(self, *a):
        pass


@requires_git
def test_push_sends_header_only_to_the_forge_and_never_persists(env, tmp_path):
    repo = make_repo(env["root"] / "repo")
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Recorder)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{srv.server_port}"
        f = forges.Forge(provider="forgejo", api_url=base + "/api/v1", git_url=base, token=TOKEN,
                         username="alice", owner="alice", repo="app")
        ws = workspace.create_worktree("a" * 32, "repo", "task")
        with pytest.raises(workspace.GitError) as e:
            workspace.push_branch(ws, f)
        assert TOKEN not in str(e.value)
    finally:
        srv.shutdown()
    want = "Basic " + base64.b64encode(f"alice:{TOKEN}".encode()).decode()
    assert want in _Recorder.seen
    no_token_on_disk(repo, ws.path, env["state"])


@requires_git
def test_manager_pr_with_forge_pushes_branch(env, tmp_path, monkeypatch):
    make_repo(env["root"] / "repo")
    bare = tmp_path / "remote" / "alice" / "app.git"
    bare.parent.mkdir(parents=True)
    sh("git", "init", "-q", "--bare", str(bare))
    opened = {}

    async def fake_pr(f, head, base, title, body, client=None):
        opened.update(head=head, base=base, title=title, provider=f.provider)
        return "https://forge.example.org/alice/app/pulls/7"

    monkeypatch.setattr(forges, "open_pr", fake_pr)
    m = Manager()

    async def go():
        sess = await m.create("alice", "worktree", "Add clamp", "eri-nothink", MODELS, path="repo", start=False)
        with open(os.path.join(sess.ws.path, "clamp.py"), "w") as fh:
            fh.write("def clamp(x): return x\n")
        forge = {"provider": "forgejo", "api_url": "http://forge:3000/api/v1",
                 "git_url": f"file://{tmp_path}/remote", "token": TOKEN, "username": "alice",
                 "owner": "alice", "repo": "app"}
        return sess, await m.finish(sess.id, "pr", forge=forge)

    sess, out = asyncio.run(go())
    assert out["pr_url"].endswith("/pulls/7") and out["repo"] == "alice/app"
    assert opened["head"] == sess.ws.branch and opened["base"] == "main"
    heads = sh("git", "--git-dir", str(bare), "for-each-ref", "--format=%(refname)")
    assert f"refs/heads/{sess.ws.branch}" in heads
    no_token_on_disk(env["root"], env["state"], bare)


@requires_git
def test_manager_publish_new_project(env, tmp_path, monkeypatch):
    bare = tmp_path / "remote" / "alice" / "demo.git"
    bare.parent.mkdir(parents=True)
    sh("git", "init", "-q", "--bare", str(bare))
    made = {}

    async def fake_create(f, description="", client=None):
        made.update(owner=f.owner, repo=f.repo, private=f.private)
        return {"full_name": "alice/demo", "html_url": "https://forge.example.org/alice/demo", "private": True}

    monkeypatch.setattr(forges, "create_repo", fake_create)
    m = Manager()

    async def go():
        sess = await m.create("alice", "new", "Start demo", "eri-nothink", MODELS, slug="demo", start=False)
        with open(os.path.join(sess.ws.path, "main.py"), "w") as fh:
            fh.write("print(1)\n")
        forge = {"provider": "forgejo", "api_url": "http://forge:3000/api/v1",
                 "git_url": f"file://{tmp_path}/remote", "public_url": "https://forge.example.org",
                 "token": TOKEN, "username": "alice", "owner": "alice", "repo": "demo", "private": True}
        with pytest.raises(ValueError):
            await m.finish(sess.id, "pr", forge=forge)          # new projects publish, not pr
        return sess, await m.finish(sess.id, "publish", forge=forge)

    sess, out = asyncio.run(go())
    assert made == {"owner": "alice", "repo": "demo", "private": True}
    assert out["repo"] == "alice/demo" and out["private"] is True
    assert "refs/heads/main" in sh("git", "--git-dir", str(bare), "for-each-ref", "--format=%(refname)")
    origin = subprocess.run(["git", "-C", str(env["root"] / "demo"), "remote", "get-url", "origin"],
                            capture_output=True, text=True).stdout.strip()
    assert origin == "https://forge.example.org/alice/demo.git"
    assert sess.public()["remotes"] == [{"name": "origin", "url": origin}]
    no_token_on_disk(env["root"], env["state"], bare)


@requires_git
def test_worktree_session_lists_remotes(env):
    repo = make_repo(env["root"] / "repo")
    sh("git", "-C", repo, "remote", "add", "origin", "https://bob:pw@forge.example.org/bob/repo.git")
    m = Manager()
    sess = asyncio.run(m.create("alice", "worktree", "x", "eri-nothink", MODELS, path="repo", start=False))
    assert sess.public()["remotes"] == [{"name": "origin", "url": "https://forge.example.org/bob/repo.git"}]
    from code_runner import paths
    row = [r for r in paths.listing(details=True) if r["path"] == "repo"][0]
    assert row["remotes"][0]["url"] == "https://forge.example.org/bob/repo.git"
