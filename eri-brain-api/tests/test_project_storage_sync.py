# SPDX-License-Identifier: MPL-2.0
"""SPEC 1001 P1/P2: a project member change re-derives the Files grants of the project's linked folders. The Files server is a
fake behind httpx.MockTransport that follows the contract of the real service routes; every name and id here is invented."""
from __future__ import annotations

import json
import re

import httpx
import pytest

import project_storage_sync as pss
import spaces_harness as hx
from brain_core.scopes.project_storage import granted_by

FOLDER = "11111111-2222-3333-4444-555555555555"
ENV = {"PROJECT_STORAGE_REFS": "1", "PROJECT_STORAGE_FILES_URL": "http://files.test", "PROJECT_STORAGE_FILES_TOKEN": "tok-invented"}


class FakeFiles:
    def __init__(self, owner="w-owner01"):
        self.owner = owner
        self.rows = {}      # (item, member) -> (role, by)
        self.auth = set()
        self.log = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.auth.add(req.headers.get("authorization"))
        path = req.url.path
        self.log.append((req.method, path))
        if path == "/v1/files/spaces":
            return httpx.Response(200, json={"spaces": [{"name": "docs", "scope": self.owner}]})
        m = re.match(r"^/v1/files/docs/items/([^/]+)/members$", path)
        if m:
            if m[1] != FOLDER:
                return httpx.Response(404)
            return httpx.Response(200, json={"members": [{"member": k[1], "role": v[0], "granted_by": v[1]}
                                                         for k, v in sorted(self.rows.items())]})
        m = re.match(r"^/v1/files/docs/items/([^/]+)/service-members/([^/]+)$", path)
        if m:
            key = (m[1], m[2])
            if req.method == "PUT":
                b = json.loads(req.content)
                if key in self.rows and self.rows[key][1] != b["granted_by"]:
                    return httpx.Response(409, json={"error": "held_by_other"})
                self.rows[key] = (b["role"], b["granted_by"])
                return httpx.Response(200, json={})
            by = req.url.params["granted_by"]
            if key not in self.rows:
                return httpx.Response(404)
            if self.rows[key][1] != by:
                return httpx.Response(409)
            del self.rows[key]
            return httpx.Response(204)
        if path == "/v1/files/docs/service-members":
            by = req.url.params["granted_by"]
            return httpx.Response(200, json={"grants": [{"item": k[0], "member": k[1], "role": v[0]}
                                                        for k, v in sorted(self.rows.items()) if v[1] == by]})
        return httpx.Response(404)


@pytest.fixture
def world():
    reg = hx.base_registry()
    store = hx.MemorySpaceStore(reg)
    for u in ("alice", "bob", "carol"):
        store.ensure_personal(u)
    files = FakeFiles()
    hook = pss.make_hook(lambda: store, env=ENV,
                         port_factory=lambda: pss.HttpGrantPort("http://files.test", "tok-invented", httpx.MockTransport(files)))
    c = hx.build_client(store, lambda: reg, members_changed=hook)
    sid = c.post("/v1/spaces", headers=hx.H("alice"), json={"name": "Lavoro"}).json()["id"]
    pid = "pr_01JAAAAAAAAAAAAAAAAAAAAAAA"
    store.add_project(sid, pid, "acme")
    files.owner = store.get_space(sid)["scope_id"]          # the Files space belongs to this work space
    store.set_link(pid, {"kind": "files_ref", "ref": f"docs:{FOLDER}", "meta": {"linked_by": "alice"}})
    return c, store, files, sid, pid


def test_project_member_change_writes_and_revokes_tagged_grants(world):
    c, store, files, sid, pid = world
    r = c.put(f"/v1/spaces/{sid}/projects/{pid}/members/carol", headers=hx.H("alice"), json={"role": "guest_readonly", "join": True})
    assert r.status_code == 200, r.text
    assert files.rows[(FOLDER, "carol")] == ("read", granted_by(pid))
    assert files.auth == {"Bearer tok-invented"}
    # the space owner is a whole-space member: the Files owner scope is `w-owner01`, alice has no row
    assert (FOLDER, "alice") in files.rows
    # promotion changes the role, removal revokes
    c.put(f"/v1/spaces/{sid}/projects/{pid}/members/carol", headers=hx.H("alice"), json={"role": "member", "join": True})
    assert files.rows[(FOLDER, "carol")][0] == "write"
    assert c.delete(f"/v1/spaces/{sid}/projects/{pid}/members/carol", headers=hx.H("alice")).status_code == 200
    assert (FOLDER, "carol") not in files.rows


