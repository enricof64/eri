# SPDX-License-Identifier: AGPL-3.0-only
"""«Nuovo progetto» (SPEC §112): project creation flow with approval."""
import asyncio
import json
import time
from typing import Dict, Any

import httpx
import pytest
import sqlite3

from conftest import bearer
from test_code import FakeNotify

from assist import approvals, model_registry, notify, spaces
from assist.code import new_project, forges
from assist.code import service as svc
from assist.mcp_client import crypto

WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
SC = "w-7k2m9q4z"
GH = "https://github.test"


def H(who):
    return bearer(f"sbmcp_{who}")


@pytest.fixture
def world(fake, monkeypatch, tmp_path):
    """Setup for new_project tests: env, tokens, mem0 routes, runner."""
    kf = tmp_path / "approval.key"
    kf.write_text(bytes(range(32)).hex())
    import os
    os.chmod(kf, 0o600)
    
    # Environment setup
    for k, v in {
        "CODE_RUNNER_URL": "http://runner", "CODE_RUNNER_TOKEN": "rt", "CODE_OWNERS": "alice",
        "CODE_STORE": str(tmp_path / "code.sqlite"), "CODE_WATCH": "0",
        "OPS_APPROVER_TOKENS": "app-alice", "OPS_APPROVALS_STORE": str(tmp_path / "approvals.sqlite"),
        "NOTIFY_INBOX_STORE": str(tmp_path / "notifications.sqlite"),
        "OPS_APPROVAL_KEY_FILE": str(kf), "MODEL_REGISTRY_FILE": "", "MCP_SECRET_KEY": "k" * 40,
        "CODE_GITHUB_API": "https://api.github.test", "CODE_GITHUB_WEB": GH,
        "CODE_FORGE_HOSTS": "forge.internal", "CODE_MEMORY": "0", "SPACES_ENABLED": "1",
        "CODE_FORK_WAIT_S": "1", "CODE_FORK_POLL_S": "0",
    }.items():
        monkeypatch.setenv(k, v)
    
    monkeypatch.delenv("MCP_SECRET_KEY_FILE", raising=False)
    model_registry.reset()
    spaces.reset_cache()
    monkeypatch.setattr(svc, "CLOSE_INLINE", True)
    
    # Tokens and users
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True}]

    # Context handler
    def ctx(req):
        u = req.url.params.get("as_user")
        if u != "alice":
            return httpx.Response(404, json={})
        return httpx.Response(200, json={
            "personal": False, "role": "owner", "project_scope": "all",
            "projects": [], "project_ids": [],
            "code": True, "code_project_ids": [],
            "space": {"id": WS, "kind": "work", "scope_id": SC, "name": "Lavoro",
                      "instructions": "", "status": "active"},
            "readable": [SC], "writable": [SC]
        })

    def spaces_list(req):
        u = req.url.params.get("as_user")
        if u != "alice":
            return httpx.Response(404, json={})
        return httpx.Response(200, json={
            "spaces": [
                {"id": f"personal:{u}", "kind": "personal", "name": ""},
                {"id": WS, "kind": "work", "name": "Lavoro", "scope_id": SC}
            ]
        })

    # In-memory project store for re-runs
    projects_store = {}
    
    def projects(req):
        u = req.url.params.get("as_user")
        if u != "alice":
            return httpx.Response(404, json={})
        space_id = req.url.path.split("/")[4]
        if space_id.startswith("personal:"):
            return httpx.Response(200, json={"projects": projects_store.get(space_id, [])})
        return httpx.Response(200, json={"projects": projects_store.get(space_id, [])})

    def create_project(req):
        u = req.url.params.get("as_user")
        if u != "alice":
            return httpx.Response(404, json={})
        space_id = req.url.path.split("/")[4]
        body = json.loads(req.content) if req.content else {}
        # Create new project
        existing = projects_store.get(space_id, [])
        pid = f"pr_new{len(existing)}"
        proj = {"id": pid, **body}
        if space_id not in projects_store:
            projects_store[space_id] = []
        projects_store[space_id].append(proj)
        return httpx.Response(201, json=proj)

    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/context"] = ctx
    fake.routes[f"GET mem0/v1/internal/spaces"] = spaces_list
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/projects"] = projects
    fake.routes[f"GET mem0/v1/internal/spaces/personal:alice/projects"] = projects
    fake.routes[f"POST mem0/v1/internal/spaces/{WS}/projects"] = create_project
    fake.routes[f"POST mem0/v1/internal/spaces/personal:alice/projects"] = create_project

    # Runner
    class Runner:
        def __init__(self):
            self.calls = []
        
        def handle(self, req):
            if req.url.path == "/projects/prepare":
                body = json.loads(req.content) if req.content else {}
                self.calls.append(body)
                return httpx.Response(200, json={"path": body.get("name", "project"), "created": True})
            return httpx.Response(404, json={})

    runner = Runner()
    fake.routes["POST runner/projects/prepare"] = runner.handle

    # Setup notify with FakeNotify
    fake_notify = FakeNotify()
    monkeypatch.setattr(notify, "notify", fake_notify)

    state = {"runner": runner, "notify": fake_notify, "projects_store": projects_store}
    return state


