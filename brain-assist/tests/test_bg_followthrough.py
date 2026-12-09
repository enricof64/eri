# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §151: ERI follows through on its background jobs.

A. a finished job a turn started -> ONE continuation in its chat (not when a
   turn already read the result, or the person wrote again);
B. a short extraction is waited for inside the turn, with a live status line;
C. background_task_status long-polls, then says not to poll again;
D. the same job asked twice in a conversation is not queued twice;
E. tool results promise only what the system delivers; prompt rule;
F. prompt rules: the source over «typical» values, compute when possible;
G. extraction returns, per value, the words of the document it came from.
"""
import asyncio
import json
import re
import time
from types import SimpleNamespace

import httpx
import pytest

from conftest import bearer
from assist import autoresume, bgtasks, brain, extract, extract_limits, prompt, steps, turns
from assist.auth import Principal
from assist.tools import REGISTRY, ToolContext

P = Principal("erin", ("erin", "family"), "t", "erin+family")
H = bearer("sbmcp_e")


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("BG_STORE", str(tmp_path / "bg.sqlite"))
    monkeypatch.setenv("AUTORESUME_DEBOUNCE_S", "0.01")
    monkeypatch.setenv("BG_WAIT_POLL_S", "0.01")
    monkeypatch.setenv("TURN_NOTIFY_GRACE_S", "0")
    autoresume.reset()
    turns.reset()
    extract.reset()
    extract_limits.reset_cache()
    yield
    autoresume.reset()
    turns.reset()
    extract.reset()


def _chat_ctx(cid="conv-x", client="chat", emitted=None):
    sess = SimpleNamespace(id="s-1", client=client, conversation_id=cid)

    async def emit(ev):
        if emitted is not None:
            emitted.append(ev)
    return ToolContext(principal=P, session=sess, turn_id="t-1", emit=emit)


def _count_route(fake, total):
    fake.routes["POST rag/v1/documents/query"] = lambda req: httpx.Response(
        200, json={"mode": "count", "total": total, "date_basis": "indexed_at"})


def _docs_route(fake, n):
    def handler(req):
        body = json.loads(req.content)
        if body.get("mode") == "count":
            return httpx.Response(200, json={"mode": "count", "total": n, "date_basis": "indexed_at"})
        docs = [{"doc_id": f"paperless:{i}", "title": f"Doc {i}", "source": "paperless",
                 "user_id": "erin"} for i in range(body["offset"], min(body["offset"] + body["limit"], n))]
        return httpx.Response(200, json={"mode": "list", "total": n, "documents": docs,
                                         "date_basis": "indexed_at", "truncated": False})
    fake.routes["POST rag/v1/documents/query"] = handler


# ── A. follow-through ────────────────────────────────────────────────────────

def _delegate_from_chat(client, fake):
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"], name="app-erin")
    fake.llm_reply("", tool_calls=[("delegate_task", {"goal": "compare the acme plans"})])
    fake.llm_reply("Ci lavoro.")
    r = client.post("/v1/assist", headers=H, json={"text": "confronta i piani acme", "client": "chat"})
    assert r.status_code == 200, r.text
    tid = client.get("/v1/app/tasks-bg", headers=H).json()["tasks"][0]["id"]
    return r.json()["conversation_id"], tid


def _messages(client, cid):
    return client.get(f"/v1/history/conversations/{cid}/messages", headers=H).json()["messages"]


async def _run_and_settle(tid, cid, n_turns=1):
    await bgtasks.process_next()
    for _ in range(300):
        await asyncio.sleep(0.01)
        if not autoresume._JOB_TASKS.get(cid) and turns.running(cid) is None and not autoresume._JOBS:
            break
    for _ in range(100):           # the continuation turn, if any
        await asyncio.sleep(0.01)
        if turns.running(cid) is None:
            break


def test_finished_job_continues_the_chat_once(client, fake):
    cid, tid = _delegate_from_chat(client, fake)
    fake.llm_reply("Plan B costs 12 a month.")          # the job's report
    fake.llm_reply("Ecco il confronto: il piano B costa 12 al mese.")   # the continuation
    n = len(fake.llm_requests)
    asyncio.run(_run_and_settle(tid, cid))
    msgs = _messages(client, cid)
    kinds = [(m["role"], m.get("kind")) for m in msgs]
    assert ("assistant", "background_task") in kinds          # the raw report stays
    note = next(m for m in msgs if m.get("kind") == "background_result")
    assert note["role"] == "user" and note["content"].startswith(autoresume.JOB_NOTE)
    assert tid in note["content"]
    assert msgs[-1]["role"] == "assistant" and "piano B" in msgs[-1]["content"]
    assert len(fake.llm_requests) == n + 2                   # job + ONE continuation
    cont = fake.llm_requests[-1]
    assert autoresume.JOB_NOTE in json.dumps(cont["messages"], ensure_ascii=False)
    offered = {t["function"]["name"] for t in cont.get("tools") or []}
    assert "estrai_da_documenti" not in offered and "delegate_task" not in offered
    row = bgtasks.get(tid)
    assert row["followup"] == "resumed"
    assert json.loads(row["delivery"])["reason"] == "follow_through"


def test_no_continuation_when_the_person_wrote_again(client, fake):
    cid, tid = _delegate_from_chat(client, fake)
    turns._USER_AT[cid] = time.time() + 1                  # a newer turn of the person
    fake.llm_reply("Plan B costs 12 a month.")
    n = len(fake.llm_requests)
    asyncio.run(_run_and_settle(tid, cid))
    assert len(fake.llm_requests) == n + 1                   # only the job
    assert not [m for m in _messages(client, cid) if m.get("kind") == "background_result"]
    assert bgtasks.get(tid)["followup"] == "skipped"


def test_no_continuation_when_a_turn_already_read_the_result(client, fake):
    """The incident: the job finished while the turn that started it was still
    running. If that turn read the result, nothing follows; if it did not, the
    continuation runs after it."""
    cid, tid = _delegate_from_chat(client, fake)
    fake.llm_reply("Plan B costs 12 a month.")
    n = len(fake.llm_requests)

    async def go():
        run = turns.TurnRun("t-live", "erin", "chat", "x")
        turns.reserve(cid, run)                              # the starting turn, still running
        await bgtasks.process_next()
        assert bgtasks.get(tid)["followup"] == "pending"
        bgtasks.mark_seen(tid)                               # it read the result after all
        await turns.finish(run, "done")
        await asyncio.sleep(0.2)
    asyncio.run(go())
    assert len(fake.llm_requests) == n + 1
    assert bgtasks.get(tid)["followup"] == "seen"


def test_continuation_waits_for_the_running_turn(client, fake):
    cid, tid = _delegate_from_chat(client, fake)
    fake.llm_reply("Plan B costs 12 a month.")
    fake.llm_reply("Il piano B costa 12.")
    n = len(fake.llm_requests)

    async def go():
        run = turns.TurnRun("t-live", "erin", "chat", "x")
        turns.reserve(cid, run)
        await bgtasks.process_next()
        await asyncio.sleep(0.1)
        assert len(fake.llm_requests) == n + 1             # nothing while it runs
        await turns.finish(run, "done")
        for _ in range(300):
            await asyncio.sleep(0.01)
            if len(fake.llm_requests) == n + 2 and turns.running(cid) is None:
                break
    asyncio.run(go())
    assert len(fake.llm_requests) == n + 2
    assert bgtasks.get(tid)["followup"] == "resumed"


def test_follow_through_kinds():
    assert set(bgtasks.FOLLOW_THROUGH) == {"assist", bgtasks.ORIGIN_EXTRACT, bgtasks.ORIGIN_CONSULT, bgtasks.ORIGIN_CREW}
    assert turns.AUTO_TURN_PREFIXES == ("approval-", autoresume.JOB_PREFIX)


# ── B. short jobs wait in the turn ──────────────────────────────────────────

def _fake_doc(monkeypatch, text="Interest rate (nominal): 2.10% per year"):
    async def fake_document(doc_id, user_id, source=None, timeout=15.0):
        return {"title": "Contract", "source": "paperless", "chunks": [{"index": 0, "text": text}]}
    monkeypatch.setattr(brain, "document", fake_document)

    async def fake_part(part_text, fields, model):
        return ({"rate": 2.1}, {"rate": "Interest rate (nominal): 2.10% per year"}, False)
    monkeypatch.setattr(extract, "extract_part", fake_part)


def test_short_extraction_is_waited_for_in_the_turn(fake, monkeypatch):
    _docs_route(fake, 1)
    _fake_doc(monkeypatch)
    emitted = []
    ctx = _chat_ctx(emitted=emitted)

    async def go():
        tool = asyncio.create_task(REGISTRY["estrai_da_documenti"].handler(
            ctx, {"fields": [{"name": "rate", "type": "number"}]}))
        await asyncio.sleep(0.05)
        await bgtasks.process_next()                          # the worker runs it meanwhile
        return await tool
    out = asyncio.run(go())
    assert "finished while you waited" in out and "Answer the user now" in out
    assert "«Interest rate (nominal): 2.10% per year»" in out     # G: the evidence
    assert "<dati_esterni" in out                                  # document data, wrapped
    tid = re.search(r"id (\w+)", out).group(1)
    assert bgtasks.get(tid)["followup"] == "seen"
    assert any(e.get("type") == "status" for e in emitted)


def test_wait_ends_with_a_true_promise(fake, monkeypatch):
    monkeypatch.setenv("BG_WAIT_IN_TURN_S", "0.05")
    monkeypatch.setattr(extract, "estimate_seconds", lambda n, *a: 0.01)   # "short enough"
    _count_route(fake, 1)
    out = asyncio.run(REGISTRY["estrai_da_documenti"].handler(_chat_ctx(), {"fields": [{"name": "rate"}]}))
    assert "queued" in out and "Still running" in out
    assert "resumed automatically" in out and "Do not poll" in out


def test_long_estimate_does_not_wait(fake, monkeypatch):
    monkeypatch.setenv("BG_WAIT_IN_TURN_S", "5")
    _count_route(fake, 1)                      # estimate ~8 s > 5 s
    t0 = time.monotonic()
    out = asyncio.run(REGISTRY["estrai_da_documenti"].handler(_chat_ctx(), {"fields": [{"name": "rate"}]}))
    assert time.monotonic() - t0 < 4 and "resumed automatically" in out    # waiting would take the 5 s above


def test_voice_turn_does_not_wait(fake, monkeypatch):
    _count_route(fake, 1)
    t0 = time.monotonic()
    out = asyncio.run(REGISTRY["estrai_da_documenti"].handler(_chat_ctx(client="app"),
                                                              {"fields": [{"name": "rate"}]}))
    # no wait: waiting would sit on the default 180 s, so a wide margin still tells them apart on a slow runner
    assert time.monotonic() - t0 < 30 and "Still running" not in out and "queued" in out


def test_no_wait_behind_other_jobs(fake, monkeypatch):
    _count_route(fake, 1)
    bgtasks.enqueue(P, "something else first", origin="assist")
    t0 = time.monotonic()
    out = asyncio.run(REGISTRY["estrai_da_documenti"].handler(_chat_ctx(), {"fields": [{"name": "rate"}]}))
    assert time.monotonic() - t0 < 30 and "queued" in out    # same: a wait would be the default 180 s


# ── C. long poll, no busy polling ────────────────────────────────────────────

def test_status_long_polls_then_says_stop(monkeypatch):
    monkeypatch.setenv("BG_STATUS_WAIT_S", "0.05")
    t = bgtasks.enqueue(P, "compare plans", origin="assist", conversation_id="conv-x")
    ctx = _chat_ctx()
    status = REGISTRY["background_task_status"].handler
    t0 = time.monotonic()
    first = asyncio.run(status(ctx, {"task_id": t["id"]}))
    assert time.monotonic() - t0 >= 0.05
    assert "still queued" in first and "Do not call background_task_status again" in first
    assert "resumed automatically" in first
    monkeypatch.setenv("BG_STATUS_WAIT_S", "30")      # a second long poll would now take 30 s, not 0.05 s
    t0 = time.monotonic()
    second = asyncio.run(status(ctx, {"task_id": t["id"]}))
    assert time.monotonic() - t0 < 15 and "already checked" in second


def test_status_returns_the_result_when_it_finishes_meanwhile(monkeypatch):
    monkeypatch.setenv("BG_STATUS_WAIT_S", "5")
    t = bgtasks.enqueue(P, "compare plans", origin="assist", conversation_id="conv-x")

    async def go():
        poll = asyncio.create_task(REGISTRY["background_task_status"].handler(
            _chat_ctx(), {"task_id": t["id"]}))
        await asyncio.sleep(0.05)
        bgtasks._exec("UPDATE bg_tasks SET status='done', result='Plan B: 12', finished=? WHERE id=?",
                      (time.time(), t["id"]))
        return await poll
    out = asyncio.run(go())
    assert "done" in out and "Plan B: 12" in out
    assert bgtasks.get(t["id"])["followup"] == "seen"


def test_loop_guard_tolerates_status_polls():
    g = steps.LoopGuard()
    hits = [g.observe("background_task_status", {"task_id": "x"}, "Job x: still running.")
            for _ in range(6)]
    assert hits == [None] * 6 and not g.blocked("background_task_status")
    g2 = steps.LoopGuard()
    assert [g2.observe("web_search", {"q": "a"}, "same") for _ in range(3)][-1] == 3


# ── D. no duplicate jobs ─────────────────────────────────────────────────────

def test_same_extraction_is_not_queued_twice(fake):
    _count_route(fake, 2)
    ctx = _chat_ctx(client="app")
    args = {"fields": [{"name": "rate"}, {"name": "amount"}], "title_contains": "Contract"}
    a = asyncio.run(REGISTRY["estrai_da_documenti"].handler(ctx, args))
    b = asyncio.run(REGISTRY["estrai_da_documenti"].handler(
        ctx, {"fields": [{"name": "amount"}], "title_contains": "  contract "}))
    ida, idb = (re.search(r"id (\w+)", x).group(1) for x in (a, b))
    assert ida == idb and "NOT started again" in b
    assert bgtasks.counts().get("queued") == 1
    # a field the running job does not cover is a new job
    c = asyncio.run(REGISTRY["estrai_da_documenti"].handler(
        ctx, {"fields": [{"name": "rate"}, {"name": "date"}], "title_contains": "Contract"}))
    assert "NOT started again" not in c and bgtasks.counts().get("queued") == 2


def test_same_extraction_in_another_conversation_is_a_new_job(fake):
    _count_route(fake, 2)
    args = {"fields": [{"name": "rate"}]}
    asyncio.run(REGISTRY["estrai_da_documenti"].handler(_chat_ctx("c1", "app"), args))
    out = asyncio.run(REGISTRY["estrai_da_documenti"].handler(_chat_ctx("c2", "app"), args))
    assert "NOT started again" not in out and bgtasks.counts().get("queued") == 2


def test_same_delegate_goal_is_not_queued_twice():
    ctx = _chat_ctx()
    a = asyncio.run(REGISTRY["delegate_task"].handler(ctx, {"goal": "Compare the acme plans"}))
    b = asyncio.run(REGISTRY["delegate_task"].handler(ctx, {"goal": "compare  the ACME plans"}))
    assert re.search(r"id (\w+)", a).group(1) == re.search(r"id (\w+)", b).group(1)
    assert "NOT started again" in b and bgtasks.counts().get("queued") == 1


# ── E. honest promises ───────────────────────────────────────────────────────

def test_next_step_says_what_will_really_happen(monkeypatch):
    chat = {"origin": "assist", "conversation_id": "c"}
    assert "resumed automatically" in bgtasks.next_step(chat)
    assert "NOT resumed" in bgtasks.next_step({"origin": "assist"})
    assert "NOT resumed" in bgtasks.next_step({"origin": "deep_research", "conversation_id": "c"})
    monkeypatch.setenv("BG_FOLLOW_THROUGH", "0")
    assert "NOT resumed" in bgtasks.next_step(chat)


def test_delegate_without_a_chat_does_not_promise_a_continuation():
    out = asyncio.run(REGISTRY["delegate_task"].handler(ToolContext(principal=P), {"goal": "x y"}))
    assert "NOT resumed" in out and "resumed automatically" not in out


def test_prompt_rule_on_promises():
    assert "Promise a later follow-up" in prompt.RULES
    assert "only when a tool result says the system will deliver it" in prompt.RULES


# ── F. source over priors, compute ───────────────────────────────────────────

def test_prompt_rules_source_and_compute():
    assert "«typical» or general-knowledge values" in prompt.RULES
    assert "quote the source, or say you have not read it yet" in prompt.RULES
    assert "do it (formula and inputs in one line) instead of asking" in prompt.RULES


# ── G. evidence ─────────────────────────────────────────────────────────────

def test_parse_json_value_and_quote():
    fields = [{"name": "rate", "type": "number", "description": ""},
              {"name": "fee", "type": "number", "description": ""}]
    v, q, err = extract._parse_json(json.dumps({
        "rate": {"value": 2.1, "quote": "Nominal rate  2.10 %"},
        "fee": {"value": None, "quote": "something"}}), fields)
    assert v == {"rate": 2.1, "fee": None} and q == {"rate": "Nominal rate 2.10 %", "fee": None}
    assert err is False
    v, q, err = extract._parse_json('{"rate": 3, "fee": null}', fields)     # bare values
    assert v == {"rate": 3, "fee": None} and q == {"rate": None, "fee": None}


def test_merge_keeps_the_quote_of_the_part_the_value_came_from():
    fields = [{"name": "rate", "type": "number", "description": ""}]
    v, q = extract._merge([{"rate": None}, {"rate": 4.0}], fields,
                          [{"rate": None}, {"rate": "Global effective rate 4.0%"}])
    assert v == {"rate": 4.0} and q == {"rate": "Global effective rate 4.0%"}


def test_evidence_lines_and_no_quote_warning():
    fields = [{"name": "rate", "type": "number", "description": ""},
              {"name": "fee", "type": "number", "description": ""}]
    rows = [{"doc_id": "d1", "title": "Contract", "values": {"rate": 2.1, "fee": 50},
             "quotes": {"rate": "Nominal rate 2.10%", "fee": None}}]
    ev = extract.evidence(fields, rows)
    assert "rate = 2.1 ← «Nominal rate 2.10%»" in ev and "fee = 50 ← (no quote: verify)" in ev
    assert extract.evidence(fields, [{"doc_id": "d", "values": {}, "quotes": {}}]) == ""


def test_extraction_prompt_asks_for_the_label():
    assert "quote" in extract.EXTRACT_SYSTEM and "label included" in extract.EXTRACT_SYSTEM
    assert "different thing than the field describes" in extract.EXTRACT_SYSTEM


def test_chain_limit_falls_back_to_the_plain_push(client, fake, monkeypatch):
    cid, tid = _delegate_from_chat(client, fake)
    autoresume._CHAIN[cid] = (autoresume.max_chain(), time.time() + 5)
    pushed = []

    async def deliver(t, row, p, payload):
        pushed.append(t)
    monkeypatch.setattr(bgtasks, "_deliver", deliver)
    fake.llm_reply("Plan B costs 12 a month.")
    n = len(fake.llm_requests)
    asyncio.run(_run_and_settle(tid, cid))
    assert len(fake.llm_requests) == n + 1 and pushed == [tid]


def test_extraction_job_in_a_chat_is_followed_through(client, fake, monkeypatch):
    cid, _ = _delegate_from_chat(client, fake)
    seen = []

    async def after_job(row, fallback=None):
        seen.append(row["origin"])
        return "queued"
    monkeypatch.setattr(autoresume, "after_job", after_job)

    async def run(tid, row, p, progress=None, extra=None):
        return "1 document(s), 1 field(s) extracted.", 1
    monkeypatch.setattr(extract, "run", run)
    bgtasks._exec("DELETE FROM bg_tasks")
    t = bgtasks.enqueue(P, "Extract rate", origin=bgtasks.ORIGIN_EXTRACT, conversation_id=cid,
                        meta={"fields": [{"name": "rate"}], "filters": {}, "scopes": ["erin"]})
    asyncio.run(bgtasks.process_next())
    assert seen == [bgtasks.ORIGIN_EXTRACT]
    assert json.loads(bgtasks.get(t["id"])["delivery"])["reason"] == "follow_through"