def test_a_manual_grant_survives_a_member_change(world):
    c, store, files, sid, pid = world
    files.rows[(FOLDER, "carol")] = ("read", "alice")
    c.put(f"/v1/spaces/{sid}/projects/{pid}/members/carol", headers=hx.H("alice"), json={"role": "member", "join": True})
    assert files.rows[(FOLDER, "carol")] == ("read", "alice")
    c.delete(f"/v1/spaces/{sid}/projects/{pid}/members/carol", headers=hx.H("alice"))
    assert files.rows[(FOLDER, "carol")] == ("read", "alice")


def test_flag_off_or_no_storage_link_means_no_call_and_files_down_never_breaks_the_route(world):
    c, store, files, sid, pid = world
    off = pss.make_hook(lambda: store, env={**ENV, "PROJECT_STORAGE_REFS": ""}, port_factory=lambda: pytest.fail("called"))
    assert off(sid, pid) is None
    store.remove_link(pid, "files_ref", f"docs:{FOLDER}")
    assert pss.make_hook(lambda: store, env=ENV, port_factory=lambda: pytest.fail("called"))(sid, pid) == []
    store.set_link(pid, {"kind": "files_ref", "ref": f"docs:{FOLDER}", "meta": {"linked_by": "alice"}})

    def down(req):
        raise httpx.ConnectError("refused")
    hook = pss.make_hook(lambda: store, env=ENV,
                         port_factory=lambda: pss.HttpGrantPort("http://files.test", "t", httpx.MockTransport(down)))
    reps = hook(sid, pid)
    assert reps and reps[0].errors and reps[0].errors[0][1] == "files_unreachable"
    boom = pss.make_hook(lambda: store, env=ENV, port_factory=lambda: (_ for _ in ()).throw(RuntimeError("x")))
    assert boom(sid, pid) is None          # swallowed
    # and the route itself answers 200 with a hook that raises
    def raising(*a):
        raise RuntimeError("x")
    c2 = hx.build_client(store, lambda: store.reg, members_changed=raising)
    r = c2.put(f"/v1/spaces/{sid}/projects/{pid}/members/carol", headers=hx.H("alice"), json={"role": "member", "join": True})
    assert r.status_code == 200, r.text


def test_a_link_by_somebody_without_authority_over_the_files_space_gets_nothing(world):
    c, store, files, sid, pid = world
    # carol is a project guest with write; the Files space belongs to the work space, not to her
    c.put(f"/v1/spaces/{sid}/projects/{pid}/members/carol", headers=hx.H("alice"), json={"role": "member", "join": True})
    assert files.rows[(FOLDER, "carol")][1] == granted_by(pid)
    # carol links another folder of a space she does not own: refused at link time...
    ok = pss.make_link_check(lambda: store, env=ENV,
                             port_factory=lambda: pss.HttpGrantPort("http://files.test", "t", httpx.MockTransport(files)))
    assert ok("alice", sid, pid, f"docs:{FOLDER}") is True            # project admin, space owned by the project's work scope
    assert ok("carol", sid, pid, f"docs:{FOLDER}") is False          # a member is not an administrator
    assert ok("alice", sid, pid, "nowhere") is False                  # unknown space: nobody owns it
    files.owner = "somebody-else"
    assert ok("alice", sid, pid, f"docs:{FOLDER}") is False          # a space of another owner
    # ...and at reconcile time: the link recorded alice, who no longer has authority, so the rows are taken back
    hook = pss.make_hook(lambda: store, env=ENV,
                         port_factory=lambda: pss.HttpGrantPort("http://files.test", "t", httpx.MockTransport(files)))
    rep = hook(sid, pid)[0]
    assert rep.refused == [f"docs:{FOLDER}"] and not files.rows
    # a link written by carol directly in the table (not through the route) is not honoured either
    files.owner = store.get_space(sid)["scope_id"]
    store.remove_link(pid, "files_ref", f"docs:{FOLDER}")
    store.set_link(pid, {"kind": "files_ref", "ref": f"docs:{FOLDER}", "meta": {"linked_by": "carol"}})
    assert hook(sid, pid)[0].refused == [f"docs:{FOLDER}"] and not files.rows
