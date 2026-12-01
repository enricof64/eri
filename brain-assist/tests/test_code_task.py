# SPDX-License-Identifier: AGPL-3.0-only
"""`code_task`: ERI Chat starts an ERI Code session on a project (SPEC §144).

* the project is found by name/slug among the person's projects (one list);
  ambiguous or unknown → the model is told to ask, nothing starts;
* nothing starts before the phone approval; the card says project, task, mode;
* on approval the ERI Code routes open the session: the project's primary,
  the mode asked (default Semi-auto), no host tools, the task as first message;
* the first finished run posts its summary (files, PR) into the same chat and
  the push opens that chat, not the session; denial/expiry close the task;
* limits (`CODE_TASKS_MAX`), permissions (code flag, membership, spaces).
Fictional people and projects only (alice, bob, carol, dave; «Acme», «Beta»)."""
import asyncio
import json
import time

import httpx
import pytest

from test_spaces_code import GH, P1, P2, SC, WS, H, _principal, world  # noqa: F401 - the fixture

from assist import approvals, bgtasks, steps
from assist.code import service as svc
from assist.history import service as history
from assist.tools import REGISTRY, ToolContext
from assist.tools import code_task as ct


@pytest.fixture
def chat(world, monkeypatch, tmp_path):  # noqa: F811 - the imported fixture
    monkeypatch.setenv("BG_STORE", str(tmp_path / "bg.sqlite"))
    monkeypatch.setenv("BG_WORKER", "0")
    monkeypatch.delenv("CODE_TASKS_MAX", raising=False)
    monkeypatch.delenv("CODE_TASK_DEFAULT_MODE", raising=False)
    return world


class Steps:
    def __init__(self):
        self.put_ = []

    async def put(self, s):
        self.put_.append(s)


def _conv(who="bob"):
    return history.store().create_conversation(SC, "app", space_id=WS, author=who, visibility="private")


def _ctx(who="bob", conv=None, space=True):
    p = _principal(who, space)
    conv = conv if conv is not None else _conv(who)
    c = ToolContext(principal=p, channel={"client": "chat"},
                    conversation={"id": conv["id"], "owner": conv["owner"]} if conv else None)
    c.steps = Steps()
    return c


def _call(ctx, **args):
    return asyncio.run(ct._handle(ctx, args))


def _tasks():
    return bgtasks._exec("SELECT * FROM bg_tasks WHERE origin='code_task' ORDER BY created")


def _approval(row):
    return approvals.get(json.loads(row["meta"])["approval_id"])


def _notes(cid):
    conv = history.store().get_conversation(cid)
    return [m for m in history.store().branch(cid, conv.get("current_leaf_id"))
            if (m.get("meta") or {}).get("kind") == "background_task"]


def _sessions(w):
    return w["runner"].of("POST", "/sessions")


# ── resolution ───────────────────────────────────────────────────────────────

def test_offered_only_to_who_may_use_code(chat):
    assert ct.offer(_principal("bob"), None, "chat") == [ct.NAME]
    assert ct.offer(_principal("dave"), None, "chat") == []          # member without the code flag
    assert ct.offer(_principal("bob"), None, "assist") == []          # no chat to show the card
    assert ct.offer(_principal("bob"), ["ask_brain"], "chat") == []   # a closed channel profile
    assert ct.offer(_principal("bob", space=False), None, "chat") == []  # bob owns no ERI Code
    assert ct.offer(_principal("alice", space=False), None, "chat") == [ct.NAME]
    assert "code_task" in REGISTRY


def test_unknown_or_ambiguous_project_starts_nothing(chat):
    ctx = _ctx()
    out = _call(ctx, project="zeta", task="Fix it")
    assert "No project" in out and "Acme" in out and "ask_user" in out
    # «a» matches Acme and Beta: ask, nothing created
    out = _call(ctx, project="a", task="Fix it")
    assert "Several projects" in out and "Acme" in out and "Beta" in out and "ask_user" in out
    assert _tasks() == [] and approvals._rows("SELECT * FROM approvals") == []
    assert _sessions(chat) == []


def test_match_is_by_name_or_slug(chat):
    cands = [{"name": "Atlas Web", "slug": "atlas-web"}, {"name": "Atlas", "slug": "atlas"},
             {"name": "Città", "slug": "citta"}]
    assert [c["slug"] for c in ct.match(cands, "atlas-web")] == ["atlas-web"]
    assert [c["slug"] for c in ct.match(cands, "ATLAS")] == ["atlas"]          # exact wins over contains
    assert [c["slug"] for c in ct.match(cands, "citta")] == ["citta"]    # accents ignored
    assert len(ct.match(cands, "web")) == 1 and ct.match(cands, "") == []


