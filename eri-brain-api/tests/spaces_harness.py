# SPDX-License-Identifier: MPL-2.0
"""Shared harness for the spaces API (SPEC §49): an in-memory store with the
same contract as ``spaces.PgSpaceStore``, a minimal app that mounts the real
router, and the scenarios.

The SAME scenarios run twice:

  * offline, in ``test_spaces_api.py``, against ``MemorySpaceStore``;
  * against real Postgres (a throwaway copy of the production schema with
    0006 applied) by ``pg_spaces_check.py``, through ``PgSpaceStore`` — that is
    what proves the SQL, which the in-memory double cannot.

Identities: the test app resolves the caller from ``X-Test-User`` (and the
registry's ``is_admin``); the real auth stack is exercised separately by the
server-level tests.
"""
from __future__ import annotations

import copy
import itertools
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from brain_core.auth.actor import Actor
from brain_core.scopes import ownership as own
from brain_core.scopes import spaces as sp

import projects as projects_api
import spaces as api


def U(kind="human", admin=False, primary=False, active=True, owner=None, name="",
      account_type="member"):
    return {"kind": kind, "is_admin": admin, "is_primary": primary, "active": active,
            "owner_id": owner, "display_name": name, "emails": [], "account_type": account_type}


def base_registry() -> Dict[str, Any]:
    """Shaped like today's reference install, plus a third person and a guest."""
    return {
        "primary": "alice",
        "users": {
            "alice": U(admin=True, primary=True, name="Alice"),
            "bob": U(name="Bob"),
            "carol": U(name="Carol"),
            "gus": U(name="Gus", account_type="guest"),
            "family": U("shared", name="Household"),
            "assistant": U("agent", owner="alice", name="Assistant"),
        },
        "groups": {"alice": ["family"], "bob": ["family"]},
        "grants": [("alice", "family", "member", "t"), ("bob", "family", "member", "t")],
    }


