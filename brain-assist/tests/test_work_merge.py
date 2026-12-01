# SPDX-License-Identifier: AGPL-3.0-only
"""Merging a personal chat folder into a work project (SPEC §98.9).

Test the `POST /v1/history/projects/{pid}/merge` endpoint: a personal chat
folder merges into an existing ERI Work project. Chats move from personal to
private/shared with the author; the personal folder is archived.

Fictional people only: alice, bob, carol, dave. Project IDs and slugs are
faked consistently.
"""
import json

import httpx
import pytest

from conftest import bearer

from assist import spaces
from assist.history import service as history

WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
SC, AG = "w-7k2m9q4z", "w-7k2m9q4z-agents"
PERSONAL = "personal:alice"


def H(who, space=False):
    h = bearer(f"sbmcp_{who}")
    return {**h, "X-Brain-Space": WS} if space else h


class Mem0Spaces:
    """Fakes GET /v1/internal/spaces and POST /v1/internal/spaces/.../projects."""

    def __init__(self):
        self.projects = {}                   # space_id -> { slug -> project }
        self.members = {"alice": "owner", "bob": "member"}

    def spaces(self, req):
        who = req.url.params.get("as_user")
        if who not in self.members:
            return httpx.Response(404, json={"detail": "space not found"})
        role = self.members[who]
        out = [
            {"id": f"personal:{who}", "kind": "personal", "name": "Personale",
             "scope_id": who, "role": "owner", "project_scope": None, "status": "active"},
        ]
        if who in ("alice", "bob"):  # both are members of the work space
            out.append({"id": WS, "kind": "work", "name": "Lavoro", "scope_id": SC,
                       "role": role, "project_scope": "all" if who == "alice" else None,
                       "status": "active"})
        return httpx.Response(200, json={"spaces": out})

    def context(self, req):
        who = req.url.params.get("as_user")
        if who not in self.members:
            return httpx.Response(404, json={"detail": "space not found"})
        return httpx.Response(200, json={
            "personal": False, "role": self.members[who], "project_scope": "all", "projects": [],
            "project_ids": [],
            "space": {"id": WS, "kind": "work", "scope_id": SC, "agent_scope": AG, "name": "Lavoro",
                      "instructions": "", "status": "active"},
            "readable": [SC, AG], "writable": [SC, AG]})

    def space_projects(self, req):
        who = req.url.params.get("as_user")
        if who not in self.members:
            return httpx.Response(404, json={"detail": "space not found"})
        # Return the projects for the work space
        projects = []
        for slug, proj in self.projects.get(WS, {}).items():
            projects.append({
                "id": proj["id"],
                "slug": slug,
                "name": proj.get("name", ""),
                "description": proj.get("description"),
                "status": proj.get("status", "active"),
                "instructions": proj.get("instructions", ""),
                "links": proj.get("links", [])
            })
        return httpx.Response(200, json={"projects": projects})

    def patch_project(self, req):
        """PATCH /v1/internal/spaces/{space_id}/projects/{project_id}"""
        who = req.url.params.get("as_user")
        if who not in self.members:
            return httpx.Response(404, json={"detail": "space not found"})
        path_parts = req.url.path.split("/")
        project_id = path_parts[-1]
        # Find and update project
        for slug, proj in self.projects.get(WS, {}).items():
            if proj["id"] == project_id:
                body = json.loads(req.content)
                proj.update(body)
                return httpx.Response(200, json=proj)
        return httpx.Response(404, json={"detail": "project not found"})

    def set_project_link(self, req):
        """POST /v1/internal/spaces/{space_id}/projects/{project_id}/links"""
        who = req.url.params.get("as_user")
        if who not in self.members:
            return httpx.Response(404, json={"detail": "space not found"})
        path_parts = req.url.path.split("/")
        project_id = path_parts[-2]
        # Find and add link
        for slug, proj in self.projects.get(WS, {}).items():
            if proj["id"] == project_id:
                body = json.loads(req.content)
                if "links" not in proj:
                    proj["links"] = []
                proj["links"].append(body)
                return httpx.Response(201, json=body)
        return httpx.Response(404, json={"detail": "project not found"})


