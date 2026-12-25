# SPDX-License-Identifier: MPL-2.0
"""First-class projects (SPEC §51, design spaces-and-work §2.3–§2.4, Phase 1 PR 4).

* the projects API on the in-memory store (the same scenario runs on real
  Postgres in pg_spaces_check.py): a project with no attachment, links CRUD
  with the legacy dual write, uniqueness, selected members, non-members;
* /v1/projects/* (legacy) mirrored into brain_projects, never failing the
  legacy write;
* project-scoped members read and write only what is tagged with their
  projects (spaces.project_visible), instead of being refused outright.
"""
from __future__ import annotations

import pytest

import conftest
import spaces_harness as hx
from brain_core.auth import deps as auth_deps
from brain_core.auth.actor import ActorResolver, AuthConfig
from conftest import ADMIN_TOKEN, CALLERS, FAKE_DB, patch_server, srv


# ── the API, in-memory store ─────────────────────────────────────────────────

def test_projects_api_scenario():
    reg = hx.base_registry()
    store = hx.MemorySpaceStore(reg)
    for u in ("alice", "bob", "carol"):
        store.ensure_personal(u)
    c = hx.build_client(store, lambda: reg)
    hx.scenario_projects(c, store, store.legacy_row)


def test_personal_projects_work_with_the_flag_off():
    reg = hx.base_registry()
    store = hx.MemorySpaceStore(reg)
    store.ensure_personal("alice")
    c = hx.build_client(store, lambda: reg, env={})
    r = c.post("/v1/spaces/personal:alice/projects", headers=hx.H("alice"), json={"name": "Notes"})
    assert r.status_code == 201
    assert c.get("/v1/spaces/personal:alice/projects", headers=hx.H("alice")).json()["projects"]


# ── /v1/projects/* → brain_projects (dual write) ─────────────────────────────

@pytest.fixture
def legacy_db(monkeypatch):
    patch_server(monkeypatch, "registry", lambda force=False: srv._REG_CACHE)
    box = {"sql": [], "tables": True, "space": True, "fail_insert": False, "existing": None}

    def handler(sql, params):
        s = " ".join(sql.split())
        box["sql"].append((s, params))
        if "to_regclass('public.brain_projects')" in s:
            return [(box["tables"],)]
        if s.startswith("SELECT 1 FROM brain_spaces WHERE id=%s"):
            return [(1,)] if box["space"] else []
        if s.startswith("SELECT 1 FROM brain_projects WHERE space_id=%s AND (legacy_slug"):
            return []
        if s.startswith("SELECT id FROM brain_projects WHERE space_id=%s AND legacy_slug"):
            return [(box["existing"],)] if box["existing"] else []
        if s.startswith("INSERT INTO brain_projects") and box["fail_insert"]:
            raise RuntimeError("boom")
        if s.startswith("INSERT INTO projects"):
            return [(conftest.datetime.now(conftest.timezone.utc),)]
        if s.startswith("UPDATE projects SET") or s.startswith("DELETE FROM projects"):
            return [(params[-1],)]
        return None
    FAKE_DB.handler = handler
    return box


def _mirror_sql(box, prefix):
    return [(s, p) for s, p in box["sql"] if s.startswith(prefix)]


def test_legacy_create_mirrors_into_the_owners_personal_space(client, legacy_db):
    r = client.post("/v1/projects/", headers=CALLERS["oidc-alice"],
                    json={"slug": "garden", "name": "Garden", "github_url": "https://github.com/o/g",
                          "forgejo_url": "https://forge.example/o/g"})
    assert r.status_code == 200, r.text
    ins = _mirror_sql(legacy_db, "INSERT INTO brain_projects")
    assert len(ins) == 1
    p = ins[0][1]
    assert p[1] == "personal:alice" and p[2] == "garden" and p[8] == "garden"   # legacy_slug
    kinds = sorted((x[1][1], x[1][2]) for x in _mirror_sql(legacy_db, "INSERT INTO brain_project_links"))
    assert kinds == [("journal_slug", "garden"), ("repo", "https://forge.example/o/g"),
                     ("repo", "https://github.com/o/g")]
    assert any(s.startswith("SAVEPOINT") for s, _ in legacy_db["sql"])


