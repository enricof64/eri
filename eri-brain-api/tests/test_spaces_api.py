# SPDX-License-Identifier: MPL-2.0
"""Spaces API (SPEC §49, design spaces-and-work §9.1 PR 2), offline.

Two layers:

* the router with the in-memory store (``spaces_harness``): create «Lavoro»,
  members, an existing account invited to two projects only, roles, 404 for
  non-members, the server administrator with ``admin_read_all`` off/on;
* the real server (``conftest.srv``): golden checks that with the flag off —
  and with work rows present in the registry — every existing response is
  unchanged (``/v1/me`` gains only additive keys), plus the schema mirror.
"""
from __future__ import annotations

import copy

import pytest

import conftest
import spaces as api
import spaces_harness as hx
from brain_core.scopes import spaces as sp
from conftest import CALLERS, FAKE_DB, patch_server, srv


# ── The router, in-memory store ──────────────────────────────────────────────

@pytest.fixture
def world():
    reg = hx.base_registry()
    store = hx.MemorySpaceStore(reg)
    for u in ("alice", "bob", "carol"):
        store.ensure_personal(u)
    return reg, store


def _client(world, env=None):
    reg, store = world
    return hx.build_client(store, lambda: reg, env=env)


def _add_project(world):
    return lambda sid, pid, slug: world[1].add_project(sid, pid, slug)


def test_create_isolation_members_projects_admin(world):
    c = _client(world)
    reg, store = world
    ws = hx.scenario_create_and_isolation(c, store, _add_project(world), lambda: reg)
    hx.scenario_members_and_projects(c, store, _add_project(world), ws)
    hx.scenario_admin_read(c, store, ws)
    hx.scenario_delete(c, store, lambda: reg)


def test_flag_off_hides_work_spaces_and_refuses_routes(world):
    reg, store = world
    on = _client(world)
    ws = on.post("/v1/spaces", json={"name": "Lavoro"}, headers=hx.H("bob")).json()
    off = _client(world, env={})
    body = off.get("/v1/spaces", headers=hx.H("bob")).json()
    assert [s["id"] for s in body["spaces"]] == [sp.personal_space_id("bob")]
    assert body["enabled"] is False and body["default_space"] == "personal:bob"
    for method, url, kw in (("post", "/v1/spaces", {"json": {}}),
                            ("get", f"/v1/spaces/{ws['id']}", {}),
                            ("get", f"/v1/spaces/{ws['id']}/members", {}),
                            ("get", "/v1/admin/spaces", {}),
                            ("get", f"/v1/admin/spaces/{ws['id']}/memories", {})):
        r = getattr(off, method)(url, headers=hx.H("alice" if "admin" in url else "bob"), **kw)
        assert r.status_code == 404 and r.headers["X-Error-Code"] == "spaces.disabled", url
    # the data is intact, and the admin can prepare the setting before the flip
    assert store.get_space(ws["id"])["name"] == "Lavoro"
    assert off.get("/v1/admin/settings/spaces", headers=hx.H("alice")).json()["enabled"] is False
    # the personal space answers whatever the flag
    assert off.get("/v1/spaces/personal:bob", headers=hx.H("bob")).json()["kind"] == "personal"


def test_personal_space_is_not_editable(world):
    c = _client(world)
    assert c.patch("/v1/spaces/personal:bob", headers=hx.H("bob"),
                   json={"name": "x"}).status_code == 422
    assert c.post("/v1/spaces/personal:bob/members", headers=hx.H("bob"),
                  json={"user_id": "carol"}).status_code == 422
    assert c.delete("/v1/spaces/personal:bob", headers=hx.H("bob")).status_code == 422
    assert c.get("/v1/spaces/personal:bob/members", headers=hx.H("bob")).json()["members"][0]["role"] == "owner"


def test_admin_setting_defaults_from_registry(world):
    reg, store = world
    c = _client(world)
    d = c.get("/v1/admin/settings/spaces", headers=hx.H("alice")).json()
    assert d == {"admin_read_all": True, "source": "default", "default": True,
                 "breakglass": False, "enabled": True}
    reg["users"]["bob"]["is_admin"] = True          # two admins: multi-tenant default
    d = c.get("/v1/admin/settings/spaces", headers=hx.H("alice")).json()
    assert d["admin_read_all"] is False and d["source"] == "default"
    store.settings[sp.SETTING_ADMIN_READ_ALL] = {"value": True, "source": "migration:0006_spaces"}
    assert c.get("/v1/admin/settings/spaces", headers=hx.H("alice")).json()["source"] == "stored"


def test_expired_membership_is_not_a_membership(world):
    reg, store = world
    c = _client(world)
    ws = c.post("/v1/spaces", json={}, headers=hx.H("bob")).json()
    c.post(f"/v1/spaces/{ws['id']}/members", headers=hx.H("bob"), json={"user_id": "carol"})
    store.members_[ws["id"]]["carol"]["expires_at"] = "2000-01-01T00:00:00+00:00"
    assert c.get(f"/v1/spaces/{ws['id']}", headers=hx.H("carol")).status_code == 404
    assert [s["id"] for s in c.get("/v1/spaces", headers=hx.H("carol")).json()["spaces"]] == \
        ["personal:carol"]


