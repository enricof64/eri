# SPDX-License-Identifier: MPL-2.0
"""The per-person assistant name: PUT /v1/users/{id}/assistant-name (self or admin) and the admin PATCH. Invented names."""
import pytest

from conftest import CALLERS, FAKE_DB
from test_user_connectors import World

ALICE, BOB = CALLERS["oidc-alice"], CALLERS["oidc-bob"]     # alice is an administrator, bob a member


class Db(World):
    def __init__(self):
        super().__init__()
        self.names = {}
        self.erased = set()
        self.updates = []

    def handler(self, sql, params):
        s = " ".join(sql.split())
        if s.startswith("UPDATE brain_users SET assistant_name=%s WHERE user_id=%s"):
            self.names[params[1]] = params[0]
            self.updates.append(tuple(params))
            return []
        if s.startswith("SELECT user_id, assistant_name FROM brain_users"):
            return [("alice", "Nova"), ("bob", "<script>")]
        if s.startswith("SELECT 1 FROM brain_settings WHERE key = %s"):
            return [(1,)] if params[0] in self.erased else []
        if s.startswith("UPDATE brain_users SET") and "assistant_name=%s" in s:
            self.updates.append(tuple(params))
            return []
        return super().handler(sql, params)


@pytest.fixture
def db():
    d = Db()
    FAKE_DB.handler = d.handler
    yield d
    FAKE_DB.handler = None


def put(client, who, user, body):
    return client.put(f"/v1/users/{user}/assistant-name", headers=who, json=body)


def test_a_person_sets_and_clears_their_own_name(client, db):
    r = put(client, BOB, "bob", {"name": "  Nova  "})
    assert r.status_code == 200 and r.json() == {"user_id": "bob", "assistant_name": "Nova"}
    assert db.names["bob"] == "Nova"
    r = put(client, BOB, "bob", {"name": None})
    assert r.status_code == 200 and r.json()["assistant_name"] is None and db.names["bob"] is None


def test_an_administrator_may_set_anyones_name_a_member_only_their_own(client, db):
    assert put(client, ALICE, "bob", {"name": "Luna"}).status_code == 200
    assert put(client, BOB, "alice", {"name": "Luna"}).status_code == 403
    assert "alice" not in db.names


@pytest.mark.parametrize("bad,code", [
    ("<b>Nova</b>", "invalid_chars"), ("No\u202eva", "invalid_chars"), ("{name}", "invalid_chars"),
    ("x" * 25, "too_long"), ("123", "no_letter"), ("Root", "reserved"), ("System", "reserved"),
])
def test_an_invalid_name_is_a_422_with_a_stable_code(client, db, bad, code):
    r = put(client, BOB, "bob", {"name": bad})
    assert r.status_code == 422 and r.headers["X-Error-Code"] == f"assistant_name.{code}"
    assert not db.updates


def test_a_name_must_be_text(client, db):
    assert put(client, BOB, "bob", {"name": 7}).status_code == 422
    assert not db.updates


def test_an_empty_name_means_follow_the_instance(client, db):
    assert put(client, BOB, "bob", {"name": ""}).json()["assistant_name"] is None


def test_only_a_person_has_one(client, db):
    r = put(client, ALICE, "family", {"name": "Nova"})
    assert r.status_code == 422 and r.headers["X-Error-Code"] == "assistant_name.not_a_person"
    r = put(client, ALICE, "nobody-here", {"name": "Nova"})
    assert r.status_code in (403, 404)


def test_an_erased_person_cannot_get_one(client, db):
    db.erased.add("erased:bob")
    r = put(client, BOB, "bob", {"name": "Nova"})
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "user.erased"


def test_the_admin_patch_validates_with_the_same_rules(client, db):
    ok = client.patch("/v1/users/bob", headers=ALICE, json={"assistant_name": "Mary  Ann"})
    assert ok.status_code == 200
    assert any(u[0] == "Mary Ann" for u in db.updates)
    bad = client.patch("/v1/users/bob", headers=ALICE, json={"assistant_name": "<x>"})
    assert bad.status_code == 422 and bad.headers["X-Error-Code"] == "assistant_name.invalid_chars"
    clear = client.patch("/v1/users/bob", headers=ALICE, json={"assistant_name": ""})
    assert clear.status_code == 200 and any(u[0] is None for u in db.updates)


def test_the_registry_carries_the_name_and_cleans_what_it_reads(client, db):
    from brain_api import identity
    reg = identity.registry(force=True)
    assert reg["users"]["alice"]["assistant_name"] == "Nova"
    assert reg["users"]["bob"]["assistant_name"] is None          # a value written by hand is never served


def test_brain_assist_forwards_with_the_bare_service_token(client, db):
    """Production path of PUT /v1/me/assistant-name: brain-assist calls with the service credential alone."""
    svc = CALLERS["service-all"]
    assert put(client, svc, "bob", {"name": "Luna"}).status_code == 403            # the service token is no administrator
    r = client.put("/v1/internal/users/bob/assistant-name", headers=svc, json={"name": "Luna"})
    assert r.status_code == 200 and db.names["bob"] == "Luna"
    assert client.put("/v1/internal/users/bob/assistant-name", headers=svc, json={"name": None}).json()["assistant_name"] is None
    assert client.put("/v1/internal/users/bob/assistant-name", headers=svc, json={"name": "<x>"}).status_code == 422
    # a person's own credentials do not open the service route
    assert client.put("/v1/internal/users/bob/assistant-name", headers=BOB, json={"name": "Luna"}).status_code == 403
    assert client.put("/v1/internal/users/bob/assistant-name", headers=CALLERS["bob-token"], json={"name": "Luna"}).status_code == 403


def test_the_audit_records_who_but_never_the_name(client, db):
    audit = []
    base = db.handler

    def h(sql, params):
        if " ".join(sql.split()).startswith("INSERT INTO brain_admin_audit"):
            audit.append(params)
            return []
        return base(sql, params)
    FAKE_DB.handler = h
    assert put(client, ALICE, "bob", {"name": "Luna"}).status_code == 200      # an administrator for somebody else
    assert audit and "Luna" not in repr(audit)
    audit.clear()
    assert put(client, BOB, "bob", {"name": "Luna"}).status_code == 200        # one's own change is not audited
    assert audit == []


def test_users_stamp_moves_with_a_name_and_is_service_only(db):
    import hashlib
    rows = [("alice", "Alice", "Nova", True)]
    seen = []

    base = db.handler

    def h(sql, params):
        if " ".join(sql.split()).startswith("SELECT user_id, display_name, assistant_name, active FROM brain_users"):
            seen.append(1)
            return rows
        return base(sql, params)
    FAKE_DB.handler = h
    from brain_api import users
    a = users.users_stamp(act=None)["stamp"]
    rows[0] = ("alice", "Alice", "Luna", True)
    b = users.users_stamp(act=None)["stamp"]
    assert a != b and len(a) == 16 and len(seen) == 2
