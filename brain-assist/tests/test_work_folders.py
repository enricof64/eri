# SPDX-License-Identifier: AGPL-3.0-only
"""Work projects and their ERI Chat folders (SPEC §98): one-to-one sync,
read-only managed fields, reconciliation, and conversion routes.

Fictional people: alice (owner), bob (all), carol (selected P1), dave (not member).
"""
import asyncio
import json

import httpx
import pytest

from test_spaces_stores import (WS, SC, P1, P2, PROJECTS, MEMBERS, H, _ok, _folder, world)  # noqa: F401

from assist import brain, work_folders
from assist.history import service as history

pytestmark = pytest.mark.usefixtures("world")


def _scopes(fake):
    """Register the space-scopes endpoint for work space listing."""
    fake.routes["GET mem0/v1/internal/space-scopes"] = lambda req: httpx.Response(
        200, json={"scopes": [{"space_id": WS, "scope_id": SC, "name": "Lavoro"}]})


@pytest.fixture(autouse=True)
def _sync_ttl_zero(monkeypatch):
    """Every listing syncs (TTL = 0); forget() before each test."""
    work_folders.forget()
    monkeypatch.setenv("WORK_FOLDERS_SYNC_TTL_S", "0")


# ── Unit tests for plan() ───────────────────────────────────────────────────────

def test_plan_missing_folder_creates():
    """Missing folder for a project: create action."""
    folders = []
    projects = [{"id": P1, "slug": "acme", "name": "Acme"}]
    actions = work_folders.plan(folders, projects, whole_space=False)
    assert len(actions) == 1
    action, target, fields = actions[0]
    assert action == "create"
    assert target["id"] == P1
    assert fields == {"name": "Acme", "archived": 0}


def test_plan_renamed_project():
    """Project renamed: update name field."""
    folders = [{"id": "f1", "name": "Acme", "brain_project_id": P1}]
    projects = [{"id": P1, "slug": "acme", "name": "Acme Rebranded"}]
    actions = work_folders.plan(folders, projects, whole_space=False)
    assert len(actions) == 1
    action, target, fields = actions[0]
    assert action == "update"
    assert target["id"] == "f1"
    assert fields == {"name": "Acme Rebranded"}


def test_plan_project_archived():
    """Project status is archived: update archived to 1."""
    folders = [{"id": "f1", "name": "Acme", "brain_project_id": P1, "archived": 0}]
    projects = [{"id": P1, "slug": "acme", "name": "Acme", "status": "archived"}]
    actions = work_folders.plan(folders, projects, whole_space=False)
    assert len(actions) == 1
    action, target, fields = actions[0]
    assert action == "update"
    assert fields == {"archived": 1}


def test_plan_project_unarchived():
    """Project was archived, now active: update archived to 0."""
    folders = [{"id": "f1", "name": "Acme", "brain_project_id": P1, "archived": 1}]
    projects = [{"id": P1, "slug": "acme", "name": "Acme"}]
    actions = work_folders.plan(folders, projects, whole_space=False)
    assert len(actions) == 1
    action, target, fields = actions[0]
    assert action == "update"
    assert fields == {"archived": 0}


def test_plan_gone_project_whole_space():
    """Folder whose project is gone: archive only when whole_space=True."""
    folders = [{"id": "f1", "name": "Acme", "brain_project_id": P1, "archived": 0}]
    projects = []  # P1 is gone
    # whole_space=False: no action
    actions = work_folders.plan(folders, projects, whole_space=False)
    assert len(actions) == 0
    # whole_space=True: archive with _gone flag
    actions = work_folders.plan(folders, projects, whole_space=True)
    assert len(actions) == 1
    action, target, fields = actions[0]
    assert action == "update"
    assert fields == {"archived": 1, "_gone": True}


def test_plan_create_with_colour():
    """Missing folder with a valid colour: create includes the colour."""
    folders = []
    projects = [{"id": P1, "slug": "acme", "name": "Acme", "color": "#ff5733"}]
    actions = work_folders.plan(folders, projects, whole_space=False)
    assert len(actions) == 1
    action, target, fields = actions[0]
    assert action == "create"
    assert fields == {"name": "Acme", "archived": 0, "color": "#ff5733"}


