# SPDX-License-Identifier: MPL-2.0
"""Work spaces in the brain-assist stores (SPEC §54, design spaces-and-work §2.5,
§3.1, §7.3, Phase 1 PR 7).

* golden: what a person with only Personal reads from every store is the same
  as on main (`golden_personal_stores.json`, produced on main from
  `spaces_stores_golden.py`), with the flag off AND on;
* migrations: additive, idempotent, an old image's statements still work;
* per store: rows carry the space, lists are filtered by the active space,
  a personal list never shows a work row and a work list never shows a
  personal one (leak tests both ways), another person gets 404;
* chats: a project chat is shared with the project (read and continue), a
  private chat is its author's, only the author or an admin rearranges it,
  a project-scoped member reaches only their projects;
* the work that runs later (background tasks, follow-ups, schedules,
  approvals) runs in its space, checks the membership again, and tells the
  PERSON with the space;
* a saved forge connection linked to a space without copying its token.
Fictional people only (alice, bob, carol, dave)."""
import asyncio
import json
import os
import sqlite3
import time
from pathlib import Path

import httpx
import pytest

import fake_mcp
import spaces_stores_golden as sg
from conftest import bearer

from assist import approvals, bgtasks, followups, inbox, notify, spaces
from assist.agents import store as agents_store
from assist.auth import Principal
from assist.code import forges
from assist.code import service as code_svc
from assist.history import migrations
from assist.history import service as history
from assist.history.store import SqliteStore
from assist.mcp_client import protocol, registry
from assist.schedules import runner as sched_runner
from assist.schedules import store as sched_store

WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
SC, AG = "w-7k2m9q4z", "w-7k2m9q4z-agents"
P1, P2 = "pr_01JAAAAAAAAAAAAAAAAAAAAAA1", "pr_01JAAAAAAAAAAAAAAAAAAAAAA2"
PROJECTS = [{"id": P1, "slug": "acme", "name": "Acme"}, {"id": P2, "slug": "beta", "name": "Beta"}]
MEMBERS = {"alice": ("owner", "all", []), "bob": ("member", "all", []),
           "carol": ("member", "selected", [P1])}
W_CANARY = "CANARY-work-fact"


def H(who, space=True):
    h = bearer(f"sbmcp_{who}")
    return {**h, "X-Brain-Space": WS} if space else h


class Spy:
    """notify.notify, recording every call (with its `space`)."""

    def __init__(self):
        self.sent = []

    async def __call__(self, user_id, payload, channel=None, **kw):
        self.sent.append({"user_id": user_id, "payload": payload, **kw})
        return notify.DeliveryResult(user_id=user_id, category=kw.get("category") or "job",
                                     requested="push", delivered=True, notification_id="n1")


@pytest.fixture
def world(fake, monkeypatch, tmp_path):
    for k, f in (("AGENTS_STORE", "agents"), ("MCP_STORE", "mcp"), ("SCHEDULES_STORE", "schedules"),
                 ("FOLLOWUPS_STORE", "followups"), ("BG_STORE", "bg"),
                 ("NOTIFY_INBOX_STORE", "notifications"), ("OPS_APPROVALS_STORE", "approvals"),
                 ("ARTIFACTS_STORE", "artifacts"), ("CODE_STORE", "code")):
        monkeypatch.setenv(k, str(tmp_path / f"{f}.sqlite"))
    monkeypatch.setenv("SPACES_ENABLED", "1")
    monkeypatch.setenv("SCHEDULES_TZ", "Europe/Paris")
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "app-alice,app-bob,app-carol")
    spaces.reset_cache()
    for u in ("alice", "bob", "carol", "dave"):
        fake.add_token(f"sbmcp_{u}", u, [u], name=f"app-{u}")
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True},
                  {"user_id": "bob", "display_name": "Bob", "kind": "human"},
                  {"user_id": "carol", "display_name": "Carol", "kind": "human"},
                  {"user_id": "dave", "display_name": "Dave", "kind": "human"},
                  {"user_id": SC, "display_name": "Lavoro", "kind": "work"},
                  {"user_id": AG, "display_name": "Lavoro agents", "kind": "agent", "owner_id": SC}]
    state = {"gone": set(), "ctx": [], "audit": [], "mem": []}

    def ctx(req):
        u = req.url.params.get("as_user")
        state["ctx"].append(u)
        if u in state["gone"] or u not in MEMBERS:
            return httpx.Response(404, json={"detail": "space not found"})
        role, scope, pids = MEMBERS[u]
        return httpx.Response(200, json={
            "personal": False, "role": role, "project_scope": scope,
            "projects": [p["slug"] for p in PROJECTS if p["id"] in pids], "project_ids": pids,
            "space": {"id": WS, "kind": "work", "scope_id": SC, "agent_scope": AG, "name": "Lavoro",
                      "instructions": "", "status": "active"},
            "readable": [SC, AG], "writable": [SC, AG]})

    def projects(req):
        u = req.url.params.get("as_user")
        if u not in MEMBERS or u in state["gone"]:
            return httpx.Response(404, json={"detail": "space not found"})
        pids = MEMBERS[u][2]
        return httpx.Response(200, json={"projects": [p for p in PROJECTS if not pids or p["id"] in pids]})

    def audit(req):
        state["audit"].append({"as_user": req.url.params.get("as_user"), **json.loads(req.content)})
        return httpx.Response(201, json={"ok": True})

    def search(req):
        body = json.loads(req.content)
        state["mem"].append(body.get("user_id"))
        hit = [{"id": "m1", "memory": W_CANARY, "user_id": SC, "score": 0.9}] if body.get("user_id") == SC else []
        return httpx.Response(200, json={"results": hit})

    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/context"] = ctx
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/projects"] = projects
    fake.routes[f"POST mem0/v1/internal/spaces/{WS}/audit"] = audit
    fake.routes["POST mem0/v1/memories/search/"] = search
    spy = Spy()
    monkeypatch.setattr(notify, "notify", spy)
    state["notify"] = spy
    return state


