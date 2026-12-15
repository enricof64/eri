# SPDX-License-Identifier: MPL-2.0
"""Converting a personal folder to a work project — brain-assist (SPEC §98.4).

Test the `POST /v1/history/projects/{pid}/convert` endpoint: a personal chat
folder becomes a project of a work space. The folder is linked to a new project
in the person's personal space, which is then moved to the target space.

Fictional people only: alice, bob, carol, dave. Personal folder IDs and slugs are
faked consistently across the move and the history store.
"""
import json
import time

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
        self.slugs_tried = []                # for slug retry assertions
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

    def create_project(self, req):
        """POST /v1/internal/spaces/{space_id}/projects"""
        who = req.url.params.get("as_user")
        if who not in self.members:
            return httpx.Response(404, json={"detail": "space not found"})
        # Extract space_id from URL: /v1/internal/spaces/{space_id}/projects
        path_parts = req.url.path.split("/")
        space_id = path_parts[-2]
        if who not in ("alice", "bob"):
            return httpx.Response(404, json={"detail": "space not found"})
        # Check if user is an admin/owner of the space
        if space_id == WS and who != "alice":
            return httpx.Response(403, json={"detail": "owner or admin required"})
        if space_id not in (f"personal:{who}", WS):
            return httpx.Response(404, json={"detail": "space not found"})

        body = json.loads(req.content)
        slug = body.get("slug", "")
        self.slugs_tried.append(slug)

        # Fake: slug "android" is taken, retry logic uses "android-2"
        if slug == "android":
            return httpx.Response(409, json={"detail": "slug already exists"})

        # Create project
        if space_id not in self.projects:
            self.projects[space_id] = {}
        if slug in self.projects[space_id]:
            return httpx.Response(409, json={"detail": "slug already exists"})

        # the id the move fake plans for (test_project_move.PID): the move then
        # finds this folder by its brain_project_id, as eri-brain-api would
        from test_project_move import PID
        pid = PID
        proj = {
            "id": pid,
            "slug": slug,
            "name": body.get("name", ""),
            "description": body.get("description"),
        }
        self.projects[space_id][slug] = proj
        return httpx.Response(201, json=proj)


@pytest.fixture
def world(fake, monkeypatch, tmp_path):
    """Setup with history store, spaces enabled, fake eri-brain-api."""
    for k, f in (("SCHEDULES_STORE", "schedules"), ("FOLLOWUPS_STORE", "followups"),
                 ("OPS_APPROVALS_STORE", "approvals"), ("ARTIFACTS_STORE", "artifacts"),
                 ("CODE_STORE", "code"), ("PROJECT_MOVES_STORE", "moves")):
        monkeypatch.setenv(k, str(tmp_path / f"{f}.sqlite"))
    monkeypatch.setenv("SPACES_ENABLED", "1")
    spaces.reset_cache()

    for u in ("alice", "bob", "carol", "dave"):
        fake.add_token(f"sbmcp_{u}", u, [u], name=f"app-{u}")

    fake.users = [{"user_id": u, "display_name": u.title(), "kind": "human", "is_admin": u == "alice"}
                  for u in ("alice", "bob", "carol", "dave")] + [
        {"user_id": SC, "display_name": "Lavoro", "kind": "work"},
        {"user_id": AG, "display_name": "Lavoro agents", "kind": "agent", "owner_id": SC}]

    m = Mem0Spaces()
    fake.routes["GET mem0/v1/internal/spaces"] = m.spaces
    fake.routes["POST mem0/v1/internal/spaces/personal:alice/projects"] = m.create_project
    fake.routes["POST mem0/v1/internal/spaces/personal:bob/projects"] = m.create_project

    # Fake the move route (reuse from test_project_move.py pattern)
    from test_project_move import Mem0Move
    move = Mem0Move()

    # Patch the fake handler to support dynamic move routes
    original_handler = fake.handler

    def enhanced_handler(req):
        # Check if this is a move route and handle it dynamically
        if "/projects/" in req.url.path and req.url.path.endswith("/move"):
            # This is a move request with dynamic project ID
            return move(req)
        return original_handler(req)

    from assist import http
    http.reset(httpx.MockTransport(enhanced_handler))

    def ctx(req):
        u = req.url.params.get("as_user")
        if u not in m.members:
            return httpx.Response(404, json={"detail": "space not found"})
        return httpx.Response(200, json={
            "personal": False, "role": m.members[u], "project_scope": "all", "projects": [],
            "project_ids": [],
            "space": {"id": WS, "kind": "work", "scope_id": SC, "agent_scope": AG, "name": "Lavoro",
                      "instructions": "", "status": "active"},
            "readable": [SC, AG], "writable": [SC, AG]})

    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/context"] = ctx
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/projects"] = lambda r: httpx.Response(
        200, json={"projects": []})

    return m, move


