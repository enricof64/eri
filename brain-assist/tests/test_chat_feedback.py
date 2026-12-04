# SPDX-License-Identifier: AGPL-3.0-only
"""«Non va» on an ERI answer → trace → diagnosis → ticket (SPEC §152).

Fictional people only (alice, bob); the diagnosis model is the fake LLM.
"""
import asyncio
import json
import time

import httpx
import pytest

from conftest import bearer

from assist import bgtasks, chat_prefs
from assist.feedback import diagnose, logring, service, store, trace
from assist.history import service as hsvc

A, B = bearer("sbmcp_alice"), bearer("sbmcp_bob")
WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"

VERDICT = {
    "what_went_wrong": "La risposta dà un valore «tipico» invece di quello del documento.",
    "cause": "La ricerca nei documenti è fallita (passo 1 ask_brain, errore) e la risposta non lo dice.",
    "evidence": ["passo 1 ask_brain · error · 0 risultati",
                 "lavoro j1 estrai_da_documenti finito 30 s prima della risposta, followup pending"],
    "category": "tool_error", "severity": "high",
    "fix": "Quando uno strumento di recupero fallisce, la risposta deve dirlo e non sostituire il dato con "
           "un valore generico; un risultato di un lavoro finito prima della risposta va letto nel turno.",
    "confidence": "medium",
}


@pytest.fixture
def users(fake, monkeypatch, tmp_path):
    monkeypatch.setenv("CHAT_PREFS_STORE", str(tmp_path / "chat_prefs.json"))
    monkeypatch.setenv("CHAT_FEEDBACK_STORE", str(tmp_path / "feedback.sqlite"))
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    logring.reset()
    return fake


def _turn(client, fake, text="Quanto costa il contratto Acme?", answer="Di solito costa 100 €."):
    fake.llm_reply("", tool_calls=[("ask_brain", {"question": "contratto Acme prezzo"})])
    fake.llm_reply(answer)
    r = client.post("/v1/assist", json={"text": text}, headers=A)
    assert r.status_code == 200, r.text
    cid = r.json()["conversation_id"]
    msgs = hsvc.store().all_messages(cid)
    user = next(m for m in msgs if m["role"] == "user")
    ans = next(m for m in msgs if m["role"] == "assistant")
    return cid, user, ans


def _url(cid, mid):
    return f"/v1/history/conversations/{cid}/messages/{mid}/feedback"


def _verdict_reply(fake, v=None):
    fake.llm_reply(json.dumps(v or VERDICT, ensure_ascii=False))


# ── the trace kept on the message ────────────────────────────────────────────

def test_turn_records_internal_trace_not_public(client, users):
    cid, _user, ans = _turn(client, users)
    tr = ans["meta"]["trace"]
    assert tr["calls"][0]["tool"] == "ask_brain" and tr["sizes"][0][1] > 0
    assert tr["llm"]["steps"] == 2
    page = client.get(f"/v1/history/conversations/{cid}", headers=A).json()
    assert all("trace" not in m for m in page["messages"])


def test_capture_limits_and_sizes():
    timings = {"tools": [{"tool": "web_search", "source": "searx", "results": 0, "ms": 30000, "ok": False,
                          "err": "timeout"}],
               "llm": [{"ms": 900, "prompt_tokens": 5000, "completion_tokens": 40},
                       {"ms": 1200, "prompt_tokens": 5400, "completion_tokens": 90}],
               "loop_stopped": "background_task_status", "truncated": 1, "text_tool_calls": ["x", "y"],
               "total": 33000}
    msgs = [{"role": "assistant", "tool_calls": [{"id": "c1", "function": {"name": "web_search"}}]},
            {"role": "tool", "tool_call_id": "c1", "content": "x" * 42}]
    tr = trace.capture(timings, msgs, "turn-1")
    assert tr["sizes"] == [["c1", 42]] and tr["turn_id"] == "turn-1"
    assert tr["limits"] == {"loop_stopped": "background_task_status", "truncated": 1, "text_tool_calls": 2}
    assert tr["llm"] == {"steps": 2, "ms": 2100, "prompt_tokens": 5400, "completion_tokens": 130}
    assert trace.capture(None, None) == {}          # never raises, never fails a turn