def test_legacy_write_never_fails_because_of_the_mirror(client, legacy_db):
    legacy_db["fail_insert"] = True
    r = client.post("/v1/projects/", headers=CALLERS["oidc-alice"], json={"slug": "g2", "name": "G2"})
    assert r.status_code == 200
    assert any(s.startswith("ROLLBACK TO SAVEPOINT") for s, _ in legacy_db["sql"])
    legacy_db["sql"].clear()
    legacy_db["tables"] = False                      # schema without 0006: as before
    r = client.post("/v1/projects/", headers=CALLERS["oidc-alice"], json={"slug": "g3", "name": "G3"})
    assert r.status_code == 200 and not _mirror_sql(legacy_db, "INSERT INTO brain_projects")


def test_legacy_update_and_delete_mirror(client, legacy_db):
    legacy_db["existing"] = "pr_01JAAAAAAAAAAAAAAAAAAAAAAA"
    r = client.patch("/v1/projects/garden", headers=CALLERS["oidc-alice"],
                     json={"name": "Garden 2", "github_url": "https://github.com/o/g2"})
    assert r.status_code == 200
    up = _mirror_sql(legacy_db, "UPDATE brain_projects SET")
    assert up and up[0][1][0] == "Garden 2"
    assert _mirror_sql(legacy_db, "DELETE FROM brain_project_links")
    assert [p[1] for s, p in _mirror_sql(legacy_db, "INSERT INTO brain_project_links")] == \
        ["https://github.com/o/g2"]
    r = client.delete("/v1/projects/garden", headers=CALLERS["oidc-alice"])
    assert r.status_code == 200
    d = _mirror_sql(legacy_db, "DELETE FROM brain_projects")
    assert d and d[0][1] == ("personal:alice", "garden")


# ── project-scoped members: filtered, not refused ────────────────────────────

WS2 = "ws_01JZZZZZZZZZZZZZZZZZZZZZZ0"
SC2 = "w-aaaaaaaa"
PA, PB = "pr_01JAAAAAAAAAAAAAAAAAAAAAAA", "pr_01JBBBBBBBBBBBBBBBBBBBBBBB"


def _row(uid, kind, owner=None):
    return {"user_id": uid, "display_name": uid, "kind": kind, "emails": [], "is_primary": False,
            "persona_prompt": None, "active": True, "is_admin": False, "owner_id": owner}


@pytest.fixture
def selected(monkeypatch):
    reg = srv._REG_CACHE
    reg["users"].update({SC2: _row(SC2, "work"), SC2 + "-agents": _row(SC2 + "-agents", "agent", SC2)})
    reg["spaces"] = {WS2: {"id": WS2, "kind": "work", "scope_id": SC2, "status": "active"}}
    reg["space_members"] = {WS2: {
        "alice": {"role": "owner", "project_scope": "all", "projects": {}},
        "bob": {"role": "member", "project_scope": "selected", "projects": {PA: "member"}}}}
    reg["projects"] = {PA: {"space_id": WS2, "slug": "acme"}, PB: {"space_id": WS2, "slug": "beta"}}
    patch_server(monkeypatch, "registry", lambda force=False: srv._REG_CACHE)
    monkeypatch.setenv("SPACES_ENABLED", "1")
    auth_deps.set_resolver(ActorResolver(
        srv.registry, AuthConfig(admin_token=ADMIN_TOKEN, trust_identity_header=True,
                                 spaces_enabled=True), mcp_verifier=conftest._verify))
    srv._scope_resolver.invalidate()
    m = srv.memory
    m.seed("m-acme", SC2, "ACME fact")
    m.store["m-acme"]["metadata"] = {"project": "acme"}
    m.seed("m-beta", SC2, "BETA fact")
    m.store["m-beta"]["metadata"] = {"project": "beta"}
    m.seed("m-none", SC2, "UNTAGGED fact")
    return {**CALLERS["oidc-bob"], "X-Brain-Space": WS2}


def _texts(r):
    return {m["memory"] for m in r.json()["results"]}