def test_member_candidates_and_scope_id(world):
    """SPEC §56: the invite picker lists active people with a full account who
    are not members — to owners/admins only; members read their scope id."""
    c = _client(world)
    ws = c.post("/v1/spaces", json={"name": "Lavoro"}, headers=hx.H("bob")).json()
    assert ws["scope_id"].startswith("w-")
    people = c.get(f"/v1/spaces/{ws['id']}/candidates", headers=hx.H("bob")).json()["people"]
    ids = [p["user_id"] for p in people]
    # not bob (member), not the guest, not groups, agents or the space's own scopes
    assert ids == ["alice", "carol"]
    assert people[1] == {"user_id": "carol", "display_name": "Carol"}
    c.post(f"/v1/spaces/{ws['id']}/members", headers=hx.H("bob"), json={"user_id": "carol"})
    assert [p["user_id"] for p in c.get(f"/v1/spaces/{ws['id']}/candidates",
                                        headers=hx.H("bob")).json()["people"]] == ["alice"]
    # a plain member may not list the install's people; a stranger gets 404
    r = c.get(f"/v1/spaces/{ws['id']}/candidates", headers=hx.H("carol"))
    assert r.status_code == 403
    assert c.get(f"/v1/spaces/{ws['id']}/candidates", headers=hx.H("alice")).status_code == 404
    assert c.get("/v1/spaces/personal:bob/candidates", headers=hx.H("bob")).status_code == 422
    mine = {s["id"]: s for s in c.get("/v1/spaces", headers=hx.H("carol")).json()["spaces"]}
    assert mine[ws["id"]]["scope_id"] == ws["scope_id"]
    assert mine["personal:carol"]["scope_id"] == "carol"


# ── The real server: zero change with the flag off ───────────────────────────

_REAL_REGISTRY = srv.registry
# conftest copies its REGISTRY shallowly, and other modules mutate the nested
# user dicts (owner_id…): the golden tests start from this pristine copy,
# taken at collection time, before any test ran.
_PRISTINE = copy.deepcopy(conftest.REGISTRY)
WORK_SCOPE = "w-7k2m9q4z"
WORK_AGENTS = WORK_SCOPE + "-agents"


def _with_work_rows():
    reg = srv._REG_CACHE
    reg["users"][WORK_SCOPE] = {"user_id": WORK_SCOPE, "display_name": "Lavoro", "kind": "work",
                                "emails": [], "is_primary": False, "persona_prompt": None,
                                "active": True, "is_admin": False, "owner_id": None}
    reg["users"][WORK_AGENTS] = {"user_id": WORK_AGENTS, "display_name": "Lavoro — agents",
                                 "kind": "agent", "emails": [], "is_primary": False,
                                 "persona_prompt": None, "active": True, "is_admin": False,
                                 "owner_id": WORK_SCOPE}
    srv._scope_resolver.invalidate()


def _responses(client):
    out = {}
    for who in ("oidc-alice", "oidc-bob", "bob-token", "service-all", "admin-token"):
        h = CALLERS[who]
        out[who] = {
            "users": client.get("/v1/users/", headers=h).json(),
            "users_active": client.get("/v1/users/?active=true", headers=h).json(),
            "me": client.get("/v1/me", headers=h).json(),
            "access": client.get("/v1/memory-access", headers=h).json(),
            "namespaces_read": sorted(client.get("/v1/memory-access/agent-namespaces",
                                                 headers=h).json().get("read") or []),
            "about_owners": client.get("/v1/about", headers=h).json().get("owner_users"),
        }
    return out


@pytest.fixture(autouse=True)
def _literal_registry(monkeypatch):
    """registry(force=True) would reload from the fake DB (empty): keep the
    literal snapshot of conftest, which is what every caller reads."""
    patch_server(monkeypatch, "registry", lambda force=False: srv._REG_CACHE)


@pytest.fixture
def no_flag(monkeypatch):
    monkeypatch.delenv("SPACES_ENABLED", raising=False)


def test_work_rows_are_invisible_to_every_existing_response(client, no_flag):
    srv._REG_CACHE.update(copy.deepcopy(_PRISTINE))
    srv._scope_resolver.invalidate()
    before = _responses(client)
    _with_work_rows()
    after = _responses(client)
    for who in before:
        b, a = before[who], after[who]
        for k in ("users", "users_active", "me", "access", "about_owners"):
            assert a[k] == b[k], (who, k)
        assert a["namespaces_read"] == b["namespaces_read"], who
    assert WORK_SCOPE not in srv.known_users() and WORK_AGENTS not in srv.known_users()