class MemorySpaceStore:
    """In-memory double of PgSpaceStore (same methods, same semantics)."""

    def __init__(self, registry: Dict[str, Any]):
        self.reg = registry
        self.spaces: Dict[str, Dict[str, Any]] = {}
        self.members_: Dict[str, Dict[str, Dict[str, Any]]] = {}
        self.projects: Dict[str, Dict[str, Any]] = {}            # pid -> {space_id, slug}
        self.pmembers: Dict[str, Dict[str, str]] = {}            # pid -> {uid: role}
        self.links_: Dict[str, Dict[Any, Dict[str, Any]]] = {}   # pid -> {(kind, ref): link}
        self.legacy: Dict[str, Dict[str, Any]] = {}              # old `projects` table
        self.audit_: List[Dict[str, Any]] = []
        self.settings: Dict[str, Any] = {}
        self.memories: Dict[str, int] = {}
        self._ids = itertools.count(1)

    # spaces
    def get_space(self, sid):
        s = self.spaces.get(sid)
        return copy.deepcopy(s) if s else None

    def work_spaces(self):
        return [copy.deepcopy(s) for s in self.spaces.values() if s["kind"] == "work"]

    def slug_taken(self, slug, except_id=""):
        return any(s["kind"] == "work" and s.get("slug") == slug and s["id"] != except_id
                   for s in self.spaces.values())

    def create_work_space(self, space, owner, agent_name):
        users = self.reg["users"]
        assert space["scope_id"] not in users
        users[space["scope_id"]] = U("work", name=space["name"])
        users[own.work_agent_scope(space["scope_id"])] = U("agent", owner=space["scope_id"],
                                                           name=agent_name)
        self.spaces[space["id"]] = {"kind": "work", "settings": {}, "status": "active",
                                    "created_by": owner, "created_at": "now",
                                    **{k: space.get(k) for k in ("id", "scope_id", "name", "slug",
                                                                  "color", "icon")},
                                    "instructions": space.get("instructions") or ""}
        self.members_[space["id"]] = {owner: {"user_id": owner, "role": "owner",
                                              "project_scope": "all", "limits": {},
                                              "invited_by": owner, "created_at": "now",
                                              "expires_at": None}}

    def update_space(self, sid, fields):
        self.spaces[sid].update(fields)
        if "name" in fields:
            self.reg["users"][self.spaces[sid]["scope_id"]]["display_name"] = fields["name"]

    def delete_space(self, sid, scope_id):
        self.members_.pop(sid, None)
        self.spaces.pop(sid, None)
        for u in (scope_id, own.work_agent_scope(scope_id)):
            if u in self.reg["users"]:
                self.reg["users"][u]["active"] = False

    def ensure_personal(self, uid):
        sid = sp.personal_space_id(uid)
        self.spaces.setdefault(sid, {"id": sid, "kind": "personal", "scope_id": uid,
                                     "name": "Personale", "slug": None, "color": None,
                                     "icon": None, "instructions": "", "settings": {},
                                     "status": "active", "created_by": "api", "created_at": None})
        self.members_.setdefault(sid, {uid: {"user_id": uid, "role": "owner",
                                             "project_scope": "all", "limits": {},
                                             "invited_by": "api", "created_at": None,
                                             "expires_at": None}})

    # members
    def _projects_of(self, sid, uid):
        return {pid: roles[uid] for pid, roles in self.pmembers.items()
                if uid in roles and self.projects.get(pid, {}).get("space_id") == sid}

    def members(self, sid):
        return [{**copy.deepcopy(m), "projects": self._projects_of(sid, m["user_id"])}
                for m in (self.members_.get(sid) or {}).values()]

    def member(self, sid, uid):
        m = (self.members_.get(sid) or {}).get(uid)
        return {**copy.deepcopy(m), "projects": self._projects_of(sid, uid)} if m else None

    def memberships_of(self, uid):
        out = []
        for sid, ms in self.members_.items():
            if uid in ms and sid in self.spaces:
                m = self.member(sid, uid)
                if m["project_scope"] != "selected":
                    m["projects"] = {}
                out.append((self.get_space(sid), m))
        out.sort(key=lambda x: (x[0]["kind"] != "personal", x[0]["id"]))
        return out

    def upsert_member(self, sid, uid, role, project_scope, invited_by, projects=None):
        cur = self.members_.setdefault(sid, {}).get(uid)
        row = {"user_id": uid, "role": role, "project_scope": project_scope,
               "limits": copy.deepcopy((cur or {}).get("limits") or {}),
               "invited_by": (cur or {}).get("invited_by") or invited_by,
               "created_at": (cur or {}).get("created_at") or "now", "expires_at": None}
        self.members_[sid][uid] = row
        if projects is not None:
            for pid in [p for p, pr in self.projects.items() if pr["space_id"] == sid]:
                self.pmembers.get(pid, {}).pop(uid, None)
            for pid, prole in projects.items():
                self.pmembers.setdefault(pid, {})[uid] = prole

    def set_member_limits(self, sid, uid, limits):
        self.members_[sid][uid]["limits"] = dict(limits)

    def remove_member(self, sid, uid):
        for pid in [p for p, pr in self.projects.items() if pr["space_id"] == sid]:
            self.pmembers.get(pid, {}).pop(uid, None)
        return (self.members_.get(sid) or {}).pop(uid, None) is not None

    # projects
    def project_ids(self, sid):
        return sorted(p for p, pr in self.projects.items() if pr["space_id"] == sid)

    def project_members(self, pid):
        return dict(sorted(self.pmembers.get(pid, {}).items()))

    def set_project_member(self, pid, uid, role):
        self.pmembers.setdefault(pid, {})[uid] = role

    def remove_project_member(self, pid, uid):
        return self.pmembers.get(pid, {}).pop(uid, None) is not None

    def add_project(self, sid, pid, slug):           # test helper
        self.projects[pid] = {"id": pid, "space_id": sid, "slug": slug, "key": None,
                              "name": slug.title(), "description": None, "instructions": "",
                              "status": "active", "legacy_slug": None, "created_by": "test",
                              "created_at": "now", "updated_at": "now"}

    # projects (same contract as PgSpaceStore, SPEC §51); `legacy` = the old
    # `projects` table, keyed by slug
    def list_projects(self, sid):
        return [copy.deepcopy(p) for p in sorted(self.projects.values(), key=lambda p: p["slug"])
                if p["space_id"] == sid]

    def get_project(self, sid, pid):
        p = self.projects.get(pid)
        return copy.deepcopy(p) if p and p["space_id"] == sid else None

    def project_by_legacy_slug(self, sid, slug):
        for p in self.projects.values():
            if p["space_id"] == sid and p.get("legacy_slug") == slug:
                return copy.deepcopy(p)
        return None

    def project_slug_taken(self, sid, slug, except_id=""):
        return any(p["space_id"] == sid and p["slug"] == slug and p["id"] != except_id
                   for p in self.projects.values())

    def project_key_taken(self, sid, key, except_id=""):
        return any(p["space_id"] == sid and p.get("key") == key and p["id"] != except_id
                   for p in self.projects.values())

    def links(self, pid):
        return [dict(lk) for lk in sorted(self.links_.get(pid, {}).values(),
                                          key=lambda x: (x["kind"], x["ref"]))]

    def _legacy_update(self, legacy):
        if legacy and legacy["slug"] in self.legacy:
            self.legacy[legacy["slug"]].update({k: v for k, v in legacy.items() if k != "slug"})

    def create_project(self, row, links, legacy=None):
        if legacy is not None:
            assert legacy["slug"] not in self.legacy
            self.legacy[legacy["slug"]] = dict(legacy)
        self.projects[row["id"]] = {**row, "created_at": "now", "updated_at": "now"}
        for lk in links:
            self.links_.setdefault(row["id"], {}).setdefault((lk["kind"], lk["ref"]), dict(lk))

    def update_project(self, pid, fields, legacy=None):
        self.projects[pid].update(fields)
        self._legacy_update(legacy)

    def delete_project(self, pid, legacy_slug=None):
        self.projects.pop(pid, None)
        self.links_.pop(pid, None)
        self.pmembers.pop(pid, None)
        if legacy_slug:
            self.legacy.pop(legacy_slug, None)

    def set_link(self, pid, link, legacy=None):
        self.links_.setdefault(pid, {})[(link["kind"], link["ref"])] = dict(link)
        self._legacy_update(legacy)

    def remove_link(self, pid, kind, ref, legacy=None):
        gone = self.links_.get(pid, {}).pop((kind, ref), None) is not None
        if gone:
            self._legacy_update(legacy)
        return gone

    def legacy_row(self, slug):
        r = self.legacy.get(slug)
        return dict(r) if r else None

    # audit / settings
    def audit(self, sid, actor, via, action, target="", detail=None):
        self.audit_.append({"id": next(self._ids), "space_id": sid, "at": "now", "actor": actor,
                            "via": via, "action": action, "target": target or None,
                            "detail": dict(detail or {})})

    def audit_rows(self, sid, limit=200):
        rows = [dict(r) for r in reversed(self.audit_) if r["space_id"] == sid][:limit]
        for r in rows:
            r.pop("space_id", None)
        return rows

    def get_setting(self, key):
        return copy.deepcopy(self.settings.get(key))

    def set_setting(self, key, value):
        self.settings[key] = dict(value)

    def memory_count(self, scope):
        return self.memories.get(scope, 0)

    def snapshot(self):
        members = {}
        for sid, ms in self.members_.items():
            for uid in ms:
                m = self.member(sid, uid)
                members.setdefault(sid, {})[uid] = {
                    "role": m["role"], "project_scope": m["project_scope"],
                    "expires_at": None, "projects": m["projects"]}
        return {"spaces": {sid: {"id": sid, "kind": s["kind"], "scope_id": s["scope_id"],
                                 "name": s["name"], "status": s["status"]}
                           for sid, s in self.spaces.items()},
                "space_members": members,
                "projects": {pid: {"space_id": p["space_id"], "slug": p["slug"]}
                             for pid, p in self.projects.items()}}


