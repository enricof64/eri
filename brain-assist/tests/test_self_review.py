# SPDX-License-Identifier: AGPL-3.0-only
"""The weekly review: evidence → recurring problems → proposals → digest (SPEC §168).

Fictional people only (alice, bob); the summary model is the fake LLM.
"""
import asyncio
import json
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from conftest import bearer

from assist import chat_prefs, jobs, notify
from assist.eval import cases as cases_mod
from assist.feedback import store as fstore
from assist.history import service as hsvc
from assist.selfreview import collect, evalcases, review, store
from assist.tickets import eri_work

A, B = bearer("sbmcp_alice"), bearer("sbmcp_bob")
WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0"
TICKETS = f"POST mem0/v1/internal/spaces/{WS}/projects/prj_1/tickets"


@pytest.fixture
def env(fake, monkeypatch, tmp_path):
    for k, v in {"CHAT_PREFS_STORE": "chat_prefs.json", "CHAT_FEEDBACK_STORE": "feedback.sqlite",
                 "SELF_REVIEW_STORE": "self_review.sqlite", "CHAT_HISTORY_STORE": "history.sqlite"}.items():
        monkeypatch.setenv(k, str(tmp_path / v))
    monkeypatch.setenv("EVAL_DIR", str(tmp_path / "eval"))
    monkeypatch.delenv("SELF_REVIEW_MODE", raising=False)
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    sent = []

    async def _notify(user, payload, channel=None, **kw):
        sent.append((user, payload, kw))
        return notify.DeliveryResult(user_id=user, category=kw.get("category") or "job", requested="push",
                                     delivered=True)
    monkeypatch.setattr(notify, "notify", _notify)
    fake.sent = sent
    return fake


def _chat(person, turns):
    """A conversation of `person`: [(role, text, meta?)…] → (cid, [messages])."""
    st = hsvc.store()
    conv = st.create_conversation(person, "chat")
    out, parent = [], None
    for t in turns:
        m = st.add_message(conv["id"], t[0], t[1], parent, meta=t[2] if len(t) > 2 else None)
        out.append(m)
        parent = m["id"]
    return conv["id"], out


def _report(person, cid, mid, verdict, trace=None):
    r = fstore.create(person=person, owner=person, space_id=None, conversation_id=cid, message_id=mid,
                      note="", principal="{}")
    fstore.finish(r["id"], "done", trace=trace or {"tools": []}, verdict=verdict)
    return r["id"]


V_TOOL = {"what_went_wrong": "La ricerca web non ha risposto e la risposta lo nasconde.",
          "cause": "web_search in timeout, nessun nuovo tentativo.", "category": "tool_error",
          "severity": "high", "fix": "Quando uno strumento fallisce, dirlo e riprovare una volta.",
          "confidence": "medium", "evidence": []}
TRACE_TOOL = {"tools": [{"n": 1, "tool": "web_search", "status": "error", "error": "timeout"}]}


def _three_reports(person="alice", verdict=V_TOOL, trace=TRACE_TOOL, n=3):
    ids = []
    for i in range(n):
        cid, ms = _chat(person, [("user", f"Domanda {i}?"), ("assistant", f"Risposta {i}.")])
        ids.append(_report(person, cid, ms[1]["id"], verdict, trace))
    return ids


def _summary_reply(fake, key="tool_error:web_search", kind="code"):
    fake.llm_reply(json.dumps({"problems": [{
        "key": key, "title": "Strumenti che falliscono in silenzio",
        "problem": "Quando la ricerca web va in timeout la risposta non lo dice.",
        "hypothesis": "Un timeout di uno strumento si dice nella risposta e si riprova una volta.",
        "kind": kind}]}, ensure_ascii=False))


def _eval_run(tmp_eval, person="alice", started=None):
    run = {"run_id": "20261101-100000-default", "set": "default", "user": person,
           "started": started or time.time() - 3600,
           "results": [
               {"id": "rate", "category": "documents", "ok": False, "tools": ["ask_brain"],
                "checks": [{"check": "number 3.23", "ok": False, "detail": "expected 3.23"}]},
               {"id": "weather", "category": "routing", "ok": False, "tools": [],
                "checks": [{"check": "tool weather", "ok": False, "detail": "called: none"}]},
               {"id": "fine", "category": "routing", "ok": True, "tools": ["weather"], "checks": []}]}
    d = tmp_eval / "runs"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{run['run_id']}.json").write_text(json.dumps(run), encoding="utf-8")
    return run