# /v1/me as main answers it (captured on origin/main with conftest's registry):
# the keys below must not change; PR 2 only ADDS `spaces` and `default_space`.
ME_MAIN = {
    "oidc-bob": {"user_id": "bob", "is_admin": False, "via": "oidc", "email": "bob@example.test",
                 "display_name": "Bob", "kind": "human", "memberships": ["family"],
                 "app_scope": "bob+family"},
    "oidc-alice": {"user_id": "alice", "is_admin": True, "via": "oidc",
                   "email": "alice@example.test", "display_name": "Alice", "kind": "human",
                   "memberships": ["family"], "app_scope": "alice+family"},
}


@pytest.mark.parametrize("who", sorted(ME_MAIN))
def test_me_is_main_plus_additive_fields(client, no_flag, who):
    me = client.get("/v1/me", headers=CALLERS[who]).json()
    extra = {k: me.pop(k) for k in ("spaces", "default_space")}
    assert me == ME_MAIN[who]
    uid = ME_MAIN[who]["user_id"]
    assert extra["default_space"] == f"personal:{uid}"
    assert [s["id"] for s in extra["spaces"]] == [f"personal:{uid}"]


def test_me_lists_work_spaces_only_with_the_flag(client, monkeypatch):
    store = hx.MemorySpaceStore(srv._REG_CACHE)
    store.ensure_personal("bob")
    patch_server(monkeypatch, "_space_store", store)
    monkeypatch.setenv("SPACES_ENABLED", "1")
    r = client.post("/v1/spaces", json={"name": "Lavoro"}, headers=CALLERS["oidc-bob"])
    assert r.status_code == 201, r.text
    ids = [s["id"] for s in client.get("/v1/me", headers=CALLERS["oidc-bob"]).json()["spaces"]]
    assert ids == ["personal:bob", r.json()["id"]]
    # the second person sees nothing of it
    ids_a = [s["id"] for s in client.get("/v1/me", headers=CALLERS["oidc-alice"]).json()["spaces"]]
    assert ids_a == ["personal:alice"]
    monkeypatch.setenv("SPACES_ENABLED", "0")
    ids = [s["id"] for s in client.get("/v1/me", headers=CALLERS["oidc-bob"]).json()["spaces"]]
    assert ids == ["personal:bob"]


def test_work_scopes_cannot_be_named_granted_or_edited(client, monkeypatch):
    _with_work_rows()
    admin = CALLERS["oidc-alice"]
    # a token cannot be scoped to a work scope, not even by an administrator
    r = client.post("/v1/mcp-tokens/", headers=admin,
                    json={"name": "sneaky", "user_scope": f"alice+{WORK_SCOPE}"})
    assert r.status_code == 422
    # no grant to or from it
    r = client.post("/v1/memory-access/grants", headers=admin,
                    json={"subject": "bob", "object": WORK_SCOPE, "mode": "reader"})
    assert r.status_code == 422 and r.headers["X-Error-Code"] == "grant.space_scope"
    r = client.patch(f"/v1/memory-access/agent-scopes/{WORK_AGENTS}", headers=admin,
                     json={"owner_id": "alice"})
    assert r.status_code == 422 and r.headers["X-Error-Code"] == "agent.space_scope"
    # the registry rows are not users to edit or deactivate
    for method, kw in (("patch", {"json": {"display_name": "x"}}), ("delete", {})):
        r = getattr(client, method)(f"/v1/users/{WORK_SCOPE}", headers=admin, **kw)
        assert r.status_code == 404, method
    # memories cannot be written there by naming it
    r = client.post("/v1/memories/", headers=admin,
                    json={"messages": [{"role": "user", "content": "x"}], "user_id": WORK_SCOPE})
    assert r.status_code in (403, 422)


def test_memory_access_lists_spaces_of_a_member(client, monkeypatch):
    _with_work_rows()
    srv._REG_CACHE["spaces"] = {"ws_01JAAAAAAAAAAAAAAAAAAAAAAA": {
        "id": "ws_01JAAAAAAAAAAAAAAAAAAAAAAA", "kind": "work", "scope_id": WORK_SCOPE,
        "name": "Lavoro", "status": "active"}}
    srv._REG_CACHE["space_members"] = {"ws_01JAAAAAAAAAAAAAAAAAAAAAAA": {
        "bob": {"role": "owner", "project_scope": "all", "projects": {}}}}
    monkeypatch.setenv("SPACES_ENABLED", "1")
    bob = client.get("/v1/memory-access", headers=CALLERS["oidc-bob"]).json()
    assert bob["spaces"] == [{"space_id": "ws_01JAAAAAAAAAAAAAAAAAAAAAAA", "name": "Lavoro",
                              "scope": WORK_SCOPE, "agent_scope": WORK_AGENTS,
                              "role": "owner", "project_scope": "all"}]
    assert WORK_SCOPE not in [s["id"] for s in bob["can_read"]]
    alice = client.get("/v1/memory-access", headers=CALLERS["oidc-alice"]).json()
    assert alice["spaces"] == [] and WORK_SCOPE not in [s["id"] for s in alice["scopes"]]
    monkeypatch.setenv("SPACES_ENABLED", "0")
    assert client.get("/v1/memory-access", headers=CALLERS["oidc-bob"]).json()["spaces"] == []