def _approve(client, aid):
    """Helper to approve an approval."""
    nonce = client.get(f"/v1/app/approvals/{aid}", headers=H("alice")).json()["nonce"]
    return client.post(f"/v1/app/approvals/{aid}", json={"decision": "approve", "nonce": nonce}, headers=H("alice"))


# ── Test: local kind ──

def test_new_project_local_kind_creates_folder_and_project(client, world):
    """POST {kind: "local", name: "notes", git_init: true} -> 201 done."""
    r = client.post("/v1/code/projects", json={
        "kind": "local",
        "name": "notes",
        "git_init": True,
        "brain_project": True,
    }, headers=H("alice"))
    
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["status"] == "done"
    assert d["kind"] == "local"
    assert d["name"] == "notes"
    assert d["folder"] == "notes"
    assert d["project_id"] is not None
    
    # Runner received the correct call
    runner_calls = world["runner"].calls
    assert len(runner_calls) == 1
    assert runner_calls[0]["name"] == "notes"
    assert runner_calls[0]["kind"] == "init"
    assert runner_calls[0]["git_init"] is True


def test_new_project_local_kind_idempotent(client, world):
    """POST {kind: "local", name: "notes"} twice -> second is 200, no duplicate runner call."""
    body = {
        "kind": "local",
        "name": "notes",
        "git_init": True,
        "brain_project": True,
    }
    
    # First call
    r1 = client.post("/v1/code/projects", json=body, headers=H("alice"))
    assert r1.status_code == 201
    d1 = r1.json()
    key = d1["key"]
    
    # Second call: same body
    r2 = client.post("/v1/code/projects", json=body, headers=H("alice"))
    assert r2.status_code == 200, r2.text
    d2 = r2.json()
    
    # Same project, same status
    assert d2["key"] == key
    assert d2["status"] == "done"
    assert d2["project_id"] == d1["project_id"]
    
    # Only one runner call
    assert len(world["runner"].calls) == 1


# ── Test: fork kind ──