def test_selected_member_sees_only_tagged_memories(client, selected):
    r = client.get("/v1/memories/", headers=selected)
    assert r.status_code == 200 and _texts(r) == {"ACME fact"}
    r = client.post("/v1/memories/search/", headers=selected, json={"query": "fact"})
    assert _texts(r) == {"ACME fact"}
    assert client.get("/v1/memories/m-acme", headers=selected).status_code == 200
    for mid in ("m-beta", "m-none"):
        assert client.get(f"/v1/memories/{mid}", headers=selected).status_code == 404
        assert client.delete(f"/v1/memories/{mid}", headers=selected).status_code in (403, 404)
    assert "m-beta" in srv.memory.store and "m-none" in srv.memory.store
    assert client.get("/v1/journal/", headers=selected).json()["results"] == []
    # the owner (whole space) sees everything of the space
    owner = {**CALLERS["oidc-alice"], "X-Brain-Space": WS2}
    assert _texts(client.get("/v1/memories/", headers=owner)) == {"ACME fact", "BETA fact",
                                                                  "UNTAGGED fact"}


def test_selected_member_writes_only_into_their_projects(client, selected):
    body = {"messages": [{"role": "user", "content": "x"}], "infer": False}
    r = client.post("/v1/memories/", headers=selected, json=body)
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "space.project_required"
    r = client.post("/v1/memories/", headers=selected, json={**body, "project": "beta"})
    assert r.status_code == 403
    r = client.post("/v1/memories/", headers=selected, json={**body, "project": "acme"})
    assert r.status_code == 200 and ("add", SC2) in srv.memory.calls


def test_unfiltered_routes_stay_closed_for_selected_members(client, selected):
    for method, url, body in (("post", "/v1/ask", {"query": "x"}),
                              ("get", "/v1/memories/fact-keys", None),
                              ("get", "/v1/graph/", None)):
        kw = {"json": body} if body else {}
        r = getattr(client, method)(url, headers=selected, **kw)
        assert r.status_code == 403 and r.headers["X-Error-Code"] == "space.project_scoped", url


# ── /v1/internal/spaces/…/projects (brain-assist, AS a person, SPEC §52) ─────

@pytest.fixture
def internal_world(monkeypatch):
    patch_server(monkeypatch, "registry", lambda force=False: srv._REG_CACHE)
    store = hx.MemorySpaceStore(srv._REG_CACHE)
    for u in ("alice", "bob"):
        store.ensure_personal(u)
    store.create_project({"id": "pr_care", "space_id": "personal:alice", "slug": "care",
                          "name": "Care", "legacy_slug": "care", "created_by": "t"},
                         [{"kind": "repo", "ref": "https://forge.example/srv/care",
                           "meta": {"provider": "forgejo"}, "role": None, "mirror_of": None}],
                         {"slug": "care", "name": "Care", "forgejo_url": "https://forge.example/srv/care"})
    patch_server(monkeypatch, "_space_store", store)
    return store


def test_internal_routes_act_as_the_person(client, internal_world):
    svc = CALLERS["service-all"]
    r = client.get("/v1/internal/spaces/personal:alice/projects?as_user=alice", headers=svc)
    assert r.status_code == 200 and [p["slug"] for p in r.json()["projects"]] == ["care"]
    r = client.post("/v1/internal/spaces/personal:alice/projects/pr_care/links?as_user=alice",
                    headers=svc, json={"kind": "repo", "ref": "https://github.com/octo/care",
                                       "role": "primary", "meta": {"provider": "github"}})
    assert r.status_code == 201, r.text
    r = client.post("/v1/internal/spaces/personal:alice/projects/pr_care/links?as_user=alice",
                    headers=svc, json={"kind": "repo", "ref": "https://forge.example/srv/care",
                                       "role": "mirror", "mirror_of": "https://github.com/octo/care",
                                       "meta": {"provider": "forgejo"}})
    assert r.status_code == 201
    roles = {lk["ref"]: (lk["role"], lk["mirror_of"]) for lk in internal_world.links("pr_care")}
    assert roles == {"https://github.com/octo/care": ("primary", None),
                     "https://forge.example/srv/care": ("mirror", "https://github.com/octo/care")}
    # the legacy registry now knows the GitHub repo (dual write)
    assert internal_world.legacy_row("care")["github_url"] == "https://github.com/octo/care"