def seed_personal_folder(owner="alice"):
    """Create a personal chat folder with some chats."""
    st = history.store()
    folder = st.create_project(owner, "Android App", kind="user")
    st.create_conversation(owner, "chat", title="UI Layout", project_id=folder["id"])
    st.create_conversation(owner, "chat", title="API Integration", project_id=folder["id"])
    return folder


def test_dry_run_unlinked_folder(client, world):
    """Dry run on an unlinked personal folder: no project created upstream."""
    mem0_spaces, move = world
    folder = seed_personal_folder("alice")

    r = client.post(f"/v1/history/projects/{folder['id']}/convert",
                   headers=H("alice"),
                   json={"target_space_id": WS, "dry_run": True, "share_chats": False})

    assert r.status_code == 200, r.text
    d = r.json()
    assert d["dry_run"] is True
    assert d["creates_project"] is True
    assert d["counts"]["chats"] == 2
    assert d["plan_id"].startswith("cv_")
    # No upstream project created
    assert not mem0_spaces.projects.get(f"personal:alice", {})
    # Folder not linked
    folder_row = history.store().get_project(folder["id"])
    assert folder_row["brain_project_id"] is None


def test_commit_converts_folder(client, world):
    """Commit with valid plan_id: folder linked to new personal project."""
    mem0_spaces, move = world
    folder = seed_personal_folder("alice")

    # Dry run to get plan_id
    dry = client.post(f"/v1/history/projects/{folder['id']}/convert",
                     headers=H("alice"),
                     json={"target_space_id": WS, "dry_run": True, "share_chats": False})
    assert dry.status_code == 200
    plan_id = dry.json()["plan_id"]

    # Commit
    r = client.post(f"/v1/history/projects/{folder['id']}/convert",
                   headers=H("alice"),
                   json={"target_space_id": WS, "dry_run": False, "plan_id": plan_id,
                         "share_chats": False})

    assert r.status_code == 200, r.text
    d = r.json()
    assert d.get("converted") is True
    assert d["folder_id"] == folder["id"]
    assert d["space_id"] == WS
    assert "brain_project_id" in d
    # Folder now linked to a personal project via brain_project_id
    folder_row = history.store().get_project(folder["id"])
    assert folder_row["brain_project_id"] is not None
    assert folder_row["brain_project_id"] == d["brain_project_id"]
    # ...and moved with its chats into the work space (SPEC §57), private to alice
    assert (folder_row["owner"], folder_row["space_id"]) == (SC, WS)
    chats = history.store().execute("SELECT * FROM conversations WHERE project_id=?", (folder["id"],))
    assert len(chats) == 2
    assert {(c["owner"], c["space_id"], c["author"], c["visibility"]) for c in chats} == {
        (SC, WS, "alice", "private")}
    assert history.public_project(folder_row).get("managed") is True


def test_commit_wrong_plan_id(client, world):
    """Commit with wrong plan_id (folder changed): 409 with new preview."""
    mem0_spaces, move = world
    folder = seed_personal_folder("alice")

    # Dry run to get plan_id
    dry = client.post(f"/v1/history/projects/{folder['id']}/convert",
                     headers=H("alice"),
                     json={"target_space_id": WS, "dry_run": True})
    plan_id = dry.json()["plan_id"]

    # Add a chat to change the plan
    st = history.store()
    st.create_conversation("alice", "chat", title="New Chat", project_id=folder["id"])

    # Try to commit with old plan_id
    r = client.post(f"/v1/history/projects/{folder['id']}/convert",
                   headers=H("alice"),
                   json={"target_space_id": WS, "dry_run": False, "plan_id": plan_id})

    assert r.status_code == 409
    assert "convert.plan_changed" in r.text or "convert" in r.json().get("error", {}).get("code", "")
    # Folder not linked
    folder_row = st.get_project(folder["id"])
    assert folder_row["brain_project_id"] is None


def test_slug_retry_on_conflict(client, world):
    """Slug retry: first POST gets 409, second uses slug-2."""
    mem0_spaces, move = world
    folder = seed_personal_folder("alice")
    history.store().update_project(folder["id"], {"name": "Android"})
    folder = history.store().get_project(folder["id"])

    # Dry run to get plan_id
    dry = client.post(f"/v1/history/projects/{folder['id']}/convert",
                     headers=H("alice"),
                     json={"target_space_id": WS, "dry_run": True})
    assert dry.status_code == 200
    plan_id = dry.json()["plan_id"]

    # Commit - the slug "android" will be taken on first try, should retry with "android-2"
    r = client.post(f"/v1/history/projects/{folder['id']}/convert",
                   headers=H("alice"),
                   json={"target_space_id": WS, "dry_run": False, "plan_id": plan_id})

    assert r.status_code == 200, r.text
    # Check that both "android" and "android-2" were tried
    assert "android" in mem0_spaces.slugs_tried
    assert "android-2" in mem0_spaces.slugs_tried