# ── A minimal app with the real router ───────────────────────────────────────

def build_client(store, get_registry: Callable[[], Mapping[str, Any]],
                 env: Optional[Dict[str, str]] = None,
                 memories: Optional[Dict[str, List[Dict[str, Any]]]] = None,
                 refresh: Callable[[], None] = lambda: None,
                 require_service=None, members_changed=None,
                 storage_changed=None) -> TestClient:
    env = {"SPACES_ENABLED": "1"} if env is None else env

    def any_actor(request: Request) -> Actor:
        uid = (request.headers.get("X-Test-User") or "").strip().lower()
        d = (get_registry().get("users") or {}).get(uid)
        if not d or not d.get("active"):
            raise HTTPException(401, "unknown test user")
        return Actor(user_id=uid, is_admin=bool(d.get("is_admin")), via="oidc", scopes=[uid])

    def admin_only(request: Request) -> Actor:
        act = any_actor(request)
        if not act.is_admin:
            raise HTTPException(403, "administrator privileges required")
        return act

    app = FastAPI()
    spaces_router = api.make_router(
        get_store=lambda: store, any_actor=any_actor, admin_only=admin_only,
        get_registry=get_registry, refresh=refresh,
        list_memories=lambda scope, limit: list((memories or {}).get(scope, []))[:limit],
        env=env, require_service=require_service, members_changed=members_changed)
    app.include_router(spaces_router)
    app.include_router(projects_api.make_router(
        get_store=lambda: store, any_actor=any_actor, get_registry=get_registry,
        spaces_router=spaces_router, refresh=refresh, storage_changed=storage_changed))
    return TestClient(app, raise_server_exceptions=True)


