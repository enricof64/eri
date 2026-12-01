# SPDX-License-Identifier: AGPL-3.0-only
"""Project catalog (SPEC §55 S5): catalog/all, from-repo, link folders, usage."""
import asyncio
import json
import time

import httpx
import pytest

from conftest import bearer

from assist import approvals, model_registry, notify, spaces
from assist.auth import Principal
from assist.code import forges
from assist.code import service as svc
from assist.mcp_client import crypto

WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
SC = "w-7k2m9q4z"
P1, P2 = ("pr_01JAAAAAAAAAAAAAAAAAAAAAA1", "pr_01JAAAAAAAAAAAAAAAAAAAAAA2")
GH = "https://github.test"
PROJECTS = [
    {
        "id": P1, "slug": "acme", "name": "Acme",
        "links": [{"kind": "repo", "ref": f"{GH}/acme/app", "role": "primary", "mirror_of": None, "meta": {}}]
    },
    {
        "id": P2, "slug": "beta", "name": "Beta",
        "links": [{"kind": "repo", "ref": f"{GH}/beta/svc", "role": None, "mirror_of": None, "meta": {}}]
    },
]
MEMBERS = {"alice": ("owner", "all", [], True, [])}
FOLDERS = [
    {"path": "app", "git": True, "kind": "repo", "branch": "main",
     "remotes": [{"name": "origin", "url": f"{GH}/acme/app.git"}]},
    {"path": "wt-acme", "git": True, "kind": "worktree", "branch": "main",
     "remotes": [{"name": "origin", "url": f"{GH}/acme/app.git"}]},
    {"path": "svc", "git": True, "kind": "repo", "branch": "main",
     "remotes": [{"name": "origin", "url": f"{GH}/beta/svc.git"}]},
    {"path": "unknown", "git": True, "kind": "repo", "branch": "main",
     "remotes": [{"name": "origin", "url": f"{GH}/unknown/repo.git"}]},
]


def H(who):
    return bearer(f"sbmcp_{who}")


class Runner:
    def __init__(self, fake):
        self.fake = fake
        fake.routes["GET runner/projects"] = self.handle

    def handle(self, req):
        p = req.url.path
        if p == "/projects":
            params = req.url.params
            return httpx.Response(200, json={
                "root": "/projects",
                "results": json.loads(json.dumps(FOLDERS))
            })
        return httpx.Response(404, json={})


@pytest.fixture
def world(fake, monkeypatch, tmp_path):
    kf = tmp_path / "approval.key"
    kf.write_text(bytes(range(32)).hex())
    import os
    os.chmod(kf, 0o600)
    for k, v in {
        "CODE_RUNNER_URL": "http://runner", "CODE_RUNNER_TOKEN": "rt", "CODE_OWNERS": "alice",
        "CODE_STORE": str(tmp_path / "code.sqlite"), "CODE_WATCH": "0",
        "OPS_APPROVER_TOKENS": "app-alice", "OPS_APPROVALS_STORE": str(tmp_path / "approvals.sqlite"),
        "NOTIFY_INBOX_STORE": str(tmp_path / "notifications.sqlite"),
        "OPS_APPROVAL_KEY_FILE": str(kf), "MODEL_REGISTRY_FILE": "", "MCP_SECRET_KEY": "k" * 40,
        "CODE_GITHUB_API": "https://api.github.test", "CODE_GITHUB_WEB": GH,
        "CODE_FORGE_HOSTS": "forge.internal", "CODE_MEMORY": "0", "SPACES_ENABLED": "1"
    }.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("MCP_SECRET_KEY_FILE", raising=False)
    model_registry.reset()
    spaces.reset_cache()
    monkeypatch.setattr(svc, "CLOSE_INLINE", True)
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True}]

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
                {"id": WS, "kind": "work", "name": "Lavoro"}
            ]
        })

    def projects(req):
        u = req.url.params.get("as_user")
        if u != "alice":
            return httpx.Response(404, json={})
        space_id = req.url.path.split("/")[4]
        if space_id.startswith("personal:"):
            return httpx.Response(200, json={"projects": []})
        return httpx.Response(200, json={"projects": PROJECTS})

    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/context"] = ctx
    fake.routes[f"GET mem0/v1/internal/spaces"] = spaces_list
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/projects"] = projects
    fake.routes[f"GET mem0/v1/internal/spaces/personal:alice/projects"] = projects

    def create_project(req):
        u = req.url.params.get("as_user")
        if u != "alice":
            return httpx.Response(404, json={})
        body = json.loads(req.content) if req.content else {}
        # Record the call and return the created project
        return httpx.Response(201, json={"id": "pr_new", **body})

    fake.routes[f"POST mem0/v1/internal/spaces/{WS}/projects"] = create_project
    fake.routes[f"POST mem0/v1/internal/spaces/personal:alice/projects"] = create_project

    state = {"runner": Runner(fake), "notify": notify}
    monkeypatch.setattr(notify, "notify", lambda *a, **k: notify.DeliveryResult(
        user_id=k.get("user_id"), category=k.get("category", "job"),
        requested="push", delivered=True, notification_id="n1"))
    return state