def test_new_person_gets_a_personal_space(client):
    seen = []

    def handler(sql, params):
        s = " ".join(sql.split())
        if s.startswith("INSERT INTO brain_spaces") or s.startswith("INSERT INTO brain_space_members"):
            seen.append((s.split()[2], params))
        if s.startswith("INSERT INTO brain_users"):
            return [(params[0],)]
        return None

    FAKE_DB.handler = handler
    r = client.post("/v1/users/", headers=CALLERS["oidc-alice"],
                    json={"user_id": "dana", "display_name": "Dana", "kind": "human"})
    assert r.status_code == 200, r.text
    assert ("brain_spaces(id,", ("personal:dana", "dana")) in seen
    assert any(t.startswith("brain_space_members") and p[0] == "personal:dana" for t, p in seen)


# ── Schema mirror (`_ensure_spaces_tables`) ──────────────────────────────────

def test_mirror_runs_the_migration_file_verbatim_and_records_it():
    calls = []

    def handler(sql, params):
        s = " ".join(sql.split())
        calls.append((s[:60], params))
        if "to_regclass('public.brain_spaces') IS NOT NULL" in s:
            return [(False,)]
        if s.startswith("SELECT to_regclass('public.schema_migrations')"):
            return [(True,)]
        return None

    FAKE_DB.handler = handler
    FAKE_DB.executed.clear()
    assert api.ensure_spaces_tables(srv.get_pg_conn, log=lambda *_: None) == "applied"
    sql = api.migration_path().read_text(encoding="utf-8")
    assert any(e[0] == sql for e in FAKE_DB.executed), "0006 must run as written"
    rec = [p for s, p in calls if s.startswith("INSERT INTO schema_migrations")]
    from brain_core.db import migrate
    assert rec == [("0006_spaces", migrate.compute_checksum(sql))]


def test_mirror_does_nothing_when_the_schema_is_there():
    FAKE_DB.handler = lambda sql, params: [(True,)] if "to_regclass" in sql else None
    FAKE_DB.executed.clear()
    assert api.ensure_spaces_tables(srv.get_pg_conn, log=lambda *_: None) == "present"
    assert len(FAKE_DB.executed) == 1          # the read-only probe, nothing else


def test_registry_carries_spaces_and_survives_missing_tables(monkeypatch):
    class Broken:
        def snapshot(self):
            raise RuntimeError("relation brain_spaces does not exist")
    patch_server(monkeypatch, "_space_store", Broken())
    saved = copy.deepcopy(dict(srv._REG_CACHE))
    srv._REG_CACHE["exp"] = 0.0
    try:
        reg = _REAL_REGISTRY(force=True)
        assert reg.get("spaces") == {} and reg.get("space_members") == {}
    finally:
        srv._REG_CACHE.clear()
        srv._REG_CACHE.update(saved)


def test_harness_store_matches_pg_store_interface():
    """The in-memory double must not drift from the real store."""
    pg = {n for n in dir(api.PgSpaceStore) if not n.startswith("_")}
    mem = {n for n in dir(hx.MemorySpaceStore) if not n.startswith("_")}
    assert pg <= mem, sorted(pg - mem)


def test_conftest_registry_untouched():
    assert "w-" not in "".join(conftest.REGISTRY["users"])


# ── Golden: the responses of origin/main, flag off ───────────────────────────
# golden_flag_off.json was produced on main (08be5509, before this PR) with
# conftests registry: 7 callers × 7 read endpoints. This branch must answer


# ── Golden: the responses of origin/main, flag off ───────────────────────────
# golden_flag_off.json was produced on main (08be5509, before this PR) with
# conftest's registry: 7 callers × 7 read endpoints. This branch must answer
# the same, except for the additive keys listed here — and also with a work
# space's registry rows present.

GOLDEN_URLS = ("/v1/users/", "/v1/users/?active=true", "/v1/me", "/v1/memory-access",
               "/v1/memory-access/agent-namespaces", "/v1/about", "/v1/mcp-tokens/")
GOLDEN_CALLERS = ("oidc-alice", "oidc-bob", "bob-token", "alice-token", "service-all",
                  "admin-token", "personal-all")
ADDITIVE = {"/v1/me": {"spaces", "default_space"}, "/v1/memory-access": {"spaces"},
            # Public launch: /v1/about names the licence and the source (courtesy source link).
            "/v1/about": {"license", "source"}}
# Present only when work rows exist (SPEC §50): the gateway's list of
# namespaces a caller may never touch.
OPTIONAL = {"/v1/memory-access/agent-namespaces": {"blocked"}}