def test_internal_routes_need_the_service_and_a_member(client, internal_world):
    url = "/v1/internal/spaces/personal:alice/projects?as_user=alice"
    for who in ("oidc-alice", "alice-token", "personal-all"):
        assert client.get(url, headers=CALLERS[who]).status_code == 403, who
    svc = CALLERS["service-all"]
    assert client.get("/v1/internal/spaces/personal:alice/projects?as_user=bob",
                      headers=svc).status_code == 404            # bob: someone else's space
    assert client.get("/v1/internal/spaces/personal:alice/projects?as_user=family",
                      headers=svc).status_code == 422            # not a person


def test_internal_list_spaces(client, internal_world):
    """GET /v1/internal/spaces?as_user= returns the person's spaces."""
    svc = CALLERS["service-all"]
    r = client.get("/v1/internal/spaces?as_user=alice", headers=svc)
    assert r.status_code == 200
    d = r.json()
    assert "spaces" in d and "default_space" in d and "enabled" in d
    # alice has personal space
    spaces = d["spaces"]
    assert any(s["kind"] == "personal" for s in spaces)


def test_internal_list_spaces_needs_service_credential(client, internal_world):
    """GET /v1/internal/spaces requires the service credential."""
    for who in ("oidc-alice", "alice-token", "personal-all"):
        r = client.get("/v1/internal/spaces?as_user=alice", headers=CALLERS[who])
        assert r.status_code == 403, who


def test_internal_list_spaces_bad_person(client, internal_world):
    """GET /v1/internal/spaces with an invalid person returns 422."""
    svc = CALLERS["service-all"]
    # not a person (work scope)
    r = client.get("/v1/internal/spaces?as_user=family", headers=svc)
    assert r.status_code == 422 and r.headers["X-Error-Code"] == "space.bad_person"


def test_internal_create_project(client, internal_world):
    """POST /v1/internal/spaces/{space_id}/projects creates a project as the person."""
    svc = CALLERS["service-all"]
    body = {
        "name": "Research",
        "slug": "research",
        "links": [
            {
                "kind": "journal_slug",
                "ref": "research",
                "meta": {},
                "role": None,
                "mirror_of": None,
            }
        ],
    }
    r = client.post("/v1/internal/spaces/personal:alice/projects?as_user=alice", headers=svc, json=body)
    assert r.status_code == 201, r.text
    project = r.json()
    assert project["name"] == "Research"
    assert project["slug"] == "research"
    assert len(project["links"]) == 1
    assert project["links"][0]["kind"] == "journal_slug"


def test_internal_create_project_requires_capability(client, internal_world):
    """POST /v1/internal/spaces/… respects project.write capability."""
    # alice is in a personal space, so has projects.write
    svc = CALLERS["service-all"]
    body = {"name": "Todo"}
    # this should work for alice (owner of personal space)
    r = client.post("/v1/internal/spaces/personal:alice/projects?as_user=alice", headers=svc, json=body)
    assert r.status_code == 201, r.text
    # bob cannot create in alice's personal space (non-member)
    r = client.post("/v1/internal/spaces/personal:alice/projects?as_user=bob", headers=svc, json=body)
    assert r.status_code == 404


def test_internal_create_project_needs_service_credential(client, internal_world):
    """POST /v1/internal/spaces/…/projects requires the service credential."""
    body = {"name": "Research"}
    for who in ("oidc-alice", "alice-token", "personal-all"):
        r = client.post(
            "/v1/internal/spaces/personal:alice/projects?as_user=alice",
            headers=CALLERS[who],
            json=body,
        )
        assert r.status_code == 403, who