@pytest.fixture
def world(fake, monkeypatch, tmp_path):
    """Setup with history store, spaces enabled, fake mem0-api."""
    for k, f in (("SCHEDULES_STORE", "schedules"), ("FOLLOWUPS_STORE", "followups"),
                 ("OPS_APPROVALS_STORE", "approvals"), ("ARTIFACTS_STORE", "artifacts"),
                 ("CODE_STORE", "code"), ("PROJECT_MOVES_STORE", "moves")):
        monkeypatch.setenv(k, str(tmp_path / f"{f}.sqlite"))
    monkeypatch.setenv("SPACES_ENABLED", "1")
    monkeypatch.setenv("PROJECT_FOLDER_LOCAL_ROOTS", f"projects={tmp_path}")
    spaces.reset_cache()

    for u in ("alice", "bob", "carol", "dave"):
        fake.add_token(f"sbmcp_{u}", u, [u], name=f"app-{u}")

    fake.users = [{"user_id": u, "display_name": u.title(), "kind": "human", "is_admin": u == "alice"}
                  for u in ("alice", "bob", "carol", "dave")] + [
        {"user_id": SC, "display_name": "Lavoro", "kind": "work"},
        {"user_id": AG, "display_name": "Lavoro agents", "kind": "agent", "owner_id": SC}]

    m = Mem0Spaces()
    fake.routes["GET mem0/v1/internal/spaces"] = m.spaces
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/context"] = m.context
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/projects"] = m.space_projects

    from assist import http

    # Enhanced handler to route PATCH and POST to project
    original_handler = fake.handler
    def enhanced_handler(req):
        # Match PATCH .../projects/{project_id}
        if req.url.path.startswith(f"/v1/internal/spaces/{WS}/projects/") and req.method == "PATCH":
            if not req.url.path.endswith("/links"):
                return m.patch_project(req)
        # Match POST .../projects/{project_id}/links
        if req.url.path.startswith(f"/v1/internal/spaces/{WS}/projects/") and req.method == "POST":
            if req.url.path.endswith("/links"):
                return m.set_project_link(req)
        return original_handler(req)

    http.reset(httpx.MockTransport(enhanced_handler))

    return m


def seed_personal_folder(owner="alice", name="Android App", instructions="Do something"):
    """Create a personal chat folder with some chats and knowledge folders."""
    st = history.store()
    folder = st.create_project(owner, name, kind="user")
    st.update_project(folder["id"], {
        "instructions": instructions,
        "knowledge_folders": [
            {"provider": "nextcloud", "path": "/Alice/Dev"},
            {"provider": "local", "path": "/projects/myapp"},
            {"provider": "local", "path": "/projects/myapp/sub"},
        ]
    })
    st.create_conversation(owner, "chat", title="UI Layout", project_id=folder["id"])
    st.create_conversation(owner, "chat", title="API Integration", project_id=folder["id"])
    return folder


def seed_work_project(space_id, scope_id, project_id, name="Android", slug="android",
                      instructions="Work on this", status="active"):
    """Create a work project and its managed folder."""
    st = history.store()
    # Create managed folder
    dest = st.create_project(scope_id, name, space_id=space_id, brain_project_id=project_id)
    st.update_project(dest["id"], {"instructions": instructions, "archived": (1 if status == "archived" else 0)})
    return dest


def test_dry_run_merge_folder(client, world):
    """Dry run merges: shows chats, code sessions, counts, adds."""
    m = world
    folder = seed_personal_folder("alice", "Android", "Fix UI bugs")
    project_id = "proj_abcd1234"
    m.projects[WS] = {
        "android": {
            "id": project_id,
            "name": "Android",
            "description": "App",
            "status": "active",
            "links": [],
            "instructions": ""
        }
    }
    seed_work_project(WS, SC, project_id, "Android", "android", "")

    r = client.post(f"/v1/history/projects/{folder['id']}/merge",
                   headers=H("alice"),
                   json={
                       "target_space_id": WS,
                       "target_project_id": project_id,
                       "dry_run": True,
                       "share_chats": False
                   })

    assert r.status_code == 200, r.text
    d = r.json()
    assert d["dry_run"] is True
    assert d["counts"]["chats"] == 2
    assert d["counts"]["code_sessions"] == 0
    assert d["plan_id"].startswith("mg_")
    # Folder not archived
    folder_row = history.store().get_project(folder["id"])
    assert folder_row["archived"] == 0