@pytest.mark.parametrize("flag", ["0", "1"])
@pytest.mark.parametrize("work_rows", [False, True])
def test_golden_responses_of_main_with_flag_off(client, no_flag, work_rows, flag, monkeypatch):
    # Also with SPACES_ENABLED on: a request WITHOUT X-Brain-Space answers
    # exactly as main did (SPEC §50).
    monkeypatch.setenv("SPACES_ENABLED", flag)
    import json
    from pathlib import Path
    golden = json.loads(Path(__file__).with_name("golden_flag_off.json").read_text())
    srv._REG_CACHE.update(copy.deepcopy(_PRISTINE))
    srv._scope_resolver.invalidate()
    if work_rows:
        _with_work_rows()
    checked = 0
    for who in GOLDEN_CALLERS:
        for url in GOLDEN_URLS:
            status, body = golden[f"{who} {url}"]
            r = client.get(url, headers=CALLERS[who])
            got = r.json()
            assert r.status_code == status, (who, url)
            if r.status_code == 200 and isinstance(got, dict):
                assert ADDITIVE.get(url, set()) <= set(got), (who, url)
                if not work_rows:
                    assert not (OPTIONAL.get(url, set()) & set(got)), (who, url)
                got = {k: v for k, v in got.items()
                       if k not in ADDITIVE.get(url, set()) | OPTIONAL.get(url, set())}
            assert got == body, (who, url)
            checked += 1
    assert checked == 49


# ── /v1/internal/spaces/{id}/context (brain-assist turns, SPEC §53) ──────────

def test_internal_space_context(client, monkeypatch):
    patch_server(monkeypatch, "registry", lambda force=False: srv._REG_CACHE)
    reg = srv._REG_CACHE
    ws, sc = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0", "w-7k2m9q4z"
    reg["users"][sc] = {"user_id": sc, "display_name": "Lavoro", "kind": "work", "emails": [],
                        "is_primary": False, "persona_prompt": None, "active": True,
                        "is_admin": False, "owner_id": None}
    reg["spaces"] = {ws: {"id": ws, "kind": "work", "scope_id": sc, "status": "active"}}
    reg["space_members"] = {ws: {"bob": {"role": "member", "project_scope": "all", "projects": {}}}}
    store = hx.MemorySpaceStore(reg)
    store.spaces[ws] = {"id": ws, "kind": "work", "scope_id": sc, "name": "Lavoro",
                        "instructions": "Formale.", "status": "active", "settings": {}}
    patch_server(monkeypatch, "_space_store", store)
    monkeypatch.setenv("SPACES_ENABLED", "1")
    svc = CALLERS["service-all"]
    d = client.get(f"/v1/internal/spaces/{ws}/context?as_user=bob", headers=svc).json()
    assert d["space"]["scope_id"] == sc and d["space"]["instructions"] == "Formale."
    assert d["readable"] == [sc, sc + "-agents"] and d["role"] == "member" and not d["personal"]
    assert client.get(f"/v1/internal/spaces/{ws}/context?as_user=alice", headers=svc).status_code == 404
    assert client.get(f"/v1/internal/spaces/personal:bob/context?as_user=bob",
                      headers=svc).json()["personal"] is True
    assert client.get(f"/v1/internal/spaces/{ws}/context?as_user=bob",
                      headers=CALLERS["oidc-bob"]).status_code == 403
    # flag off on eri-brain-api: the request stays personal (brain-assist then runs it there)
    monkeypatch.setenv("SPACES_ENABLED", "0")
    assert client.get(f"/v1/internal/spaces/{ws}/context?as_user=bob", headers=svc).json()["personal"] is True


# ── SPEC §54: project ids in the context, brain-assist's audit rows ──────────