def test_internal_create_project_with_repo_and_metadata(client, internal_world):
    """POST /v1/internal/spaces/…/projects with repo link and metadata.upstream."""
    svc = CALLERS["service-all"]
    body = {
        "name": "Tool",
        "slug": "tool",
        "links": [
            {
                "kind": "repo",
                "ref": "https://github.test/alice/tool",
                "role": "primary",
                "mirror_of": None,
                "meta": {"provider": "github", "upstream": "https://github.test/acme/tool"}
            },
            {
                "kind": "code_path",
                "ref": "tool",
                "role": None,
                "mirror_of": None,
                "meta": {}
            },
            {
                "kind": "journal_slug",
                "ref": "tool",
                "role": None,
                "mirror_of": None,
                "meta": {}
            }
        ],
    }
    r = client.post("/v1/internal/spaces/personal:alice/projects?as_user=alice", headers=svc, json=body)
    assert r.status_code == 201, r.text
    project = r.json()
    assert project["name"] == "Tool"
    assert project["slug"] == "tool"
    assert len(project["links"]) == 3

    # Verify repo link has metadata.upstream
    repo_link = next((l for l in project["links"] if l["kind"] == "repo"), None)
    assert repo_link is not None
    assert repo_link["role"] == "primary"
    assert repo_link["meta"]["upstream"] == "https://github.test/acme/tool"

    # Verify code_path link
    code_link = next((l for l in project["links"] if l["kind"] == "code_path"), None)
    assert code_link is not None
    assert code_link["ref"] == "tool"

    # Verify journal_slug link
    journal_link = next((l for l in project["links"] if l["kind"] == "journal_slug"), None)
    assert journal_link is not None
    assert journal_link["ref"] == "tool"


def test_folder_links_are_normalised():
    """SPEC §62: an ERI Note folder and a Nextcloud folder of the space."""
    reg = hx.base_registry()
    store = hx.MemorySpaceStore(reg)
    for u in ("alice", "bob"):
        store.ensure_personal(u)
    c = hx.build_client(store, lambda: reg)
    ws = c.post("/v1/spaces", headers=hx.H("bob"), json={"name": "Lavoro"}).json()
    pid = c.post(f"/v1/spaces/{ws['id']}/projects", headers=hx.H("bob"), json={"name": "Acme Care"}).json()["id"]
    url = f"/v1/spaces/{ws['id']}/projects/{pid}/links"
    for body in ({"kind": "note_folder", "ref": "/Lavoro/Acme Care/"},
                 {"kind": "nextcloud_folder", "ref": "Lavoro//Acme Care"}):
        assert c.post(url, headers=hx.H("bob"), json=body).status_code == 201
    links = {(lk["kind"], lk["ref"]) for lk in c.get(url, headers=hx.H("bob")).json()["links"]}
    assert links == {("note_folder", "Lavoro/Acme Care"), ("nextcloud_folder", "/Lavoro/Acme Care")}
    for bad in ({"kind": "note_folder", "ref": "/"}, {"kind": "nextcloud_folder", "ref": "a/../b"}):
        r = c.post(url, headers=hx.H("bob"), json=bad)
        assert r.status_code == 422 and r.headers["X-Error-Code"] == "project.bad_link"


def test_storage_refs_are_off_by_default_and_validated_when_on(monkeypatch):
    """SPEC 1001: files_ref / notes_ref / wiki_ref link a project to ERI Files storage, behind PROJECT_STORAGE_REFS."""
    reg = hx.base_registry()
    store = hx.MemorySpaceStore(reg)
    store.ensure_personal("alice")
    c = hx.build_client(store, lambda: reg, storage_link_ok=lambda *a: True)
    sid = "personal:alice"
    pid = c.post(f"/v1/spaces/{sid}/projects", headers=hx.H("alice"), json={"name": "Kitchen"}).json()["id"]
    url = f"/v1/spaces/{sid}/projects/{pid}/links"
    uid = "0a1b2c3d4e5f60718293a4b5c6d7e8f9"
    off = c.post(url, headers=hx.H("alice"), json={"kind": "notes_ref", "ref": "notes"})
    assert off.status_code == 422 and off.headers["X-Error-Code"] == "project.storage_refs_off"
    monkeypatch.setenv("PROJECT_STORAGE_REFS", "1")
    for body in ({"kind": "files_ref", "ref": "acme"}, {"kind": "notes_ref", "ref": f"notes:{uid}"},
                 {"kind": "wiki_ref", "ref": f"wiki:{uid}"}, {"kind": "wiki_ref", "ref": "wiki"}):
        assert c.post(url, headers=hx.H("alice"), json=body).status_code == 201
    for bad in ("Notes", "notes:", "notes:/Projects/kitchen", "notes:XYZ", "a/b", "notes:" + "f" * 65):
        r = c.post(url, headers=hx.H("alice"), json={"kind": "notes_ref", "ref": bad})
        assert r.status_code == 422 and r.headers["X-Error-Code"] == "project.bad_link", bad
    # one notes folder per project; several wikis are fine
    dup = c.post(url, headers=hx.H("alice"), json={"kind": "notes_ref", "ref": "other"})
    assert dup.status_code == 409 and dup.headers["X-Error-Code"] == "project.storage_ref_exists"
    again = c.post(url, headers=hx.H("alice"), json={"kind": "notes_ref", "ref": f"notes:{uid}"})
    assert again.status_code == 201                                   # the same link again is a replace, not a duplicate
    proj = c.get(f"/v1/spaces/{sid}/projects/{pid}", headers=hx.H("alice")).json()
    assert proj["capabilities"]["notes_space"] and proj["capabilities"]["wiki_space"] and proj["capabilities"]["files_space"]
    # unlinking works with the flag off again (cleanup is never blocked)
    monkeypatch.delenv("PROJECT_STORAGE_REFS")
    assert c.delete(url, headers=hx.H("alice"), params={"kind": "files_ref", "ref": "acme"}).status_code == 200