def test_bob_no_permission(client, world):
    """Bob (member, not owner of work space) gets 403."""
    mem0_spaces, move = world
    folder = seed_personal_folder("bob")

    r = client.post(f"/v1/history/projects/{folder['id']}/convert",
                   headers=H("bob"),
                   json={"target_space_id": WS, "dry_run": True})

    assert r.status_code == 403
    assert "move.forbidden" in r.text or "forbidden" in r.json().get("error", {}).get("code", "")


def test_dave_not_member(client, world):
    """Dave (not a member of work space) cannot access alice's folder."""
    mem0_spaces, move = world
    folder = seed_personal_folder("alice")

    # Dave can't see alice's personal folder, so gets 404
    r = client.post(f"/v1/history/projects/{folder['id']}/convert",
                   headers=H("dave"),
                   json={"target_space_id": WS, "dry_run": True})

    assert r.status_code == 404
    # Endpoint checks folder owner first, before checking space membership
    assert "history.project_not_found" in r.text or "project" in r.json().get("error", {}).get("code", "")


def test_another_person_folder(client, world):
    """Converting another person's folder: 404."""
    mem0_spaces, move = world
    folder = seed_personal_folder("bob")

    r = client.post(f"/v1/history/projects/{folder['id']}/convert",
                   headers=H("alice"),
                   json={"target_space_id": WS, "dry_run": True})

    assert r.status_code == 404
    assert "history.project_not_found" in r.text or "project" in r.json().get("error", {}).get("code", "")


def test_system_folder_cannot_convert(client, world):
    """System folders (kind != 'user') cannot be converted."""
    st = history.store()
    system_folder = st.create_project("alice", "System", kind="system")

    r = client.post(f"/v1/history/projects/{system_folder['id']}/convert",
                   headers=H("alice"),
                   json={"target_space_id": WS, "dry_run": True})

    assert r.status_code == 409
    assert "system" in r.text.lower() or "system_project" in r.json().get("error", {}).get("code", "")


def test_convert_from_work_space_forbidden(client, world):
    """Converting from inside a work space (X-Brain-Space header): 422."""
    mem0_spaces, move = world
    folder = seed_personal_folder("alice")

    r = client.post(f"/v1/history/projects/{folder['id']}/convert",
                   headers={**H("alice", space=True)},  # space=True adds X-Brain-Space header
                   json={"target_space_id": WS, "dry_run": True})

    assert r.status_code == 422
    assert "personal_only" in r.text or "personal" in r.json().get("error", {}).get("code", "")


def test_spaces_disabled(client, world, monkeypatch):
    """Spaces disabled: 404."""
    monkeypatch.setenv("SPACES_ENABLED", "0")
    spaces.reset_cache()
    folder = seed_personal_folder("alice")

    r = client.post(f"/v1/history/projects/{folder['id']}/convert",
                   headers=H("alice"),
                   json={"target_space_id": WS, "dry_run": True})

    assert r.status_code == 404
    assert "spaces.disabled" in r.text or "disabled" in r.json().get("error", {}).get("code", "")


def test_nonexistent_project(client, world):
    """Non-existent project: 404."""
    r = client.post(f"/v1/history/projects/nonexistent/convert",
                   headers=H("alice"),
                   json={"target_space_id": WS, "dry_run": True})

    assert r.status_code == 404
    assert "history.project_not_found" in r.text or "project" in r.json().get("error", {}).get("code", "")


def test_invalid_space_id(client, world):
    """Invalid target_space_id format: 404."""
    folder = seed_personal_folder("alice")

    r = client.post(f"/v1/history/projects/{folder['id']}/convert",
                   headers=H("alice"),
                   json={"target_space_id": "invalid", "dry_run": True})

    assert r.status_code == 404
    assert "space.not_found" in r.text or "space" in r.json().get("error", {}).get("code", "")


def test_unauthenticated(client, world):
    """No authorization header: 401."""
    folder = seed_personal_folder("alice")

    r = client.post(f"/v1/history/projects/{folder['id']}/convert",
                   json={"target_space_id": WS, "dry_run": True})

    assert r.status_code == 401