# ── grouping ────────────────────────────────────────────────────────────────

def _item(fam, occ, sub="", src="feedback", **kw):
    return {"source": src, "family": fam, "subject": sub, "occ": occ, "ref": occ, "text": f"{fam} {occ}",
            "fix": kw.get("fix", ""), "procedure": kw.get("procedure", ""), "severity": kw.get("severity", "medium"),
            "at": kw.get("at", 1.0), **({"set": "s", "run_id": "r"} if src == "eval" else {})}


def test_group_needs_evidence_from_distinct_sources():
    items = [_item("reasoning", "chat:1"), _item("reasoning", "chat:2"), _item("reasoning", "chat:3"),
             # one conversation looping five times is a one-off
             *[_item("loop_guard", "chat:9", "background_task_status", src="limit") for _ in range(5)],
             _item("timeout", "chat:4", "web_search"), _item("timeout", "chat:5", "read_url")]
    rec, iso = collect.group(items, min_evidence=3, min_sources=2)
    assert [c["key"] for c in rec] == ["reasoning"]
    assert {c["key"] for c in iso} == {"loop_guard:background_task_status", "timeout:web_search", "timeout:read_url"}
    assert rec[0]["count"] == 3 and rec[0]["sources"] == 3


def test_group_keys_are_general_and_procedures_win_by_majority():
    assert collect.key(_item("reasoning", "x", "ask_brain")) == "reasoning"     # not per tool
    assert collect.key(_item("timeout", "x", "web_search")) == "timeout:web_search"
    items = [_item("prompt", f"chat:{i}", procedure="Leggere la tabella" if i < 2 else "") for i in range(3)]
    rec, _ = collect.group(items, min_evidence=3, min_sources=2)
    assert rec[0]["procedure"] == "Leggere la tabella"


def test_eval_items_map_checks_to_families(env, tmp_path):
    run = _eval_run(tmp_path / "eval")
    items = collect.eval_items(run)
    fam = {x["ref"]: x["family"] for x in items}
    assert fam == {"rate": "retrieval", "weather": "routing"}            # passing case not evidence
    assert all(x["occ"].startswith("eval:default:") for x in items)
    assert collect.latest_run("alice", time.time() - 86400)["run_id"] == run["run_id"]
    assert collect.latest_run("bob", 0) is None                          # another person's run
    assert collect.latest_run("alice", time.time()) is None              # too old


def test_limit_items_from_recorded_answers(env):
    loop = {"trace": {"limits": {"loop_stopped": "background_task_status"}}}
    tout = {"trace": {"calls": [{"tool": "web_search", "ok": False, "err": "timeout", "ms": 30000},
                                {"tool": "web_search", "ok": False, "err": "timeout", "ms": 30000}]}}
    _chat("alice", [("user", "a"), ("assistant", "b", loop)])
    _chat("alice", [("user", "a"), ("assistant", "b", tout)])
    _chat("bob", [("user", "a"), ("assistant", "b", loop)])
    now = time.time()
    items = collect.limit_items("alice", now - 60, now + 60)
    assert sorted((x["family"], x["subject"]) for x in items) == [
        ("loop_guard", "background_task_status"), ("timeout", "web_search")]   # one per tool and answer


# ── the review ──────────────────────────────────────────────────────────────

def test_dry_run_is_the_default_and_creates_nothing(env, tmp_path):
    asyncio.run(chat_prefs.put("alice", feedback_project=f"{WS}/prj_1"))
    _three_reports()
    _summary_reply(env)
    n = len(env.llm_requests)
    assert review.effective("alice")["mode"] == "dry_run"
    r = asyncio.run(review.run("alice", mode=review.effective("alice")["mode"]))
    assert r["status"] == "done"
    rep = r["report"]
    assert len(env.llm_requests) == n + 1                                 # ONE summary call
    req = env.llm_requests[n]
    assert req["response_format"]["json_schema"]["name"] == "weekly_review" and not req.get("tools")
    assert "web_search" in json.dumps(req["messages"], ensure_ascii=False)
    (p,) = rep["problems"]
    assert p["key"] == "tool_error:web_search" and p["title"] == "Strumenti che falliscono in silenzio"
    assert "ticket" not in p
    assert rep["digest"] == ("Questa settimana: 3 risposte segnate «Non va», 1 problema ricorrente, "
                             "1 proposta pronta.")
    assert rep["notified"] is False and env.sent == []
    assert not any("/tickets" in c for c in env.paths())
    assert store.latest_review("alice")["report"]["problems"][0]["key"] == p["key"]