def test_plan_create_with_invalid_colour():
    """Missing folder with invalid colour: create with colour=None."""
    folders = []
    projects = [{"id": P1, "slug": "acme", "name": "Acme", "color": "red"}]
    actions = work_folders.plan(folders, projects, whole_space=False)
    assert len(actions) == 1
    action, target, fields = actions[0]
    assert action == "create"
    assert fields == {"name": "Acme", "archived": 0, "color": None}


def test_plan_create_no_colour_key():
    """Missing folder with no colour key: create without colour field."""
    folders = []
    projects = [{"id": P1, "slug": "acme", "name": "Acme"}]
    actions = work_folders.plan(folders, projects, whole_space=False)
    assert len(actions) == 1
    action, target, fields = actions[0]
    assert action == "create"
    assert fields == {"name": "Acme", "archived": 0}
    assert "color" not in fields


def test_plan_recolour_update():
    """Project colour changed: update includes colour field."""
    folders = [{"id": "f1", "name": "Acme", "brain_project_id": P1, "color": "#112233"}]
    projects = [{"id": P1, "slug": "acme", "name": "Acme", "color": "#ff5733"}]
    actions = work_folders.plan(folders, projects, whole_space=False)
    assert len(actions) == 1
    action, target, fields = actions[0]
    assert action == "update"
    assert fields == {"color": "#ff5733"}


def test_plan_clear_colour():
    """Project colour cleared to None: update includes colour=None."""
    folders = [{"id": "f1", "name": "Acme", "brain_project_id": P1, "color": "#112233"}]
    projects = [{"id": P1, "slug": "acme", "name": "Acme", "color": None}]
    actions = work_folders.plan(folders, projects, whole_space=False)
    assert len(actions) == 1
    action, target, fields = actions[0]
    assert action == "update"
    assert fields == {"color": None}


def test_plan_colour_unchanged():
    """Project colour unchanged: no update field."""
    folders = [{"id": "f1", "name": "Acme", "brain_project_id": P1, "color": "#ff5733"}]
    projects = [{"id": P1, "slug": "acme", "name": "Acme", "color": "#ff5733"}]
    actions = work_folders.plan(folders, projects, whole_space=False)
    assert len(actions) == 1
    action, target, fields = actions[0]
    assert action == "update"
    assert fields == {}


def test_plan_colour_key_absent():
    """Project without colour key: never touch folder's colour."""
    folders = [{"id": "f1", "name": "Acme", "brain_project_id": P1, "color": "#112233"}]
    projects = [{"id": P1, "slug": "acme", "name": "Acme"}]
    actions = work_folders.plan(folders, projects, whole_space=False)
    assert len(actions) == 1
    action, target, fields = actions[0]
    assert action == "update"
    assert "color" not in fields


# ── Integration: GET /v1/history/spaces/projects ────────────────────────────────

def test_listing_spaces_projects_creates_managed_folders(client, fake, monkeypatch):
    """GET /v1/history/spaces/projects creates one managed folder per project."""
    _scopes(fake)
    monkeypatch.setenv("WORK_FOLDERS_SYNC_TTL_S", "0")
    # Call the endpoint as alice (has all projects: P1 and P2)
    r = _ok(client.get("/v1/history/spaces/projects", headers=H("alice", False)))
    work_folders_in_response = [f for f in r["results"] if f.get("space")]
    assert len(work_folders_in_response) == 2
    # Check the response carries the managed flag and correct names
    by_name = {f["name"]: f for f in work_folders_in_response}
    assert "Acme" in by_name and "Beta" in by_name
    assert by_name["Acme"].get("managed") is True
    assert by_name["Beta"].get("managed") is True
    # Check database: exactly 2 rows with brain_project_id set and owned by the work scope
    rows = history.store().execute(
        "SELECT * FROM projects WHERE brain_project_id IS NOT NULL AND owner=? AND space_id=?",
        (SC, WS))
    assert len(rows) == 2


