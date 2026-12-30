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
    def __init__(self):
        self.rows = {}      # (item, member) -> (role, by)
        self.auth = set()
        self.log = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.auth.add(req.headers.get("authorization"))
        path = req.url.path
        self.log.append((req.method, path))
        if path == "/v1/files/spaces":
            return httpx.Response(200, json={"spaces": [{"name": "docs", "scope": "w-owner01"}]})
        m = re.match(r"^/v1/files/docs/items/([^/]+)/members$", path)
        if m:
            if m[1].replace('-', '') != FOLDER.replace('-', ''):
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
    store.set_link(pid, {"kind": "files_ref", "ref": f"docs:{FOLDER}", "meta": {}})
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
    store.set_link(pid, {"kind": "files_ref", "ref": f"docs:{FOLDER}", "meta": {}})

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


# ── SPEC 1012: the project folder of a shared project (alice and carol stand for Nova and Luna) ─────────────────────────────────

PROJECTS_SPACE = "docs"


def test_setting_the_storage_link_grants_the_existing_members_and_removing_it_revokes(world, monkeypatch):
    monkeypatch.setenv("PROJECT_STORAGE_REFS", "1")
    """Luna was added BEFORE the folder existed: setting the files_ref link must grant her (no later member change needed)."""
    _, store, files, sid, pid = world
    reg = hx.base_registry()
    hook = pss.make_hook(lambda: store, env=ENV,
                         port_factory=lambda: pss.HttpGrantPort("http://files.test", "tok-invented", httpx.MockTransport(files)))
    c = hx.build_client(store, lambda: reg, members_changed=hook, storage_changed=hook,
                        env={"SPACES_ENABLED": "1", "PROJECT_STORAGE_REFS": "1"})
    c.put(f"/v1/spaces/{sid}/projects/{pid}/members/carol", headers=hx.H("alice"), json={"role": "guest_readonly", "join": True})
    files.rows.clear()
    store.remove_link(pid, "files_ref", f"docs:{FOLDER}", {})
    r = c.post(f"/v1/spaces/{sid}/projects/{pid}/links", headers=hx.H("alice"), json={"kind": "files_ref", "ref": f"docs:{FOLDER.replace('-', '')}"})
    assert r.status_code == 201, r.text
    assert files.rows[(FOLDER.replace("-", ""), "carol")] == ("read", granted_by(pid)), "read-only project role -> read grant"
    assert c.delete(f"/v1/spaces/{sid}/projects/{pid}/links", headers=hx.H("alice"),
                    params={"kind": "files_ref", "ref": f"docs:{FOLDER.replace('-', '')}"}).status_code == 200
    assert not [k for k in files.rows if files.rows[k][1] == granted_by(pid)], "unlinking revokes every grant the project wrote"


def test_sync_counts_estimate_then_apply_then_are_idempotent(world):
    c, store, files, sid, pid = world
    c.put(f"/v1/spaces/{sid}/projects/{pid}/members/carol", headers=hx.H("alice"), json={"role": "member", "join": True})
    files.rows.clear()
    mk = lambda: pss.HttpGrantPort("http://files.test", "tok-invented", httpx.MockTransport(files))  # noqa: E731
    dry = pss.sync_counts(store, sid, pid, "alice", dry_run=True, env=ENV, port_factory=mk)
    assert dry["eligible"] == 1 and dry["added"] == 2 and not files.rows, "dry run counts and writes nothing"
    done = pss.sync_counts(store, sid, pid, "alice", dry_run=False, env=ENV, port_factory=mk)
    assert done["added"] == 2 and files.rows[(FOLDER, "carol")][0] == "write"
    again = pss.sync_counts(store, sid, pid, "alice", dry_run=False, env=ENV, port_factory=mk)
    assert again["added"] == again["changed"] == again["removed"] == 0
    off = pss.sync_counts(store, sid, pid, "alice", dry_run=False, env={}, port_factory=mk)
    assert off["enabled"] is False and off["added"] == 0


def test_the_files_token_may_come_from_a_file(tmp_path):
    f = tmp_path / "tok"
    f.write_text("file-token-invented\n")
    base = {"PROJECT_STORAGE_REFS": "1", "PROJECT_STORAGE_FILES_URL": "http://files.test"}
    assert pss.enabled({**base, "PROJECT_STORAGE_FILES_TOKEN_FILE": str(f)})
    assert pss._files_token({**base, "PROJECT_STORAGE_FILES_TOKEN_FILE": str(f), "PROJECT_STORAGE_FILES_TOKEN": "v"}) == "file-token-invented"
    # an unreadable file is no token, and does not fall back to the variable
    gone = {**base, "PROJECT_STORAGE_FILES_TOKEN_FILE": str(tmp_path / "missing"), "PROJECT_STORAGE_FILES_TOKEN": "v"}
    assert pss._files_token(gone) == "" and not pss.enabled(gone)