def test_internal_context_project_ids_and_audit(client, monkeypatch):
    patch_server(monkeypatch, "registry", lambda force=False: srv._REG_CACHE)
    reg = srv._REG_CACHE
    ws, sc, pid = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0", "w-7k2m9q4z", "pr_01JAAAAAAAAAAAAAAAAAAAAAA1"
    reg["users"][sc] = {"user_id": sc, "display_name": "Lavoro", "kind": "work", "emails": [],
                        "is_primary": False, "persona_prompt": None, "active": True,
                        "is_admin": False, "owner_id": None}
    reg["spaces"] = {ws: {"id": ws, "kind": "work", "scope_id": sc, "status": "active"}}
    reg["space_members"] = {ws: {"bob": {"role": "member", "project_scope": "selected",
                                         "projects": {pid: "member"}}}}
    reg["projects"] = {pid: {"id": pid, "space_id": ws, "slug": "acme"}}
    store = hx.MemorySpaceStore(reg)
    store.spaces[ws] = {"id": ws, "kind": "work", "scope_id": sc, "name": "Lavoro",
                        "instructions": "", "status": "active", "settings": {}}
    store.members_[ws] = {"bob": {"user_id": "bob", "role": "member", "project_scope": "selected"}}
    patch_server(monkeypatch, "_space_store", store)
    monkeypatch.setenv("SPACES_ENABLED", "1")
    svc = CALLERS["service-all"]
    d = client.get(f"/v1/internal/spaces/{ws}/context?as_user=bob", headers=svc).json()
    assert d["project_scope"] == "selected" and d["project_ids"] == [pid] and d["projects"] == ["acme"]
    body = {"action": "connection.link", "target": "c1", "detail": {"provider": "github", "x": "y" * 500}}
    r = client.post(f"/v1/internal/spaces/{ws}/audit?as_user=bob", headers=svc, json=body)
    assert r.status_code == 201, r.text
    row = store.audit_[-1]
    assert (row["actor"], row["via"], row["action"], row["target"]) == ("bob", "brain-assist",
                                                                         "connection.link", "c1")
    assert len(row["detail"]["x"]) == 120
    # only brain-assist's own actions, only for a member, only with the service credential
    bad = {**body, "action": "member.add"}
    assert client.post(f"/v1/internal/spaces/{ws}/audit?as_user=bob", headers=svc, json=bad).status_code == 422
    assert client.post(f"/v1/internal/spaces/{ws}/audit?as_user=alice", headers=svc,
                       json=body).status_code == 404
    assert client.post(f"/v1/internal/spaces/{ws}/audit?as_user=bob", headers=CALLERS["oidc-bob"],
                       json=body).status_code == 403
    monkeypatch.setenv("SPACES_ENABLED", "0")
    assert client.post(f"/v1/internal/spaces/{ws}/audit?as_user=bob", headers=svc,
                       json=body).status_code == 404


# ── SPEC §55: the member's ERI Code flag, and the context brain-assist reads ──

def test_member_code_flag(world):
    c = _client(world)
    reg, store = world
    ws = c.post("/v1/spaces", json={"name": "Lavoro"}, headers=hx.H("alice")).json()["id"]
    r = c.post(f"/v1/spaces/{ws}/members", headers=hx.H("alice"), json={"user_id": "bob", "share_history": True})
    assert r.status_code == 201 and r.json()["code"] is False
    r = c.post(f"/v1/spaces/{ws}/members", headers=hx.H("alice"),
               json={"user_id": "carol", "code": True, "share_history": True})
    assert r.json()["code"] is True
    assert store.member(ws, "carol")["limits"] == {"code": True}
    # a member cannot give it to themselves; an owner/admin can, and take it back
    assert c.patch(f"/v1/spaces/{ws}/members/bob", headers=hx.H("bob"),
                   json={"code": True}).status_code == 403
    assert c.patch(f"/v1/spaces/{ws}/members/bob", headers=hx.H("alice"),
                   json={"code": True}).json()["code"] is True
    # a role change keeps the flag; removing it leaves no key behind
    c.patch(f"/v1/spaces/{ws}/members/bob", headers=hx.H("alice"), json={"role": "admin"})
    c.patch(f"/v1/spaces/{ws}/members/bob", headers=hx.H("alice"), json={"role": "member"})
    assert store.member(ws, "bob")["limits"] == {"code": True}
    assert c.patch(f"/v1/spaces/{ws}/members/bob", headers=hx.H("alice"),
                   json={"code": False}).json()["code"] is False
    assert store.member(ws, "bob")["limits"] == {}
    owner = [m for m in c.get(f"/v1/spaces/{ws}/members", headers=hx.H("alice")).json()["members"]
             if m["user_id"] == "alice"][0]
    assert owner["code"] is True                              # by role
    actions = [(a["action"], a["detail"].get("code")) for a in store.audit_ if a["target"] == "bob"]
    assert ("member.update", True) in actions and ("member.update", False) in actions


@pytest.mark.parametrize("role,scope,limits,want", [
    ("owner", "all", {}, (True, [])),
    ("admin", "all", {}, (True, [])),
    ("member", "all", {}, (False, [])),
    ("member", "all", {"code": True}, (True, [])),
    ("member", "selected", {"code": True}, (True, ["pr_01JAAAAAAAAAAAAAAAAAAAAAA1"])),
    ("member", "selected", {}, (False, [])),
])
def test_internal_context_code(client, monkeypatch, role, scope, limits, want):
    patch_server(monkeypatch, "registry", lambda force=False: srv._REG_CACHE)
    reg = srv._REG_CACHE
    ws, sc, pid = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0", "w-7k2m9q4z", "pr_01JAAAAAAAAAAAAAAAAAAAAAA1"
    reg["users"][sc] = {"user_id": sc, "display_name": "Lavoro", "kind": "work", "emails": [],
                        "is_primary": False, "persona_prompt": None, "active": True,
                        "is_admin": False, "owner_id": None}
    projects = {pid: "member"} if scope == "selected" else {}
    reg["spaces"] = {ws: {"id": ws, "kind": "work", "scope_id": sc, "status": "active"}}
    reg["space_members"] = {ws: {"bob": {"role": role, "project_scope": scope, "projects": projects}}}
    reg["projects"] = {pid: {"id": pid, "space_id": ws, "slug": "acme"}}
    store = hx.MemorySpaceStore(reg)
    store.spaces[ws] = {"id": ws, "kind": "work", "scope_id": sc, "name": "Lavoro",
                        "instructions": "", "status": "active", "settings": {}}
    store.members_[ws] = {"bob": {"user_id": "bob", "role": role, "project_scope": scope,
                                  "limits": limits}}
    if projects:
        store.pmembers[pid] = {"bob": "member"}
        store.projects[pid] = {"id": pid, "space_id": ws, "slug": "acme"}
    patch_server(monkeypatch, "_space_store", store)
    monkeypatch.setenv("SPACES_ENABLED", "1")
    d = client.get(f"/v1/internal/spaces/{ws}/context?as_user=bob", headers=CALLERS["service-all"]).json()
    assert (d["code"], d["code_project_ids"]) == want