def _ok(r, code=(200, 201)):
    assert r.status_code in code, r.text
    return r.json()


# ── catalog/all ──

def test_catalog_all_lists_projects_once(client, world):
    """A worktree folder of a project is not a separate project."""
    r = client.get("/v1/code/catalog/all", headers=H("alice"))
    assert r.status_code == 200
    data = r.json()
    # Projects: app and svc (wt-acme is not a project, unknown is unlinked)
    assert len(data["projects"]) == 2
    assert {p["id"] for p in data["projects"]} == {P1, P2}
    # app: matched by app and wt-acme; svc: matched by svc
    acme_proj = next(p for p in data["projects"] if p["id"] == P1)
    assert len(acme_proj["folders"]) >= 1
    assert any(f["path"] == "app" for f in acme_proj["folders"])
    # Unlinked: unknown repo
    assert len(data["unlinked"]) == 1
    assert data["unlinked"][0]["path"] == "unknown"
    # Spaces: personal + work
    assert len(data["spaces"]) == 2
    assert any(sp["kind"] == "personal" for sp in data["spaces"])
    assert any(sp["kind"] == "work" for sp in data["spaces"])


def test_catalog_all_work_space_rejected(client, world, monkeypatch):
    """X-Brain-Space header -> 409 personal_only."""
    r = client.get("/v1/code/catalog/all", headers={**H("alice"), "X-Brain-Space": WS})
    assert r.status_code == 409
    assert "code.personal_only" in r.text


def test_catalog_all_non_owner_forbidden(client, world, monkeypatch):
    """Non-owner -> 403 code_forbidden."""
    fake = world  # Access to add a non-owner token
    fake["runner"].fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    r = client.get("/v1/code/catalog/all", headers=bearer("sbmcp_bob"))
    assert r.status_code == 403


# ── from-repo ──

def test_from_repo_creates_project_with_links(client, world, fake, monkeypatch):
    """from-repo creates primary+mirror+journal_slug links from collected inventory."""
    from assist.code import repo_inventory

    # Monkeypatch collect to return fake repos: github + forgejo mirror
    captured_mem0 = {"posts": []}

    async def fake_collect(uid, conns):
        gh_repo = {
            "html_url": f"{GH}/acme/newrepo",
            "clone_url": f"{GH}/acme/newrepo.git",
            "ssh_url": f"git@github.test:acme/newrepo.git",
            "name": "newrepo",
            "full_name": "acme/newrepo",
            "default_branch": "main",
            "archived": False,
            "fork": False,
            "mirror": False,
        }
        fj_repo = {
            "html_url": "https://forge.internal/acme/newrepo",
            "clone_url": "https://forge.internal/acme/newrepo.git",
            "name": "newrepo",
            "full_name": "acme/newrepo",
            "default_branch": "main",
            "archived": False,
            "fork": False,
            "mirror": True,
            "original_url": f"{GH}/acme/newrepo",
        }
        gh_list = [gh_repo]
        fj_list = [fj_repo]
        return (gh_list, fj_list, [], [], {})

    def capture_create_project(req):
        body = json.loads(req.content) if req.content else {}
        captured_mem0["posts"].append(body)
        return httpx.Response(201, json={"id": "pr_new", **body})

    monkeypatch.setattr(repo_inventory, "collect", fake_collect)
    fake.routes[f"POST mem0/v1/internal/spaces/{WS}/projects"] = capture_create_project

    body = {
        "space_id": WS,
        "url": f"{GH}/acme/newrepo",
        "name": "NewProject"
    }
    r = client.post("/v1/code/projects/from-repo", headers=H("alice"), json=body)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["project"]["id"] == "pr_new"
    assert data["project"]["name"] == "NewProject"
    assert data["project"]["slug"] == "newrepo"

    # Check that mem0 received the right links
    assert len(captured_mem0["posts"]) == 1
    links = captured_mem0["posts"][0].get("links", [])
    assert len(links) >= 3

    primary = next((l for l in links if l.get("role") == "primary"), None)
    assert primary is not None
    assert primary["ref"] == f"{GH}/acme/newrepo"
    assert primary["kind"] == "repo"

    mirrors = [l for l in links if l.get("role") == "mirror"]
    assert len(mirrors) >= 1
    assert any(m["ref"] == "https://forge.internal/acme/newrepo" for m in mirrors)

    journal_slug = next((l for l in links if l.get("kind") == "journal_slug"), None)
    assert journal_slug is not None
    assert journal_slug["ref"] == "newrepo"


