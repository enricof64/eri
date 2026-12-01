# SPDX-License-Identifier: AGPL-3.0-only
"""The project hub (SPEC §809): one resolver, counts as the caller, a stranger's folder is a plain 404. No network."""
import asyncio

import pytest

from assist import project_hub as H
from assist import project_spaces
from assist.auth import Principal
from assist.errors import ApiError
from assist.history import service as hsvc

PID = "pr_" + "0" * 25 + "1"
PID2 = "pr_" + "0" * 25 + "2"
PID3 = "pr_" + "0" * 25 + "3"


def P(u):
    return Principal(user_id=u, scopes=(u,), token_name="t", declared_scope=u)


def run(c):
    return asyncio.run(c)


@pytest.fixture
def env(fake, monkeypatch):
    async def space_of(uid, pid):
        return f"personal:{uid}" if (uid, pid) in {("alice", PID)} else None
    monkeypatch.setattr(project_spaces, "space_of", space_of)
    st = hsvc.store()
    st.execute("DELETE FROM conversations")
    st.execute("DELETE FROM projects")
    mine = st.create_project("alice", "Kitchen", brain_project_id=PID)
    loose = st.create_project("alice", "No project yet")
    theirs = st.create_project("bob", "Bob folder", brain_project_id=PID2)
    return {"mine": mine["id"], "loose": loose["id"], "theirs": theirs["id"]}


def test_resolve_each_door_maps_to_the_same_project(env):
    r = run(H.resolve(chat_folder=env["mine"], p=P("alice")))
    assert r == {"project_id": PID, "space_id": "personal:alice", "chat_folder_id": env["mine"]}
    assert run(H.resolve(project=PID, p=P("alice")))["chat_folder_id"] == env["mine"]


def test_a_strangers_folder_and_project_are_plain_404s(env):
    for kw in ({"chat_folder": env["theirs"]}, {"chat_folder": env["mine"]}, {"project": PID}, {"project": "nope"}):
        with pytest.raises(ApiError) as e:
            run(H.resolve(p=P("bob"), **kw))
        assert e.value.status_code == 404 and e.value.code == "project.not_found"
    with pytest.raises(ApiError) as e:
        run(H.resolve(chat_folder=env["loose"], p=P("alice")))                 # no first-class project yet: also 404
    assert e.value.status_code == 404


def test_exactly_one_selector(env):
    with pytest.raises(ApiError) as e:
        run(H.resolve(p=P("alice")))
    assert e.value.status_code == 422


def test_promote_is_explicit_idempotent_and_owner_only(env, monkeypatch):
    from assist import work_folders
    made = []

    async def create(person, pr):
        made.append(pr["name"])
        return PID3
    monkeypatch.setattr(work_folders, "_create_personal_project", create)
    async def space_of(uid, pid):
        return f"personal:{uid}" if (uid, pid) in {("alice", PID), ("alice", PID3)} else None
    monkeypatch.setattr(project_spaces, "space_of", space_of)
    out = run(H.promote(H.PromoteIn(chat_folder=env["loose"]), p=P("alice")))
    assert out["project_id"] == PID3 and made == ["No project yet"]
    assert hsvc.store().get_project(env["loose"])["brain_project_id"] == PID3
    run(H.promote(H.PromoteIn(chat_folder=env["loose"]), p=P("alice")))
    assert made == ["No project yet"]                                           # no second project, no second id
    with pytest.raises(ApiError) as e:
        run(H.promote(H.PromoteIn(chat_folder=env["theirs"]), p=P("alice")))
    assert e.value.status_code == 404


def test_rows_are_counted_as_the_caller_and_hide_a_disabled_kind(env, monkeypatch):
    from assist.tools import wiki as wtools

    async def call(method, path, user, **kw):
        assert user == "alice" and path == f"/projects/{PID}/summary"
        return 200, {"pages": 3}
    monkeypatch.setattr(wtools, "call", call)
    monkeypatch.setenv("WIKI_ENABLED", "1")
    out = run(H.rows(PID, p=P("alice")))
    assert out["rows"]["wiki"] == 3 and out["rows"]["chat"] == 0 and out["links"]["android"] == f"brain://project/{PID}"
    monkeypatch.delenv("WIKI_ENABLED")
    assert run(H.rows(PID, p=P("alice")))["rows"]["wiki"] is None                # kind off: no row, no hint
    with pytest.raises(ApiError):
        run(H.rows(PID, p=P("bob")))