def test_live_creates_one_ticket_then_updates_it(env, tmp_path):
    asyncio.run(chat_prefs.put("alice", feedback_project=f"{WS}/prj_1"))
    _eval_run(tmp_path / "eval")
    created, comments = [], []
    env.routes[TICKETS] = lambda req: (created.append(req), httpx.Response(
        201, json={"id": "tk_1", "key": "ERI-9"}))[1]
    env.routes[f"GET mem0/v1/internal/spaces/{WS}/tickets/tk_1"] = lambda req: httpx.Response(
        200, json={"id": "tk_1", "key": "ERI-9", "status_category": "unstarted"})
    env.routes[f"POST mem0/v1/internal/spaces/{WS}/tickets/tk_1/comments"] = lambda req: (
        comments.append(req), httpx.Response(201, json={"id": "c1"}))[1]
    v = {**V_TOOL, "category": "retrieval"}
    _three_reports(verdict=v, trace={"tools": []})
    _summary_reply(env, key="retrieval")
    rep = asyncio.run(review.run("alice", mode="on"))["report"]
    (req,) = created
    assert req.url.params["as_user"] == "alice" and req.url.params["via"] == "eri:review"
    body = json.loads(req.content)
    assert body["title"] == "Miglioramento proposto: Strumenti che falliscono in silenzio"
    assert body["type"] == "feature" and body["labels"] == ["eri-miglioramento", "retrieval"]
    # the failed eval case of the same family is the verification
    cmd = "docker exec -w /app brain-assist python -m assist.eval run --set default --case rate " \
          "--compare 20261101-100000-default"
    assert "## Verifica" in body["body"] and cmd in body["body"] and "`default:rate`" in body["body"]
    assert "## For ERI Code" in body["body"] and "Do not merge" in body["body"]
    assert "brain://chat/" in body["body"]
    assert req.headers["Idempotency-Key"].startswith("eri-review-alice-retrieval-")
    assert rep["problems"][0]["ticket"]["action"] == "created"
    (user, payload, kw) = env.sent[0]
    assert user == "alice" and payload["body"].startswith("Questa settimana: 3 risposte segnate «Non va», "
                                                          "1 problema ricorrente, 1 proposta pronta")
    assert payload["deep_link"] == f"brain://work/{WS}/tickets/tk_1" and kw["source"] == "self_review"

    # next week: same problem, its ticket still open → a comment, no new ticket
    _three_reports(verdict=v, trace={"tools": []})
    _summary_reply(env, key="retrieval")
    rep2 = asyncio.run(review.run("alice", mode="on", now=time.time() + 7 * 86400 - 60))["report"]
    assert len(created) == 1 and len(comments) == 1
    assert "si ripresenta" in json.loads(comments[0].content)["body"]
    assert rep2["problems"][0]["ticket"]["action"] == "updated"
    assert store.proposal("alice", "retrieval")["weeks"] == 2


def test_closed_ticket_gets_a_new_one(env):
    asyncio.run(chat_prefs.put("alice", feedback_project=f"{WS}/prj_1"))
    store.save_proposal("alice", "tool_error:web_search", {"id": "tk_old", "key": "ERI-1", "space_id": WS,
                                                           "project_id": "prj_1"}, new=True)
    env.routes[f"GET mem0/v1/internal/spaces/{WS}/tickets/tk_old"] = lambda req: httpx.Response(
        200, json={"id": "tk_old", "status_category": "done"})
    env.routes[TICKETS] = lambda req: httpx.Response(201, json={"id": "tk_2", "key": "ERI-2"})
    _three_reports()
    _summary_reply(env)
    rep = asyncio.run(review.run("alice", mode="on"))["report"]
    assert rep["problems"][0]["ticket"]["id"] == "tk_2"
    assert store.proposal("alice", "tool_error:web_search")["ticket_id"] == "tk_2"


def test_no_project_keeps_the_proposal_in_the_report(env):
    _three_reports()
    _summary_reply(env)
    rep = asyncio.run(review.run("alice", mode="on"))["report"]
    assert rep["problems"][0]["ticket"] == {"skipped": "no_project"}
    assert "0 proposte pronte" in rep["digest"] and env.sent      # the person still learns it


