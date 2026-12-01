# SPDX-License-Identifier: AGPL-3.0-only
"""A project's artifacts for ERI Code (SPEC §145).

* `GET /v1/code/projects/{id}/artifacts[/{aid}]`: the artifacts of the chats of
  a project, with the chat's visibility (a member's private chat stays theirs,
  a project-scoped member sees only their projects, a stranger gets 404);
  versions, pages (`offset`/`limit`), the trash;
* `POST /v1/code/internal/artifacts`: the same for a session, as the person
  who drives it (code-runner's bearer only);
* «Manda a ERI Code»: `artifact_id` on a new session (same space only) and the
  project's checkout.
Fictional people and projects only (alice, bob, carol, dave, erin; «Acme», «Beta»)."""
import httpx
import pytest

from conftest import bearer
from test_spaces_code import P1, P2, SC, WS, H, _new, _ok, world  # noqa: F401 - the fixture

from assist.artifacts.store import store as art_store
from assist.code import service as svc
from assist.history import service as history

RT = {"Authorization": "Bearer rt"}
LONG = "".join(f"riga {i:05d}\n" for i in range(3000))          # 33 000 characters


@pytest.fixture
def proj(world):  # noqa: F811 - the imported fixture
    art_store()._conn().execute("DELETE FROM artifacts").connection.commit()
    hs = history.store()
    f1 = hs.create_project(SC, "Acme", space_id=WS, brain_project_id=P1)
    f2 = hs.create_project(SC, "Beta", space_id=WS, brain_project_id=P2)

    def chat(author, folder, vis="project", title="Design"):
        return hs.create_conversation(SC, "app", project_id=folder["id"], space_id=WS, author=author,
                                      visibility=vis, title=title)

    def art(conv, title, content="# Piano\n", type_="markdown"):
        return art_store().create(conv["id"], SC, type_, title, content, space_id=WS)

    shared = chat("alice", f1, title="Login")
    plan = art(shared, "Piano login", LONG)
    art_store().add_version(plan["id"], "markdown", "Piano login", "# v2\n" + LONG)
    private_bob = chat("bob", f1, "private", title="Note di Bob")
    bob_art = art(private_bob, "Bozza di Bob")
    beta = chat("alice", f2, title="Beta chat")
    beta_art = art(beta, "Spec Beta")
    return {**world, "f1": f1, "f2": f2, "shared": shared, "plan": plan, "bob_art": bob_art,
            "beta_art": beta_art, "private_bob": private_bob, "chat": chat, "art": art}


def _ids(client, who, pid=P1, space=True):
    r = client.get(f"/v1/code/projects/{pid}/artifacts", headers=H(who, space))
    return r.status_code, {a["id"] for a in (r.json().get("artifacts") or [])} if r.status_code == 200 else r.json()


# ── who sees what ────────────────────────────────────────────────────────────

def test_list_follows_the_chat_rules(client, proj):
    plan, bob_art, beta = proj["plan"]["id"], proj["bob_art"]["id"], proj["beta_art"]["id"]
    # bob: the project chat and his own private one, not another project's
    assert _ids(client, "bob") == (200, {plan, bob_art})
    # alice (owner of the space) does NOT see bob's private chat
    assert _ids(client, "alice") == (200, {plan})
    # carol, scoped to Acme and Beta: the shared chat only
    assert _ids(client, "carol") == (200, {plan})
    # dave has no ERI Code but sees the project: the permission is the project's
    assert _ids(client, "dave") == (200, {plan})
    # erin is not a member: 404, never 403
    st, _ = _ids(client, "erin")
    assert st == 404
    # the other project lists its own
    assert _ids(client, "bob", P2) == (200, {beta})
    rows = client.get(f"/v1/code/projects/{P1}/artifacts", headers=H("bob")).json()["artifacts"]
    row = next(a for a in rows if a["id"] == plan)
    assert row["title"] == "Piano login" and row["latest_version"] == 2 and row["type"] == "markdown"
    assert row["conversation_title"] == "Login" and row["updated_at"] >= row["created_at"]
    assert rows[0]["updated_at"] >= rows[-1]["updated_at"]               # newest first


