# SPDX-License-Identifier: AGPL-3.0-only
"""The space of a request comes from the project it names (SPEC §128): a chat
folder, a conversation, a Brain project, an ERI Code session on a project —
no `X-Brain-Space` needed; a header naming another space is a 409.
Fictional people only (alice, bob, dave)."""
import asyncio

import httpx
import pytest

from test_spaces_stores import H, MEMBERS, P1, PROJECTS, WS, _ok, _turn, world  # noqa: F401 (fixture)

from assist import project_spaces, spaces
from assist.errors import ApiError
from assist.history import service as history

WS2 = "ws_01JZZZZZZZZZZZZZZZZZZZZZZ0"


@pytest.fixture
def derive(fake, world):  # noqa: F811
    project_spaces.reset()

    def person_spaces(req):
        u = req.url.params.get("as_user")
        rows = [{"id": f"personal:{u}", "kind": "personal", "name": ""}]
        if u in MEMBERS and u not in world["gone"]:
            rows.append({"id": WS, "kind": "work", "name": "Lavoro", "status": "active"})
        return httpx.Response(200, json={"spaces": rows})

    fake.routes["GET mem0/v1/internal/spaces"] = person_spaces
    for u in ("alice", "bob", "carol", "dave"):
        fake.routes[f"GET mem0/v1/internal/spaces/personal:{u}/projects"] = \
            lambda req: httpx.Response(200, json={"projects": []})
    yield world
    project_spaces.reset()


def test_space_of_finds_the_project_and_caches(derive, fake):
    assert asyncio.run(project_spaces.space_of("alice", P1)) == WS
    assert asyncio.run(project_spaces.space_of("alice", "pr_nope")) is None
    assert asyncio.run(project_spaces.space_of("dave", P1)) is None      # not a member
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/projects"] = lambda req: httpx.Response(500)
    assert asyncio.run(project_spaces.space_of("alice", P1)) == WS       # cached
    project_spaces.reset()
    assert asyncio.run(project_spaces.space_of("alice", P1)) is None


def test_narrow_to(derive):
    from test_spaces_stores import _ws_principal
    from assist.auth import Principal
    me = Principal(user_id="alice", scopes=("alice",), token_name="app-alice", declared_scope="alice")
    wp = asyncio.run(spaces.narrow_to(me, WS))
    assert wp.space.id == WS
    assert asyncio.run(spaces.narrow_to(me, None)) is me
    assert asyncio.run(spaces.narrow_to(me, "personal:alice")) is me
    inws = _ws_principal()
    assert asyncio.run(spaces.narrow_to(inws, WS)) is inws
    for other in (WS2, "personal:alice"):
        with pytest.raises(ApiError) as e:
            asyncio.run(spaces.narrow_to(inws, other))
        assert e.value.status_code == 409 and e.value.code == "space.project_mismatch"
    with pytest.raises(ApiError) as e:
        dave = Principal(user_id="dave", scopes=("dave",), token_name="app-dave", declared_scope="dave")
        asyncio.run(spaces.narrow_to(dave, WS))
    assert e.value.status_code == 404


def test_chat_folder_and_chat_of_a_work_project_without_the_header(client, derive):
    folder = _ok(client.post("/v1/history/projects", headers=H("alice", space=False),
                             json={"name": "Acme", "brain_project_id": P1}))
    row = history.store().get_project(folder["id"])
    assert row["space_id"] == WS
    conv = _ok(client.post("/v1/history/conversations", headers=H("alice", space=False),
                           json={"title": "Piano", "project_id": folder["id"]}))
    assert history.store().get_conversation(conv["id"])["space_id"] == WS
    # bob, another member, sees it in the space; dave (not a member) cannot use the folder
    r = client.post("/v1/history/conversations", headers=H("dave", space=False),
                    json={"title": "x", "project_id": folder["id"]})
    assert r.status_code == 404


def test_a_turn_in_a_work_conversation_without_the_header(client, fake, derive):
    folder = _ok(client.post("/v1/history/projects", headers=H("alice"), json={"name": "Acme",
                                                                             "brain_project_id": P1}))
    conv = _ok(client.post("/v1/history/conversations", headers=H("alice"),
                           json={"title": "Piano", "project_id": folder["id"]}))
    r = _turn(client, fake, H("alice", space=False), text="hello there", conversation_id=conv["id"])
    assert r.status_code == 200, r.text
    msgs = history.store().all_messages(conv["id"])
    assert any(m["role"] == "user" and "hello there" in (m.get("content") or "") for m in msgs)
    # dave is not a member: the conversation is not his to continue
    r = _turn(client, fake, H("dave", space=False), conversation_id=conv["id"])
    assert r.status_code == 404


def test_a_header_naming_another_space_is_a_409(client, fake, derive):
    mine = "pr_01JPPPPPPPPPPPPPPPPPPPPPP1"
    fake.routes["GET mem0/v1/internal/spaces/personal:alice/projects"] = \
        lambda req: httpx.Response(200, json={"projects": [{"id": mine, "slug": "mine", "name": "Mine"}]})
    r = client.post("/v1/history/projects", headers=H("alice"), json={"name": "Mine", "brain_project_id": mine})
    assert r.status_code == 409 and "space.project_mismatch" in r.text
    # without the header the same folder is the person's own
    r = client.post("/v1/history/projects", headers=H("alice", space=False),
                    json={"name": "Mine", "brain_project_id": mine})
    assert r.status_code == 201, r.text


def test_code_session_on_a_work_project_without_the_header(client, derive, monkeypatch):
    from assist.code import routes
    from assist.code import service as code_svc
    seen = {}

    async def stop(p, req):
        seen["space"] = p.space.id if getattr(p, "space", None) else None
        raise ApiError(418, "test.stop", "stop")

    monkeypatch.setattr(routes, "_work_project", stop)
    monkeypatch.setattr(code_svc, "require_code", lambda p: None)
    r = client.post("/v1/code/sessions", headers=H("alice", space=False),
                    json={"mode": "worktree", "path": "acme", "project_id": P1})
    assert r.status_code == 418 and seen["space"] == WS
    r = client.post("/v1/code/sessions", headers=H("alice", space=False),
                    json={"mode": "worktree", "path": "acme", "project_id": "pr_01JAAAAAAAAAAAAAAAAAAAAAA9"})
    assert r.status_code == 404 and "code.project_not_found" in r.text