def test_new_project_fork_approval_then_execution(client, world, fake):
    """Fork creation needs approval. After approval, fork exists and project created."""
    # Setup: acme/tool exists on GitHub
    def get_repo(req):
        path = req.url.path
        if path == "/repos/acme/tool":
            return httpx.Response(200, json={
                "full_name": "acme/tool",
                "html_url": f"{GH}/acme/tool",
                "default_branch": "main",
                "private": False,
                "fork": False,
            })
        if path == "/repos/alice/tool":
            # First time: doesn't exist
            if getattr(get_repo, "alice_tool_exists", False):
                return httpx.Response(200, json={
                    "full_name": "alice/tool",
                    "html_url": f"{GH}/alice/tool",
                    "default_branch": "main",
                    "private": False,
                    "fork": True,
                    "parent": {"full_name": "acme/tool"},
                })
            return httpx.Response(404)
        return httpx.Response(404)
    
    def create_fork(req):
        path = req.url.path
        if path == "/repos/acme/tool/forks":
            # Mark that fork now exists
            get_repo.alice_tool_exists = True
            return httpx.Response(202, json={
                "full_name": "alice/tool",
                "html_url": f"{GH}/alice/tool",
                "default_branch": "main",
                "fork": True,
                "parent": {"full_name": "acme/tool"},
            })
        return httpx.Response(404)
    
    fake.routes["GET api.github.test/repos/acme/tool"] = get_repo
    fake.routes["GET api.github.test/repos/alice/tool"] = get_repo
    fake.routes["POST api.github.test/repos/acme/tool/forks"] = create_fork
    
    # Add a GitHub connection for alice using forges._q
    forges._q("""INSERT INTO code_connections 
        (id, owner, provider, label, base_url, public_url, token_enc, login, created, updated)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        ("gh-alice", "alice", "github", "My GitHub", "https://api.github.test", GH,
         crypto.encrypt("gh-token"), "alice", time.time(), time.time()))
    
    # POST fork request
    r = client.post("/v1/code/projects", json={
        "kind": "fork",
        "source_url": f"{GH}/acme/tool",
        "connection_id": "gh-alice",
        "space_id": "personal:alice",
    }, headers=H("alice"))
    
    assert r.status_code == 202, r.text
    d = r.json()
    assert d["status"] == "approval_pending"
    assert "approval_id" in d
    assert "approval" in d
    aid = d["approval_id"]
    key = d["key"]
    
    # Approve
    assert _approve(client, aid).status_code == 200
    
    # The approval itself runs the steps in the background (`execute_approved`). Running them here as
    # well made two `run_steps` race on the same key (UNIQUE projects.owner/brain_project_id): wait.
    deadline = time.time() + 10
    while time.time() < deadline and (approvals.get(aid) or {}).get("status") not in ("executed", "failed"):
        time.sleep(0.02)
    assert approvals.get(aid)["status"] == "executed"
    
    # Check result
    r = client.get(f"/v1/code/projects/new/{key}", headers=H("alice"))
    result = r.json()
    assert result["status"] == "done"
    assert result["repo"]["full"] == "alice/tool"
    assert result["folder"] == "tool"
    assert result["project_id"] is not None


def test_new_project_fork_exists_reuse_no_approval(client, world, fake):
    """Fork of acme/tool by alice already exists -> reuse without approval."""
    # Pre-populate: alice/tool already is a fork of acme/tool
    def get_repo(req):
        path = req.url.path
        if path == "/repos/acme/tool":
            return httpx.Response(200, json={
                "full_name": "acme/tool",
                "html_url": f"{GH}/acme/tool",
                "default_branch": "main",
                "fork": False,
            })
        if path == "/repos/alice/tool":
            return httpx.Response(200, json={
                "full_name": "alice/tool",
                "html_url": f"{GH}/alice/tool",
                "default_branch": "main",
                "fork": True,
                "parent": {"full_name": "acme/tool"},
            })
        return httpx.Response(404)
    
    fake.routes["GET api.github.test/repos/acme/tool"] = get_repo
    fake.routes["GET api.github.test/repos/alice/tool"] = get_repo
    
    # Connection
    forges._q("""INSERT INTO code_connections 
        (id, owner, provider, label, base_url, public_url, token_enc, login, created, updated)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        ("gh-alice", "alice", "github", "My GitHub", "https://api.github.test", GH,
         crypto.encrypt("gh-token"), "alice", time.time(), time.time()))
    
    # POST fork request
    r = client.post("/v1/code/projects", json={
        "kind": "fork",
        "source_url": f"{GH}/acme/tool",
        "connection_id": "gh-alice",
        "space_id": "personal:alice",
    }, headers=H("alice"))
    
    # Should complete directly, no approval
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["status"] == "done"
    assert d["repo"]["full"] == "alice/tool"
    assert d["repo"].get("reused") is True