def test_storage_link_needs_authority_over_the_files_space_and_records_the_linker(monkeypatch):
    """SPEC 1001 review H1: the server writes grants with its own credential, so a link is refused unless the linker is authorised."""
    monkeypatch.setenv("PROJECT_STORAGE_REFS", "1")
    reg = hx.base_registry()
    store = hx.MemorySpaceStore(reg)
    store.ensure_personal("alice")
    seen = []

    def ok(user, space_id, project_id, ref):
        seen.append((user, ref))
        return ref == "mine"
    sid = "personal:alice"
    for checker in (None, ok):
        c = hx.build_client(store, lambda: reg, storage_link_ok=checker)
        pid = c.post(f"/v1/spaces/{sid}/projects", headers=hx.H("alice"), json={"name": "K" + str(bool(checker))}).json()["id"]
        url = f"/v1/spaces/{sid}/projects/{pid}/links"
        r = c.post(url, headers=hx.H("alice"), json={"kind": "files_ref", "ref": "theirs"})
        assert r.status_code == 403 and r.headers["X-Error-Code"] == "project.storage_ref_forbidden"
        assert not [x for x in store.links(pid) if x["kind"] == "files_ref"]
    r = c.post(url, headers=hx.H("alice"), json={"kind": "files_ref", "ref": "mine", "meta": {"linked_by": "mallory"}})
    assert r.status_code == 201 and seen[-1] == ("alice", "mine")
    assert [x["meta"] for x in store.links(pid) if x["kind"] == "files_ref"] == [{"linked_by": "alice"}]          # a client cannot name the linker
    # other link kinds never ask
    assert c.post(url, headers=hx.H("alice"), json={"kind": "repo", "ref": "org/repo"}).status_code == 201


# ── Project color (migration 0012) ────────────────────────────────────────

def test_project_color_create_and_view(monkeypatch):
    """Create a project with color and verify it is stored and returned."""
    import spaces as _sp_api
    monkeypatch.setattr(_sp_api, "PROJECT_COLOR", {"on": True})
    reg = hx.base_registry()
    store = hx.MemorySpaceStore(reg)
    store.ensure_personal("alice")
    c = hx.build_client(store, lambda: reg)
    r = c.post("/v1/spaces/personal:alice/projects", headers=hx.H("alice"),
               json={"name": "Garden", "color": "#ff6b6b"})
    assert r.status_code == 201
    p = r.json()
    assert p["color"] == "#ff6b6b"
    # verify it's returned on GET
    assert c.get(f"/v1/spaces/personal:alice/projects/{p['id']}", headers=hx.H("alice")).json()["color"] == "#ff6b6b"


def test_project_color_case_insensitive(monkeypatch):
    """Color input is normalized to lowercase."""
    import spaces as _sp_api
    monkeypatch.setattr(_sp_api, "PROJECT_COLOR", {"on": True})
    reg = hx.base_registry()
    store = hx.MemorySpaceStore(reg)
    store.ensure_personal("alice")
    c = hx.build_client(store, lambda: reg)
    r = c.post("/v1/spaces/personal:alice/projects", headers=hx.H("alice"),
               json={"name": "x", "color": "#FF6B6B"})
    assert r.status_code == 201
    assert r.json()["color"] == "#ff6b6b"