def _turn(client, fake, h, text="ciao", tool_calls=None, **body):
    if tool_calls:
        fake.llm_reply("", tool_calls=tool_calls)
    fake.llm_reply("ok")
    r = client.post("/v1/assist", headers=h, json={"text": text, "client": "chat", **body})
    return r


def _ok(r, code=(200, 201)):
    assert r.status_code in code, r.text
    return r.json()


def _folder(client, who="alice", pid=P1, name="Acme"):
    return _ok(client.post("/v1/history/projects", headers=H(who),
                           json={"name": name, "brain_project_id": pid}))


def _project_chat(client, folder, who="alice", **kw):
    return _ok(client.post("/v1/history/conversations", headers=H(who),
                           json={"title": "Piano", "project_id": folder["id"], **kw}))


def _ids(r):
    return [c["id"] for c in _ok(r)["results"]]


def _ws_principal(who="alice"):
    p = Principal(user_id=who, scopes=(who,), token_name=f"app-{who}", declared_scope=who,
                  display_name=who.capitalize())
    return asyncio.run(spaces.apply(p, WS))


# ── golden: Personal reads exactly what it read on main ──────────────────────

@pytest.mark.parametrize("on", [False, True])
def test_personal_stores_identical_to_main(client, fake, monkeypatch, tmp_path, on):
    spaces.reset_cache()
    if on:
        monkeypatch.setenv("SPACES_ENABLED", "1")
    sg.build_world(client, fake, monkeypatch, tmp_path)
    path = Path(__file__).with_name("golden_personal_stores.json")
    snap = sg.snapshot(client)
    if os.getenv("REGEN_GOLDEN") == "1" and not on:
        # an intended change of what Personal reads: rewrite the golden
        path.write_text(json.dumps(snap, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    assert snap == json.loads(path.read_text())


# ── migrations: additive, idempotent, readable by an old image ───────────────

def test_history_migration_10_is_additive(tmp_path):
    path = str(tmp_path / "h.sqlite")
    c = sqlite3.connect(path)
    migrations.migrate(c, migrations.MIGRATIONS[:9])
    c.execute("INSERT INTO projects (id, owner, name, created_at, updated_at) VALUES ('p1','alice','P',1,1)")
    c.execute("INSERT INTO conversations (id, owner, project_id, title, channel, created_at, updated_at) "
              "VALUES ('c1','alice','p1','T','app',1,1)")
    c.commit()
    c.close()
    SqliteStore._migrated.pop(path, None)
    st = SqliteStore(path)
    assert st.migrate() == [v for v, _, _ in migrations.MIGRATIONS[9:]] and st.migrate() == []
    row = st.get_conversation("c1")
    assert row["space_id"] is None and row["visibility"] is None and row["author"] is None
    assert [r["id"] for r in st.list_conversations("alice", vis={"space_id": None})] == ["c1"]
    assert [r["id"] for r in st.list_projects("alice", vis={"space_id": None})] == ["p1"]
    # the statements of the previous image still work on the migrated schema
    st.execute("INSERT INTO conversations (id, owner, project_id, title, title_source, channel, "
               "channel_key, read_only, model, meta, created_at, updated_at, category) "
               "VALUES ('c2','alice',NULL,'x','none','app',NULL,0,NULL,'{}',2,2,'chat')")
    assert len(st.list_conversations("alice", vis={"space_id": None})) == 2


def test_agents_migration_4_is_additive(tmp_path):
    path = str(tmp_path / "a.sqlite")
    c = sqlite3.connect(path)
    migrations.migrate(c, agents_store.MIGRATIONS[:3])
    c.execute("INSERT INTO agents (id, owner, name, visibility, created_at, updated_at) "
              "VALUES ('a1','alice','Chef','everyone',1,1)")
    c.commit()
    c.close()
    st = agents_store.AgentStore(path)
    rows = st.list(["bob"], space_id=None)
    assert [r["id"] for r in rows] == ["a1"] and rows[0]["space_id"] is None
    assert st.list([SC], space_id=WS) == []           # a personal public agent never in a space


# ── chats: private by default, shared in a project ───────────────────────────

def test_turn_chat_is_private_to_its_author(client, fake, world):
    cid = _ok(_turn(client, fake, H("alice"), "domanda di lavoro"))["conversation_id"]
    row = history.store().get_conversation(cid)
    assert (row["owner"], row["space_id"], row["author"], row["visibility"]) == (SC, WS, "alice", "private")
    mine = _ok(client.get("/v1/history/conversations", headers=H("alice")))["results"]
    assert [c["id"] for c in mine] == [cid]
    assert mine[0]["needs_project"] is True and mine[0]["visibility"] == "private"
    assert cid not in _ids(client.get("/v1/history/conversations", headers=H("bob")))
    assert client.get(f"/v1/history/conversations/{cid}", headers=H("bob")).status_code == 404
    r = _turn(client, fake, H("bob"), "continuo io", conversation_id=cid)
    assert r.status_code == 404
    # leak both ways: Personal never lists it, the space never lists Personal
    assert cid not in _ids(client.get("/v1/history/conversations", headers=H("alice", False)))
    pcid = _ok(_turn(client, fake, H("alice", False), "domanda personale"))["conversation_id"]
    assert pcid not in _ids(client.get("/v1/history/conversations", headers=H("alice")))
    assert client.get(f"/v1/history/conversations/{pcid}", headers=H("alice")).status_code == 404
    assert client.get(f"/v1/history/conversations/{cid}", headers=H("alice", False)).status_code == 404


def test_project_chat_is_shared_with_the_project(client, fake, world):
    r = client.post("/v1/history/projects", headers=H("alice"), json={"name": "x"})
    assert r.status_code == 422 and "project_required" in r.text
    assert client.post("/v1/history/projects", headers=H("alice"),
                       json={"name": "x", "brain_project_id": "pr_nope"}).status_code == 404
    folder = _folder(client)
    assert folder["space_id"] == WS and folder["brain_project_id"] == P1
    assert client.post("/v1/history/projects", headers=H("alice"),
                       json={"name": "again", "brain_project_id": P1}).status_code == 409
    conv = _project_chat(client, folder)
    assert conv["visibility"] == "project" and conv["author"] == "alice"
    # «Recenti» of another member: the chat, with its project label
    listed = _ok(client.get("/v1/history/conversations", headers=H("bob")))["results"]
    assert [c["id"] for c in listed] == [conv["id"]]
    assert listed[0]["project"]["name"] == "Acme" and listed[0]["needs_project"] is False
    assert listed[0]["can_manage"] is False
    # bob continues it (a turn) and pins it for himself only
    assert _turn(client, fake, H("bob"), "aggiungo io", conversation_id=conv["id"]).status_code == 200
    assert _ok(client.patch(f"/v1/history/conversations/{conv['id']}", headers=H("bob"),
                            json={"pinned": True}))["pinned"] is True
    assert _ok(client.get(f"/v1/history/conversations/{conv['id']}",
                          headers=H("alice")))["conversation"]["pinned"] is False
    # only its author or an admin rearranges it
    for body in ({"title": "mio"}, {"visibility": "private"}, {"project_id": None}):
        assert client.patch(f"/v1/history/conversations/{conv['id']}", headers=H("bob"),
                            json=body).status_code == 403
    assert client.delete(f"/v1/history/conversations/{conv['id']}", headers=H("bob")).status_code == 403
    assert _ok(client.patch(f"/v1/history/conversations/{conv['id']}", headers=H("alice"),
                            json={"visibility": "private"}))["visibility"] == "private"
    assert client.get(f"/v1/history/conversations/{conv['id']}", headers=H("bob")).status_code == 404
    # a member's own private chat inside the project
    mine = _project_chat(client, folder, who="bob", visibility="private")
    assert mine["id"] not in _ids(client.get("/v1/history/conversations", headers=H("alice")))
    # non-members: nothing
    assert client.get("/v1/history/conversations", headers=H("dave")).status_code == 404
    # personal turns never see the folder
    assert folder["id"] not in [p["id"] for p in _ok(client.get(
        "/v1/history/projects", headers=H("alice", False)))["results"]]
    assert client.put("/v1/history/settings", headers=H("bob"),
                      json={"retention_days": 1}).status_code == 403


def test_project_scoped_member_reaches_only_their_projects(client, fake, world):
    f1, f2 = _folder(client), _folder(client, pid=P2, name="Beta")
    c1, c2 = _project_chat(client, f1), _project_chat(client, f2)
    priv = _ok(_turn(client, fake, H("alice"), "privata"))["conversation_id"]
    assert _ids(client.get("/v1/history/conversations", headers=H("carol"))) == [c1["id"]]
    assert [p["id"] for p in _ok(client.get("/v1/history/projects", headers=H("carol")))["results"]] == [f1["id"]]
    for cid in (c2["id"], priv):
        assert client.get(f"/v1/history/conversations/{cid}", headers=H("carol")).status_code == 404
    # #30: her only project — a chat started by a turn lands in its chat folder
    r = _turn(client, fake, H("carol"), "nuova chat")
    assert r.status_code == 200, r.text
    conv = _ok(client.get(f"/v1/history/conversations/{r.json()['conversation_id']}", headers=H("carol")))
    assert (conv.get("conversation") or conv)["project_id"] == f1["id"]
    r = client.post("/v1/history/conversations", headers=H("carol"), json={"title": "x"})
    assert r.status_code == 403
    assert client.post("/v1/history/conversations", headers=H("carol"),
                       json={"title": "x", "project_id": f2["id"]}).status_code == 404
    assert client.post("/v1/history/projects", headers=H("carol"),
                       json={"name": "b", "brain_project_id": P2}).status_code == 404
    # in her project she chats, without the space-wide memory
    world["mem"].clear()
    fake.llm_queue.clear()
    r = _turn(client, fake, H("carol"), "cosa sappiamo?", tool_calls=[("ask_brain", {"question": "x"})],
              conversation_id=c1["id"])
    assert r.status_code == 200, r.text
    tool_msgs = [m for m in fake.llm_requests[-1]["messages"] if m.get("role") == "tool"]
    assert tool_msgs and "not available" in tool_msgs[0]["content"]
    assert SC not in world["mem"] and W_CANARY not in json.dumps(fake.llm_requests[-2:])


# ── background work runs in its space and tells the person ───────────────────

def test_background_task_keeps_the_space(client, fake, world):
    p = _ws_principal("alice")
    t = bgtasks.enqueue(p, "cerca i prezzi del fornitore")
    row = bgtasks.get(t["id"])
    assert (row["user_id"], row["space_id"], row["requested_by"]) == (SC, WS, "alice")
    assert t["space_id"] == WS
    assert _ok(client.get("/v1/app/tasks-bg", headers=H("alice", False)))["tasks"] == []
    assert [x["id"] for x in _ok(client.get("/v1/app/tasks-bg", headers=H("alice")))["tasks"]] == [t["id"]]
    assert _ok(client.get("/v1/app/tasks-bg", headers=H("bob")))["tasks"] == []
    assert client.get(f"/v1/app/tasks-bg/{t['id']}", headers=H("bob")).status_code == 404
    before = len(world["ctx"])
    fake.llm_reply("resoconto del lavoro")
    asyncio.run(bgtasks.process_next())
    assert bgtasks.get(t["id"])["status"] == "done"
    assert world["ctx"][before:] == ["alice"]                  # membership asked again
    offered = {x["function"]["name"] for x in fake.llm_requests[-1].get("tools") or []}
    assert offered and offered <= spaces.SPACE_TOOLS
    sent = world["notify"].sent[-1]
    assert sent["user_id"] == "alice" and sent["space"]["id"] == WS
    # a person who left the space: the task fails, and is still reported
    t2 = bgtasks.enqueue(p, "un altro")
    world["gone"].add("alice")
    asyncio.run(bgtasks.process_next())
    r2 = bgtasks.get(t2["id"])
    assert r2["status"] == "failed" and "space.member_gone" in r2["error"]
    assert world["notify"].sent[-1]["user_id"] == "alice"


def test_delegate_and_deep_research_open_in_a_work_space(client, fake, world):
    r = _turn(client, fake, H("alice"), "fammi sapere", tool_calls=[("delegate_task", {"goal": "studia X"})])
    assert r.status_code == 200
    tool = [m for m in fake.llm_requests[-1]["messages"] if m.get("role") == "tool"][0]["content"]
    assert "queued" in tool
    rows = bgtasks._exec("SELECT * FROM bg_tasks WHERE space_id=?", (WS,))
    assert len(rows) == 1 and rows[0]["requested_by"] == "alice"


def test_follow_up_runs_in_its_space(client, fake, world):
    folder = _folder(client)
    conv = _project_chat(client, folder)
    r = _turn(client, fake, H("alice"), "ricontrolla tra 5 minuti", conversation_id=conv["id"],
              tool_calls=[("follow_up", {"action": "create", "check": "lo stato", "minutes": 5})])
    assert r.status_code == 200, r.text
    rows = followups.store().for_owner("alice", conv["id"])
    assert len(rows) == 1 and rows[0]["space_id"] == WS
    assert _ok(client.get("/v1/followups", headers=H("alice", False)))["followups"] == []
    assert len(_ok(client.get("/v1/followups", headers=H("alice")))["followups"]) == 1
    assert _ok(client.get("/v1/followups", headers=H("bob")))["followups"] == []
    assert client.get(f"/v1/followups/{rows[0]['id']}", headers=H("alice", False)).status_code == 404
    fake.llm_reply("tutto a posto")
    asyncio.run(followups.tick(time.time() + 6 * 60))
    f = followups.store().get(rows[0]["id"])
    assert f["last_status"] == "ok", f
    sent = world["notify"].sent[-1]
    assert sent["user_id"] == "alice" and sent["space"]["id"] == WS
    msgs = _ok(client.get(f"/v1/history/conversations/{conv['id']}/messages", headers=H("bob")))["messages"]
    assert msgs[-1]["content"] == "tutto a posto"


def test_schedules_of_a_space(client, fake, world):
    body = {"name": "Ogni mattina", "prompt": "riassumi", "schedule": {"kind": "cron", "cron": "0 8 * * *"}}
    s = _ok(client.post("/v1/schedules", headers=H("alice"), json=body))
    assert (s["space_id"], s["run_as"], s["trigger"]) == (WS, "alice", "cron")
    row = sched_store.get(s["id"])
    assert row["owner"] == SC and row["principal"]["space_id"] == WS
    assert _ok(client.get("/v1/schedules", headers=H("alice", False)))["schedules"] == []
    assert [x["id"] for x in _ok(client.get("/v1/schedules", headers=H("bob")))["schedules"]] == [s["id"]]
    assert client.patch(f"/v1/schedules/{s['id']}", headers=H("bob"), json={"name": "mio"}).status_code == 403
    assert client.get(f"/v1/schedules/{s['id']}", headers=H("alice", False)).status_code == 404
    assert _ok(client.get("/v1/schedules", headers=H("carol")))["schedules"] == []
    r = client.post("/v1/schedules", headers=H("carol"), json=body)
    assert r.status_code == 403 and "project_required" in r.text
    assert client.post("/v1/schedules", headers=H("alice"),
                       json={**body, "project_id": "pr_nope"}).status_code == 404
    _folder(client)
    sp = _ok(client.post("/v1/schedules", headers=H("alice"), json={**body, "project_id": P1}))
    assert [x["id"] for x in _ok(client.get("/v1/schedules", headers=H("carol")))["schedules"]] == [sp["id"]]
    # a run: rebuilt from its member, results in the project, push to the person
    rid, _ = sched_store.add_manual_run(sp["id"], SC)
    fake.llm_reply("fatto")
    run = asyncio.run(sched_runner.execute_run(rid))
    assert run["status"] == "ok", run
    conv = history.store().get_conversation(run["conversation_id"])
    assert (conv["space_id"], conv["visibility"], conv["author"]) == (WS, "project", "alice")
    assert world["notify"].sent[-1]["user_id"] == "alice" and world["notify"].sent[-1]["space"]["id"] == WS
    world["gone"].add("alice")
    rid, _ = sched_store.add_manual_run(s["id"], SC)
    run = asyncio.run(sched_runner.execute_run(rid))
    assert run["status"] == "failed" and "space.member_gone" in run["error"]


# ── agents, MCP servers, artifacts, notifications ────────────────────────────

def test_agents_belong_to_their_space(client, fake, world):
    a = _ok(client.post("/v1/agents", headers=H("alice"), json={"name": "Revisore", "visibility": "everyone"}))
    mine = _ok(client.post("/v1/agents", headers=H("bob", False), json={"name": "Di Bob", "visibility": "everyone"}))
    names = lambda h: [x["name"] for x in _ok(client.get("/v1/agents", headers=h))["results"]]  # noqa: E731
    assert "Revisore" not in names(H("alice", False)) and "Revisore" not in names(H("bob", False))
    assert "Revisore" in names(H("bob")) and "Di Bob" not in names(H("bob"))
    assert client.get(f"/v1/agents/{a['id']}", headers=H("bob", False)).status_code == 404
    assert client.get(f"/v1/agents/{mine['id']}", headers=H("bob")).status_code == 404
    assert client.patch(f"/v1/agents/{a['id']}", headers=H("bob"), json={"name": "x"}).status_code == 403
    b = _ok(client.post("/v1/agents", headers=H("bob"), json={"name": "Mio di lavoro"}))
    assert _ok(client.patch(f"/v1/agents/{b['id']}", headers=H("bob"), json={"name": "Mio"}))["name"] == "Mio"
    assert _ok(client.patch(f"/v1/agents/{b['id']}", headers=H("alice"), json={"name": "Suo"}))["name"] == "Suo"
    assert client.get("/v1/agents", headers=H("dave")).status_code == 404


@pytest.fixture
def mcp_env(monkeypatch):
    url = fake_mcp.start()
    monkeypatch.setenv("MCP_OWNERS", "alice,bob")
    monkeypatch.setenv("MCP_ALLOWED_NETWORKS", "127.0.0.0/8")
    monkeypatch.setenv("MCP_SECRET_KEY", "k" * 40)
    protocol.reset()
    fake_mcp.STATE.reset()
    yield url
    protocol.reset()


def _add_server(client, h, url, name="Notes"):
    return client.post("/v1/mcp/servers", headers=h, json={"name": name, "url": url + "/mcp"})


def test_mcp_servers_of_a_space(client, fake, world, mcp_env):
    r = _add_server(client, H("alice"), mcp_env, "Lavoro notes")
    assert r.status_code == 201, r.text
    s = r.json()
    assert s["owner"] == SC
    from assist.mcp_client import store as mcp_store
    assert mcp_store.get(s["id"])["space_id"] == WS
    assert _add_server(client, H("bob"), mcp_env, "di bob").status_code == 403      # a member reads
    assert [x["id"] for x in _ok(client.get("/v1/mcp/servers", headers=H("bob")))["servers"]] == [s["id"]]
    p = _ok(_add_server(client, H("alice", False), mcp_env, "Personale"))
    assert [x["id"] for x in _ok(client.get("/v1/mcp/servers", headers=H("alice", False)))["servers"]] == [p["id"]]
    assert client.get(f"/v1/mcp/servers/{s['id']}", headers=H("alice", False)).status_code == 404
    assert client.get(f"/v1/mcp/servers/{p['id']}", headers=H("alice")).status_code == 404


def test_work_approval_goes_to_the_person_who_asked(client, fake, world, mcp_env):
    s = _ok(_add_server(client, H("alice"), mcp_env, "Lavoro notes"))
    asyncio.run(registry.refresh(s["id"]))
    slug = s["slug"]
    folder = _folder(client)
    conv = _project_chat(client, folder)
    r = _turn(client, fake, H("alice"), "crea una nota", conversation_id=conv["id"],
              tool_calls=[(f"mcp__{slug}__create_note", {"text": "riunione"})])
    assert r.status_code == 200, r.text
    rows = approvals._rows("SELECT * FROM approvals")
    assert len(rows) == 1
    row = rows[0]
    assert (row["owner"], row["space_id"], row["requested_by"]) == (SC, WS, "alice")
    push = [x for x in world["notify"].sent if x.get("category") == "approval"][-1]
    assert push["user_id"] == "alice" and push["space"]["id"] == WS
    # another member of the space: invisible, cannot decide
    assert _ok(client.get("/v1/app/approvals", headers=H("bob")))["results"] == []
    assert client.get(f"/v1/app/approvals/{row['id']}", headers=H("bob")).status_code == 404
    assert client.post(f"/v1/app/approvals/{row['id']}", headers=H("bob"),
                       json={"decision": "approve", "nonce": row["nonce"]}).status_code == 404
    cards = _ok(client.get(f"/v1/history/conversations/{conv['id']}/approvals", headers=H("bob")))["results"]
    assert cards and cards[0]["can_approve"] is False and "nonce" not in cards[0]
    # the person's phone (personal profile): listed with «all spaces», decided there
    assert _ok(client.get("/v1/app/approvals", headers=H("alice", False)))["results"] == []
    listed = _ok(client.get("/v1/app/approvals?all_spaces=true", headers=H("alice", False)))["results"]
    assert [x["id"] for x in listed] == [row["id"]] and listed[0]["space_id"] == WS
    d = client.post(f"/v1/app/approvals/{row['id']}", headers=H("alice", False),
                    json={"decision": "approve", "nonce": row["nonce"]})
    assert d.status_code == 200, d.text
    deadline = time.time() + 5
    while approvals.get(row["id"])["status"] in ("approved", "pending") and time.time() < deadline:
        time.sleep(0.02)
    assert approvals.get(row["id"])["status"] == "executed"
    assert fake_mcp.STATE.calls[-1]["name"] == "create_note"


def test_artifacts_follow_their_chat(client, fake, world):
    cid = _ok(_turn(client, fake, H("alice"), "fammi una nota", tool_calls=[(
        "artifact", {"action": "create", "type": "markdown", "title": "Nota", "content": "# ok"})]))[
        "conversation_id"]
    from assist.artifacts.store import store as art_store
    arts = art_store().by_conversation(cid)
    assert len(arts) == 1 and arts[0]["space_id"] == WS
    assert [a["id"] for a in _ok(client.get("/v1/artifacts", headers=H("alice")))["results"]] == [arts[0]["id"]]
    assert _ok(client.get("/v1/artifacts", headers=H("alice", False)))["results"] == []
    assert _ok(client.get("/v1/artifacts", headers=H("bob")))["results"] == []       # a private chat
    assert client.get(f"/v1/artifacts/{arts[0]['id']}", headers=H("bob")).status_code == 404


def test_inbox_by_space(client, world):
    inbox.record("alice", "job", "personale", "x", None, "t")
    inbox.record("alice", "job", "di lavoro", "x", "brain://chat/c?space=" + WS, "t", space_id=WS)
    titles = lambda h, q="": [n["title"] for n in _ok(client.get(  # noqa: E731
        "/v1/app/notifications" + q, headers=h))["results"]]
    assert titles(H("alice", False)) == ["personale"]
    assert titles(H("alice")) == ["di lavoro"]
    assert sorted(titles(H("alice", False), "?all_spaces=true")) == ["di lavoro", "personale"]
    assert titles(H("bob")) == []
    assert _ok(client.get("/v1/app/notifications/unread-count", headers=H("alice")))["unread"] == 1


def test_notify_carries_the_space_and_never_whatsapp(monkeypatch, tmp_path):
    monkeypatch.setenv("NOTIFY_INBOX_STORE", str(tmp_path / "n.sqlite"))
    sent = {"push": [], "wa": []}

    async def push(uid, payload, app="brain", skip=None, app_fallback=True):
        sent["push"].append(payload)
        return {"ok": False, "error": "no registration"}

    async def wa(uid, text):
        sent["wa"].append(text)
        return {"ok": True}
    monkeypatch.setattr(notify, "_send_push", push)
    monkeypatch.setattr(notify, "_send_whatsapp", wa)
    real = notify.__dict__["notify"]
    res = asyncio.run(real("alice", {"title": "x", "body": "y", "deep_link": "brain://chat/c1"},
                           space={"id": WS, "name": "Lavoro"}))
    assert sent["wa"] == [] and not res.delivered
    assert sent["push"][0]["deep_link"] == f"brain://chat/c1?space={WS}"
    assert sent["push"][0]["space"] == {"id": WS, "name": "Lavoro"}
    row = inbox.get(res.notification_id)
    assert row["space_id"] == WS


# ── stored principals ─────────────────────────────────────────────────────────

def test_stored_principal_is_fail_closed_until_rechecked(world):
    base = Principal(user_id=SC, scopes=(SC,), token_name="t", declared_scope=SC)
    st = spaces.stub(base, {"space_id": WS, "speaker": "bob"})
    assert st.space.stored and spaces.person(st) == "bob"
    assert not spaces.tool_allowed(st, "mail_send") and not spaces.tool_allowed(st, "ask_brain")
    p = asyncio.run(spaces.recheck(st))
    assert p.user_id == SC and p.speaker == "bob" and p.space.role == "member" and not p.space.stored
    world["gone"].add("bob")
    with pytest.raises(Exception) as e:
        asyncio.run(spaces.recheck(st))
    assert getattr(e.value, "code", "") == "space.member_gone"
    assert spaces.stub(base, {}) is base                       # personal rows: untouched


def test_code_sessions_listed_by_space(world):
    alice = Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice")
    code_svc.insert("s-personal-01", alice, "worktree", "/x", "P", "m", None, "idle", None)
    ws_p = _ws_principal("alice")
    code_svc.insert("s-work-00001", ws_p, "worktree", "/y", "W", "m", None, "idle", None)
    assert code_svc.row("s-work-00001")["space_id"] == WS
    assert [r["id"] for r in code_svc.list_rows("alice")] == ["s-personal-01"]
    assert [r["id"] for r in code_svc.list_rows(SC, space_id=WS)] == ["s-work-00001"]
    with pytest.raises(Exception):
        code_svc.owned("s-personal-01", ws_p)


# ── forge connections: a space links a saved one, the token is never copied ──

from test_code_forges import ALICE, BOB, FJ_TOKEN, GH_TOKEN, env  # noqa: E402,F401
from test_repo_inventory import forge_world  # noqa: E402,F401


def test_space_links_a_saved_connection(client, fake, world, forge_world, tmp_path):  # noqa: F811
    fake.routes[f"GET mem0/v1/internal/spaces/{WS}/projects"] = lambda req: httpx.Response(
        200, json={"projects": []})
    conns = _ok(client.get("/v1/code/connections", headers=ALICE))["connections"]
    gh = next(c for c in conns if c["provider"] == "github")
    assert _ok(client.get(f"/v1/code/connections?space_id={WS}", headers=ALICE))["connections"] == []
    # a member who is not owner/admin cannot add tools to the space
    MEMBERS["alice"] = ("member", "all", [])
    spaces.reset_cache()
    try:
        r = client.post(f"/v1/code/connections/{gh['id']}/spaces", headers=ALICE, json={"space_id": WS})
        assert r.status_code == 403
    finally:
        MEMBERS["alice"] = ("owner", "all", [])
        spaces.reset_cache()
    r = client.post(f"/v1/code/connections/{gh['id']}/spaces", headers=ALICE, json={"space_id": WS})
    assert r.status_code == 201, r.text
    link = r.json()
    assert link["space_id"] == WS and link["linked"] is True and GH_TOKEN not in r.text
    assert client.post(f"/v1/code/connections/{gh['id']}/spaces", headers=ALICE,
                       json={"space_id": WS}).status_code == 409
    raw = forges._q("SELECT * FROM code_connections WHERE id=?", (link["id"],))[0]
    assert raw["owner"] == SC and raw["token_enc"] == "" and raw["linked_from"] == gh["id"]
    assert forges.token_of(raw) == GH_TOKEN                       # read from alice's row
    assert world["audit"][-1] == {"as_user": "alice", "action": "connection.link", "target": link["id"],
                                  "detail": {"provider": "github", "login": "alice-gh"}}
    listed = _ok(client.get(f"/v1/code/connections?space_id={WS}", headers=ALICE))
    assert [c["id"] for c in listed["connections"]] == [link["id"]] and listed["can_manage"] is True
    assert link["id"] not in [c["id"] for c in _ok(client.get("/v1/code/connections", headers=ALICE))["connections"]]
    # the work space's inventory uses the space's connections only
    inv = _ok(client.get(f"/v1/code/repo-inventory?space_id={WS}", headers=ALICE))
    assert [c["id"] for c in inv["connections"]] == [link["id"]]
    # a non-member: 404; deleting the saved connection removes the link
    assert client.get(f"/v1/code/connections?space_id={WS}", headers=BOB).status_code in (403, 404)
    assert _ok(client.delete(f"/v1/code/connections/{gh['id']}", headers=ALICE)) == {"deleted": True}
    assert forges.space_rows(WS) == []
    assert world["audit"][-1]["action"] == "connection.unlink"


def test_work_tool_calls_use_the_space_connectors(world):
    """A work space's tool servers get the SPACE's connectors (its scope),
    never the person's own credentials (design §2.7)."""
    from assist import caller
    assert caller.acting_user(_ws_principal("alice")) == SC
    alice = Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice")
    assert caller.acting_user(alice) == "alice"


# ── SPEC §245: the picker and the copy of an agent into a space ──────────────

def test_agent_catalogue_in_a_space_is_the_spaces(client, fake, world, mcp_env):
    s = _ok(_add_server(client, H("alice"), mcp_env, "Lavoro notes"))
    p = _ok(_add_server(client, H("alice", False), mcp_env, "Personale"))
    asyncio.run(registry.refresh(s["id"]))
    asyncio.run(registry.refresh(p["id"]))
    work = {t["name"] for t in _ok(client.get("/v1/agents/tools", headers=H("bob")))["tools"]}
    mine = {t["name"] for t in _ok(client.get("/v1/agents/tools", headers=H("alice", False)))["tools"]}
    assert "web_search" in work and "task_list" not in work       # personal tools are refused in a space
    assert "task_list" in mine
    assert any(n.startswith(f"mcp__{s['slug']}__") for n in work)
    assert not any(n.startswith(f"mcp__{p['slug']}__") for n in work)
    assert not any(n.startswith(f"mcp__{s['slug']}__") for n in mine)
    assert not any(n.startswith("device:") and n != "device:set_timer" for n in work)


def test_agent_exposes_its_space(client, fake, world):
    a = _ok(client.post("/v1/agents", headers=H("alice"), json={"name": "Di lavoro"}))
    b = _ok(client.post("/v1/agents", headers=H("alice", False), json={"name": "Mio"}))
    assert a["space_id"] == WS and b["space_id"] is None


def test_copy_to_space_is_a_copy_without_personal_data(client, fake, world):
    src = _ok(client.post("/v1/agents", headers=H("alice", False), json={
        "name": "Mio", "instructions": "Be brief.", "visibility": "everyone",
        "tools": ["web_search", "task_list", "device:call", "device:set_timer", "oapi__mine__*"],
        "knowledge": [{"type": "document", "id": "private-doc"}],
        "autonomy": "propose", "alias": "mine", "callable": True, "can_consult": True,
        "budget": {"monthly": 3}}))
    assert src["autonomy"] == "propose"
    r = client.post(f"/v1/agents/{src['id']}/copy-to-space", headers=H("alice", False), json={"space_id": WS})
    cp = _ok(r)
    assert cp["id"] != src["id"] and cp["space_id"] == WS and cp["owner"] == SC
    assert cp["knowledge"] == [] and cp["visibility"] == "private" and cp["instructions"] == "Be brief."
    assert cp["tools"] == ["web_search", "device:set_timer"]
    # SPEC §264: autonomy, alias, consult flags and budget never travel into a space (an admin sets them there)
    assert (cp["autonomy"], cp["alias"], cp["callable"], cp["can_consult"], cp["budget"]) == ("off", None, False, False, None)
    assert set(cp["unmapped_tools"]) == {"task_list", "device:call", "oapi__mine__*"}
    # the source is untouched and still invisible in the space; the copy is invisible outside it
    assert _ok(client.get(f"/v1/agents/{src['id']}", headers=H("alice", False)))["knowledge"]
    assert client.get(f"/v1/agents/{src['id']}", headers=H("bob")).status_code == 404
    assert client.get(f"/v1/agents/{cp['id']}", headers=H("alice", False)).status_code == 404
    assert _ok(client.get(f"/v1/agents/{cp['id']}", headers=H("bob")))["name"] == "Mio"


def test_copy_to_space_refusals(client, fake, world):
    src = _ok(client.post("/v1/agents", headers=H("alice", False), json={"name": "Mio"}))
    # not a member
    assert client.post(f"/v1/agents/{src['id']}/copy-to-space", headers=H("dave", False),
                       json={"space_id": WS}).status_code in (403, 404)
    # from inside a space
    assert client.post(f"/v1/agents/{src['id']}/copy-to-space", headers=H("alice"),
                       json={"space_id": WS}).status_code in (404, 422)
    # somebody else's agent
    other = _ok(client.post("/v1/agents", headers=H("bob", False), json={"name": "Di bob", "visibility": "everyone"}))
    assert client.post(f"/v1/agents/{other['id']}/copy-to-space", headers=H("alice", False),
                       json={"space_id": WS}).status_code in (403, 404)
    # a project-scoped member creates nothing in the space
    assert client.post(f"/v1/agents/{src['id']}/copy-to-space", headers=H("carol", False),
                       json={"space_id": WS}).status_code in (403, 404)
    # an unknown space
    assert client.post(f"/v1/agents/{src['id']}/copy-to-space", headers=H("alice", False),
                       json={"space_id": "ws_01JZZZZZZZZZZZZZZZZZZZZZZZ"}).status_code in (403, 404)


def test_space_agent_saved_before_the_picker_filter_still_saves(client, fake, world):
    """A space agent that lists a tool the space refuses (made before SPEC §245) must
    keep saving: the picker is filtered, the validation is not."""
    from assist.agents import service as agents_service
    a = agents_service.store().create(SC, {"name": "Vecchio", "tools": ["task_list", "web_search"]},
                                      space_id=WS, created_by="alice")
    r = client.patch(f"/v1/agents/{a['id']}", headers=H("alice"),
                     json={"tools": ["task_list", "web_search"], "name": "Vecchio 2"})
    assert r.status_code == 200, r.text
    assert r.json()["tools"] == ["task_list", "web_search"]


def test_studio_draft_runs_as_the_draft_in_a_space_but_not_for_a_project_member(client, fake, world):
    d = {"name": "Prova", "instructions": "Be brief.", "tools": ["web_search"]}
    r = _ok(_turn(client, fake, H("bob"), "ciao", agent_draft=d))
    assert r["timings"].get("agent") == "draft"
    conv = _project_chat(client, _folder(client, "carol"), who="carol")
    r = _ok(_turn(client, fake, H("carol"), "ciao", agent_draft=d, conversation_id=conv["id"]))
    assert r["timings"].get("agent") != "draft"          # project-scoped: plain ERI, as before