def test_dry_run_with_instructions_and_links(client, world):
    """Dry run shows instructions block and links to be added."""
    m = world
    folder = seed_personal_folder("alice", "Android", "UI fixes and refactoring")
    project_id = "proj_abcd1234"
    m.projects[WS] = {
        "android": {
            "id": project_id,
            "name": "Android",
            "description": "App",
            "status": "active",
            "links": [],
            "instructions": "Main project instructions"
        }
    }
    seed_work_project(WS, SC, project_id, "Android", "android", "Main project instructions")

    r = client.post(f"/v1/history/projects/{folder['id']}/merge",
                   headers=H("alice"),
                   json={
                       "target_space_id": WS,
                       "target_project_id": project_id,
                       "dry_run": True
                   })

    assert r.status_code == 200, r.text
    d = r.json()
    # Should have instructions block
    assert d["adds"]["instructions"] is True
    # Should have links (nextcloud + local if valid)
    assert len(d["adds"]["links"]) >= 1


def test_commit_merges_chats(client, world, monkeypatch):
    """Commit with valid plan_id: moves chats to project folder."""
    m = world
    folder = seed_personal_folder("alice", "Android", "Bug fixes")
    project_id = "proj_abcd1234"
    m.projects[WS] = {
        "android": {
            "id": project_id,
            "name": "Android",
            "description": "App",
            "status": "active",
            "links": [],
            "instructions": ""
        }
    }
    dest = seed_work_project(WS, SC, project_id, "Android", "android", "")

    # Mock the brain API calls
    from assist import brain
    async def mock_patch_project(*args, **kwargs):
        return {}
    async def mock_set_link(*args, **kwargs):
        return {}
    monkeypatch.setattr(brain, "patch_space_project", mock_patch_project)
    monkeypatch.setattr(brain, "set_project_link", mock_set_link)

    # Dry run
    dry = client.post(f"/v1/history/projects/{folder['id']}/merge",
                     headers=H("alice"),
                     json={
                         "target_space_id": WS,
                         "target_project_id": project_id,
                         "dry_run": True,
                         "share_chats": False
                     })
    assert dry.status_code == 200
    plan_id = dry.json()["plan_id"]

    # Commit
    r = client.post(f"/v1/history/projects/{folder['id']}/merge",
                   headers=H("alice"),
                   json={
                       "target_space_id": WS,
                       "target_project_id": project_id,
                       "dry_run": False,
                       "plan_id": plan_id,
                       "share_chats": False
                   })

    assert r.status_code == 200, r.text
    d = r.json()
    assert d.get("merged") is True
    assert d["folder_id"] == dest["id"]
    assert d["space_id"] == WS
    assert d["brain_project_id"] == project_id

    # Check chats moved to managed folder
    st = history.store()
    chats = st.execute("SELECT * FROM conversations WHERE project_id=?", (dest["id"],))
    assert len(chats) == 2
    for c in chats:
        assert c["owner"] == SC
        assert c["space_id"] == WS
        assert c["author"] == "alice"
        assert c["visibility"] == "private"

    # Check personal folder archived
    folder_row = st.get_project(folder["id"])
    assert folder_row["archived"] == 1


def test_commit_with_shared_chats(client, world, monkeypatch):
    """Commit with share_chats=true: chats become project-visible."""
    m = world
    folder = seed_personal_folder("alice", "Docs", "Documentation")
    project_id = "proj_docs"
    m.projects[WS] = {
        "docs": {
            "id": project_id,
            "name": "Docs",
            "status": "active",
            "links": [],
            "instructions": ""
        }
    }
    seed_work_project(WS, SC, project_id, "Docs", "docs", "")

    # Mock the brain API calls
    from assist import brain
    async def mock_patch_project(*args, **kwargs):
        return {}
    async def mock_set_link(*args, **kwargs):
        return {}
    monkeypatch.setattr(brain, "patch_space_project", mock_patch_project)
    monkeypatch.setattr(brain, "set_project_link", mock_set_link)

    # Dry run with share_chats
    dry = client.post(f"/v1/history/projects/{folder['id']}/merge",
                     headers=H("alice"),
                     json={
                         "target_space_id": WS,
                         "target_project_id": project_id,
                         "dry_run": True,
                         "share_chats": True
                     })
    plan_id = dry.json()["plan_id"]

    # Commit
    r = client.post(f"/v1/history/projects/{folder['id']}/merge",
                   headers=H("alice"),
                   json={
                       "target_space_id": WS,
                       "target_project_id": project_id,
                       "dry_run": False,
                       "plan_id": plan_id,
                       "share_chats": True
                   })

    assert r.status_code == 200
    # Check chats are shared
    st = history.store()
    chats = st.execute("SELECT * FROM conversations WHERE project_id=?", (folder["id"],))
    for c in chats:
        assert c["visibility"] == "project"