def test_procedural_fix_is_a_skill_update(env):
    asyncio.run(chat_prefs.put("alice", feedback_project=f"{WS}/prj_1"))
    got = []
    env.routes[TICKETS] = lambda req: (got.append(json.loads(req.content)), httpx.Response(
        201, json={"id": "tk_3", "key": "ERI-3"}))[1]
    v = {**V_TOOL, "category": "reasoning", "procedure": {"name": "Leggere gli estratti conto", "when": "x",
                                                         "steps": "y"}}
    _three_reports(verdict=v, trace={"tools": []})
    env.llm_reply("not json at all")                                     # the model fails: texts from the evidence
    rep = asyncio.run(review.run("alice", mode="on"))["report"]
    p = rep["problems"][0]
    assert p["kind"] == "skill" and p["title"] == "Ragionamento sulla risposta"
    assert p["hypothesis"] == V_TOOL["fix"]
    assert got[0]["type"] == "task" and "procedura" in got[0]["labels"]
    assert "Studio → Skill" in got[0]["body"] and "«Leggere gli estratti conto»" in got[0]["body"]


def test_nothing_to_say_sends_nothing(env):
    n = len(env.llm_requests)
    rep = asyncio.run(review.run("alice", mode="on"))["report"]
    assert rep["digest"] is None and env.sent == [] and len(env.llm_requests) == n   # no model call
    # one isolated report: counted, no problem, no model call
    _three_reports(n=1)
    rep = asyncio.run(review.run("alice", mode="on"))["report"]
    assert rep["problems"] == [] and rep["isolated"][0]["count"] == 1 and len(env.llm_requests) == n
    assert rep["digest"].startswith("Questa settimana: 1 risposta segnata «Non va», 0 problemi ricorrenti")


def test_digest_wording():
    assert review.digest(0, 0, 0, 0) is None
    assert review.digest(5, 3, 2, 1) == ("Questa settimana: 5 risposte segnate «Non va», 3 problemi ricorrenti, "
                                         "2 proposte pronte, 1 caso di test da approvare.")


# ── eval cases from real failures ───────────────────────────────────────────

def _corrected(person="alice", confirm="esatto, grazie"):
    cid, ms = _chat(person, [("user", "Che tasso ha il mutuo?"), ("assistant", "Il tasso è 3,50 % (TAEG)."),
                             ("user", "no, è sbagliato: quello è il TAEG, il nominale è 3,23 %"),
                             ("assistant", "Hai ragione: il tasso nominale è 3,23 %, il TAEG 3,50 %."),
                             ("user", confirm)])
    return cid, ms, _report(person, cid, ms[1]["id"], {**V_TOOL, "category": "data"})


def test_eval_case_from_a_confirmed_correction(env, tmp_path):
    cid, ms, fid = _corrected()
    rep = asyncio.run(review.run("alice", mode="on"))["report"]
    (prop,) = rep["eval_cases"]
    assert prop["question"] == "Che tasso ha il mutuo?" and prop["numbers"] == ["3,23"]
    assert prop["kind"] == "confirmed" and "3,23 %" in prop["reference"]
    assert "1 caso di test da approvare" in rep["digest"]
    # only once per report
    assert asyncio.run(review.run("alice", mode="on"))["report"]["eval_cases"] == []
    # one tap → the person's set on the server, valid for the eval
    row = evalcases.approve("alice", prop["id"])
    assert row["status"] == "approved"
    data = cases_mod.load(tmp_path / "eval" / "cases" / "feedback-alice.json")
    assert data["user"] == "alice" and data["cases"][0]["expect"]["numbers"][0]["value"] == 3.23
    case = data["cases"][0]
    assert cases_mod.score(case, {"text": "Il nominale è 3,23 %.", "tools": []})["ok"]
    assert not cases_mod.score(case, {"text": "Il tasso è 3,50 %.", "tools": []})["ok"]
    assert evalcases.approved_for("alice", [fid]) == [("feedback-alice", case["id"])]