# ── share ONE project with a person outside the space (project_scope=selected) ──

def test_share_one_project_join_and_isolation(world):
    reg, store = world
    c = _client(world)
    ws = c.post("/v1/spaces", headers=hx.H("alice"), json={"name": "Lavoro"}).json()
    sid = ws["id"]
    for pid, slug in (("pr_01JAAAAAAAAAAAAAAAAAAAAAAA", "micro"), ("pr_01JBBBBBBBBBBBBBBBBBBBBBBB", "eri")):
        store.add_project(sid, pid, slug)
    micro, eri = "pr_01JAAAAAAAAAAAAAAAAAAAAAAA", "pr_01JBBBBBBBBBBBBBBBBBBBBBBB"
    # without `join` a stranger is refused (the old contract)
    r = c.put(f"/v1/spaces/{sid}/projects/{micro}/members/carol", headers=hx.H("alice"), json={"role": "member"})
    assert r.status_code == 422 and r.headers["X-Error-Code"] == "space.not_member"
    # with `join`: carol enters through THIS project only
    r = c.put(f"/v1/spaces/{sid}/projects/{micro}/members/carol", headers=hx.H("alice"),
              json={"role": "guest_readonly", "join": True})
    assert r.status_code == 200 and r.json()["joined"] is True, r.text
    m = store.member(sid, "carol")
    assert m["role"] == "member" and m["project_scope"] == "selected" and m["projects"] == {micro: "guest_readonly"}
    assert c.get(f"/v1/spaces/{sid}/projects/{micro}/members", headers=hx.H("carol")).status_code == 200
    other = c.get(f"/v1/spaces/{sid}/projects/{eri}/members", headers=hx.H("carol"))
    assert other.status_code == 404                       # nothing else of the space
    assert c.get(f"/v1/spaces/{sid}/projects/{micro}/members", headers=hx.H("alice")).json()["can_manage"] is True
    assert c.get(f"/v1/spaces/{sid}/projects/{micro}/members", headers=hx.H("carol")).json()["can_manage"] is False
    # carol cannot share onwards
    assert c.put(f"/v1/spaces/{sid}/projects/{micro}/members/bob", headers=hx.H("carol"),
                 json={"role": "member", "join": True}).status_code == 403
    # `join` never widens a whole-space member
    r = c.put(f"/v1/spaces/{sid}/projects/{micro}/members/alice", headers=hx.H("alice"),
              json={"role": "member", "join": True})
    assert r.status_code == 422
    # changing the role keeps the single project
    assert c.put(f"/v1/spaces/{sid}/projects/{micro}/members/carol", headers=hx.H("alice"),
                 json={"role": "member", "join": True}).json()["joined"] is False
    # removing the last project drops her from the space (prune); without prune she stays, empty
    r = c.delete(f"/v1/spaces/{sid}/projects/{micro}/members/carol?prune=true", headers=hx.H("alice"))
    assert r.status_code == 200 and r.json()["left_space"] is True
    assert store.member(sid, "carol") is None
    assert c.get(f"/v1/spaces/{sid}", headers=hx.H("carol")).status_code == 404


def test_project_capabilities_follow_the_links():
    caps = sp.project_capabilities
    base = {"code": False, "architecture": False, "maps": False, "tickets": False, "board": False}
    assert caps([]) == base and caps(None) == base
    assert caps([{"kind": "note_folder", "ref": "x"}, {"kind": "nextcloud_folder", "ref": "/a"}]) == base
    code = caps([{"kind": "repo", "ref": "https://github.com/a/b"}])
    assert code == {"code": True, "architecture": True, "maps": True, "tickets": True, "board": True}
    assert caps([{"kind": "tracker", "ref": "x"}]) == {**base, "tickets": True, "board": True}
    assert caps([{"kind": "code_path", "ref": "/p"}])["code"] and caps([{"kind": "graph_repo", "ref": "r"}])["maps"]
    # SPEC 1001: storage refs add their flag ONLY when linked; the base shape is untouched
    assert caps([{"kind": "notes_ref", "ref": "notes"}]) == {**base, "notes_space": True}
    assert caps([{"kind": "files_ref", "ref": "acme"}, {"kind": "wiki_ref", "ref": "wiki"}]) == {
        **base, "files_space": True, "wiki_space": True}


