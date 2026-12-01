# SPDX-License-Identifier: AGPL-3.0-only
"""Folders linked to ONE conversation (SPEC §21.11).

Same validation, permissions and limits as a project's folders; in a turn the
project's folders and the conversation's own are merged, and `project_files`,
scoped retrieval, the files API and «save answer» work the same.

Fictional users (`alice`, `bob`, shared `team`), a fake WebDAV, a fake RAG and
a temporary directory; no network.
"""
import pytest

from conftest import bearer
from test_project_folders import A, B, FOLDER, _hit, project, turn
from test_project_folders import env as _base_env  # noqa: F401  (fixture, by this name)
from test_project_folders_rag_local import tree as _base_tree  # noqa: F401  (fixture, by this name)

from assist import project_folders as pf

BUDGET = "/Personal"


@pytest.fixture
def env(request):
    return request.getfixturevalue("_base_env")


@pytest.fixture
def tree(request):
    return request.getfixturevalue("_base_tree")


def new_chat(client, h=A, **body):
    r = client.post("/v1/history/conversations", json=body, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def link(client, cid, folders, h=A):
    return client.patch(f"/v1/history/conversations/{cid}", json={"knowledge_folders": folders},
                        headers=h)


# ── the field ───────────────────────────────────────────────────────────────

def test_conversation_stores_and_clears_folders(client, env):
    c = new_chat(client)
    assert c["knowledge_folders"] == []
    r = link(client, c["id"], ["Work//Client Città/"])
    assert r.status_code == 200, r.text
    assert r.json()["knowledge_folders"] == [{"provider": "nextcloud", "path": FOLDER}]
    got = client.get(f"/v1/history/conversations/{c['id']}", headers=A).json()["conversation"]
    assert got["knowledge_folders"][0]["path"] == FOLDER
    # listed with its folders too
    rows = client.get("/v1/history/conversations", headers=A).json()["results"]
    assert next(x for x in rows if x["id"] == c["id"])["knowledge_folders"]
    r = link(client, c["id"], [])
    assert r.status_code == 200 and r.json()["knowledge_folders"] == []
    # created with folders in one call (a new chat linked before its first message)
    c2 = new_chat(client, knowledge_folders=[{"provider": "nextcloud", "path": FOLDER}])
    assert c2["knowledge_folders"] == [{"provider": "nextcloud", "path": FOLDER}]


def test_same_validation_and_limits_as_projects(client, env):
    c = new_chat(client)
    for bad in ([{"path": "/a/../b"}], [{"provider": "dropbox", "path": "/a"}],
                [{"path": f"/{i}"} for i in range(6)]):
        r = link(client, c["id"], bad)
        assert r.status_code == 422, bad
        assert r.json()["error"]["code"] == "projects.folders_invalid"
    r = client.post("/v1/history/conversations", json={"knowledge_folders": [{"path": "/../x"}]},
                    headers=A)
    assert r.status_code == 422


def test_only_who_sees_the_conversation_can_link(client, env):
    c = new_chat(client)
    r = link(client, c["id"], [FOLDER], h=B)
    assert r.status_code == 404
    # a conversation of the shared account: its members may link (fallback root)
    t = new_chat(client, h=B, owner="team")
    r = link(client, t["id"], ["/Budget"], h=A)
    assert r.status_code == 200 and r.json()["knowledge_folders"][0]["path"] == "/Budget"
    d = client.get(f"/v1/history/conversations/{t['id']}/files", headers=B).json()
    assert [e["name"] for e in d["entries"]] == ["plan.txt"]


def test_read_only_conversations_have_no_folders(client, env):
    from assist.history import service as svc
    c = new_chat(client)
    svc.store().update_conversation(c["id"], {"read_only": 1})
    r = link(client, c["id"], [FOLDER])
    assert r.status_code == 409 and r.json()["error"]["code"] == "history.read_only"


def test_server_folders_only_for_their_allowed_owner(client, env, tree):
    lf = {"provider": "local", "path": "/code/demo-repo"}
    c = new_chat(client)
    assert link(client, c["id"], [lf]).status_code == 200
    b = new_chat(client, h=B)
    r = link(client, b["id"], [lf], h=B)
    assert r.status_code == 403 and r.json()["error"]["code"] == "projects.provider_denied"
    t = new_chat(client, owner="team")
    assert link(client, t["id"], [lf]).status_code == 403


# ── merge with the project ──────────────────────────────────────────────────

def test_merged_folders_dedupe_and_origin():
    pr = {"id": "p", "owner": "alice", "kind": "user",
          "knowledge_folders": [{"provider": "nextcloud", "path": "/A"}]}
    conv = {"id": "c", "owner": "alice",
            "knowledge_folders": [{"provider": "nextcloud", "path": "/A"},
                                  {"provider": "nextcloud", "path": "/B"}]}
    assert pf.merged_folders(pr, conv) == [
        {"provider": "nextcloud", "path": "/A", "origin": "project"},
        {"provider": "nextcloud", "path": "/B", "origin": "conversation"}]
    assert pf.merged_folders(None, conv)[0]["origin"] == "conversation"
    # a system project contributes nothing
    assert pf.merged_folders({**pr, "kind": "secretary"}, None) == []


def test_files_api_merges_project_and_conversation_folders(client, env):
    pr = project(client, [FOLDER])
    c = new_chat(client, project_id=pr["id"])
    assert link(client, c["id"], [BUDGET]).status_code == 200
    d = client.get(f"/v1/history/conversations/{c['id']}/files", headers=A).json()
    assert [(f["path"], f["origin"]) for f in d["folders"]] == [
        (FOLDER, "project"), (BUDGET, "conversation")]
    d = client.get(f"/v1/history/conversations/{c['id']}/files", params={"folder": 1},
                   headers=A).json()
    assert [e["name"] for e in d["entries"]] == ["diary.txt"]
    p = client.get(f"/v1/history/conversations/{c['id']}/files/preview",
                   params={"path": FOLDER + "/notes.md"}, headers=A).json()
    assert "kickoff" in p["text"]
    r = client.get(f"/v1/history/conversations/{c['id']}/files/raw",
                   params={"path": BUDGET + "/diary.txt"}, headers=A)
    assert r.status_code == 200 and r.headers["content-security-policy"] == "sandbox"
    # outside both: refused; the project's own API does not see the chat's folder
    r = client.get(f"/v1/history/conversations/{c['id']}/files/preview",
                   params={"path": "/Shared Team/Budget/plan.txt"}, headers=A)
    assert r.status_code == 404 and r.json()["error"]["code"] == "projects.path_outside"
    r = client.get(f"/v1/history/projects/{pr['id']}/files/preview",
                   params={"path": BUDGET + "/diary.txt"}, headers=A)
    assert r.status_code == 404
    # someone else's conversation does not exist for them
    assert client.get(f"/v1/history/conversations/{c['id']}/files", headers=B).status_code == 404


def test_turn_in_a_chat_without_project_gets_the_tool_and_scoped_retrieval(client, env):
    fake, dav, rag = env
    c = new_chat(client)
    link(client, c["id"], [FOLDER])
    rag.results = [_hit(dav, "Work/Client Città/notes.md", "The kickoff is on Monday."),
                   _hit(dav, "Personal/diary.txt", "a private line that must not leak")]
    d = turn(client, fake, "When is the kickoff?", c["id"], reply="Monday (notes.md).")
    s = rag.searches[-1]
    assert dav.href("Work/Client Città", True) in s["doc_id_prefixes"]
    user_msg = [m for m in fake.llm_requests[-1]["messages"] if m["role"] == "user"][-1]["content"]
    assert "kickoff is on Monday" in user_msg and "private line" not in user_msg
    tools = [t["function"]["name"] for t in fake.llm_requests[-1]["tools"]]
    assert tools[-1] == "project_files"
    # the tool's description does not change with the scope (cached prefix, §17.3)
    desc = next(t["function"]["description"] for t in fake.llm_requests[-1]["tools"]
                if t["function"]["name"] == "project_files")
    assert desc == pf.TOOL.description
    assert d["citations"][0]["path"] == FOLDER + "/notes.md"


def test_turn_merges_project_and_chat_folders_for_the_tool(client, env):
    fake, dav, rag = env
    pr = project(client, [FOLDER])
    c = new_chat(client, project_id=pr["id"])
    link(client, c["id"], [BUDGET])
    turn(client, fake, "read both", c["id"], tool_calls=[
        ("project_files", {"action": "read", "path": FOLDER + "/notes.md"}),
        ("project_files", {"action": "read", "path": BUDGET + "/diary.txt"}),
        ("project_files", {"action": "read", "path": "/Shared Team/Budget/plan.txt"}),
    ], reply="Done.")
    res = [m["content"] for m in fake.llm_requests[-1]["messages"] if m["role"] == "tool"]
    assert "kickoff" in res[0] and "private" in res[1]
    assert "Path outside" in res[2]
    s = rag.searches[-1]
    assert {dav.href("Work/Client Città", True), dav.href("Personal", True)} <= set(s["doc_id_prefixes"])


def test_no_tool_in_a_chat_without_folders(client, env):
    fake, dav, rag = env
    c = new_chat(client)
    turn(client, fake, "hello", c["id"])
    tools = [t["function"]["name"] for t in fake.llm_requests[-1]["tools"]]
    assert "project_files" not in tools and rag.searches == []


def test_save_answer_into_a_chat_folder(client, env):
    fake, dav, rag = env
    c = new_chat(client)
    link(client, c["id"], [BUDGET])
    d = turn(client, fake, "summarise", c["id"], reply="## Summary")
    url = f"/v1/history/conversations/{c['id']}/messages/{d['message_id']}/save-to-project"
    r = client.post(url, json={"dry_run": True, "filename": "sum"}, headers=A)
    assert r.status_code == 200 and r.json()["folder"] == BUDGET
    r = client.post(url, json={"filename": "sum"}, headers=A)
    assert r.status_code == 201 and dav.files["Personal/sum.md"] == b"## Summary"


def test_conversation_reindex_has_its_own_state(client, env):
    c = new_chat(client)
    r = client.post(f"/v1/history/conversations/{c['id']}/reindex", headers=A)
    assert r.status_code == 409
    st = client.get(f"/v1/history/conversations/{c['id']}/reindex", headers=A).json()
    assert st["status"] == "idle"
    assert client.get(f"/v1/history/conversations/{c['id']}/reindex",
                      headers=bearer("sbmcp_bob")).status_code == 404