def H(uid: str) -> Dict[str, str]:
    return {"X-Test-User": uid}


# ── Scenarios (each returns nothing; asserts inside) ─────────────────────────

def scenario_create_and_isolation(c: TestClient, store, add_project: Callable[[str, str, str], None],
                                  reg: Callable[[], Mapping[str, Any]]) -> Dict[str, Any]:
    """Create «Lavoro»; another person who is not a member gets 404 everywhere;
    the work rows never become a person's scope."""
    r = c.post("/v1/spaces", json={}, headers=H("bob"))
    assert r.status_code == 201, r.text
    ws = r.json()
    assert ws["name"] == sp.DEFAULT_WORK_SPACE_NAME and ws["role"] == "owner"
    assert ws["kind"] == "work" and sp.is_work_space_id(ws["id"])
    s = store.get_space(ws["id"])
    assert sp.is_work_scope_id(s["scope_id"])
    users = reg()["users"]
    assert users[s["scope_id"]]["kind"] == "work"
    agents = own.work_agent_scope(s["scope_id"])
    assert users[agents]["kind"] == "agent" and users[agents]["owner_id"] == s["scope_id"]
    assert own.is_space_scope(reg(), s["scope_id"]) and own.is_space_scope(reg(), agents)

    # bob sees it; carol (not a member) gets 404 on every URL of it
    ids = [x["id"] for x in c.get("/v1/spaces", headers=H("bob")).json()["spaces"]]
    assert ids == [sp.personal_space_id("bob"), ws["id"]]
    assert [x["id"] for x in c.get("/v1/spaces", headers=H("carol")).json()["spaces"]] == \
        [sp.personal_space_id("carol")]
    for method, url, body in (
            ("get", f"/v1/spaces/{ws['id']}", None),
            ("patch", f"/v1/spaces/{ws['id']}", {"name": "X"}),
            ("delete", f"/v1/spaces/{ws['id']}", None),
            ("get", f"/v1/spaces/{ws['id']}/members", None),
            ("post", f"/v1/spaces/{ws['id']}/members", {"user_id": "carol"}),
            ("get", f"/v1/spaces/{ws['id']}/audit", None),
            ("get", "/v1/spaces/ws_01JZZZZZZZZZZZZZZZZZZZZZZZ", None)):
        kw = {"json": body} if body is not None else {}
        rr = getattr(c, method)(url, headers=H("carol"), **kw)
        assert rr.status_code == 404, (method, url, rr.status_code)
        assert rr.headers.get("X-Error-Code") == "space.not_found"
    # someone else's personal space is 404 too, for an admin as well
    assert c.get(f"/v1/spaces/{sp.personal_space_id('bob')}", headers=H("alice")).status_code == 404
    # a guest account cannot create work spaces (Phase 4 limits)
    assert c.post("/v1/spaces", json={"name": "G"}, headers=H("gus")).status_code == 403
    # slug clash is reported only for an explicit slug
    assert c.post("/v1/spaces", json={"name": "Lavoro", "slug": "lavoro"},
                  headers=H("carol")).status_code == 409
    return ws