def test_new_project_fork_name_taken_not_fork(client, world, fake):
    """alice/tool exists but is NOT a fork -> 409 code.name_taken."""
    def get_repo(req):
        path = req.url.path
        if path == "/repos/acme/tool":
            return httpx.Response(200, json={
                "full_name": "acme/tool", "fork": False
            })
        if path == "/repos/alice/tool":
            return httpx.Response(200, json={
                "full_name": "alice/tool", "fork": False
            })
        return httpx.Response(404)
    
    fake.routes["GET api.github.test/repos/acme/tool"] = get_repo
    fake.routes["GET api.github.test/repos/alice/tool"] = get_repo
    
    forges._q("""INSERT INTO code_connections 
        (id, owner, provider, label, base_url, public_url, token_enc, login, created, updated)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        ("gh-alice", "alice", "github", "My GitHub", "https://api.github.test", GH,
         crypto.encrypt("gh-token"), "alice", time.time(), time.time()))
    
    r = client.post("/v1/code/projects", json={
        "kind": "fork",
        "source_url": f"{GH}/acme/tool",
        "connection_id": "gh-alice",
        "space_id": "personal:alice",
    }, headers=H("alice"))
    
    assert r.status_code == 409
    assert "code.name_taken" in r.text


def test_new_project_work_space_personal_connection_forbidden(client, world, fake):
    """A personal connection NOT linked to the work space -> 422 code.connection_not_linked
    (still refused, now saying how to fix it; SPEC §126)."""
    forges._q("""INSERT INTO code_connections 
        (id, owner, provider, label, base_url, public_url, token_enc, login, created, updated)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        ("gh-alice", "alice", "github", "My GitHub", "https://api.github.test", GH,
         crypto.encrypt("gh-token"), "alice", time.time(), time.time()))
    
    r = client.post("/v1/code/projects", json={
        "kind": "fork",
        "source_url": f"{GH}/acme/tool",
        "connection_id": "gh-alice",
        "space_id": WS,  # Work space, not personal
    }, headers=H("alice"))
    
    assert r.status_code == 422
    assert "code.connection_not_linked" in r.text and "Lavoro" in r.text


def test_new_project_work_space_header_rejected(client, world):
    """X-Brain-Space header on new_project -> 409 code.personal_only."""
    r = client.post("/v1/code/projects", json={
        "kind": "local",
        "name": "test",
    }, headers={**H("alice"), "X-Brain-Space": WS})
    
    assert r.status_code == 409
    assert "code.personal_only" in r.text


# ── Test: scratch kind with scope error ──

# ── Test: scratch kind with scope error ──

def test_new_project_scratch_token_scope_error_then_retry(client, world, fake):
    """scratch POST /user/repos returns 403 -> error; retry after fixing -> done."""
    call_state = {"first_403": True}
    create_bodies = []
    
    def create_repo(req):
        body = json.loads(req.content) if req.content else {}
        create_bodies.append(body)
        if call_state["first_403"]:
            call_state["first_403"] = False
            return httpx.Response(403, json={"message": "token lacks repo.write permission"})
        # Second call succeeds
        return httpx.Response(201, json={
            "full_name": "alice/newapp",
            "html_url": f"{GH}/alice/newapp",
            "default_branch": "main",
            "private": True,
        })
    
    fake.routes["POST api.github.test/user/repos"] = create_repo
    
    forges._q("""INSERT INTO code_connections 
        (id, owner, provider, label, base_url, public_url, token_enc, login, created, updated)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        ("gh-alice", "alice", "github", "My GitHub", "https://api.github.test", GH,
         crypto.encrypt("gh-token"), "alice", time.time(), time.time()))
    
    # First attempt
    r = client.post("/v1/code/projects", json={
        "kind": "scratch",
        "name": "newapp",
        "connection_id": "gh-alice",
        "space_id": "personal:alice",
    }, headers=H("alice"))
    
    d = r.json()
    assert r.status_code == 202, r.text
    aid = d["approval_id"]
    key = d["key"]
    
    # Approve first attempt - this also runs the steps
    _approve(client, aid)
    
    # Check status - should be error due to 403
    r = client.get(f"/v1/code/projects/new/{key}", headers=H("alice"))
    result = r.json()
    assert result["status"] == "error"
    assert "code.forge_scope" in result["error"]
    
    # Re-POST same body to retry
    r2 = client.post("/v1/code/projects", json={
        "kind": "scratch",
        "name": "newapp",
        "connection_id": "gh-alice",
        "space_id": "personal:alice",
    }, headers=H("alice"))
    
    # Should either ask for approval again or go straight to done
    if r2.status_code == 202:
        # Need approval again
        _approve(client, r2.json()["approval_id"])
    
    # Check status - should be done now
    r3 = client.get(f"/v1/code/projects/new/{key}", headers=H("alice"))
    result = r3.json()
    assert result["status"] == "done"
    
    # Verify body had auto_init and private
    assert len(create_bodies) >= 2
    assert create_bodies[1]["auto_init"] is True
    assert create_bodies[1]["private"] is True
    
    # Exactly one project created
    projects = world["projects_store"].get("personal:alice", [])
    assert len(projects) == 1
    
    # Exactly one runner prepare call with kind "clone"
    clone_calls = [c for c in world["runner"].calls if c.get("kind") == "clone"]
    assert len(clone_calls) == 1


def test_new_project_fork_deny_approval(client, world, fake):
    """Approve with decision 'deny' -> status 'denied', no fork POST."""
    def get_repo(req):
        path = req.url.path
        if path == "/repos/acme/tool":
            return httpx.Response(200, json={
                "full_name": "acme/tool",
                "html_url": f"{GH}/acme/tool",
                "default_branch": "main",
                "fork": False,
            })
        if path == "/repos/alice/tool":
            return httpx.Response(404)
        return httpx.Response(404)
    
    fake.routes["GET api.github.test/repos/acme/tool"] = get_repo
    fake.routes["GET api.github.test/repos/alice/tool"] = get_repo
    
    forges._q("""INSERT INTO code_connections 
        (id, owner, provider, label, base_url, public_url, token_enc, login, created, updated)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        ("gh-alice", "alice", "github", "My GitHub", "https://api.github.test", GH,
         crypto.encrypt("gh-token"), "alice", time.time(), time.time()))
    
    # POST fork request
    r = client.post("/v1/code/projects", json={
        "kind": "fork",
        "source_url": f"{GH}/acme/tool",
        "connection_id": "gh-alice",
        "space_id": "personal:alice",
    }, headers=H("alice"))
    
    assert r.status_code == 202, r.text
    d = r.json()
    aid = d["approval_id"]
    key = d["key"]
    
    # Get nonce and deny
    nonce = client.get(f"/v1/app/approvals/{aid}", headers=H("alice")).json()["nonce"]
    r_deny = client.post(f"/v1/app/approvals/{aid}", json={"decision": "deny", "nonce": nonce}, headers=H("alice"))
    assert r_deny.status_code == 200
    
    # Check status is denied
    r = client.get(f"/v1/code/projects/new/{key}", headers=H("alice"))
    result = r.json()
    assert result["status"] == "denied"
    
    # No fork POST call was made
    fork_posts = [c for c in fake.calls if c.method == "POST" and "/forks" in str(c.url.path)]
    assert len(fork_posts) == 0