def test_redact_removes_secrets_and_query_strings():
    s = trace.redact("Bearer abcdefghij1234567890 sbmcp_0123456789abcdef token=hunter2xyz "
                     "https://example.com/a?key=s3cret&x=1 " + "f" * 48)
    for leak in ("abcdefghij1234567890", "sbmcp_0123456789abcdef", "hunter2xyz", "s3cret", "f" * 48):
        assert leak not in s
    assert "https://example.com/a?…" in s and "token=" in s


# ── the route ────────────────────────────────────────────────────────────────

def test_feedback_diagnoses_and_notifies_without_ticket(client, users):
    cid, user, ans = _turn(client, users, answer="Di solito costa 100 €. Usa Bearer abcdefghij1234567890")
    r = client.post(_url(cid, ans["id"]), json={"note": "Il prezzo è inventato"}, headers=A)
    assert r.status_code == 202, r.text
    fb = r.json()["feedback"]
    assert fb["status"] == "queued" and fb["note"] == "Il prezzo è inventato"
    # a second tap: the same report
    assert client.post(_url(cid, ans["id"]), headers=A).json()["feedback"]["id"] == fb["id"]

    _verdict_reply(users)
    n = len(users.llm_requests)
    asyncio.run(service.run(fb["id"]))
    req = users.llm_requests[n]
    sent = json.dumps(req["messages"], ensure_ascii=False)
    assert "ask_brain" in sent and "Quanto costa il contratto Acme?" in sent and "Il prezzo è inventato" in sent
    assert "abcdefghij1234567890" not in sent                       # redacted
    assert req["model"] == diagnose.model()
    assert req["response_format"]["json_schema"]["name"] == "diagnosis"

    got = client.get(_url(cid, ans["id"]), headers=A).json()["feedback"]
    assert got["status"] == "done"
    assert got["verdict"]["category"] == "tool_error" and got["verdict"]["severity"] == "high"
    assert got["ticket_skipped"] == "no_project"


def test_only_the_owner_and_only_answers(client, users):
    cid, user, ans = _turn(client, users)
    assert client.post(_url(cid, ans["id"]), headers=B).status_code == 404      # never confirm it exists
    assert client.get(_url(cid, ans["id"]), headers=B).status_code == 404
    assert client.post(_url(cid, user["id"]), headers=A).status_code == 404     # a question, not an answer
    assert client.post(_url(cid, "nope"), headers=A).status_code == 404


def test_is_owner_rules():
    class Acc:
        def __init__(self, user_id, space_id=None, person=""):
            self.user_id, self.space_id, self.viewer = user_id, space_id, person or user_id
    assert service.is_owner({"owner": "alice"}, Acc("alice"))
    assert not service.is_owner({"owner": "home"}, Acc("alice"))                 # a shared account's chat
    work = {"owner": "scope_x", "author": "alice"}
    assert service.is_owner(work, Acc("scope_x", WS, "alice"))
    assert not service.is_owner(work, Acc("scope_x", WS, "bob"))                 # another member
    assert not service.is_owner({"owner": "scope_x", "author": None}, Acc("scope_x", WS, "alice"))


def test_failed_diagnosis_is_stored_and_retried(client, users):
    cid, _user, ans = _turn(client, users)
    fid = client.post(_url(cid, ans["id"]), headers=A).json()["feedback"]["id"]
    users.llm_reply("non è JSON")
    asyncio.run(service.run(fid))
    got = client.get(_url(cid, ans["id"]), headers=A).json()["feedback"]
    assert got["status"] == "failed" and got["error"] == "feedback.unparsable"
    again = client.post(_url(cid, ans["id"]), json={"note": "riprova"}, headers=A).json()["feedback"]
    assert again["id"] == fid and again["status"] == "queued" and again["note"] == "riprova"


def test_daily_limit(client, users, monkeypatch):
    monkeypatch.setenv("CHAT_FEEDBACK_DAILY_MAX", "1")
    cid, _u, ans = _turn(client, users)
    assert client.post(_url(cid, ans["id"]), headers=A).status_code == 202
    cid2, _u2, ans2 = _turn(client, users)
    r = client.post(_url(cid2, ans2["id"]), headers=A)
    assert r.status_code == 429 and r.json()["error"]["code"] == "feedback.too_many"