def test_from_repo_unknown_url(client, world, monkeypatch):
    """Unknown repo URL -> 404 code.repo_not_found."""
    from assist.code import repo_inventory

    async def fake_collect(uid, conns):
        # Return empty lists - the repo won't be found
        return ([], [], [], [], {})

    monkeypatch.setattr(repo_inventory, "collect", fake_collect)

    body = {
        "space_id": WS,
        "url": f"{GH}/unknown/repo"
    }
    r = client.post("/v1/code/projects/from-repo", headers=H("alice"), json=body)
    assert r.status_code == 404
    assert "code.repo_not_found" in r.text


def test_from_repo_already_attached(client, world, monkeypatch):
    """Repo already in a project -> 409 code.repo_attached."""
    from assist.code import repo_inventory

    async def fake_collect(uid, conns):
        # Return the acme/app repo that is already in P1
        gh_repo = {
            "html_url": f"{GH}/acme/app",
            "clone_url": f"{GH}/acme/app.git",
            "name": "app",
            "full_name": "acme/app",
            "default_branch": "main",
            "archived": False,
            "fork": False,
            "mirror": False,
        }
        return ([gh_repo], [], [], [], {})

    monkeypatch.setattr(repo_inventory, "collect", fake_collect)

    body = {
        "space_id": WS,
        "url": f"{GH}/acme/app"
    }
    r = client.post("/v1/code/projects/from-repo", headers=H("alice"), json=body)
    assert r.status_code == 409
    assert "code.repo_attached" in r.text


def test_from_repo_space_not_found(client, world):
    """Unknown space -> 404 space.not_found."""
    body = {
        "space_id": "unknown-space",
        "url": f"{GH}/acme/app"
    }
    r = client.post("/v1/code/projects/from-repo", headers=H("alice"), json=body)
    assert r.status_code == 404
    assert "space.not_found" in r.text


def test_from_repo_invalid_code_path(client, world, monkeypatch):
    """Invalid code_path (../, a/b) -> 422 code.folder_invalid."""
    from assist.code import repo_inventory

    async def fake_collect(uid, conns):
        gh_repo = {
            "html_url": f"{GH}/acme/new",
            "clone_url": f"{GH}/acme/new.git",
            "name": "new",
            "full_name": "acme/new",
            "default_branch": "main",
            "archived": False,
        }
        return ([gh_repo], [], [], [], {})

    monkeypatch.setattr(repo_inventory, "collect", fake_collect)

    for invalid_path in ["../x", "a/b", ""]:
        body = {
            "space_id": WS,
            "url": f"{GH}/acme/new",
            "code_path": invalid_path
        }
        r = client.post("/v1/code/projects/from-repo", headers=H("alice"), json=body)
        if invalid_path:  # "" is allowed (means no code_path)
            assert r.status_code == 422
            assert "code.folder_invalid" in r.text


def test_from_repo_valid_code_path(client, world, monkeypatch, fake):
    """Valid code_path (existing folder) is accepted and linked."""
    from assist.code import repo_inventory

    captured_mem0 = {"posts": []}

    async def fake_collect(uid, conns):
        gh_repo = {
            "html_url": f"{GH}/acme/new",
            "clone_url": f"{GH}/acme/new.git",
            "name": "new",
            "full_name": "acme/new",
            "default_branch": "main",
            "archived": False,
        }
        return ([gh_repo], [], [], [], {})

    def capture_create_project(req):
        body = json.loads(req.content) if req.content else {}
        captured_mem0["posts"].append(body)
        return httpx.Response(201, json={"id": "pr_new", **body})

    monkeypatch.setattr(repo_inventory, "collect", fake_collect)
    fake.routes[f"POST mem0/v1/internal/spaces/{WS}/projects"] = capture_create_project

    body = {
        "space_id": WS,
        "url": f"{GH}/acme/new",
        "code_path": "app"  # "app" is in FOLDERS
    }
    r = client.post("/v1/code/projects/from-repo", headers=H("alice"), json=body)
    assert r.status_code == 200

    # Check that code_path link was created
    links = captured_mem0["posts"][0].get("links", [])
    code_path_link = next((l for l in links if l.get("kind") == "code_path"), None)
    assert code_path_link is not None
    assert code_path_link["ref"] == "app"