def test_wrong_plan_id(client, world):
    """Commit with wrong plan_id: 409 with new preview."""
    m = world
    folder = seed_personal_folder("alice", "Android", "Bug fixes")
    project_id = "proj_abcd1234"
    m.projects[WS] = {
        "android": {
            "id": project_id,
            "name": "Android",
            "status": "active",
            "links": [],
            "instructions": ""
        }
    }
    seed_work_project(WS, SC, project_id)

    # Dry run
    dry = client.post(f"/v1/history/projects/{folder['id']}/merge",
                     headers=H("alice"),
                     json={
                         "target_space_id": WS,
                         "target_project_id": project_id,
                         "dry_run": True
                     })
    plan_id = dry.json()["plan_id"]

    # Add a chat to change the plan
    st = history.store()
    st.create_conversation("alice", "chat", title="New Chat", project_id=folder["id"])

    # Try to commit with old plan_id
    r = client.post(f"/v1/history/projects/{folder['id']}/merge",
                   headers=H("alice"),
                   json={
                       "target_space_id": WS,
                       "target_project_id": project_id,
                       "dry_run": False,
                       "plan_id": plan_id
                   })

    assert r.status_code == 409
    assert "merge.plan_changed" in r.text or "plan_changed" in r.json().get("error", {}).get("code", "")


def test_not_your_folder(client, world):
    """Merge another person's folder: 404."""
    m = world
    folder = seed_personal_folder("bob", "Work", "Bob's work")
    project_id = "proj_abcd1234"
    m.projects[WS] = {
        "android": {
            "id": project_id,
            "name": "Android",
            "status": "active",
            "links": [],
            "instructions": ""
        }
    }
    seed_work_project(WS, SC, project_id)

    r = client.post(f"/v1/history/projects/{folder['id']}/merge",
                   headers=H("alice"),
                   json={
                       "target_space_id": WS,
                       "target_project_id": project_id,
                       "dry_run": True
                   })

    assert r.status_code == 404
    assert "project_not_found" in r.text


def test_work_context_forbidden(client, world):
    """Merge in a work space context (X-Brain-Space set): 422."""
    m = world
    folder = seed_personal_folder("alice", "Work", "Test")
    project_id = "proj_abcd1234"
    m.projects[WS] = {"android": {"id": project_id, "name": "A", "status": "active", "links": [], "instructions": ""}}
    seed_work_project(WS, SC, project_id)

    # Request with X-Brain-Space header
    r = client.post(f"/v1/history/projects/{folder['id']}/merge",
                   headers=H("alice", space=True),
                   json={
                       "target_space_id": WS,
                       "target_project_id": project_id,
                       "dry_run": True
                   })

    assert r.status_code == 422
    assert "personal_only" in r.text


def test_spaces_disabled(client, monkeypatch, world):
    """Spaces disabled: 404 spaces.disabled."""
    monkeypatch.setenv("SPACES_ENABLED", "")
    spaces.reset_cache()

    folder = seed_personal_folder("alice")
    project_id = "proj_abcd1234"

    r = client.post(f"/v1/history/projects/{folder['id']}/merge",
                   headers=H("alice"),
                   json={
                       "target_space_id": "anything",
                       "target_project_id": project_id,
                       "dry_run": True
                   })

    assert r.status_code == 404
    assert "spaces.disabled" in r.text


def test_archived_project(client, world):
    """Merge into archived project: 409."""
    m = world
    folder = seed_personal_folder("alice")
    project_id = "proj_archived"
    m.projects[WS] = {
        "archived": {
            "id": project_id,
            "name": "Archived",
            "status": "archived",
            "links": [],
            "instructions": ""
        }
    }
    seed_work_project(WS, SC, project_id, status="archived")

    r = client.post(f"/v1/history/projects/{folder['id']}/merge",
                   headers=H("alice"),
                   json={
                       "target_space_id": WS,
                       "target_project_id": project_id,
                       "dry_run": True
                   })

    assert r.status_code == 409
    assert "project_archived" in r.text


def test_member_forbidden(client, world):
    """Member (not admin) of space: 403."""
    # Bob is a member, not admin
    folder = seed_personal_folder("bob")

    r = client.post(f"/v1/history/projects/{folder['id']}/merge",
                   headers=H("bob"),
                   json={
                       "target_space_id": WS,
                       "target_project_id": "proj",
                       "dry_run": True
                   })

    # Bob isn't owner/admin so can't merge
    assert r.status_code == 403
    assert "move.forbidden" in r.text