# ── jobs, later messages and warnings in the trace ───────────────────────────

def test_trace_shows_job_finished_before_the_answer(client, users):
    cid, user, ans = _turn(client, users)
    st = hsvc.store()
    t0 = time.time() - 600
    st.execute("UPDATE messages SET created_at=? WHERE id=?", (t0, user["id"]))
    st.execute("UPDATE messages SET created_at=? WHERE id=?", (t0 + 60, ans["id"]))
    for tid in ("job111111", "job222222"):
        bgtasks._exec("INSERT INTO bg_tasks (id,user_id,principal,goal,origin,status,created,started,finished,"
                      "result,conversation_id,followup) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                      (tid, "alice", "{}", "Estrai il prezzo dal contratto Acme", "extract", "done",
                       t0 + 5, t0 + 6, t0 + 30, "prezzo = 120 € ← «Canone annuo: 120 €»", cid, "pending"))
    logring.install()
    import logging
    logging.getLogger("brain-assist.bg").warning("job job111111: slow document")
    logging.getLogger("brain-assist.bg").warning("another person's job zzz999999")
    tr = trace.build(st, st.get_conversation(cid), st.get_message(ans["id"]), "prezzo sbagliato")
    jobs = tr["background_jobs"]
    assert [j["id"] for j in jobs] == ["job111111", "job222222"]
    assert jobs[0]["finished_vs_answer_s"] == -30.0 and jobs[0]["created_s"] == 5.0
    assert jobs[0]["same_goal_jobs"] == 2 and jobs[0]["followup"] == "pending"
    assert "Canone annuo" in jobs[0]["result_head"]
    assert tr["answer_after_s"] == 60.0 and tr["user_note"] == "prezzo sbagliato"
    assert any("job111111" in w for w in tr["warnings"])
    assert not any("zzz999999" in w for w in tr["warnings"])
    assert tr["tools"][0]["tool"] == "ask_brain" and tr["tools"][0]["result_chars"] > 0


def test_trace_is_bounded():
    tr = {"answer": "a" * 30000, "question": "q" * 9000, "tools": [{"n": i, "args": "x" * 150} for i in range(40)]}
    out = trace._bound(tr)
    assert len(json.dumps(out)) <= trace.TRACE_CHARS


# ── the ticket ───────────────────────────────────────────────────────────────

def test_ticket_created_as_the_person_and_linked(client, users):
    asyncio.run(chat_prefs.put("alice", feedback_project=f"{WS}/prj_1"))
    seen = []

    def create(req):
        seen.append(req)
        return httpx.Response(201, json={"id": "tk_1", "key": "ACME-7", "title": json.loads(req.content)["title"]})

    def link(req):
        seen.append(req)
        return httpx.Response(201, json={"ok": True})

    users.routes[f"POST mem0/v1/internal/spaces/{WS}/projects/prj_1/tickets"] = create
    users.routes[f"POST mem0/v1/internal/spaces/{WS}/tickets/tk_1/links"] = link
    cid, _user, ans = _turn(client, users)
    fid = client.post(_url(cid, ans["id"]), json={"note": "prezzo inventato", "share_text": True},
                      headers=A).json()["feedback"]["id"]
    _verdict_reply(users)
    asyncio.run(service.run(fid))
    c_req, l_req = seen
    assert c_req.url.params["as_user"] == "alice" and c_req.url.params["via"] == "eri:feedback"
    body = json.loads(c_req.content)
    assert body["type"] == "bug" and body["priority"] == "high"
    assert body["labels"] == ["eri-feedback", "tool_error"]
    assert body["title"].startswith("«Non va»: La risposta dà un valore")
    assert "Correzione generale proposta" in body["body"] and f"brain://chat/{cid}" in body["body"]
    assert "ask_brain" in body["body"] and "prezzo inventato" in body["body"]
    assert c_req.headers["Idempotency-Key"] == "eri-" + fid
    assert json.loads(l_req.content) == {"kind": "conversation", "ref": cid, "meta": {"message_id": ans["id"]}}
    got = client.get(_url(cid, ans["id"]), headers=A).json()["feedback"]
    assert got["ticket"] == {"key": "ACME-7", "id": "tk_1", "space_id": WS, "project_id": "prj_1"}