def test_project_without_a_checkout_or_permission(chat):
    # carol may use ERI Code in Acme only: Beta is not even in her list
    out = _call(_ctx("carol"), project="beta", task="x")
    assert "No project" in out and "Beta" not in out.split("codebase:")[1]
    # dave has no code flag: the space lists nothing he may work on
    out = _call(_ctx("dave"), project="acme", task="x")
    assert "No project" in out
    assert _tasks() == [] and _sessions(chat) == []


def test_needs_a_saved_chat(chat):
    ctx = _ctx(conv=False)
    assert "saved chat" in _call(ctx, project="acme", task="x")
    assert _tasks() == []


# ── approval gating ─────────────────────────────────────────────────────────

def test_nothing_before_the_approval_then_the_session(client, chat):
    conv = _conv()
    ctx = _ctx(conv=conv)
    out = _call(ctx, project="acme", task="Aggiorna le dipendenze\ne lancia i test")
    assert "waiting for the user's approval" in out and "Do NOT do the task" in out
    assert _sessions(chat) == []                                     # no session yet
    row = _tasks()[0]
    assert row["status"] == "waiting" and row["conversation_id"] == conv["id"] and row["space_id"] == WS
    ar = _approval(row)
    assert ar["kind"] == "code_task" and ar["status"] == "pending" and ar["space_id"] == WS
    assert "Acme" in ar["title"] and "Semi-auto" in ar["body"] and "Aggiorna le dipendenze" in ar["body"]
    params = json.loads(ar["params"])["params"]
    assert params["progetto"] == "Acme" and params["modalità"] == "Semi-auto"
    # the turn's card: waiting for the approval, live
    card = ctx.steps.put_[0]
    assert card["kind"] == "code_task" and card["state"] == "approval" and card["live"] is True
    assert card["name"] == "Acme" and card["mode"] == "semi_auto" and card["space"] == WS
    assert steps.sanitize([card]) == [card]
    # «Approva» on bob's phone
    nonce = client.get(f"/v1/app/approvals/{ar['id']}", headers=H("bob")).json()["nonce"]
    r = client.post(f"/v1/app/approvals/{ar['id']}", headers=H("bob"),
                    json={"decision": "approve", "nonce": nonce})
    assert r.status_code == 200, r.text
    t0 = time.time()
    while time.time() - t0 < 3 and (bgtasks.get(row["id"]) or {}).get("status") != "running":
        time.sleep(0.02)
    row = bgtasks.get(row["id"])
    assert row["status"] == "running" and row["ref"]
    create = _sessions(chat)[-1][2]
    assert create["mode"] == "worktree" and create["path"] == "app"
    assert create["code_mode"] == "semi_auto" and create["meta"]["host_off"] is True
    assert create["meta"]["space_id"] == WS and create["meta"]["project_id"] == P1
    assert create["task"].startswith("Aggiorna le dipendenze") and create["actor"] == "bob"
    r = svc.row(row["ref"])
    assert r["author"] == "bob" and r["project_id"] == P1
    # «Sessione ERI Code avviata su Acme» in the same chat, with its card
    notes = _notes(conv["id"])
    assert len(notes) == 1 and "started on Acme" in notes[0]["content"]
    st = notes[0]["meta"]["steps"][0]
    assert st["state"] == "running" and st["session"] == row["ref"]
    # the turn's card, read again when the chat is loaded
    live = ct.live_steps([card])[0]
    assert live["state"] == "running" and live["session"] == row["ref"]


def test_mode_and_default(chat, monkeypatch):
    ctx = _ctx()
    assert "Invalid mode" in _call(ctx, project="acme", task="x", mode="full_auto")
    monkeypatch.setenv("CODE_TASK_DEFAULT_MODE", "plan")
    _call(ctx, project="acme", task="Piano per il login")
    row = _tasks()[-1]
    assert json.loads(row["meta"])["mode"] == "plan"
    ok, title, _ = asyncio.run(ct.execute_approved(_approval(row)))
    assert ok and "Acme" in title
    create = _sessions(chat)[-1][2]
    assert create["code_mode"] == "plan" and create["openspec_init"] is True