def test_eval_case_needs_the_right_answer_in_the_chat(env):
    st = hsvc.store()
    cid, ms = _chat("alice", [("user", "Quanto costa?"), ("assistant", "Costa 120 €."), ("user", "boh")])
    fid = _report("alice", cid, ms[1]["id"], V_TOOL)
    assert evalcases.candidate(st, fstore.get(fid)) is None
    # a plain correction with the value is enough
    cid, ms = _chat("alice", [("user", "Quanto costa?"), ("assistant", "Costa 120 €."),
                              ("user", "no, costa 135 €")])
    fid = _report("alice", cid, ms[1]["id"], V_TOOL)
    c = evalcases.candidate(st, fstore.get(fid))
    assert c["expect"]["numbers"] == [{"value": 135.0, "label": "135"}] and c["source"]["kind"] == "correction"
    # a confirmed later answer that was itself reported is not the truth
    cid, ms, fid = _corrected()
    _report("alice", cid, ms[3]["id"], V_TOOL)
    c = evalcases.candidate(st, fstore.get(fid))
    assert c["source"]["kind"] == "correction"


def test_dry_run_proposes_no_pending_case(env):
    _corrected()
    rep = asyncio.run(review.run("alice", mode="dry_run"))["report"]
    assert rep["eval_cases"][0]["status"] == "dry_run" and store.pending_eval_cases("alice") == []


# ── schedule and job ────────────────────────────────────────────────────────

def test_last_slot_and_due(env, monkeypatch):
    tz = ZoneInfo("UTC")
    monkeypatch.setattr(review, "tz", lambda: tz)
    sun_19 = datetime(2026, 11, 8, 19, 0, tzinfo=tz)                     # a Sunday
    assert review.last_slot(6, "18:00", sun_19) == datetime(2026, 11, 8, 18, 0, tzinfo=tz)
    assert review.last_slot(6, "18:00", datetime(2026, 11, 8, 17, 0, tzinfo=tz)) == \
        datetime(2026, 11, 1, 18, 0, tzinfo=tz)
    assert review.due("alice", sun_19)
    rv = store.start_review("alice", "dry_run", "schedule")
    store.finish_review(rv["id"], "done", {})
    assert not review.due("alice")                                       # this week's already ran
    store.put_settings("alice", mode="off")
    assert not review.due("alice", sun_19)


def test_job_runs_only_who_is_due(env, monkeypatch):
    _three_reports(person="alice", n=1)
    _three_reports(person="bob", n=1)
    store.put_settings("bob", mode="off")
    assert "self-review" in jobs.JOBS
    out = asyncio.run(jobs.run("self-review", {"force": True, "dry_run": True}))
    assert out["status"] == "ok" and "alice: dry_run done" in out["detail"] and "bob" not in out["detail"]
    out = asyncio.run(jobs.run("self-review", {}))                       # alice ran this week already
    assert "alice" not in out["detail"]


# ── routes (web-first) ──────────────────────────────────────────────────────

def test_routes_settings_run_and_eval_case(client, env):
    r = client.get("/v1/self-review", headers=A)
    assert r.status_code == 200 and r.json()["settings"]["mode"] == "dry_run"
    r = client.put("/v1/self-review/settings", json={"mode": "on", "day": 0, "time": "08:30"}, headers=A)
    assert r.json()["settings"] | {} and r.json()["settings"]["custom"] == {"mode": "on", "day": 0, "time": "08:30"}
    assert client.put("/v1/self-review/settings", json={"time": "25:00"}, headers=A).status_code == 422
    assert client.put("/v1/self-review/settings", json={"mode": "", "day": -1, "time": ""},
                      headers=A).json()["settings"]["custom"] == {}
    assert client.post("/v1/self-review/run", json={"dry_run": False}, headers=A).status_code == 409
    assert client.post("/v1/self-review/run", headers=A).status_code == 202
    _cid, _ms, _fid = _corrected()
    asyncio.run(review.run("alice", mode="on"))
    (ev,) = client.get("/v1/self-review", headers=A).json()["eval_cases"]
    # bob cannot decide alice's case
    assert client.post(f"/v1/self-review/eval-cases/{ev['id']}", json={"decision": "approve"},
                       headers=B).status_code == 404
    r = client.post(f"/v1/self-review/eval-cases/{ev['id']}", json={"decision": "reject"}, headers=A)
    assert r.json()["eval_case"]["status"] == "rejected"
    assert client.get("/v1/self-review", headers=A).json()["eval_cases"] == []


def test_eri_code_task_asks_for_the_eval_command_in_the_pr():
    t = {"key": "ERI-9", "title": "Miglioramento proposto: x", "type": "feature", "labels": ["eri-miglioramento"],
         "body": "## Verifica\n..."}
    assert "«Verifica»" in eri_work.task_text(t, "ERI", [], [])
    assert "«Verifica»" not in eri_work.task_text({**t, "labels": []}, "ERI", [], [])