def test_listing_spaces_projects_idempotent(client, fake, monkeypatch):
    """Calling GET /v1/history/spaces/projects twice creates no duplicates."""
    _scopes(fake)
    monkeypatch.setenv("WORK_FOLDERS_SYNC_TTL_S", "0")
    # First call
    _ok(client.get("/v1/history/spaces/projects", headers=H("alice", False)))
    # Second call
    _ok(client.get("/v1/history/spaces/projects", headers=H("alice", False)))
    # Check database: still exactly 2 rows
    rows = history.store().execute(
        "SELECT COUNT(*) as cnt FROM projects WHERE brain_project_id IS NOT NULL AND owner=? "
        "AND space_id=?",
        (SC, WS))
    count = rows[0]["cnt"]
    assert count == 2


def test_listing_projects_in_space_creates_folders(client, fake, monkeypatch):
    """GET /v1/history/projects in a work space also creates managed folders."""
    _scopes(fake)
    monkeypatch.setenv("WORK_FOLDERS_SYNC_TTL_S", "0")
    # Call the endpoint as alice inside the space (H("alice") adds X-Brain-Space)
    r = _ok(client.get("/v1/history/projects", headers=H("alice")))
    work_folders_in_response = [f for f in r["results"] if f.get("managed")]
    assert len(work_folders_in_response) == 2
    assert {f["name"] for f in work_folders_in_response} == {"Acme", "Beta"}


def test_rename_and_archive_follow(client, fake, monkeypatch):
    """Project renamed and archived: folder name and archived follow."""
    _scopes(fake)
    monkeypatch.setenv("WORK_FOLDERS_SYNC_TTL_S", "0")
    # Create folders
    r1 = _ok(client.get("/v1/history/spaces/projects", headers=H("alice", False)))
    by_name = {f["name"]: f for f in r1["results"] if f.get("space")}
    acme_id = by_name["Acme"]["id"]
    # Mutate PROJECTS: rename P1 and archive P2
    monkeypatch.setitem(PROJECTS[0], "name", "Acme 2")
    monkeypatch.setitem(PROJECTS[1], "status", "archived")
    work_folders.forget()
    # List again
    r2 = _ok(client.get("/v1/history/spaces/projects", headers=H("alice", False)))
    by_name2 = {f["name"]: f for f in r2["results"] if f.get("space")}
    assert "Acme 2" in by_name2
    assert by_name2["Acme 2"]["id"] == acme_id  # same folder id
    assert by_name2["Acme 2"].get("archived") == 0
    # Beta should now show archived
    beta = next((f for f in r2["results"] if f.get("brain_project_id") == P2), None)
    assert beta is not None
    assert beta.get("archived") == 1


def test_gone_project_archived_when_whole_space(client, fake, monkeypatch):
    """When a person can see the whole space, gone projects are archived."""
    _scopes(fake)
    monkeypatch.setenv("WORK_FOLDERS_SYNC_TTL_S", "0")
    # Create folders for both projects (alice has all)
    r1 = _ok(client.get("/v1/history/spaces/projects", headers=H("alice", False)))
    by_name = {f["name"]: f for f in r1["results"] if f.get("space")}
    beta_id = by_name["Beta"]["id"]
    # Create a conversation in beta to verify it persists
    _ok(client.post("/v1/history/conversations", headers=H("alice"),
                   json={"project_id": beta_id}))
    # Remove P2 from the projects route
    def projects_p1_only(req):
        u = req.url.params.get("as_user")
        if u not in MEMBERS:
            return httpx.Response(404, json={"detail": "space not found"})
        return httpx.Response(200, json={"projects": [PROJECTS[0]]})  # only P1
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/projects"] = projects_p1_only
    work_folders.forget()
    # List again as alice (whole_space=True)
    r2 = _ok(client.get("/v1/history/spaces/projects", headers=H("alice", False)))
    beta2 = next((f for f in r2["results"] if f.get("id") == beta_id), None)
    assert beta2 is not None
    assert beta2.get("archived") == 1
    # Conversation still exists
    convs = _ok(client.get("/v1/history/conversations", headers=H("alice"),
                          params={"project_id": beta_id}))
    assert len(convs["results"]) == 1