def test_unknown_project_and_project_scoped_member(client, proj, fake):
    assert client.get("/v1/code/projects/pr_nope/artifacts", headers=H("bob")).status_code == 404
    # a member of a project-scoped kind outside their projects
    from test_spaces_code import MEMBERS
    MEMBERS["carol"] = ("member", "selected", [P2], True, [P2])
    try:
        from assist import spaces
        spaces.reset_cache()
        assert client.get(f"/v1/code/projects/{P1}/artifacts", headers=H("carol")).status_code == 404
        assert client.get(f"/v1/code/projects/{P1}/artifacts/{proj['plan']['id']}",
                          headers=H("carol")).status_code == 404
    finally:
        MEMBERS["carol"] = ("member", "selected", [P1, P2], True, [P1])


def test_read_versions_and_pages(client, proj):
    aid = proj["plan"]["id"]
    d = _ok(client.get(f"/v1/code/projects/{P1}/artifacts/{aid}", headers=H("carol")))
    assert d["version"] == 2 and d["versions"] == [1, 2] and d["content"].startswith("# v2\n")
    assert len(d["content"]) == 12000 and d["offset"] == 0 and d["next_offset"] == 12000
    assert d["length"] == len("# v2\n" + LONG)
    d = _ok(client.get(f"/v1/code/projects/{P1}/artifacts/{aid}?version=1&offset=32990&limit=500",
                       headers=H("carol")))
    assert d["version"] == 1 and d["content"] == LONG[32990:] and d["next_offset"] is None
    assert client.get(f"/v1/code/projects/{P1}/artifacts/{aid}?version=9", headers=H("bob")).status_code == 404
    assert client.get(f"/v1/code/projects/{P1}/artifacts/{aid}?limit=99999", headers=H("bob")).status_code == 422


def test_private_other_project_and_trash_are_404(client, proj):
    # another member's private chat
    r = client.get(f"/v1/code/projects/{P1}/artifacts/{proj['bob_art']['id']}", headers=H("alice"))
    assert r.status_code == 404 and r.json()["error"]["code"] == "artifact.not_found"
    # an artifact of another project, read through this one
    assert client.get(f"/v1/code/projects/{P1}/artifacts/{proj['beta_art']['id']}",
                      headers=H("bob")).status_code == 404
    # a chat in the trash takes its artifacts out of the list
    history.store().trash_conversation(proj["shared"]["id"], "alice")
    assert _ids(client, "bob") == (200, {proj["bob_art"]["id"]})
    assert client.get(f"/v1/code/projects/{P1}/artifacts/{proj['plan']['id']}",
                      headers=H("bob")).status_code == 404


def test_personal_project_and_no_leak_across_spaces(client, proj, fake):
    diary = "pr_01JAAAAAAAAAAAAAAAAAAAAAA9"
    fake.routes["GET mem0/v1/internal/spaces"] = lambda req: httpx.Response(200, json={"spaces": [
        {"id": "personal:alice", "kind": "personal", "name": ""}, {"id": WS, "kind": "work", "name": "Lavoro"}]})
    fake.routes["GET mem0/v1/internal/spaces/personal:alice/projects"] = lambda req: httpx.Response(
        200, json={"projects": [{"id": diary, "slug": "diario", "name": "Diario", "links": []}]})
    hs = history.store()
    folder = hs.create_project("alice", "Diario", brain_project_id=diary)
    conv = hs.create_conversation("alice", "app", project_id=folder["id"])
    mine = art_store().create(conv["id"], "alice", "markdown", "Idee", "# idee\n")
    loose = art_store().create(hs.create_conversation("alice", "app")["id"], "alice", "markdown", "Fuori", "x")
    # no header: the project names its space (SPEC §128)
    assert _ids(client, "alice", diary, space=False) == (200, {mine["id"]})
    # a work project from a personal request: narrowed to its space, the space's rules
    assert _ids(client, "alice", P1, space=False) == (200, {proj["plan"]["id"]})
    # the personal artifact is never reachable through a work project, nor a chat outside the project
    for aid in (mine["id"], loose["id"]):
        assert client.get(f"/v1/code/projects/{P1}/artifacts/{aid}", headers=H("alice")).status_code == 404
    assert client.get(f"/v1/code/projects/{diary}/artifacts/{loose['id']}",
                      headers=H("alice", False)).status_code == 404
    # bob reaches no such personal project
    fake.add_token("sbmcp_bob2", "bob", ["bob"], name="app-bob")
    assert client.get(f"/v1/code/projects/{diary}/artifacts", headers=bearer("sbmcp_bob2")).status_code == 404