def test_unknown_project(client, world):
    """Merge into non-existent project: 404."""
    folder = seed_personal_folder("alice")

    r = client.post(f"/v1/history/projects/{folder['id']}/merge",
                   headers=H("alice"),
                   json={
                       "target_space_id": WS,
                       "target_project_id": "nonexistent",
                       "dry_run": True
                   })

    assert r.status_code == 404
    assert "project.not_found" in r.text


def _merge(client, folder, project_id, **kw):
    body = {"target_space_id": WS, "target_project_id": project_id, **kw}
    return client.post(f"/v1/history/projects/{folder['id']}/merge", headers=H("alice"), json=body)


def test_commit_appends_instructions_and_links_once(client, world):
    m = world
    m.projects[WS] = {"android": {"id": "proj_a", "name": "Android", "status": "active",
                                  "instructions": "Project rules",
                                  "links": [{"kind": "code_path", "ref": "other"}]}}
    seed_work_project(WS, SC, "proj_a", "Android", "android", "")
    folder = seed_personal_folder("alice", "Mine", "Folder rules")
    dry = _merge(client, folder, "proj_a").json()
    assert dry["adds"]["instructions"] is True
    assert dry["adds"]["links"] == [{"kind": "nextcloud_folder", "ref": "/Alice/Dev"},
                                    {"kind": "code_path", "ref": "myapp"}]
    assert dry["adds"]["skipped"] == [{"provider": "local", "path": "/projects/myapp/sub",
                                       "reason": "not_a_code_folder"}]
    assert "_instructions" not in dry
    r = _merge(client, folder, "proj_a", dry_run=False, plan_id=dry["plan_id"])
    assert r.status_code == 200, r.text
    proj = m.projects[WS]["android"]
    assert proj["instructions"] == "Project rules\n\n## Mine\n\nFolder rules"   # appended, not replaced
    assert {(lk["kind"], lk["ref"]) for lk in proj["links"]} == {
        ("code_path", "other"), ("nextcloud_folder", "/Alice/Dev"), ("code_path", "myapp")}

    # the same folder content again: nothing more is added
    again = seed_personal_folder("alice", "Mine", "Folder rules")
    d2 = _merge(client, again, "proj_a").json()
    assert d2["adds"]["instructions"] is False and d2["adds"]["links"] == []
    assert {x["reason"] for x in d2["adds"]["skipped"]} == {"already_linked", "not_a_code_folder"}


def test_instructions_too_long_blocks_and_moves_nothing(client, world):
    m = world
    m.projects[WS] = {"android": {"id": "proj_a", "name": "Android", "status": "active",
                                  "instructions": "x" * 7990, "links": []}}
    dest = seed_work_project(WS, SC, "proj_a", "Android", "android", "")
    folder = seed_personal_folder("alice", "Mine", "Folder rules")
    dry = _merge(client, folder, "proj_a").json()
    assert dry["blockers"] == {"instructions_too_long": 1}
    r = _merge(client, folder, "proj_a", dry_run=False, plan_id=dry["plan_id"])
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "move.blocked"
    assert r.json()["merge"]["blockers"] == {"instructions_too_long": 1}
    st = history.store()
    assert not st.execute("SELECT id FROM conversations WHERE project_id=?", (dest["id"],))
    assert st.get_project(folder["id"])["archived"] == 0
    assert m.projects[WS]["android"]["instructions"] == "x" * 7990


def test_mem0_refusal_stops_before_chats_move(client, world, monkeypatch):
    from assist import brain
    from assist.errors import ApiError
    m = world
    m.projects[WS] = {"android": {"id": "proj_a", "name": "Android", "status": "active",
                                  "instructions": "", "links": []}}
    dest = seed_work_project(WS, SC, "proj_a", "Android", "android", "")
    folder = seed_personal_folder("alice", "Mine", "Folder rules")

    async def refuse(*a, **k):
        raise ApiError(403, "space.forbidden", "no")
    monkeypatch.setattr(brain, "patch_space_project", refuse)
    dry = _merge(client, folder, "proj_a").json()
    r = _merge(client, folder, "proj_a", dry_run=False, plan_id=dry["plan_id"])
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "space.forbidden"
    assert not history.store().execute("SELECT id FROM conversations WHERE project_id=?", (dest["id"],))
