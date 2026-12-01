# SPDX-License-Identifier: AGPL-3.0-only
"""Isolation matrix of the attachment routes (SPEC 313): own chat, a shared
account, a work space (personal reach, stranger, project-scoped member, a
private chat). Every case is asserted on the fetch route AND the link route.
Fictional people: alice, bob, carol, dave."""
import pytest

from conftest import bearer

from assist import attachment_files as af
from assist.history import service as svc

from test_spaces_stores import (H, _folder, _project_chat, world)  # noqa: F401

PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa7\x9a\xa0\xa0\x00\x00\x00\x00IEND\xaeB`\x82")


def seed(cid):
    """A stored attachment on a message of conversation `cid`; its id."""
    aid = af.new_id()
    assert af.put(aid, PNG)
    m = svc.store().add_message(cid, "user", "look", None)
    svc.store().add_attachments(m["id"], cid, [{"name": "p.png", "mime": "image/png", "size": len(PNG),
                                                "kind": "image", "att_id": aid, "stored": True,
                                                "width": 1, "height": 1, "thumb": True}], trusted=True)
    return aid


def codes(client, aid, headers):
    return (client.get(f"/v1/history/attachments/{aid}", headers=headers).status_code,
            client.post(f"/v1/history/attachments/{aid}/link", headers=headers).status_code)


@pytest.fixture(autouse=True)
def _dir(tmp_path, monkeypatch):
    monkeypatch.setenv("ATTACH_FILES_DIR", str(tmp_path / "att"))


# ── work spaces ─────────────────────────────────────────────────────────────

@pytest.mark.usefixtures("world")
def test_work_space_matrix(client, fake):
    f1, f2 = _folder(client), _folder(client, pid="pr_01JAAAAAAAAAAAAAAAAAAAAAA2", name="Beta")
    shared = seed(_project_chat(client, f1)["id"])
    other_project = seed(_project_chat(client, f2)["id"])
    private = seed(_project_chat(client, f1, visibility="private")["id"])
    alice, bob, carol, dave = (H("alice"), H("bob"), H("carol"), H("dave"))
    assert codes(client, shared, alice) == (200, 200)
    assert codes(client, shared, bob) == (200, 200)                  # a member of the space
    assert codes(client, shared, H("alice", False)) == (404, 404)    # personal reach of the author
    assert codes(client, shared, dave) == (404, 404)                 # a stranger
    assert codes(client, other_project, carol) == (404, 404)         # project-scoped: another project
    assert codes(client, shared, carol) == (200, 200)                # … her own project
    assert codes(client, private, alice) == (200, 200)               # the author
    assert codes(client, private, bob) == (404, 404)                 # another member's private chat


@pytest.mark.usefixtures("world")
def test_personal_chat_is_invisible_from_a_work_space_and_to_others(client, fake):
    from test_spaces_stores import _turn, _ok
    cid = _ok(_turn(client, fake, H("alice", False), "personal"))["conversation_id"]
    aid = seed(cid)
    assert codes(client, aid, H("alice", False)) == (200, 200)
    assert codes(client, aid, H("alice")) == (404, 404)              # a work space never opens a personal chat
    assert codes(client, aid, H("bob", False)) == (404, 404)


# ── shared account ──────────────────────────────────────────────────────────

def test_shared_account_matrix(client, fake):
    fake.users = [
        {"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True, "memberships": ["family"]},
        {"user_id": "bob", "display_name": "Bob", "kind": "human", "memberships": ["family"]},
        {"user_id": "carol", "display_name": "Carol", "kind": "human", "memberships": []},
        {"user_id": "family", "display_name": "Family", "kind": "shared", "memberships": []},
    ]
    fake.add_token("sbmcp_alice", "alice", ["alice", "family"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob", "family"], name="app-bob")
    fake.add_token("sbmcp_carol", "carol", ["carol", "family"], name="app-carol")   # lists family, is not a member
    fake.llm_reply("ok")
    cid = client.post("/v1/assist", json={"text": "groceries"}, headers=bearer("sbmcp_alice")).json()["conversation_id"]
    own = seed(cid)
    fam_cid = svc.store().create_conversation("family", "app")["id"]
    fam = seed(fam_cid)
    A, B, C = bearer("sbmcp_alice"), bearer("sbmcp_bob"), bearer("sbmcp_carol")
    assert codes(client, fam, A) == (200, 200) and codes(client, fam, B) == (200, 200)
    assert codes(client, fam, C) == (404, 404)                       # the registry decides, not the token
    assert codes(client, own, A) == (200, 200)
    assert codes(client, own, B) == (404, 404) and codes(client, own, C) == (404, 404)