def scenario_members_and_projects(c: TestClient, store, add_project, ws: Mapping[str, Any]) -> None:
    sid = ws["id"]
    for pid, slug in (("pr_01JAAAAAAAAAAAAAAAAAAAAAAA", "acme"),
                      ("pr_01JBBBBBBBBBBBBBBBBBBBBBBB", "beta"),
                      ("pr_01JCCCCCCCCCCCCCCCCCCCCCCC", "gamma")):
        add_project(sid, pid, slug)
    pa, pb, pc = sorted(store.project_ids(sid))

    # carol invited to two projects only
    r = c.post(f"/v1/spaces/{sid}/members", headers=H("bob"),
               json={"user_id": "carol", "role": "member", "project_scope": "selected",
                     "projects": [pa, pb]})
    assert r.status_code == 201, r.text
    assert sorted(r.json()["projects"]) == [pa, pb]
    me = c.get(f"/v1/spaces/{sid}", headers=H("carol")).json()
    assert me["project_scope"] == "selected" and me["projects"] == [pa, pb]
    assert "instructions" not in me                       # no space settings for her
    assert c.get(f"/v1/spaces/{sid}/projects/{pa}/members", headers=H("carol")).status_code == 200
    third = c.get(f"/v1/spaces/{sid}/projects/{pc}/members", headers=H("carol"))
    assert third.status_code == 404 and third.headers["X-Error-Code"] == "project.not_found"
    # she cannot administer
    assert c.post(f"/v1/spaces/{sid}/members", headers=H("carol"),
                  json={"user_id": "alice"}).status_code == 403
    assert c.patch(f"/v1/spaces/{sid}", headers=H("carol"), json={"name": "Mine"}).status_code == 403
    # she sees the whole-space owner and herself
    names = {m["user_id"] for m in c.get(f"/v1/spaces/{sid}/members", headers=H("carol")).json()["members"]}
    assert names == {"bob", "carol"}

    # validation
    bad = [({"user_id": "family"}, "space.member_not_person"),
           ({"user_id": "gus"}, "space.guest_phase4"),
           ({"user_id": "alice", "role": "guest"}, "space.role_unavailable"),
           ({"user_id": "alice", "project_scope": "selected", "projects": ["pr_nope"]},
            "space.unknown_project"),
           ({"user_id": "alice", "projects": [pa]}, "space.projects_need_selected")]
    for body, code in bad:
        rr = c.post(f"/v1/spaces/{sid}/members", headers=H("bob"), json=body)
        assert rr.status_code == 422 and rr.headers["X-Error-Code"] == code, (body, rr.text)
    assert c.post(f"/v1/spaces/{sid}/members", headers=H("bob"),
                  json={"user_id": "carol"}).status_code == 409

    # project roles: read-only in beta
    r = c.put(f"/v1/spaces/{sid}/projects/{pb}/members/carol", headers=H("bob"),
              json={"role": "guest_readonly"})
    assert r.status_code == 200, r.text
    assert store.member(sid, "carol")["projects"] == {pa: "member", pb: "guest_readonly"}
    rows = c.get(f"/v1/spaces/{sid}/projects/{pb}/members", headers=H("bob")).json()["members"]
    assert {(m["user_id"], m["project_role"]) for m in rows} == {("bob", None),
                                                                  ("carol", "guest_readonly")}
    assert c.delete(f"/v1/spaces/{sid}/projects/{pb}/members/carol",
                    headers=H("bob")).status_code == 200
    assert c.get(f"/v1/spaces/{sid}/projects/{pb}/members", headers=H("carol")).status_code == 404

    # widening to the whole space drops the per-project rows
    r = c.patch(f"/v1/spaces/{sid}/members/carol", headers=H("bob"), json={"project_scope": "all"})
    assert r.status_code == 200 and store.member(sid, "carol")["projects"] == {}
    assert c.get(f"/v1/spaces/{sid}/projects/{pc}/members", headers=H("carol")).status_code == 200

    # roles: an admin cannot touch owners; the last owner stays
    assert c.patch(f"/v1/spaces/{sid}/members/carol", headers=H("bob"),
                   json={"role": "admin"}).status_code == 200
    assert c.patch(f"/v1/spaces/{sid}/members/bob", headers=H("carol"),
                   json={"role": "member"}).status_code == 403
    assert c.post(f"/v1/spaces/{sid}/members", headers=H("carol"),
                  json={"user_id": "alice", "role": "owner"}).status_code == 403
    last = c.patch(f"/v1/spaces/{sid}/members/bob", headers=H("bob"), json={"role": "member"})
    assert last.status_code == 422 and last.headers["X-Error-Code"] == "space.last_owner"
    assert c.delete(f"/v1/spaces/{sid}/members/bob", headers=H("bob")).status_code == 422
    # carol leaves on her own
    assert c.delete(f"/v1/spaces/{sid}/members/carol", headers=H("carol")).status_code == 200
    assert c.get(f"/v1/spaces/{sid}", headers=H("carol")).status_code == 404
    # a space with projects cannot be deleted
    assert c.delete(f"/v1/spaces/{sid}", headers=H("bob")).status_code == 409

    actions = [e["action"] for e in c.get(f"/v1/spaces/{sid}/audit", headers=H("bob")).json()["events"]]
    for a in ("space.create", "member.add", "project_member.set", "project_member.remove",
              "member.update", "member.leave"):
        assert a in actions, a