def test_ticket_refused_keeps_the_verdict(client, users):
    asyncio.run(chat_prefs.put("alice", feedback_project=f"{WS}/prj_1"))
    users.routes[f"POST mem0/v1/internal/spaces/{WS}/projects/prj_1/tickets"] = lambda req: httpx.Response(
        403, json={"detail": "no"}, headers={"X-Error-Code": "space.forbidden"})
    cid, _user, ans = _turn(client, users)
    fid = client.post(_url(cid, ans["id"]), headers=A).json()["feedback"]["id"]
    _verdict_reply(users)
    asyncio.run(service.run(fid))
    got = client.get(_url(cid, ans["id"]), headers=A).json()["feedback"]
    assert got["status"] == "done" and got["verdict"]["fix"] and got["ticket_skipped"] == "space.forbidden"


# ── the verdict parser ───────────────────────────────────────────────────────

def test_parse_tolerates_wrapped_json_and_bad_enums():
    v = diagnose.parse("Ecco:\n```json\n" + json.dumps({**VERDICT, "category": "nonsense",
                                                       "evidence": ["a"] * 10}) + "\n```")
    assert v["category"] == "reasoning" and len(v["evidence"]) == diagnose.MAX_EVIDENCE
    assert diagnose.parse("") is None and diagnose.parse("{}") is None


def test_recover_requeues_running(users, monkeypatch):
    r = store.create(person="alice", owner="alice", space_id=None, conversation_id="c1", message_id="m1",
                     note="", principal="{}")
    assert store.claim(r["id"]) and store.get(r["id"])["status"] == "running"
    monkeypatch.setenv("CHAT_FEEDBACK_AUTORUN", "1")
    monkeypatch.setattr(service, "_spawn", lambda fid: None)
    assert service.recover() == 1 and store.get(r["id"])["status"] == "queued"


def test_ticket_does_not_copy_the_chat_without_consent(client, users):
    """Audit P-15: question, answer, note, the diagnosis' wording and the tool arguments stay out of a project
    that other people read, unless the person said yes when they reported."""
    asyncio.run(chat_prefs.put("alice", feedback_project=f"{WS}/prj_1"))
    seen = []

    def create(req):
        seen.append(json.loads(req.content))
        return httpx.Response(201, json={"id": "tk_1", "key": "ACME-7", "title": "t"})

    users.routes[f"POST mem0/v1/internal/spaces/{WS}/projects/prj_1/tickets"] = create
    users.routes[f"POST mem0/v1/internal/spaces/{WS}/tickets/tk_1/links"] = lambda req: httpx.Response(201, json={})
    cid, _user, ans = _turn(client, users)
    fid = client.post(_url(cid, ans["id"]), json={"note": "prezzo inventato"}, headers=A).json()["feedback"]["id"]
    _verdict_reply(users)
    asyncio.run(service.run(fid))
    body = seen[0]
    text = body["title"] + body["body"]
    for private in ("contratto Acme", "Di solito costa 100", "prezzo inventato", "valore «tipico»", "passo 1 ask_brain"):
        assert private not in text, private
    assert "Correzione generale proposta" in body["body"] and "ask_brain" in body["body"]      # the structure is there
    assert body["title"] == "«Non va»: errore di strumento"


def test_the_diagnosis_model_is_under_the_privacy_gate(client, users, monkeypatch):
    from assist import model_registry
    monkeypatch.setenv("CHAT_FEEDBACK_MODEL", "cloud-big")
    monkeypatch.setattr(model_registry, "is_paid", lambda m: m == "cloud-big")
    cid, _user, ans = _turn(client, users)
    fid = client.post(_url(cid, ans["id"]), headers=A).json()["feedback"]["id"]
    n = len(users.llm_requests)
    asyncio.run(service.run(fid))
    got = client.get(_url(cid, ans["id"]), headers=A).json()["feedback"]
    assert got["status"] == "failed" and got["error"] == "privacy.cloud_model_blocked"
    assert all(r.get("model") != "cloud-big" for r in users.llm_requests[n:])