# ── Test: parse_source ──

def test_parse_source_web_url(client):
    """parse_source extracts owner/repo from web URLs."""
    # Test from GitHub web URL
    result = new_project.parse_source(f"{GH}/alice/tool")
    assert result == ("github.test", "alice", "tool")
    
    # Test with /tree/main path
    result = new_project.parse_source(f"{GH}/alice/tool/tree/main")
    assert result == ("github.test", "alice", "tool")
    
    # Test with .git extension
    result = new_project.parse_source(f"{GH}/alice/tool.git")
    assert result == ("github.test", "alice", "tool")


def test_parse_source_git_remote(client):
    """parse_source handles git:// and ssh:// remotes."""
    result = new_project.parse_source("git@github.test:alice/tool.git")
    assert result == ("github.test", "alice", "tool")
    
    result = new_project.parse_source("ssh://git@github.test/alice/tool.git")
    assert result == ("github.test", "alice", "tool")


def test_parse_source_invalid(client):
    """parse_source rejects invalid URLs."""
    assert new_project.parse_source("not a url") is None
    assert new_project.parse_source(f"{GH}/alice") is None  # Missing repo
    assert new_project.parse_source(f"{GH}") is None


# ── SPEC §126: the default projects space ──

def _seed_work_project(world, pid="pr_01JABCDEFGHJKMNPQRSTVWXYZ1"):
    world["projects_store"].setdefault(WS, []).append({"id": pid, "name": "old", "links": []})


def test_default_space_is_the_work_space_holding_the_projects(client, world):
    _seed_work_project(world)
    assert client.get("/v1/code/projects/space", headers=H("alice")).json()["space"] == {
        "id": WS, "kind": "work", "name": "Lavoro", "source": "auto"}
    r = client.post("/v1/code/projects", json={"kind": "local", "name": "scan"}, headers=H("alice"))
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["space_id"] == WS and d["space"] == {"id": WS, "kind": "work", "name": "Lavoro"}
    pid = d["project_id"]
    assert any(x["id"] == pid for x in world["projects_store"][WS])
    assert not world["projects_store"].get("personal:alice")
    assert d["project_url"] == f"/?space={WS}&project={pid}"
    # the same request again: same key, nothing duplicated
    r2 = client.post("/v1/code/projects", json={"kind": "local", "name": "scan"}, headers=H("alice"))
    assert r2.status_code == 200 and r2.json()["key"] == d["key"]
    assert len(world["runner"].calls) == 1


