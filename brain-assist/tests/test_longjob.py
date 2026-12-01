# SPDX-License-Identifier: AGPL-3.0-only
"""Long jobs (SPEC §109): plan, subtasks as chat turns, synthesis (fake LLM)."""
import asyncio

import pytest

from conftest import bearer
from test_mcp import FakeNotify

from assist import bgtasks, longjob, notify

H = bearer("sbmcp_e")
PLAN = [{"title": "Leggi i requisiti", "expected": "elenco"},
        {"title": "Progetta lo schema", "expected": "schema"},
        {"title": "Scrivi il codice", "expected": "codice"}]


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch, fake):
    monkeypatch.setenv("BG_STORE", str(tmp_path / "bg.sqlite"))
    fake.add_token("sbmcp_e", "erin", ["erin"], name="app-erin")
    longjob.reset()
    yield
    longjob.reset()


@pytest.fixture
def phone(monkeypatch):
    fn = FakeNotify()
    monkeypatch.setattr(notify, "notify", fn)
    return fn


def _start(client, fake, text="esamina tutto e crea un progetto completo"):
    fake.llm_reply("", tool_calls=[("piano_lavoro", {"goal": "progetto completo", "subtasks": PLAN})])
    fake.llm_reply("Ecco il piano, parto.")
    r = client.post("/v1/assist", headers=H, json={"text": text, "client": "chat"})
    assert r.status_code == 200, r.text
    tid = client.get("/v1/app/tasks-bg", headers=H).json()["tasks"][0]["id"]
    return r.json()["conversation_id"], tid


def test_plan_steps_and_synthesis(client, fake, phone):
    cid, tid = _start(client, fake)
    n = len(fake.llm_requests)
    fake.llm_reply("Requisiti: A, B.")
    fake.llm_reply("Schema: tabella X.")
    fake.llm_reply("Codice scritto.")
    fake.llm_reply("Progetto finito. Fatto: tutto. Non fatto: niente.")
    assert asyncio.run(bgtasks.process_next()) == tid
    reqs = fake.llm_requests[n:]
    assert len(reqs) == 4
    last_user = [m for m in reqs[1]["messages"] if m["role"] == "user"][-1]["content"]
    assert "passo 2/3" in last_user and "Requisiti: A, B." in last_user
    d = client.get(f"/v1/app/tasks-bg/{tid}", headers=H).json()
    assert d["status"] == "done" and d["result"].startswith("Progetto finito")
    assert [s["status"] for s in d["plan"]] == ["done", "done", "done"]
    msgs = client.get(f"/v1/history/conversations/{cid}/messages", headers=H).json()["messages"]
    assert msgs[-1]["content"].startswith("Progetto finito")
    assert len([m for m in msgs if m.get("kind") == "long_job"]) == 4
    assert len([s for s in phone.sent if s["category"] == "message"]) == 1


def test_clean_plan_and_command():
    # clean_plan: accept strings and dicts, drop empty titles
    assert len(longjob.clean_plan(["A", "B", "C"], 10)) == 3
    assert len(longjob.clean_plan([{"title": "X"}, {"title": "Y"}, "Z"], 10)) == 3
    assert len(longjob.clean_plan(["A", "", "B", "C"], 10)) == 3  # empty dropped
    assert len(longjob.clean_plan([{"title": None}, "A", "B", "C"], 10)) == 3
    # too few: ValueError
    with pytest.raises(ValueError):
        longjob.clean_plan(["A", "B"], 10)
    # too many: ValueError
    with pytest.raises(ValueError):
        longjob.clean_plan([{"title": f"P{i}"} for i in range(16)], 15)
    # command parsing
    assert longjob.command("/lavoro crea X") == ("crea X", True)
    assert longjob.command("/LAVORO: crea") == ("crea", True)
    assert longjob.command("ciao") == ("ciao", False)
    assert longjob.command("/altro") == ("/altro", False)


def test_slash_lavoro_asks_for_a_plan(client, fake):
    fake.add_token("sbmcp_e", "erin", ["erin"], name="app-erin")
    fake.llm_reply("ok")
    r = client.post("/v1/assist", headers=H, json={"text": "/lavoro crea un progetto", "client": "chat"})
    assert r.status_code == 200
    msgs = fake.llm_requests[0]["messages"]
    last_user = [m for m in msgs if m["role"] == "user"][-1]["content"]
    assert "/lavoro command" in last_user
    assert "/lavoro crea un progetto" not in last_user