def scenario_admin_read(c: TestClient, store, ws: Mapping[str, Any]) -> None:
    """The server administrator: metadata always; content only with
    admin_read_all on, read-only, audited once per 10 minutes."""
    sid = ws["id"]
    assert c.patch("/v1/admin/settings/spaces", headers=H("alice"),
                   json={"admin_read_all": False}).status_code == 200
    assert c.get("/v1/admin/settings/spaces", headers=H("alice")).json()["admin_read_all"] is False
    meta = c.get(f"/v1/admin/spaces/{sid}", headers=H("alice"))
    assert meta.status_code == 200 and meta.json()["owners"] == ["bob"]
    assert meta.json()["access"]["read"] is False
    assert [s["id"] for s in c.get("/v1/admin/spaces", headers=H("alice")).json()["spaces"]] == [sid]
    off = c.get(f"/v1/admin/spaces/{sid}/memories", headers=H("alice"))
    assert off.status_code == 404
    # the admin still cannot use the member routes
    assert c.get(f"/v1/spaces/{sid}", headers=H("alice")).status_code == 404
    # members see the setting
    assert c.get(f"/v1/spaces/{sid}", headers=H("bob")).json()["admin_read_all"] is False

    assert c.patch("/v1/admin/settings/spaces", headers=H("alice"),
                   json={"admin_read_all": True}).status_code == 200
    on = c.get(f"/v1/admin/spaces/{sid}/memories", headers=H("alice"))
    assert on.status_code == 200 and on.json()["read_only"] is True
    c.get(f"/v1/admin/spaces/{sid}/memories", headers=H("alice"))      # throttled
    ev = c.get(f"/v1/spaces/{sid}/audit", headers=H("bob")).json()["events"]
    reads = [e for e in ev if e["action"] == "admin.read"]
    assert len(reads) == 1 and reads[0]["actor"] == "alice"
    assert [e["detail"]["after"] for e in ev if e["action"] == "settings.admin_read_all"] == [True, False]
    # non-admins: 403 on admin routes
    for url in ("/v1/admin/spaces", f"/v1/admin/spaces/{sid}", "/v1/admin/settings/spaces"):
        assert c.get(url, headers=H("bob")).status_code == 403
    # an admin may add themselves — as a plain member, audited
    r = c.post(f"/v1/spaces/{sid}/members", headers=H("alice"), json={"user_id": "alice"})
    assert r.status_code == 201
    assert c.post(f"/v1/spaces/{sid}/members", headers=H("alice"),
                  json={"user_id": "carol"}).status_code == 403   # now a member: needs members.write
    ev = c.get(f"/v1/spaces/{sid}/audit", headers=H("bob")).json()["events"]
    assert any(e["action"] == "member.add.admin_self" for e in ev)
    # a member sees admin reads, not other members' actions
    mine = c.get(f"/v1/spaces/{sid}/audit", headers=H("alice")).json()["events"]
    assert {e["action"] for e in mine} <= {"admin.read", "settings.admin_read_all",
                                           "member.add.admin_self"}