def test_denied_or_expired_closes_the_task(client, chat):
    conv = _conv()
    _call(_ctx(conv=conv), project="acme", task="x")
    row = _tasks()[-1]
    ar = _approval(row)
    nonce = client.get(f"/v1/app/approvals/{ar['id']}", headers=H("bob")).json()["nonce"]
    client.post(f"/v1/app/approvals/{ar['id']}", headers=H("bob"), json={"decision": "deny", "nonce": nonce})
    row = bgtasks.get(row["id"])
    assert row["status"] == "failed" and row["error"] == "denied" and ct.state(row) == "denied"
    assert "approval denied" in _notes(conv["id"])[-1]["content"]
    assert _sessions(chat) == []
    # an expiry (the sweeper)
    _call(_ctx(conv=conv), project="acme", task="y")
    row = _tasks()[-1]
    approvals._write("UPDATE approvals SET expires=? WHERE id=?", (time.time() - 1, _approval(row)["id"]))
    asyncio.run(approvals.sweep())
    row = bgtasks.get(row["id"])
    assert row["status"] == "failed" and row["error"] == "expired"
    assert "expired" in _notes(conv["id"])[-1]["content"] and _sessions(chat) == []
    # the executor never starts a task that is no longer waiting
    ok, _t, why = asyncio.run(ct.execute_approved(_approval(row)))
    assert ok is False and why == "the task is gone" and _sessions(chat) == []


def test_member_gone_before_approval(chat):
    _call(_ctx(), project="acme", task="x")
    row = _tasks()[-1]
    chat["gone"].add("bob")
    from assist import spaces
    spaces.reset_cache()
    ok, _t, _b = asyncio.run(ct.execute_approved(_approval(row)))
    assert ok is False and _sessions(chat) == []
    assert bgtasks.get(row["id"])["status"] == "failed"


# ── the result comes back ───────────────────────────────────────────────────

def _started(chat, conv, **kw):
    _call(_ctx(conv=conv), project="acme", task="Sistema il login", **kw)
    row = _tasks()[-1]
    ok, _t, _b = asyncio.run(ct.execute_approved(_approval(row)))
    assert ok
    return bgtasks.get(row["id"])


def test_run_done_posts_the_summary_in_the_chat(chat):
    conv = _conv()
    row = _started(chat, conv)
    sid = row["ref"]
    pushes = len(chat["notify"].sent)
    # a queued follow-up is not the end
    asyncio.run(svc.handle(sid, {"type": "done", "seq": 1, "status": "ok", "text": "metà", "more": True}))
    assert bgtasks.get(row["id"])["status"] == "running"
    # an approval the run waits for is said in the chat
    asyncio.run(svc.handle(sid, {"type": "approval_pending", "seq": 2, "request_id": "r1",
                                 "reason": "bash", "args": "npm install\n--save"}))
    assert "waits for your approval" in _notes(conv["id"])[-1]["content"]
    assert "npm install" in _notes(conv["id"])[-1]["content"]
    pr = f"{GH}/acme/app/pull/9"
    asyncio.run(svc.handle(sid, {"type": "done", "seq": 3, "status": "ok", "text": f"Login sistemato. {pr}",
                                 "pr_url": pr, "files": [{"path": "src/login.ts", "added": 3, "removed": 1}]}))
    row = bgtasks.get(row["id"])
    assert row["status"] == "done" and "Login sistemato" in row["result"]
    last = _notes(conv["id"])[-1]
    assert "Acme" in last["content"] and "src/login.ts" in last["content"] and pr in last["content"]
    st = last["meta"]["steps"][0]
    assert st["state"] == "done" and st["url"] == pr and st["session"] == sid
    # ONE push for the end, and it opens the chat (not the session)
    new = chat["notify"].sent[pushes:]
    ends = [x for x in new if x.get("source") in ("code_task", "eri-code") and x.get("category") != "approval"]
    assert len(ends) == 1 and ends[0]["source"] == "code_task" and ends[0]["user_id"] == "bob"
    assert ends[0]["payload"]["deep_link"].startswith(f"brain://chat/{conv['id']}")
    assert ends[0]["space"]["id"] == WS
    # a later run: the task is closed, the session's usual push only
    n = len(_notes(conv["id"]))
    asyncio.run(svc.handle(sid, {"type": "done", "seq": 4, "status": "ok", "text": "altro"}))
    assert len(_notes(conv["id"])) == n
    assert chat["notify"].sent[-1]["source"] == "eri-code"