def test_gone_project_not_archived_for_scoped_member(client, fake, monkeypatch):
    """When a person sees only their projects, absence doesn't mean gone."""
    _scopes(fake)
    monkeypatch.setenv("WORK_FOLDERS_SYNC_TTL_S", "0")
    # Create folders (carol sees only P1)
    r1 = _ok(client.get("/v1/history/spaces/projects", headers=H("carol", False)))
    carol_folders = [f for f in r1["results"] if f.get("space")]
    assert len(carol_folders) == 1
    p1_folder = carol_folders[0]
    assert p1_folder["brain_project_id"] == P1
    # Remove P1 from carol's view (simulate gone for her)
    def projects_empty(req):
        return httpx.Response(200, json={"projects": []})     # P1 absent from her list
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/projects"] = projects_empty
    work_folders.forget()
    # List again as carol (whole_space=False: she sees only her projects)
    r2 = _ok(client.get("/v1/history/spaces/projects", headers=H("carol", False)))
    # P1 folder should NOT be archived (whole_space=False, so gone projects not archived)
    carol_folders2 = [f for f in r2["results"] if f.get("space")]
    p1_folder2 = next((f for f in carol_folders2 if f.get("id") == p1_folder["id"]), None)
    assert p1_folder2 is not None
    assert p1_folder2.get("archived") == 0


# ── Read-only managed fields: PATCH and DELETE restrictions ───────────────────

def test_patch_managed_folder_forbids_name_change(client, fake):
    """PATCH with name change on managed folder: 403 history.project_managed."""
    _scopes(fake)
    # Create a managed folder
    folder = _folder(client)
    # Try to rename it
    r = client.patch(f"/v1/history/projects/{folder['id']}", headers=H("alice"),
                    json={"name": "Other"})
    assert r.status_code == 403
    assert "history.project_managed" in r.text


def test_patch_managed_folder_forbids_knowledge_folders(client, fake):
    """PATCH knowledge_folders on managed folder: 403 history.project_managed."""
    _scopes(fake)
    folder = _folder(client)
    r = client.patch(f"/v1/history/projects/{folder['id']}", headers=H("alice"),
                    json={"knowledge_folders": [{"provider": "nextcloud", "path": "/X"}]})
    assert r.status_code == 403
    assert "history.project_managed" in r.text


def test_patch_managed_folder_forbids_color_change(client, fake):
    """PATCH color on managed folder: 403 history.project_managed."""
    _scopes(fake)
    folder = _folder(client)
    r = client.patch(f"/v1/history/projects/{folder['id']}", headers=H("alice"),
                    json={"color": "#112233"})
    assert r.status_code == 403
    assert "history.project_managed" in r.text


def test_patch_managed_folder_forbids_archived_change(client, fake):
    """PATCH archived on managed folder: 403 history.project_managed."""
    _scopes(fake)
    folder = _folder(client)
    r = client.patch(f"/v1/history/projects/{folder['id']}", headers=H("alice"),
                    json={"archived": True})
    assert r.status_code == 403
    assert "history.project_managed" in r.text


def test_patch_managed_folder_allows_same_name_and_instructions(client, fake):
    """PATCH with current name and instructions: 200 (no managed field change)."""
    _scopes(fake)
    folder = _folder(client, name="Acme")
    # Re-send the same name (no change) + instructions (not a managed field)
    r = _ok(client.patch(f"/v1/history/projects/{folder['id']}", headers=H("alice"),
                        json={"name": "Acme", "instructions": "be brief"}))
    assert r["instructions"] == "be brief"


def test_delete_managed_folder_forbidden(client, fake):
    """DELETE on managed folder: 403 history.project_managed."""
    _scopes(fake)
    folder = _folder(client)
    r = client.delete(f"/v1/history/projects/{folder['id']}", headers=H("alice"))
    assert r.status_code == 403
    assert "history.project_managed" in r.text


# ── Personal folders unaffected ─────────────────────────────────────────────────

def test_personal_folder_can_be_renamed(client, fake):
    """Personal (non-managed) folder can be renamed."""
    # Create a personal folder (no brain_project_id, no space_id)
    folder = _ok(client.post("/v1/history/projects", headers=H("alice", False),
                            json={"name": "Mine"}))
    assert folder.get("managed") is None or folder.get("managed") is False
    # Rename it
    r = _ok(client.patch(f"/v1/history/projects/{folder['id']}", headers=H("alice", False),
                        json={"name": "Personal"}))
    assert r["name"] == "Personal"


# ── mem0 projects route failing ────────────────────────────────────────────────

