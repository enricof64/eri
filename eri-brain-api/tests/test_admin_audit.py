# SPDX-License-Identifier: MPL-2.0
"""Admin "manage this user": an administrator may open and change another
person's configuration; every such read/change is recorded, the person sees
it, nobody else does, and no value (let alone a secret) is ever stored."""
import json
from datetime import datetime, timezone

import pytest

from conftest import CALLERS, FAKE_DB, patch_server, set_server, srv
from test_user_connectors import GMAIL, URL, World


class AuditWorld(World):
    def __init__(self):
        super().__init__()
        self.audit = []

    def handler(self, sql, params):
        s = " ".join(sql.split())
        if s.startswith("INSERT INTO brain_admin_audit"):
            actor, via, target, action, detail = params
            self.audit.append({"id": len(self.audit) + 1, "at": datetime.now(timezone.utc),
                               "actor": actor, "via": via, "target": target, "action": action,
                               "detail": json.loads(detail)})
            return []
        if s.startswith("SELECT id, at, actor, via, target, action, detail FROM brain_admin_audit"):
            rows = list(reversed(self.audit))
            args = list(params[:-1])
            if "target=%s" in s:
                want = args.pop(0)
                rows = [r for r in rows if r["target"] == want]
            if "actor=%s" in s:
                want = args.pop(0)
                rows = [r for r in rows if r["actor"] == want]
            return [(r["id"], r["at"], r["actor"], r["via"], r["target"], r["action"], r["detail"])
                    for r in rows][:params[-1]]
        return super().handler(sql, params)


@pytest.fixture
def aw():
    w = AuditWorld()
    FAKE_DB.handler = w.handler
    set_server("_audit_ready", True)
    srv._audit_views.clear()
    yield w
    FAKE_DB.handler = None


ALICE, BOB = CALLERS["oidc-alice"], CALLERS["oidc-bob"]


def test_admin_configuring_a_member_is_recorded_without_values(client, aw):
    # a mailbox is its owner's to create, edit and test (SPEC 311.1): refused for an admin, nothing audited
    assert client.patch(URL.format(u="bob", i="personale"), headers=ALICE,
                        json={"config": GMAIL}).status_code == 403
    assert client.post(URL.format(u="bob", i="personale") + "/test", headers=ALICE).status_code == 403
    assert ("bob", "email:personale") not in aw.services
    assert client.patch("/v1/users/bob/services/mealie", headers=ALICE,
                        json={"config": {"token": "mealie-SECRET"}}).status_code == 200
    acts = [(r["actor"], r["target"], r["action"]) for r in aw.audit]
    assert ("alice", "bob", "instance.update") not in acts
    assert ("alice", "bob", "service.update") in acts
    dump = json.dumps([r["detail"] for r in aw.audit])
    assert GMAIL["password"] not in dump and "mealie-SECRET" not in dump
    assert "token" in dump                          # the key NAME is recorded


def test_own_changes_are_not_audited(client, aw):
    client.patch(URL.format(u="bob", i="personale"), headers=BOB, json={"config": GMAIL})
    client.get("/v1/users/bob/services", headers=BOB)
    assert aw.audit == []


def test_views_are_recorded_once_per_window(client, aw):
    for _ in range(3):
        assert client.get("/v1/users/bob/services", headers=ALICE).status_code == 200
    views = [r for r in aw.audit if r["action"] == "view"]
    assert len(views) == 1 and views[0]["detail"] == {"what": "services"}


def test_member_sees_what_the_admin_did_on_her_profile(client, aw):
    client.patch("/v1/users/bob/services/mealie", headers=ALICE, json={"config": {"token": "t-secret"}})
    r = client.get("/v1/users/bob/audit", headers=BOB)
    assert r.status_code == 200
    ev = r.json()["events"]
    assert ev and all(e["target"] == "bob" for e in ev) and ev[0]["actor"] == "alice"


def test_non_admin_cannot_read_others_or_global_audit(client, aw):
    assert client.get("/v1/users/alice/audit", headers=BOB).status_code == 403
    assert client.get("/v1/admin/audit", headers=BOB).status_code == 403
    assert client.get("/v1/admin/audit", headers=CALLERS["bob-token"]).status_code == 403


def test_non_admin_cannot_manage_someone_else(client, aw):
    """Server-side, not just UI: a member's attempts are refused (403) and
    nothing is written or audited as if it had happened."""
    assert client.get("/v1/users/alice/services", headers=BOB).status_code == 403
    assert client.patch("/v1/users/alice/services/mealie", headers=BOB,
                        json={"config": {"token": "x"}}).status_code == 403
    assert client.patch("/v1/users/alice", headers=BOB, json={"display_name": "x"}).status_code == 403
    assert aw.audit == [] and aw.services == {}


def test_admin_global_log_and_filters(client, aw):
    client.patch(URL.format(u="bob", i="a"), headers=BOB, json={"config": GMAIL})
    client.delete(URL.format(u="bob", i="a"), headers=ALICE)
    client.get("/v1/users/bob/services", headers=ALICE)
    r = client.get("/v1/admin/audit?target=bob", headers=ALICE)
    assert r.status_code == 200
    assert {e["action"] for e in r.json()["events"]} == {"instance.delete", "view"}
    assert client.get("/v1/users/bob/audit", headers=ALICE).status_code == 200


def test_profile_and_grants_changes_reach_both_sides(client, aw):
    assert client.patch("/v1/users/bob", headers=ALICE,
                        json={"display_name": "Bob C."}).status_code == 200
    up = [r for r in aw.audit if r["action"] == "user.update"]
    assert up and up[0]["detail"] == {"fields": ["display_name"]} and up[0]["target"] == "bob"
    assert client.post("/v1/users/helper/grants", headers=ALICE,
                       json={"object": "bob", "mode": "reader"}).status_code == 200
    targets = {r["target"] for r in aw.audit if r["action"] == "grant.add"}
    assert targets == {"helper", "bob"}


def test_audit_failure_never_breaks_the_change(client, aw, monkeypatch):
    def boom():
        raise RuntimeError("db down")
    patch_server(monkeypatch, "_ensure_audit_table", boom)
    client.patch(URL.format(u="bob", i="personale"), headers=BOB, json={"config": GMAIL})
    assert client.delete(URL.format(u="bob", i="personale"), headers=ALICE).status_code == 200
    assert ("bob", "email:personale") not in aw.services


def test_patch_active_false_revokes_access_like_delete(client, aw, monkeypatch):
    from brain_api import users
    revoked = []
    monkeypatch.setattr(users, "_revoke_access_of", lambda uid: revoked.append(uid))
    assert client.patch("/v1/users/bob", headers=ALICE, json={"active": False}).status_code == 200
    assert revoked == ["bob"]
    revoked.clear()
    assert client.patch("/v1/users/bob", headers=ALICE, json={"display_name": "B"}).status_code == 200
    assert revoked == []                       # only a deactivation revokes


def test_patch_cannot_deactivate_the_primary(client, aw, monkeypatch):
    from brain_api import users
    monkeypatch.setattr(users, "_revoke_access_of", lambda uid: None)
    primary = users.registry()["primary"]
    r = client.patch(f"/v1/users/{primary}", headers=ALICE, json={"active": False})
    assert r.status_code == 422 and r.headers.get("X-Error-Code") == "user.primary", r.text