def test_failed_run_and_pr_later(chat):
    conv = _conv()
    row = _started(chat, conv)
    sid = row["ref"]
    asyncio.run(svc.handle(sid, {"type": "done", "seq": 1, "status": "timeout", "text": ""}))
    row = bgtasks.get(row["id"])
    assert row["status"] == "failed" and ct.state(row) == "failed" and "stopped" in row["result"]
    asyncio.run(ct.on_pr(svc.row(sid), f"{GH}/acme/app/pull/12"))
    assert "pull/12" in _notes(conv["id"])[-1]["content"]
    assert json.loads(bgtasks.get(row["id"])["meta"])["pr_url"].endswith("/12")


def test_task_list_and_cancel(client, chat):
    conv = _conv()
    _call(_ctx(conv=conv), project="acme", task="x")
    row = _tasks()[-1]
    lst = client.get("/v1/app/tasks-bg", headers=H("bob")).json()["tasks"]
    assert [t["id"] for t in lst] == [row["id"]] and lst[0]["status"] == "waiting"
    r = client.post(f"/v1/app/tasks-bg/{row['id']}/cancel", headers=H("bob"))
    assert r.status_code == 200, r.text
    assert bgtasks.get(row["id"])["error"] == "cancelled" and _approval(row)["status"] == "cancelled"
    # a running task stops from its session, not from here
    row = _started(chat, conv)
    r = client.post(f"/v1/app/tasks-bg/{row['id']}/cancel", headers=H("bob"))
    assert r.status_code == 409
    # another person never sees it
    assert client.get(f"/v1/app/tasks-bg/{row['id']}", headers=H("alice")).status_code == 404


def test_restart_never_reruns_a_code_task(chat):
    row = _started(chat, _conv())
    bgtasks.recover()
    assert bgtasks.get(row["id"])["status"] == "running"
    assert asyncio.run(bgtasks.process_next()) is None


# ── limits ──────────────────────────────────────────────────────────────────

def test_limit_per_person(chat, monkeypatch):
    monkeypatch.setenv("CODE_TASKS_MAX", "1")
    ctx = _ctx()
    _call(ctx, project="acme", task="uno")
    out = _call(ctx, project="acme", task="due")
    assert "limit 1" in out and len(_tasks()) == 1
    # another person has their own budget
    _call(_ctx("alice"), project="acme", task="tre")
    assert len(_tasks()) == 2
    # the code tasks do not use the background jobs' quota
    for i in range(3):
        bgtasks.enqueue(_principal("bob"), f"cerca {i}")
    monkeypatch.setenv("CODE_TASKS_MAX", "0")
    assert ct.offer(_principal("bob"), None, "chat") == []


# ── personal space: the owner's local folder ────────────────────────────────

DIARY = {"id": "pr_01JAAAAAAAAAAAAAAAAAAAAAA9", "slug": "diario", "name": "Diario", "links": [
    {"kind": "repo", "ref": f"{GH}/alice/diary", "role": "primary", "mirror_of": None, "meta": {}}]}


@pytest.fixture
def personal(chat, fake):
    fake.routes["GET mem0/v1/internal/spaces"] = lambda req: httpx.Response(200, json={"spaces": [
        {"id": "personal:alice", "kind": "personal", "name": ""}, {"id": WS, "kind": "work", "name": "Lavoro"}]})
    fake.routes["GET mem0/v1/internal/spaces/personal:alice/projects"] = lambda req: httpx.Response(
        200, json={"projects": [DIARY]})
    return chat


def test_personal_chat_of_the_owner_reaches_a_personal_folder(personal):
    conv = history.store().create_conversation("alice", "app")
    out = _call(_ctx("alice", conv=conv, space=False), project="diario", task="Riordina le note")
    assert "waiting for the user's approval" in out, out
    row = _tasks()[-1]
    ok, _t, _b = asyncio.run(ct.execute_approved(_approval(row)))
    assert ok
    create = _sessions(personal)[-1][2]
    assert create["mode"] == "worktree" and create["path"] == "diary" and create["meta"]["host_off"] is True
    assert "space_id" not in create["meta"]


def test_personal_chat_of_the_owner_reaches_a_work_project(personal):
    chat = personal
    conv = history.store().create_conversation("alice", "app")
    ctx = _ctx("alice", conv=conv, space=False)
    out = _call(ctx, project="beta", task="Aggiorna il README")
    assert "waiting for the user's approval" in out, out
    row = _tasks()[-1]
    assert row["space_id"] is None and json.loads(row["meta"])["project"]["space_id"] == WS
    ok, _t, _b = asyncio.run(ct.execute_approved(_approval(row)))
    assert ok
    create = _sessions(chat)[-1][2]
    # the session lives in the project's space (SPEC §128), on its primary
    assert create["meta"]["space_id"] == WS and create["meta"]["project_id"] == P2 and create["path"] == "svc"