@pytest.mark.lang("it")      # asserts the Italian server texts
def test_failing_subtask_does_not_stop_the_job(client, fake, phone, monkeypatch):
    cid, tid = _start(client, fake)
    orig_turn = longjob._turn

    async def wrap_turn(*a, **k):
        prompt = a[7] if len(a) > 7 else k.get("prompt", "")
        if "passo 2/3" in prompt:
            raise RuntimeError("boom")
        return await orig_turn(*a, **k)

    monkeypatch.setattr(longjob, "_turn", wrap_turn)
    n = len(fake.llm_requests)
    fake.llm_reply("Step 1 done.")
    fake.llm_reply("Step 3 done.")
    fake.llm_reply("Finito con errori nel passo 2.")
    assert asyncio.run(bgtasks.process_next()) == tid
    d = client.get(f"/v1/app/tasks-bg/{tid}", headers=H).json()
    assert d["status"] == "done"
    assert [s["status"] for s in d["plan"]] == ["done", "failed", "done"]
    reqs = fake.llm_requests[n:]
    synth_msg = [m for m in reqs[-1]["messages"] if m["role"] == "user"][-1]["content"]
    assert "NON FATTO" in synth_msg
    assert len([s for s in phone.sent if s["category"] == "message"]) == 1


def test_cancel_stops_the_job(client, fake, phone, monkeypatch):
    cid, tid = _start(client, fake)
    orig_turn = longjob._turn

    async def wrap_turn(*a, **k):
        prompt = a[7] if len(a) > 7 else k.get("prompt", "")
        if "passo 2/3" in prompt:
            longjob.cancel(tid)
            raise asyncio.CancelledError
        return await orig_turn(*a, **k)

    monkeypatch.setattr(longjob, "_turn", wrap_turn)
    fake.llm_reply("Step 1 done.")
    assert asyncio.run(bgtasks.process_next()) == tid
    d = client.get(f"/v1/app/tasks-bg/{tid}", headers=H).json()
    assert d["status"] == "failed"
    assert d["error"] == "cancelled"
    assert [s["status"] for s in d["plan"]] == ["done", "failed", "pending"]
    assert len([s for s in phone.sent if s["category"] == "message"]) == 0
    msgs = client.get(f"/v1/history/conversations/{cid}/messages", headers=H).json()["messages"]
    assert msgs[-1].get("kind") == "long_job_report"
    assert "fermato" in msgs[-1]["content"]


def test_cancel_queued_over_rest(client, fake):
    cid, tid = _start(client, fake)
    r = client.post(f"/v1/app/tasks-bg/{tid}/cancel", headers=H)
    assert r.status_code == 200
    d = client.get(f"/v1/app/tasks-bg/{tid}", headers=H).json()
    assert d["status"] == "failed"
    assert d["error"] == "cancelled"
    assert asyncio.run(bgtasks.process_next()) is None
    fake.add_token("sbmcp_o", "otto", ["otto"], name="app-otto")
    r_other = client.post(f"/v1/app/tasks-bg/{tid}/cancel", headers={"Authorization": "Bearer sbmcp_o"})
    assert r_other.status_code == 404


def test_resume_from_saved_results(client, fake):
    cid, tid = _start(client, fake)
    bgtasks.save_meta(tid, {"plan": PLAN,
                            "results": [{"status": "done", "summary": "Requisiti già fatti."}, None, None]}, 1)
    n = len(fake.llm_requests)
    fake.llm_reply("Step 2 done.")
    fake.llm_reply("Step 3 done.")
    fake.llm_reply("Finito con il resto.")
    assert asyncio.run(bgtasks.process_next()) == tid
    reqs = fake.llm_requests[n:]
    assert len(reqs) == 3
    step2_msg = [m for m in reqs[0]["messages"] if m["role"] == "user"][-1]["content"]
    assert "Requisiti già fatti." in step2_msg
    assert "passo 2/3" in step2_msg


def test_nested_plan_is_refused(client, fake):
    cid, tid = _start(client, fake)
    n = len(fake.llm_requests)
    fake.llm_reply("", tool_calls=[("piano_lavoro", {"goal": "x", "subtasks": PLAN})])
    fake.llm_reply("You cannot nest long jobs.")
    fake.llm_reply("Step 2 done.")
    fake.llm_reply("Step 3 done.")
    fake.llm_reply("Finished.")
    assert asyncio.run(bgtasks.process_next()) == tid
    reqs = fake.llm_requests[n:]
    tool_msgs = []
    for req in reqs:
        tool_msgs.extend([m for m in req.get("messages", []) if m["role"] == "tool"])
    assert tool_msgs
    assert "You are already inside a long job" in tool_msgs[0]["content"]
    tasks = client.get("/v1/app/tasks-bg", headers=H).json()["tasks"]
    assert len(tasks) == 1