def test_project_color_validation(monkeypatch):
    """Invalid color format is rejected with 422 project.bad_color."""
    import spaces as _sp_api
    monkeypatch.setattr(_sp_api, "PROJECT_COLOR", {"on": True})
    reg = hx.base_registry()
    store = hx.MemorySpaceStore(reg)
    store.ensure_personal("alice")
    c = hx.build_client(store, lambda: reg)
    for bad_color in ("red", "#FF6B", "#FF6B6B6B", "#GGGGGG", "ff6b6b"):
        r = c.post("/v1/spaces/personal:alice/projects", headers=hx.H("alice"),
                   json={"name": "x", "color": bad_color})
        assert r.status_code == 422 and r.headers["X-Error-Code"] == "project.bad_color", bad_color


def test_project_color_unavailable_when_disabled(monkeypatch):
    """When color feature is disabled, 503 project.color_unavailable is returned."""
    import spaces as _sp_api
    monkeypatch.setattr(_sp_api, "PROJECT_COLOR", {"on": False})
    reg = hx.base_registry()
    store = hx.MemorySpaceStore(reg)
    store.ensure_personal("alice")
    c = hx.build_client(store, lambda: reg)
    r = c.post("/v1/spaces/personal:alice/projects", headers=hx.H("alice"),
               json={"name": "x", "color": "#ff6b6b"})
    assert r.status_code == 503 and r.headers["X-Error-Code"] == "project.color_unavailable"


def test_project_color_patch(monkeypatch):
    """PATCH can set, change, or clear project color."""
    import spaces as _sp_api
    monkeypatch.setattr(_sp_api, "PROJECT_COLOR", {"on": True})
    reg = hx.base_registry()
    store = hx.MemorySpaceStore(reg)
    store.ensure_personal("alice")
    c = hx.build_client(store, lambda: reg)
    p = c.post("/v1/spaces/personal:alice/projects", headers=hx.H("alice"),
               json={"name": "x"}).json()
    pid = p["id"]
    # set color
    r = c.patch(f"/v1/spaces/personal:alice/projects/{pid}", headers=hx.H("alice"),
                json={"color": "#ff6b6b"})
    assert r.status_code == 200 and r.json()["color"] == "#ff6b6b"
    # change color
    r = c.patch(f"/v1/spaces/personal:alice/projects/{pid}", headers=hx.H("alice"),
                json={"color": "#4ecdc4"})
    assert r.status_code == 200 and r.json()["color"] == "#4ecdc4"
    # clear color with empty string
    r = c.patch(f"/v1/spaces/personal:alice/projects/{pid}", headers=hx.H("alice"),
                json={"color": ""})
    assert r.status_code == 200 and r.json()["color"] is None


def test_project_color_patch_validation(monkeypatch):
    """PATCH color validation works the same as create."""
    import spaces as _sp_api
    monkeypatch.setattr(_sp_api, "PROJECT_COLOR", {"on": True})
    reg = hx.base_registry()
    store = hx.MemorySpaceStore(reg)
    store.ensure_personal("alice")
    c = hx.build_client(store, lambda: reg)
    p = c.post("/v1/spaces/personal:alice/projects", headers=hx.H("alice"),
               json={"name": "x"}).json()
    pid = p["id"]
    r = c.patch(f"/v1/spaces/personal:alice/projects/{pid}", headers=hx.H("alice"),
                json={"color": "notacolor"})
    assert r.status_code == 422 and r.headers["X-Error-Code"] == "project.bad_color"


def test_internal_patch_project_with_color(client, internal_world, monkeypatch):
    """Internal PATCH route works as the person and supports color."""
    import spaces as _sp_api
    monkeypatch.setattr(_sp_api, "PROJECT_COLOR", {"on": True})
    svc = CALLERS["service-all"]
    r = client.patch("/v1/internal/spaces/personal:alice/projects/pr_care?as_user=alice",
                    headers=svc, json={"color": "#5c7cfa"})
    assert r.status_code == 200
    assert r.json()["color"] == "#5c7cfa"
    # non-member gets 404
    r = client.patch("/v1/internal/spaces/personal:alice/projects/pr_care?as_user=bob",
                    headers=svc, json={"color": "#5c7cfa"})
    assert r.status_code == 404

