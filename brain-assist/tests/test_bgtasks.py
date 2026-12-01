# SPDX-License-Identifier: AGPL-3.0-only
"""P9/P5: delegate_task e lavori in background (LLM finto)."""
import asyncio
import json

import httpx
import pytest

from conftest import bearer
from assist import bgtasks, notify, push

EP = "https://ntfy.example.com/upErin1?up=1"


@pytest.fixture(autouse=True)
def _p9(tmp_path, monkeypatch):
    monkeypatch.setenv("PUSH_STORE", str(tmp_path / "push.json"))
    monkeypatch.setenv("NOTIFY_PREFS_STORE", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("BG_STORE", str(tmp_path / "bg.sqlite"))
    monkeypatch.setenv("NTFY_PUSH_TOKEN", "tk_test")
    monkeypatch.setenv("BG_MAX_STEPS", "4")
    push.reset()
    notify.reset_stats()
    (tmp_path / "push.json").write_text(json.dumps({"version": 1, "registrations": [
        {"user_id": "erin", "device_id": "pixel9", "instance": "", "endpoint": EP,
         "updated": 1, "created": 1}]}))
    yield
    push.reset()


def _ntfy(fake):
    seen = []
    fake.routes["POST ntfy.example.com/upErin1"] = lambda req: (seen.append(req), httpx.Response(200))[1]
    return seen


def _searx(fake):
    fake.routes["GET searx/search"] = lambda req: httpx.Response(200, json={"results": [
        {"title": "Treni Parigi-Torino", "url": "https://example.org/t", "content": "Frecciarossa 6h50"}]})


def test_delegate_then_worker_notifies_with_deep_link(client, fake, monkeypatch):
    # the plain push path (the follow-through turn is tested in test_bg_followthrough.py)
    monkeypatch.setenv("BG_FOLLOW_THROUGH", "0")
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"], name="app-erin")
    seen = _ntfy(fake)
    _searx(fake)
    # turno interattivo: il modello delega, poi risponde subito
    fake.llm_reply("", tool_calls=[("delegate_task", {"goal": "confronta treni Parigi-Torino a novembre"})])
    fake.llm_reply("Ci lavoro, ti avviso.")
    r = client.post("/v1/assist", headers=bearer("sbmcp_e"), json={"text": "cercami i treni e fammi sapere"})
    assert r.status_code == 200, r.text
    assert r.json()["text"] == "Ci lavoro, ti avviso."
    cid = r.json()["conversation_id"]
    lst = client.get("/v1/app/tasks-bg", headers=bearer("sbmcp_e")).json()["tasks"]
    assert len(lst) == 1 and lst[0]["status"] == "queued"
    tid = lst[0]["id"]
    # lavoro in background: un giro di strumenti, poi il resoconto
    n_before = len(fake.llm_requests)
    fake.llm_reply("", tool_calls=[("web_search", {"query": "treni Parigi Torino novembre"})])
    fake.llm_reply("Frecciarossa diretto, 6h50, da 29 euro.")
    assert asyncio.run(bgtasks.process_next()) == tid
    reqs = fake.llm_requests[n_before:]
    assert reqs[0]["model"] == "eri-high"
    offered = {t["function"]["name"] for t in reqs[0]["tools"]}
    assert "web_search" in offered and "delegate_task" not in offered
    assert not offered & {"home_control", "remember", "task_add", "journal_note"}
    d = client.get(f"/v1/app/tasks-bg/{tid}", headers=bearer("sbmcp_e")).json()
    assert d["status"] == "done" and d["result"].startswith("Frecciarossa") and d["notified"] is True
    sent = json.loads(seen[0].content)
    # SPEC §16: the task came from a conversation -> the link opens it, and
    # the report is appended to it as an assistant note
    assert sent["deep_link"] == f"brain://chat/{cid}?task_id={tid}" and sent["type"] == "assist"
    assert sent["turn_id"] == tid
    msgs = client.get(f"/v1/history/conversations/{cid}", headers=bearer("sbmcp_e")).json()["messages"]
    assert msgs[-1]["kind"] == "background_task" and msgs[-1]["content"].startswith("Frecciarossa")


@pytest.mark.lang("it")      # asserts the Italian server texts
def test_failed_task_is_notified_as_failed(client, fake):
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    seen = _ntfy(fake)
    from assist.auth import Principal
    p = Principal("erin", ("erin", "family"), "t", "erin+family")
    t = bgtasks.enqueue(p, "qualcosa")
    orig = fake.handler

    def broken(req):
        return httpx.Response(500, text="x") if req.url.host == "llm" else orig(req)
    from assist import http
    http.reset(httpx.MockTransport(broken))
    asyncio.run(bgtasks.process_next())
    row = bgtasks.get(t["id"])
    assert row["status"] == "failed" and "llm.error" in row["error"]
    assert json.loads(seen[0].content)["title"].startswith("Non riuscito")


def test_forbidden_tool_is_not_executed(client, fake):
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    _ntfy(fake)
    from assist.auth import Principal
    p = Principal("erin", ("erin", "family"), "t", "erin+family")
    bgtasks.enqueue(p, "spegni le luci")
    fake.llm_reply("", tool_calls=[("home_control", {"entity_id": "light.x", "action": "turn_off"})])
    fake.llm_reply("Non posso farlo da qui.")
    asyncio.run(bgtasks.process_next())
    assert not [c for c in fake.calls if c.url.host == "ha"]


@pytest.mark.lang("it")      # asserts the Italian server texts
def test_budget_timeout(client, fake, monkeypatch):
    _ntfy(fake)
    monkeypatch.setenv("BG_BUDGET_S", "0.01")
    from assist.auth import Principal
    p = Principal("erin", ("erin",), "t", "erin")
    t = bgtasks.enqueue(p, "lento")

    async def slow(*a, **k):
        await asyncio.sleep(1)
    monkeypatch.setattr("assist.llm.chat", slow)
    asyncio.run(bgtasks.process_next())
    assert "tempo scaduto" in bgtasks.get(t["id"])["error"]


def test_limits_scope_and_recover(client, fake):
    from assist.auth import Principal
    p = Principal("erin", ("erin",), "t", "erin")
    for i in range(3):
        bgtasks.enqueue(p, f"lavoro {i}")
    with pytest.raises(Exception) as e:
        bgtasks.enqueue(p, "uno di troppo")
    assert getattr(e.value, "code", "") == "bg.too_many"
    # cleo non vede i lavori di erin
    fake.add_token("sbmcp_c", "cleo", ["cleo"])
    assert client.get("/v1/app/tasks-bg", headers=bearer("sbmcp_c")).json()["tasks"] == []
    tid = bgtasks._exec("SELECT id FROM bg_tasks LIMIT 1")[0]["id"]
    assert client.get(f"/v1/app/tasks-bg/{tid}", headers=bearer("sbmcp_c")).status_code == 404
    # un lavoro rimasto 'running' (riavvio) torna in coda
    bgtasks._exec("UPDATE bg_tasks SET status='running', attempts=1 WHERE id=?", (tid,))
    assert bgtasks.recover() == 1 and bgtasks.get(tid)["status"] == "queued"


def test_delivery_error_does_not_leave_the_task_running(client, fake, monkeypatch):
    """B11: a notify (or history) error after the work used to leave the job
    `running` forever, counting against the per-user limit."""
    from assist.auth import Principal
    p = Principal("erin", ("erin",), "t", "erin")
    t = bgtasks.enqueue(p, "riassumi", conversation_id="missing-conversation")
    fake.llm_reply("Fatto il riassunto.")

    async def boom(*a, **k):
        raise RuntimeError("push down")
    monkeypatch.setattr(notify, "notify", boom)
    from assist.history import service as history

    def bad_note(*a, **k):
        raise RuntimeError("history down")
    monkeypatch.setattr(history, "append_note", bad_note)
    asyncio.run(bgtasks.process_next())
    row = bgtasks.get(t["id"])
    assert row["status"] == "done" and row["result"] == "Fatto il riassunto."
    assert json.loads(row["delivery"]) == {"delivered": False, "error": "RuntimeError"}