# ── a session reads them (code-runner) ───────────────────────────────────────

def _internal(client, sid, **body):
    return client.post("/v1/code/internal/artifacts", headers=RT, json={"session_id": sid, **body})


def test_session_reads_as_its_person(client, proj):
    sid = _ok(_new(client, "bob"))["id"]
    assert client.post("/v1/code/internal/artifacts", json={"session_id": sid, "op": "list"}).status_code == 401
    assert client.post("/v1/code/internal/artifacts", headers={"Authorization": "Bearer nope"},
                       json={"session_id": sid, "op": "list"}).status_code == 401
    assert _internal(client, "f" * 32, op="list").status_code == 404
    d = _ok(_internal(client, sid, op="list"))
    assert d["project"] == {"id": P1}
    assert {a["id"] for a in d["artifacts"]} == {proj["plan"]["id"], proj["bob_art"]["id"]}
    d = _ok(_internal(client, sid, op="read", id=proj["plan"]["id"], offset=12000, limit=100))
    assert d["offset"] == 12000 and len(d["content"]) == 100 and d["next_offset"] == 12100
    assert _internal(client, sid, op="read", id=proj["beta_art"]["id"]).status_code == 404
    assert _internal(client, sid, op="nope").status_code == 422
    assert _internal(client, sid, op="read", id=proj["plan"]["id"], offset="x").status_code == 422
    # alice drives it now: bob's private chat is no longer readable through it
    svc.update(sid, driver="alice")
    d = _ok(_internal(client, sid, op="list"))
    assert {a["id"] for a in d["artifacts"]} == {proj["plan"]["id"]}
    assert _internal(client, sid, op="read", id=proj["bob_art"]["id"]).status_code == 404


def test_send_to_eri_code_attaches_the_artifact(client, proj):
    # an artifact of another project of the same space, visible to bob: sent with the session
    beta = proj["beta_art"]["id"]
    sid = _ok(_new(client, "bob", artifact_id=beta))["id"]
    assert svc.row(sid)["artifacts"] == f'["{beta}"]'
    d = _ok(_internal(client, sid, op="list"))
    row = next(a for a in d["artifacts"] if a["id"] == beta)
    assert row["attached"] is True
    assert _ok(_internal(client, sid, op="read", id=beta))["content"] == "# Piano\n"
    # a chat bob cannot see is refused at creation (and nothing is created)
    before = len(world_sessions(proj))
    alice_private = proj["art"](proj["chat"]("alice", proj["f1"], "private"), "Segreto")
    r = _new(client, "bob", artifact_id=alice_private["id"])
    assert r.status_code == 422 and r.json()["error"]["code"] == "code.artifact_space"
    # a personal artifact into a work session: another space, refused
    personal = art_store().create(history.store().create_conversation("bob", "app")["id"], "bob",
                                  "markdown", "Mio", "x")
    r = _new(client, "bob", artifact_id=personal["id"])
    assert r.status_code == 422
    assert len(world_sessions(proj)) == before
    assert _new(client, "bob", artifact_id="not-an-id").status_code == 422


def world_sessions(w):
    return w["runner"].of("POST", "/sessions")


def test_checkout_for_send_to_eri_code(client, proj):
    d = _ok(client.get(f"/v1/code/projects/{P1}/checkout", headers=H("bob")))
    assert d == {"project_id": P1, "name": "Acme", "slug": "acme", "space_id": WS, "mode": "worktree",
                 "path": "app"}
    assert client.get("/v1/code/projects/pr_nope/checkout", headers=H("bob")).status_code == 404
    # dave sees the project but may not use ERI Code in it
    assert client.get(f"/v1/code/projects/{P1}/checkout", headers=H("dave")).status_code == 404