# ── folders ──

def test_project_folders_lists_candidates(client, world):
    """GET /projects/{pid}/folders lists folders by remote or code_path."""
    r = client.get(f"/v1/code/projects/{P1}/folders?space_id={WS}", headers=H("alice"))
    assert r.status_code == 200
    data = r.json()
    assert "folders" in data
    folders = data["folders"]

    # Project Acme (P1) primary is {GH}/acme/app
    # "app" has remotes matching it
    # "wt-acme" also matches by remote
    # "svc" does not match (Beta project)
    # "unknown" does not match (different remote)
    paths = {f["path"] for f in folders}
    assert "app" in paths
    assert "wt-acme" in paths
    assert "svc" not in paths
    assert "unknown" not in paths


def test_project_folders_unknown_project(client, world):
    """Unknown project -> 404 code.project_not_found."""
    r = client.get(f"/v1/code/projects/unknown-proj/folders?space_id={WS}", headers=H("alice"))
    assert r.status_code == 404
    assert "code.project_not_found" in r.text


def test_link_folder_rejects_invalid_names(client, world):
    """POST /projects/{pid}/folders rejects ../, a/b, non-existent paths."""
    space_id = WS
    # Test invalid paths
    for invalid in ["../x", "a/b"]:
        r = client.post(f"/v1/code/projects/{P1}/folders", headers=H("alice"),
                       json={"space_id": space_id, "path": invalid})
        assert r.status_code == 422
        assert "code.folder_invalid" in r.text

    # Test non-existent folder
    r = client.post(f"/v1/code/projects/{P1}/folders", headers=H("alice"),
                   json={"space_id": space_id, "path": "nope"})
    assert r.status_code == 422
    assert "code.folder_invalid" in r.text


def test_link_folder_accepts_valid(client, world, fake):
    """POST /projects/{pid}/folders accepts a valid, listed folder."""
    def link_project(req):
        body = json.loads(req.content) if req.content else {}
        return httpx.Response(200, json={"links": body.get("links", [])})

    fake.routes[f"POST mem0/v1/internal/spaces/{WS}/projects/{P1}/links"] = link_project

    # Test a valid folder from the listing
    r = client.post(f"/v1/code/projects/{P1}/folders", headers=H("alice"),
                   json={"space_id": WS, "path": "app"})
    assert r.status_code == 200
    data = r.json()
    assert data["path"] == "app"
    assert data["project_id"] == P1
    assert "same_remote" in data
    assert data["same_remote"] is True  # app is the primary's remote


def test_link_folder_different_remote(client, world, fake):
    """POST /projects/{pid}/folders with a folder from different remote."""
    def link_project(req):
        return httpx.Response(200, json={"links": []})

    fake.routes[f"POST mem0/v1/internal/spaces/{WS}/projects/{P1}/links"] = link_project

    # Link a folder from a different project (unknown remote)
    # This should work but same_remote should be False
    r = client.post(f"/v1/code/projects/{P1}/folders", headers=H("alice"),
                   json={"space_id": WS, "path": "unknown"})
    assert r.status_code == 200
    data = r.json()
    assert data["same_remote"] is False


# ── usage ──

def test_connections_usage(client, world, fake, monkeypatch):
    """GET /connections/usage shows linked count per personal connection and spaces."""

    # Create a personal connection for alice
    now = time.time()
    forges._q("INSERT INTO code_connections (id, owner, provider, label, base_url, public_url, token_enc, "
              "token_hint, login, check_json, created, updated) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
              ("c0nn0a11ce02", "alice", "github", "TestConn", "", "", "", "github…",
               "alice-gh", '{"ok": true}', now, now))

    # Link it to the work space
    forges._q("INSERT INTO code_connections (id, owner, provider, label, base_url, public_url, token_enc, "
              "token_hint, login, check_json, created, updated, space_id, linked_from, linked_by) "
              "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
              ("c0nn0115w001", WS, "github", "TestConn", "", "", "", "github…", "alice-gh", '{"ok": true}',
               now, now, WS, "c0nn0a11ce02", "alice"))

    r = client.get("/v1/code/connections/usage", headers=H("alice"))
    assert r.status_code == 200
    data = r.json()
    assert "usage" in data
    usage = data["usage"]

    # The personal connection should show it's linked to the work space
    assert usage["c0nn0a11ce02"] == {"linked": 1, "spaces": [{"id": WS, "name": "Lavoro"}]}
