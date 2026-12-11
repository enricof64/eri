# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811
"""SPEC §880: capability classes of a scheduled job (`read` | `inbox` | `propose`), the `inbox` autonomy level, the
inbox allowlist enforced by tool NAME in the unattended loop, and `ticket_open`.
Fictional people: alice and carol."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from conftest import bearer

from assist import llm, notify, orchestrator, unattended
from assist.agents import autonomy
from assist.schedules import capability, runner, store as sstore
from assist.tickets import inbox as ticket_open
from assist.tools import REGISTRY, ServerTool
from test_agent_autonomy import HA, HC, connect, env, new_agent, writes  # noqa: F401  (fixtures and helpers)
from test_schedules import at, create

PARAMS = {"type": "object", "properties": {"title": {"type": "string"}, "text": {"type": "string"},
                                           "list": {"type": "string"}, "user_id": {"type": "string"},
                                           "labels": {"type": "array", "items": {"type": "string"}},
                                           "description": {"type": "string"}, "shared_with": {"type": "string"}}}
INBOX = ("task_add", "journal_note", "ticket_open")
EFFECTFUL = ("mail_send", "home_control", "azione_server", "nextcloud_delete", "share_create", "task_update",
             "wiki_update", "code_task", "mail_reply", "paperless_upload")


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("SCHEDULES_INBOX", "1")
    for k in ("SCHEDULES_INBOX_TASKS", "SCHEDULES_INBOX_NOTES", "SCHEDULES_INBOX_TICKETS"):
        monkeypatch.delenv(k, raising=False)


@pytest.fixture
def stubs(monkeypatch):
    """Every inbox tool and every effectful tool is a recorder: what ran is what the loop let through."""
    calls = []

    async def handler(ctx, args):
        calls.append(ctx.__dict__.get("_name") or "?")
        return "done"

    def make(name):
        async def h(ctx, args):
            calls.append((name, dict(args)))
            return f"{name} done"
        return ServerTool(name, "t", PARAMS, h, idempotency="key")

    for n in INBOX + EFFECTFUL:
        monkeypatch.setitem(REGISTRY, n, make(n))
    return calls


def run_job(client, fake, replies, *, capability_=None, agent_id=None):
    t = at(2026, 10, 12, 8, 0)
    kw = {}
    if capability_:
        kw["capability"] = capability_
    if agent_id:
        kw["agent_id"] = agent_id
    d = create(client, **kw)
    sstore.update(d["id"], {"next_run": t})
    runner.tick(t)
    for r in replies:
        fake.llm_reply(*r) if isinstance(r, tuple) else fake.llm_reply(r)
    asyncio.run(runner.run_pending(t))
    return d, sstore.runs_for(d["id"], 1)[0]


def offered(fake):
    return {x["function"]["name"] for x in (fake.llm_requests[0].get("tools") or [])}


# ── the table: lower of the job's class and the agent's level ───────────────

@pytest.mark.parametrize("job,agent,eff,lvl", [
    (None, None, None, None), (None, "off", None, None), (None, "read", None, "read"),
    (None, "inbox", None, "read"), (None, "propose", None, "propose"), (None, "act", None, "act"),
    ("read", None, "read", None), ("inbox", None, "inbox", None), ("propose", None, "propose", None),
    ("read", "off", "read", None), ("inbox", "off", "inbox", None), ("propose", "off", "propose", None),
    ("read", "read", "read", "read"), ("inbox", "read", "read", "read"), ("propose", "read", "read", "read"),
    ("read", "inbox", "read", "read"), ("inbox", "inbox", "inbox", "inbox"), ("propose", "inbox", "inbox", "inbox"),
    ("read", "propose", "read", "read"), ("inbox", "propose", "inbox", "inbox"), ("propose", "propose", "propose", "propose"),
    ("inbox", "act", "inbox", "inbox"), ("propose", "act", "propose", "act"),
    ("act", "propose", None, "propose"), ("root", None, None, None),           # `act` and nonsense are not classes
])
def test_effective_class_and_run_level_table(on, job, agent, eff, lvl):
    assert capability.effective(job, agent) == eff
    assert capability.run_level(job, agent) == lvl


def test_switch_off_ignores_every_stored_class(monkeypatch):
    monkeypatch.delenv("SCHEDULES_INBOX", raising=False)
    assert capability.effective("inbox", None) is None and capability.run_level("inbox", "propose") == "propose"
    assert autonomy.effective({"autonomy": "inbox"}) == "read"          # a stored `inbox` is held to `read`


def test_the_allowlist_is_exactly_three_tools():
    assert set(capability.INBOX_TOOLS) == {"task_add", "journal_note", "ticket_open"}
    assert set(capability.CLASSES) == {"read", "inbox", "propose"}      # `act` is not a job class


# ── API: field, validation, rights ──────────────────────────────────────────

def test_class_is_off_by_default_and_validated(client, env, on, monkeypatch):
    monkeypatch.delenv("SCHEDULES_INBOX")
    r = client.post("/v1/schedules", headers=HA, json={"name": "n", "prompt": "p", "schedule": {"kind": "daily", "time": "08:00"},
                                                      "capability": "inbox"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "schedule.capability_disabled"
    assert "capability" not in create(client)                         # additive: absent while off
    monkeypatch.setenv("SCHEDULES_INBOX", "1")
    d = create(client, capability="inbox")
    assert d["capability"] == "inbox" and "tasks" in d["capability_label"]
    assert client.get(f"/v1/schedules/{d['id']}", headers=HA).json()["capability"] == "inbox"
    for bad in ("act", "root", "INBOX "):
        r = client.post("/v1/schedules", headers=HA, json={"name": "n", "prompt": "p", "schedule": {"kind": "daily", "time": "08:00"},
                                                          "capability": bad})
        assert r.status_code == 422, bad
    assert client.patch(f"/v1/schedules/{d['id']}", headers=HA, json={"capability": "act"}).status_code == 422
    assert client.patch(f"/v1/schedules/{d['id']}", headers=HA, json={"capability": None}).json()["capability"] is None
    assert create(client)["capability"] is None                       # no class = today's job


def test_a_crew_takes_no_class(client, env, on):
    r = client.post("/v1/schedules", headers=HA, json={"name": "n", "prompt": "p", "schedule": {"kind": "daily", "time": "08:00"},
                                                      "capability": "inbox", "agent_id": "crew:cr_0123456789ab"})
    assert r.status_code == 422


def test_inbox_class_is_personal_only(on):
    from assist.errors import ApiError
    from assist.schedules.routes import _capability_ok
    ws = SimpleNamespace(space=SimpleNamespace(id="ws1"))
    with pytest.raises(ApiError) as e:
        _capability_ok(ws, "inbox", None)
    assert e.value.code == "schedule.capability_personal_only"
    assert _capability_ok(ws, "read", None) == "read"


def test_another_person_cannot_see_or_change_the_class(client, env, on):
    d = create(client, capability="inbox")
    assert client.get(f"/v1/schedules/{d['id']}", headers=HC).status_code == 404
    assert client.patch(f"/v1/schedules/{d['id']}", headers=HC, json={"capability": "read"}).status_code == 404
    assert client.get("/v1/schedules", headers=HC).json()["schedules"] == []
    assert client.get(f"/v1/schedules/{d['id']}", headers=HA).json()["capability"] == "inbox"


def test_agent_level_inbox_needs_the_switch(client, env, monkeypatch):
    a = new_agent(client)
    monkeypatch.delenv("SCHEDULES_INBOX", raising=False)
    r = client.patch(f"/v1/agents/{a['id']}", headers=HA, json={"autonomy": "inbox"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "agents.autonomy_inbox_disabled"
    assert "inbox" not in client.get("/v1/agents/tools", headers=HA).json()["autonomy"]["levels"]
    monkeypatch.setenv("SCHEDULES_INBOX", "1")
    assert client.patch(f"/v1/agents/{a['id']}", headers=HA, json={"autonomy": "inbox"}).json()["autonomy"] == "inbox"
    levels = client.get("/v1/agents/tools", headers=HA).json()["autonomy"]["levels"]
    assert levels.index("read") < levels.index("inbox") < levels.index("propose")


# ── one test per allowlist entry, through a real scheduled run ──────────────

@pytest.mark.parametrize("tool,args,summary", [
    ("task_add", {"title": "Pay the water bill tomorrow"}, "Pay the water bill"),
    ("journal_note", {"text": "Seen a duplicate invoice"}, "Seen a duplicate invoice"),
    ("ticket_open", {"title": "Backup job fails", "description": "It failed twice this week."}, "Backup job fails"),
])
def test_each_inbox_tool_runs_only_for_an_inbox_job_and_is_recorded(client, fake, env, on, stubs, tool, args, summary):
    d, run = run_job(client, fake, [("", [(tool, args)]), "Did one thing."], capability_="inbox")
    assert tool in offered(fake)
    assert [c[0] for c in stubs] == [tool] and run["status"] == "ok"
    acts = json.loads(run["actions"])                                  # in the run history
    assert acts[0]["tool"] == tool and acts[0]["ok"] is True and summary in acts[0]["summary"]
    shown = client.get(f"/v1/schedules/{d['id']}/runs", headers=HA).json()["runs"][0]
    assert shown["actions"][0]["tool"] == tool


@pytest.mark.parametrize("tool,args", [
    ("task_add", {"title": "x"}), ("journal_note", {"text": "x"}),
    ("ticket_open", {"title": "x", "description": "y"}),
])
@pytest.mark.parametrize("cls", [None, "read", "propose"])
def test_no_other_class_runs_an_inbox_tool(client, fake, env, on, stubs, tool, args, cls):
    d, run = run_job(client, fake, [("", [(tool, args)]), "Nothing done."], capability_=cls)
    assert tool not in offered(fake)                                   # not even offered
    assert stubs == [] and run["actions"] is None


def test_inbox_class_with_the_switch_off_is_today(client, fake, env, on, stubs, monkeypatch):
    d = create(client, capability="inbox")
    monkeypatch.delenv("SCHEDULES_INBOX")
    t = at(2026, 10, 12, 8, 0)
    sstore.update(d["id"], {"next_run": t})
    runner.tick(t)
    fake.llm_reply("", [("task_add", {"title": "x"})])
    fake.llm_reply("ok")
    asyncio.run(runner.run_pending(t))
    assert "task_add" not in offered(fake) and stubs == []


def test_caps_are_per_run_and_parallel_calls_cannot_overshoot(client, fake, env, on, stubs):
    d, run = run_job(client, fake, [("", [("task_add", {"title": f"t{i}"}) for i in range(7)]
                                     + [("journal_note", {"text": f"n{i}"}) for i in range(4)]
                                     + [("ticket_open", {"title": f"k{i}", "description": "d"}) for i in range(3)]),
                                    "Done."], capability_="inbox")
    ran = [c[0] for c in stubs]
    assert ran.count("task_add") == 5 and ran.count("journal_note") == 3 and ran.count("ticket_open") == 2
    acts = json.loads(run["actions"])
    assert sum(1 for a in acts if a.get("refused")) == 2 + 1 + 1
    assert any("limit for this run" in a["result"] for a in acts if a.get("refused"))


def test_cap_env_changes_and_zero_turns_the_tool_off(client, fake, env, on, stubs, monkeypatch):
    monkeypatch.setenv("SCHEDULES_INBOX_TASKS", "1")
    monkeypatch.setenv("SCHEDULES_INBOX_NOTES", "0")
    d, run = run_job(client, fake, [("", [("task_add", {"title": "a"}), ("task_add", {"title": "b"})]), "ok"], capability_="inbox")
    assert [c[0] for c in stubs] == ["task_add"] and "journal_note" not in offered(fake)


def test_task_add_is_pinned_to_the_persons_own_list_and_tagged(client, fake, env, on, stubs):
    d, run = run_job(client, fake, [("", [("task_add", {"title": "ok", "labels": ["a"]}),
                                          ("task_add", {"title": "shared", "list": "Home"}),
                                          ("task_add", {"title": "shared2", "shared_with": "Carol"}),
                                          ("task_add", {"title": "secret", "description": "token sk-abcdefghijklmnop1234567890abcd"})]),
                                    "ok"], capability_="inbox")
    assert [c[1]["title"] for c in stubs] == ["ok"]
    assert stubs[0][1]["labels"][0] == "a" and stubs[0][1]["labels"][-1] == "job-" + d["id"]
    acts = json.loads(run["actions"])
    assert len([a for a in acts if a.get("refused")]) == 3


def test_journal_note_is_the_owners_own_and_titled_with_the_job(client, fake, env, on, stubs):
    d, run = run_job(client, fake, [("", [("journal_note", {"text": "hello", "user_id": "family"}),
                                          ("journal_note", {"text": "mine", "user_id": "alice"})]), "ok"], capability_="inbox")
    assert len(stubs) == 1 and stubs[0][1]["text"] == "[Expenses review] mine" and "user_id" not in stubs[0][1]


@pytest.mark.parametrize("name", EFFECTFUL)
@pytest.mark.parametrize("cls", [None, "read", "inbox", "propose"])
def test_everything_else_is_never_offered_nor_run_unattended(client, fake, env, on, stubs, name, cls):
    d, run = run_job(client, fake, [("", [(name, {"title": "x", "text": "x"})]), "Described it."], capability_=cls)
    assert name not in offered(fake)
    assert stubs == [], f"{name} must not run unattended (class {cls})"


@pytest.mark.parametrize("name", EFFECTFUL)
def test_the_loop_refuses_an_effectful_tool_even_if_a_caller_offered_it(monkeypatch, stubs, name):
    """Enforcement is by NAME in the loop, not only by what is offered."""
    ran = []
    replies = [{"message": {"content": "", "tool_calls": [{"id": "c1", "function": {"name": name, "arguments": "{}"}},
                                                          {"id": "c2", "function": {"name": "weather", "arguments": "{}"}}]}},
               {"message": {"content": "Report."}}]
    sent = []

    async def chat(messages, tools, model, max_tokens=None, timeout=None):
        sent.append(messages)
        return replies[len(sent) - 1]

    async def exec_tool(ctx, call):
        ran.append(call["function"]["name"])
        return call["id"], call["function"]["name"], "ok", True, 1

    monkeypatch.setattr(llm, "chat", chat)
    monkeypatch.setattr(orchestrator, "_exec_tool", exec_tool)
    ctx = SimpleNamespace(background=[], speculative=None, extra_tools={}, channel={"capability": "inbox"})
    guard = capability.Inbox("j1", "Job", "alice")
    text, _s, used = asyncio.run(unattended.run(ctx, [], [{"type": "function"}], ["weather", name], "m", 3, 100, inbox=guard))
    assert text == "Report." and ran == ["weather"]                  # the refused call never reached the dispatcher
    assert any(a.get("refused") and a["tool"] == name for a in guard.actions)
    tool_msgs = [m for m in sent[1] if m.get("role") == "tool"]
    assert len(tool_msgs) == 2 and "not allowed in an unattended run" in tool_msgs[0]["content"]


@pytest.mark.parametrize("name", INBOX)
def test_without_a_guard_the_loop_never_runs_an_inbox_tool(monkeypatch, name):
    ran = []
    replies = [{"message": {"content": "", "tool_calls": [{"id": "c1", "function": {"name": name, "arguments": "{}"}}]}},
               {"message": {"content": "R"}}]
    n = []

    async def chat(messages, tools, model, max_tokens=None, timeout=None):
        n.append(1)
        return replies[len(n) - 1]

    async def exec_tool(ctx, call):
        ran.append(call["function"]["name"])
        return call["id"], call["function"]["name"], "ok", True, 1

    monkeypatch.setattr(llm, "chat", chat)
    monkeypatch.setattr(orchestrator, "_exec_tool", exec_tool)
    ctx = SimpleNamespace(background=[], speculative=None, extra_tools={}, channel={})
    asyncio.run(unattended.run(ctx, [], [{"type": "function"}], [name], "m", 3, 100))      # offered, but no inbox guard
    assert ran == []


# ── MCP writes keep their gate ──────────────────────────────────────────────

def test_an_mcp_write_under_an_inbox_job_stays_a_phone_approval_and_an_agent_proposes(client, fake, env, on, stubs):
    connect(client, env)
    plain = run_job(client, fake, [("", [("mcp__notes__create_note", {"text": "pay it"})]), "ok"], capability_="inbox")
    assert not writes()                                                # not executed on plain ERI: a phone approval
    a = new_agent(client, tools=["mcp__notes__*", "task_add"])
    client.patch(f"/v1/agents/{a['id']}", headers=HA, json={"autonomy": "propose"})
    d, run = run_job(client, fake, [("", [("mcp__notes__create_note", {"text": "pay it later"}), ("task_add", {"title": "t"})]), "ok"],
                     capability_="inbox", agent_id=a["id"])
    assert not writes() and [c[0] for c in stubs] == ["task_add"]
    props = client.get(f"/v1/agents/{a['id']}/proposals", headers=HA).json()["results"]
    assert len(props) == 1 and props[0]["status"] == "pending"


def test_the_agent_caps_the_job(client, fake, env, on, stubs):
    a = new_agent(client, tools=["task_add"])
    client.patch(f"/v1/agents/{a['id']}", headers=HA, json={"autonomy": "read"})
    d, run = run_job(client, fake, [("", [("task_add", {"title": "t"})]), "ok"], capability_="inbox", agent_id=a["id"])
    assert "task_add" not in offered(fake) and stubs == []             # the lower of the two: `read`


def test_no_class_keeps_todays_propose_agent(client, fake, env, on, stubs):
    connect(client, env)
    a = new_agent(client, tools=["mcp__notes__*", "task_add"])
    client.patch(f"/v1/agents/{a['id']}", headers=HA, json={"autonomy": "propose"})
    d, run = run_job(client, fake, [("", [("mcp__notes__create_note", {"text": "x"}), ("task_add", {"title": "t"})]), "ok"],
                     agent_id=a["id"])
    assert not writes() and stubs == []
    assert len(client.get(f"/v1/agents/{a['id']}/proposals", headers=HA).json()["results"]) == 1


def test_an_inbox_agent_without_a_job_class_only_reads(client, fake, env, on, stubs):
    a = new_agent(client, tools=["task_add"])
    client.patch(f"/v1/agents/{a['id']}", headers=HA, json={"autonomy": "inbox"})
    d, run = run_job(client, fake, [("", [("task_add", {"title": "t"})]), "ok"], agent_id=a["id"])
    assert "task_add" not in offered(fake) and stubs == []


def test_an_inbox_agent_with_an_inbox_job_does_the_inbox_things(client, fake, env, on, stubs):
    a = new_agent(client, tools=["task_add"])
    client.patch(f"/v1/agents/{a['id']}", headers=HA, json={"autonomy": "inbox"})
    d, run = run_job(client, fake, [("", [("task_add", {"title": "t"})]), "ok"], capability_="inbox", agent_id=a["id"])
    assert [c[0] for c in stubs] == ["task_add"]


# ── undo log ────────────────────────────────────────────────────────────────

def test_an_inbox_action_is_written_to_the_undo_log(client, fake, env, on, stubs, tmp_path, monkeypatch):
    monkeypatch.setenv("UNDO_LOG", "1")
    monkeypatch.setenv("UNDO_LOG_STORE", str(tmp_path / "undo.sqlite"))
    d, run = run_job(client, fake, [("", [("task_add", {"title": "pay"}), ("journal_note", {"text": "n"}),
                                          ("ticket_open", {"title": "k", "description": "d"})]), "ok"], capability_="inbox")
    import sqlite3
    rows = sqlite3.connect(tmp_path / "undo.sqlite").execute("SELECT tool, person, cls, status FROM undo_log ORDER BY id").fetchall()
    assert sorted(r[0] for r in rows) == ["journal_note", "task_add", "ticket_open"]
    assert all(r[1] == "alice" and r[3] == "done" for r in rows)
    assert {r[0]: r[2] for r in rows}["ticket_open"] == "reversible"


# ── ticket_open ─────────────────────────────────────────────────────────────

class FakeTickets:
    def __init__(self):
        self.calls = []
        self.open = True

    async def __call__(self, method, path, *, as_user, via="eri", params=None, json=None, headers=None, timeout=15.0):
        self.calls.append({"method": method, "path": path, "as_user": as_user, "via": via, "json": json})
        if method == "POST" and path.endswith("/tickets"):
            return {"id": "tk_1", "key": "ACME-1"}
        if method == "GET":
            return {"id": "tk_1", "key": "ACME-1", "status_category": "started" if self.open else "done"}
        return {}


@pytest.fixture
def tk(monkeypatch, tmp_path, on):
    from assist.tickets import client as tclient
    from assist.tools import code_task
    monkeypatch.setenv("INBOX_TICKETS_STORE", str(tmp_path / "inbox_tickets.sqlite"))
    fx = FakeTickets()
    monkeypatch.setattr(tclient, "call", fx)
    cands = [{"id": "p1", "name": "Acme", "slug": "acme", "space_id": "sp_own", "space_name": "", "personal": True},
             {"id": "p2", "name": "Shared", "slug": "shared", "space_id": "sp_team", "space_name": "Team", "personal": False}]

    async def candidates(p):
        return cands

    monkeypatch.setattr(code_task, "candidates", candidates)
    spawned = []
    monkeypatch.setattr(ticket_open, "_spawn", lambda *a: spawned.append(a))
    monkeypatch.setenv("AGENT_TICKET_PROJECT", "acme")
    fx.spawned = spawned
    return fx


def tctx(**ch):
    from assist.auth import Principal
    from assist.tools import ToolContext
    p = Principal("alice", ("alice",), "schedule:j1", "alice")
    return ToolContext(principal=p, user_text="", channel={"channel": "schedule", "schedule_id": "j1", "capability": "inbox",
                                                           "job_name": "Weekly check", **ch})


def call_open(ctx, **a):
    return asyncio.run(ticket_open._handle(ctx, {"title": "Backup fails", "description": "Failed twice.", **a}))


def test_ticket_open_is_offered_to_a_schedule_principal_only(on):
    from assist.auth import Principal
    assert ticket_open.offered(Principal("alice", ("alice",), "schedule:j1", "alice"))
    assert not ticket_open.offered(Principal("alice", ("alice",), "app-alice", "alice"))
    assert not ticket_open.offered(Principal("alice", ("alice",), "channel:whatsapp", "alice"))
    assert not ticket_open.offered(Principal("family", ("family",), "schedule:j1", "family"))


def test_ticket_open_creates_as_the_person_assigned_to_eri_and_starts_the_investigation(tk):
    out = call_open(tctx())
    assert "ACME-1" in out
    c = tk.calls[0]
    assert c["as_user"] == "alice" and c["via"] == "eri:job" and c["path"].endswith("/projects/p1/tickets")
    assert c["json"]["assignee"] == "agent:eri" and "agent:eri" in c["json"]["labels"] and "job-inbox" in c["json"]["labels"]
    assert len(tk.spawned) == 1 and tk.spawned[0][4] == ""             # the Code agent investigates


def test_ticket_open_not_in_a_chat_nor_without_the_inbox_run(tk):
    assert asyncio.run(ticket_open._handle(tctx(capability="read"), {"title": "a", "description": "b"})) == "Tool not available here."
    assert tk.calls == []


def test_ticket_open_names_one_of_the_persons_agents_or_refuses(tk, client, env):
    a = new_agent(client, name="Detective")
    out = call_open(tctx(), agent="detective")
    assert "Detective" in out or "detective" in out
    assert tk.spawned[-1][4] == a["id"]
    assert "No agent of the person" in call_open(tctx(), title="Other", agent="nobody")


def test_ticket_open_dedupes_an_open_title_with_a_comment_and_reopens_when_closed(tk):
    call_open(tctx())
    out = call_open(tctx())
    assert "added a comment" in out and tk.calls[-1]["path"].endswith("/tickets/tk_1/comments")
    assert sum(1 for c in tk.calls if c["method"] == "POST" and c["path"].endswith("/tickets")) == 1
    tk.open = False
    assert "opened" in call_open(tctx())
    assert sum(1 for c in tk.calls if c["method"] == "POST" and c["path"].endswith("/tickets")) == 2


def test_ticket_open_daily_cap_per_job(tk, monkeypatch):
    monkeypatch.setenv("SCHEDULES_INBOX_TICKETS_PER_DAY", "2")
    for i in range(2):
        assert "opened" in call_open(tctx(), title=f"Problem {i}")
    assert "Limit reached" in call_open(tctx(), title="Problem 3")
    assert "opened" in asyncio.run(ticket_open._handle(tctx(schedule_id="j2"), {"title": "Problem 3", "description": "x"}))


def test_ticket_open_refuses_secrets_masks_contacts_and_private_data_into_shared_projects(tk):
    assert "secret" in call_open(tctx(), description="the key is sk-abcdefghijklmnop1234567890abcd")
    assert tk.calls == []
    call_open(tctx(), title="Contact", description="write to bob@example.com or +1 555 0100 0100")
    body = tk.calls[0]["json"]["body"]
    assert "bob@example.com" not in body and "[email]" in body
    ctx = tctx()
    ctx.private_read = True
    assert "personal space" in asyncio.run(ticket_open._handle(ctx, {"title": "Leak", "description": "d", "project": "shared"}))
    assert "opened" in asyncio.run(ticket_open._handle(ctx, {"title": "Fine", "description": "d", "project": "acme"}))


def test_the_investigation_is_read_only_posts_a_strategy_and_notifies(tk, monkeypatch):
    seen = {}

    async def loop(p, sch, agent, c, cid, usage=None, run_id=""):
        seen["sch"] = sch
        return "Strategy: restart nothing, check the disk first.", 2, [], "m"

    sent = []

    async def notify_(user, payload, channel=None, *, category=None, source=None, app=None):
        sent.append((user, payload))
        return notify.DeliveryResult(user_id=user, category="job", requested="push", delivered=True, notification_id="n")

    monkeypatch.setattr(runner, "_loop", loop)
    monkeypatch.setattr(notify, "notify", notify_)
    monkeypatch.setattr(ticket_open, "_SEM", None)
    from assist.auth import Principal
    p = Principal("alice", ("alice",), "schedule:j1", "alice")
    asyncio.run(ticket_open._investigate(p, {"id": "tk_1", "key": "ACME-1", "title": "Backup fails", "body": "b"}, "sp_own", "alice", ""))
    assert seen["sch"]["capability"] == "read"                          # never able to open tickets itself
    com = tk.calls[-1]
    assert com["path"].endswith("/tickets/tk_1/comments") and com["json"]["as_eri"] is True and "Strategy" in com["json"]["body"]
    assert sent[0][0] == "alice" and sent[0][1]["deep_link"] == "brain://work/tickets/tk_1"


def test_a_failed_investigation_says_so_on_the_ticket(tk, monkeypatch):
    async def loop(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(runner, "_loop", loop)
    monkeypatch.setattr(notify, "notify", lambda *a, **k: asyncio.sleep(0))
    monkeypatch.setattr(ticket_open, "_SEM", None)
    from assist.auth import Principal
    asyncio.run(ticket_open._investigate(Principal("alice", ("alice",), "schedule:j1", "alice"),
                                         {"id": "tk_1", "key": "ACME-1", "title": "t", "body": "b"}, "sp_own", "alice", ""))
    assert "did not complete" in tk.calls[-1]["json"]["body"]