def test_projects_route_503_listing_still_succeeds(client, fake, monkeypatch):
    """If mem0 projects route returns 503, listing is 200 with no new folders."""
    _scopes(fake)
    monkeypatch.setenv("WORK_FOLDERS_SYNC_TTL_S", "0")
    # Create initial folders
    r1 = _ok(client.get("/v1/history/spaces/projects", headers=H("alice", False)))
    initial_count = len([f for f in r1["results"] if f.get("space")])
    # Make projects route fail
    def projects_fail(req):
        return httpx.Response(503, json={"detail": "db"})
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/projects"] = projects_fail
    work_folders.forget()
    # List again: still 200, no new folder created
    r2 = _ok(client.get("/v1/history/spaces/projects", headers=H("alice", False)))
    count2 = len([f for f in r2["results"] if f.get("space")])
    assert count2 == initial_count


# ── Non-member (dave) should see no work folders ────────────────────────────────

def test_non_member_sees_no_work_folders(client, fake):
    """Dave (not a member of WS) listing: no work folders created."""
    _scopes(fake)
    # Create folders for alice
    _ok(client.get("/v1/history/spaces/projects", headers=H("alice", False)))
    # Dave lists: should see none (he's not a member, so no context call succeeds)
    r = _ok(client.get("/v1/history/spaces/projects", headers=H("dave", False)))
    work_folders = [f for f in r["results"] if f.get("space")]
    assert len(work_folders) == 0


# ── the one-time reconciliation ─────────────────────────────────────────────

def _person_spaces(fake):
    def spaces_of(req):
        who = req.url.params.get("as_user")
        out = [{"id": f"personal:{who}", "kind": "personal", "scope_id": who, "status": "active"}]
        if who in MEMBERS:
            role, scope, _ = MEMBERS[who]
            out.append({"id": WS, "kind": "work", "scope_id": SC, "status": "active",
                        "role": role, "project_scope": scope})
        return httpx.Response(200, json={"spaces": out})
    fake.routes["GET mem0/v1/internal/spaces"] = spaces_of


def _work_rows():
    return history.store().execute("SELECT * FROM projects WHERE brain_project_id IS NOT NULL")


def test_reconcile_all_dry_run_then_apply_is_idempotent(fake):
    """Dry run writes nothing; apply creates each missing folder once; again: nothing."""
    _person_spaces(fake)
    brain.reset_cache()
    dry = asyncio.run(work_folders.reconcile_all(dry_run=True))
    assert dry["dry_run"] is True and dry["created"] == 2 and dry["spaces"] == 1
    assert _work_rows() == []
    done = asyncio.run(work_folders.reconcile_all(dry_run=False))
    assert done["created"] == 2
    assert {r["brain_project_id"] for r in _work_rows()} == {P1, P2}
    assert {(r["owner"], r["space_id"]) for r in _work_rows()} == {(SC, WS)}
    again = asyncio.run(work_folders.reconcile_all(dry_run=False))
    assert again["created"] == 0 and again["renamed"] == 0 and again["archived"] == 0
    assert len(_work_rows()) == 2


def test_reconcile_once_writes_its_marker(fake, monkeypatch, tmp_path):
    """At startup it runs once per data directory; `off` never runs."""
    _person_spaces(fake)
    brain.reset_cache()
    marker = tmp_path / "m.json"
    monkeypatch.setenv("WORK_FOLDERS_MARKER", str(marker))
    first = asyncio.run(work_folders.reconcile_once())
    assert first is not None and first["created"] == 2 and marker.exists()
    assert json.loads(marker.read_text())["created"] == 2
    assert asyncio.run(work_folders.reconcile_once()) is None
    monkeypatch.setenv("WORK_FOLDERS_RECONCILE", "off")
    marker.unlink()
    assert asyncio.run(work_folders.reconcile_once()) is None and not marker.exists()


def test_reconcile_unreachable_leaves_no_marker(fake, monkeypatch, tmp_path):
    """mem0-api down: nothing written, no marker (the next start retries)."""
    fake.routes["GET mem0/v1/internal/spaces"] = lambda req: httpx.Response(503, json={})
    brain.reset_cache()
    marker = tmp_path / "m.json"
    monkeypatch.setenv("WORK_FOLDERS_MARKER", str(marker))
    out = asyncio.run(work_folders.reconcile_once())
    assert out["unreachable"] > 0 and not marker.exists() and _work_rows() == []