def test_default_space_without_work_projects_is_personal(client, world):
    assert client.get("/v1/code/projects/space", headers=H("alice")).json()["space"]["id"] == "personal:alice"
    d = client.post("/v1/code/projects", json={"kind": "local", "name": "notes"}, headers=H("alice")).json()
    assert d["space_id"] == "personal:alice" and d["space"]["kind"] == "personal"
    assert d["project_url"] is None


def test_default_space_without_work_spaces_is_personal(client, world, fake):
    fake.routes["GET mem0/v1/internal/spaces"] = lambda req: httpx.Response(200, json={
        "spaces": [{"id": "personal:alice", "kind": "personal", "name": ""}]})
    d = client.post("/v1/code/projects", json={"kind": "local", "name": "notes"}, headers=H("alice")).json()
    assert d["space_id"] == "personal:alice"


def test_explicit_space_id_is_respected(client, world):
    _seed_work_project(world)
    d = client.post("/v1/code/projects", json={"kind": "local", "name": "notes", "space_id": "personal:alice"},
                    headers=H("alice")).json()
    assert d["space_id"] == "personal:alice"
    assert len(world["projects_store"]["personal:alice"]) == 1


def test_the_setting_wins_over_auto(client, world, monkeypatch, tmp_path):
    monkeypatch.setenv("CHAT_PREFS_STORE", str(tmp_path / "prefs.json"))
    _seed_work_project(world)
    client.put("/v1/app/chat/prefs", json={"projects_space": "personal"}, headers=H("alice"))
    sp = client.get("/v1/code/projects/space", headers=H("alice")).json()["space"]
    assert sp["id"] == "personal:alice" and sp["source"] == "setting"
    client.put("/v1/app/chat/prefs", json={"projects_space": WS}, headers=H("alice"))
    world["projects_store"][WS].clear()
    sp = client.get("/v1/code/projects/space", headers=H("alice")).json()["space"]
    assert sp["id"] == WS and sp["source"] == "setting"
    # a space the person is no longer in: back to auto
    client.put("/v1/app/chat/prefs", json={"projects_space": "ws_01JZZZZZZZZZZZZZZZZZZZZZZZ"}, headers=H("alice"))
    assert client.get("/v1/code/projects/space", headers=H("alice")).json()["space"]["source"] == "auto"


def test_a_linked_personal_connection_is_accepted_by_its_personal_id(client, world):
    _seed_work_project(world)
    now = time.time()
    forges._q("""INSERT INTO code_connections
        (id, owner, provider, label, base_url, public_url, token_enc, login, created, updated)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        ("gh-alice", "alice", "github", "My GitHub", "https://api.github.test", GH,
         crypto.encrypt("gh-token"), "alice", now, now))
    forges._q("""INSERT INTO code_connections
        (id, owner, provider, label, base_url, public_url, token_enc, login, created, updated,
         space_id, linked_from, linked_by)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        ("gh-link", SC, "github", "My GitHub", "https://api.github.test", GH,
         "", "alice", now, now, WS, "gh-alice", "alice"))
    pl = asyncio.run(new_project.plan("alice", new_project.NewProjectIn(
        kind="scratch", name="tool", connection_id="gh-alice")))
    assert pl["space_id"] == WS and pl["connection_id"] == "gh-link"


def test_open_session_in_a_work_project_opens_it_in_its_space(client, world, monkeypatch):
    _seed_work_project(world)
    from assist.code import routes
    seen = {}

    async def fake_create(ci, p):
        seen["ci"], seen["space"] = ci, getattr(getattr(p, "space", None), "id", None)
        return {"id": "cs_work"}

    monkeypatch.setattr(routes, "create", fake_create)
    d = client.post("/v1/code/projects", json={"kind": "local", "name": "scan", "open_session": True,
                                               "task": "look around"}, headers=H("alice")).json()
    assert d["session_id"] == "cs_work"
    assert seen["space"] == WS and seen["ci"].project_id == d["project_id"] and seen["ci"].path == "scan"