def scenario_delete(c: TestClient, store, reg) -> None:
    r = c.post("/v1/spaces", json={"name": "Cliente X", "color": "#AA3300", "icon": "briefcase"},
               headers=H("carol"))
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    assert r.json()["color"] == "#aa3300"
    scope = store.get_space(sid)["scope_id"]
    assert c.patch(f"/v1/spaces/{sid}", headers=H("carol"), json={"color": "red"}).status_code == 422
    assert c.patch(f"/v1/spaces/{sid}", headers=H("carol"),
                   json={"name": "Cliente Y"}).json()["name"] == "Cliente Y"
    assert reg()["users"][scope]["display_name"] == "Cliente Y"
    assert c.delete(f"/v1/spaces/{sid}", headers=H("carol")).status_code == 200
    assert c.get(f"/v1/spaces/{sid}", headers=H("carol")).status_code == 404
    assert reg()["users"][scope]["active"] is False          # data kept, scope off


def stamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def scenario_projects(c: TestClient, store, legacy_row: Callable[[str], Optional[Mapping[str, Any]]]
                      ) -> None:
    """First-class projects (SPEC §51): personal (with the legacy dual write
    for the primary user), work space, links, uniqueness, selected members."""
    # alice is the primary user: her personal projects mirror the legacy registry
    r = c.post("/v1/spaces/personal:alice/projects", headers=H("alice"),
               json={"name": "Garden Planner", "description": "d"})
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["slug"] == "garden-planner" and p["legacy_slug"] == "garden-planner"
    assert [lk["kind"] for lk in p["links"]] == ["journal_slug"] and p["has_repo"] is False
    assert legacy_row("garden-planner")["name"] == "Garden Planner"
    base = f"/v1/spaces/personal:alice/projects/{p['id']}"
    r = c.post(base + "/links", headers=H("alice"),
               json={"kind": "repo", "ref": "https://github.com/octo/garden", "meta": {"provider": "github"}})
    assert r.status_code == 201 and legacy_row("garden-planner")["github_url"] == "https://github.com/octo/garden"
    r = c.post(base + "/links", headers=H("alice"),
               json={"kind": "repo", "ref": "https://forge.example/octo/garden", "meta": {"provider": "forgejo"}})
    assert legacy_row("garden-planner")["forgejo_url"] == "https://forge.example/octo/garden"
    assert c.get(base, headers=H("alice")).json()["has_repo"] is True
    for bad in ({"kind": "repo", "ref": "https://user:tok@github.com/x/y"},
                {"kind": "nope", "ref": "x"},
                {"kind": "siyuan_doc", "ref": "x", "role": "primary"},
                {"kind": "repo", "ref": "https://forge.example/a", "mirror_of": "x"},
                {"kind": "repo", "ref": "https://forge.example/a", "meta": {"api_token": "x"}}):
        rr = c.post(base + "/links", headers=H("alice"), json=bad)
        assert rr.status_code == 422 and rr.headers["X-Error-Code"] == "project.bad_link", bad
    r = c.request("DELETE", base + "/links", headers=H("alice"),
                  params={"kind": "repo", "ref": "https://github.com/octo/garden"})
    assert r.status_code == 200 and legacy_row("garden-planner")["github_url"] is None
    assert c.request("DELETE", base + "/links", headers=H("alice"),
                     params={"kind": "repo", "ref": "https://nope.example"}).status_code == 404
    r = c.patch(base, headers=H("alice"), json={"name": "Garden", "status": "paused"})
    assert r.status_code == 200 and legacy_row("garden-planner")["name"] == "Garden"
    assert legacy_row("garden-planner")["status"] == "paused"
    rr = c.patch(base, headers=H("alice"), json={"slug": "other"})
    assert rr.status_code == 422 and rr.headers["X-Error-Code"] == "project.slug_locked"
    assert c.post("/v1/spaces/personal:alice/projects", headers=H("alice"),
                  json={"name": "Garden Planner"}).status_code == 409
    # someone else's personal space: 404; bob's own: no legacy mirror (not primary)
    assert c.get("/v1/spaces/personal:alice/projects", headers=H("bob")).status_code == 404
    rb = c.post("/v1/spaces/personal:bob/projects", headers=H("bob"), json={"name": "Bob's notes"})
    assert rb.status_code == 201 and rb.json()["legacy_slug"] is None
    assert legacy_row("bob-s-notes") is None
    # delete removes the legacy row too
    assert c.delete(base, headers=H("alice")).status_code == 200
    assert legacy_row("garden-planner") is None

    # a work space: projects without any attachment are valid
    ws = c.post("/v1/spaces", json={"name": "Clienti"}, headers=H("bob")).json()
    sid = ws["id"]
    ids = {}
    for name, key in (("Acme Care", "ACME"), ("Beta Shop", "BETA"), ("Gamma", None)):
        body = {"name": name, **({"key": key} if key else {})}
        r = c.post(f"/v1/spaces/{sid}/projects", headers=H("bob"), json=body)
        assert r.status_code == 201, r.text
        assert r.json()["links"] == [] and r.json()["legacy_slug"] is None
        ids[name] = r.json()["id"]
    assert c.post(f"/v1/spaces/{sid}/projects", headers=H("bob"),
                  json={"name": "Other", "key": "ACME"}).status_code == 409
    assert c.post(f"/v1/spaces/{sid}/projects", headers=H("bob"),
                  json={"name": "x", "slug": "Bad Slug"}).status_code == 422
    assert c.post(f"/v1/spaces/{sid}/projects", headers=H("bob"),
                  json={"name": "x", "key": "1-bad"}).status_code == 422
    # carol, invited to Acme only
    r = c.post(f"/v1/spaces/{sid}/members", headers=H("bob"),
               json={"user_id": "carol", "project_scope": "selected", "projects": [ids["Acme Care"]]})
    assert r.status_code == 201, r.text
    listed = [p["slug"] for p in c.get(f"/v1/spaces/{sid}/projects", headers=H("carol")).json()["projects"]]
    assert listed == ["acme-care"]
    assert c.get(f"/v1/spaces/{sid}/projects/{ids['Beta Shop']}", headers=H("carol")).status_code == 404
    assert c.patch(f"/v1/spaces/{sid}/projects/{ids['Acme Care']}", headers=H("carol"),
                   json={"description": "x"}).status_code == 200
    assert c.post(f"/v1/spaces/{sid}/projects", headers=H("carol"), json={"name": "Mine"}).status_code == 403
    assert c.delete(f"/v1/spaces/{sid}/projects/{ids['Acme Care']}", headers=H("carol")).status_code == 403
    assert c.get(f"/v1/spaces/{sid}/projects/{ids['Acme Care']}/links", headers=H("carol")).status_code == 200
    # a non-member: 404 everywhere
    assert c.get(f"/v1/spaces/{sid}/projects", headers=H("alice")).status_code == 404
    assert c.get(f"/v1/spaces/{sid}/projects/{ids['Gamma']}", headers=H("alice")).status_code == 404
    # cleanup so the space can go
    for pid in ids.values():
        assert c.delete(f"/v1/spaces/{sid}/projects/{pid}", headers=H("bob")).status_code == 200
    assert c.delete(f"/v1/spaces/{sid}", headers=H("bob")).status_code == 200