# ── Fence-removal plan: «does anybody else read this?» in the turn context ───

def test_internal_context_says_whether_the_space_is_shared(client, monkeypatch):
    patch_server(monkeypatch, "registry", lambda force=False: srv._REG_CACHE)
    reg = srv._REG_CACHE
    ws, sc = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0", "w-7k2m9q4z"
    p1, p2 = "pr_01JAAAAAAAAAAAAAAAAAAAAAA1", "pr_01JAAAAAAAAAAAAAAAAAAAAAA2"
    reg["users"][sc] = {"user_id": sc, "display_name": "Lavoro", "kind": "work", "emails": [],
                        "is_primary": False, "persona_prompt": None, "active": True,
                        "is_admin": False, "owner_id": None}
    reg["spaces"] = {ws: {"id": ws, "kind": "work", "scope_id": sc, "status": "active"}}
    reg["space_members"] = {ws: {"bob": {"role": "owner", "project_scope": "all", "projects": {}}}}
    reg["projects"] = {p1: {"id": p1, "space_id": ws, "slug": "a"}, p2: {"id": p2, "space_id": ws, "slug": "b"}}
    store = hx.MemorySpaceStore(reg)
    store.spaces[ws] = {"id": ws, "kind": "work", "scope_id": sc, "name": "Lavoro",
                        "instructions": "", "status": "active", "settings": {}}
    store.members_[ws] = {"bob": {"user_id": "bob", "role": "owner", "project_scope": "all"}}
    store.projects[p1] = {"id": p1, "space_id": ws, "slug": "a"}
    store.projects[p2] = {"id": p2, "space_id": ws, "slug": "b"}
    patch_server(monkeypatch, "_space_store", store)
    monkeypatch.setenv("SPACES_ENABLED", "1")
    svc = CALLERS["service-all"]

    def ctx():
        return client.get(f"/v1/internal/spaces/{ws}/context?as_user=bob", headers=svc).json()

    d = ctx()                                   # alone: nobody else reads anything
    assert d["shared"] is False and d["private_project_ids"] == [p1, p2]
    # carol is invited to project 1 only: that project is shared, project 2 is not
    store.members_[ws]["carol"] = {"user_id": "carol", "role": "member", "project_scope": "selected"}
    store.set_project_member(p1, "carol", "member")
    d = ctx()
    assert d["shared"] is True and d["private_project_ids"] == [p2]
    # a whole-space member reads every project
    store.members_[ws]["dave"] = {"user_id": "dave", "role": "member", "project_scope": "all"}
    d = ctx()
    assert d["shared"] is True and d["private_project_ids"] == []

# ── SPEC 53.7: an invitation shares what comes after, or the full history ────

def test_invitation_history_default_is_after_only(world):
    c = _client(world)
    reg, store = world
    ws = c.post("/v1/spaces", json={"name": "Orto"}, headers=hx.H("alice")).json()["id"]
    r = c.post(f"/v1/spaces/{ws}/members", headers=hx.H("alice"), json={"user_id": "bob"})
    assert r.status_code == 201 and list(r.json()["history_from"]) == ["*"]
    r = c.post(f"/v1/spaces/{ws}/members", headers=hx.H("alice"), json={"user_id": "carol", "share_history": True})
    assert r.status_code == 201 and r.json()["history_from"] == {}
    assert "history_from" not in store.member(ws, "carol")["limits"]


def test_project_share_history_per_project_and_never_moved_later(world):
    c = _client(world)
    reg, store = world
    ws = c.post("/v1/spaces", json={"name": "Orto"}, headers=hx.H("alice")).json()["id"]
    p1, p2 = "pr_01JAAAAAAAAAAAAAAAAAAAAAA1", "pr_01JAAAAAAAAAAAAAAAAAAAAAA2"
    store.add_project(ws, p1, "a")
    store.add_project(ws, p2, "b")
    put = lambda pid, **b: c.put(f"/v1/spaces/{ws}/projects/{pid}/members/bob", headers=hx.H("alice"),
                                 json={"role": "member", "join": True, **b})
    assert put(p1).status_code == 200
    first = store.member(ws, "bob")["limits"]["history_from"]
    assert list(first) == [p1]
    assert put(p2, share_history=True).status_code == 200      # project 2: full history, project 1 untouched
    assert store.member(ws, "bob")["limits"]["history_from"] == first
    assert put(p1).status_code == 200                          # sharing again never moves the cutoff later
    assert store.member(ws, "bob")["limits"]["history_from"] == first
    assert put(p1, share_history=True).status_code == 200      # explicit full history lifts it
    assert "history_from" not in store.member(ws, "bob")["limits"]
