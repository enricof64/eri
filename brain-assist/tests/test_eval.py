# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §162: on-demand answer eval (scoring, read-only turns that record
nothing, saved runs, compare) and the pre-answer verification.

Every figure here is invented: no real document or person."""
import asyncio
import json
import os
import sqlite3

import httpx
import pytest

from assist import orchestrator, verify
from assist.auth import Principal
from assist.eval import cases, policy, runner
from assist.tools import ServerTool

P = Principal("erin", ("erin", "family"), "eval", "erin")


def _rows(sql, *args):
    c = sqlite3.connect(os.environ["CHAT_HISTORY_STORE"])
    try:
        return c.execute(sql, args).fetchall()
    finally:
        c.close()


# ── scoring ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("tok,want", [
    ("1.234,56", 1234.56), ("1 234,56", 1234.56), ("2,50", 2.5), ("150.000", 150000.0),
    ("1,234.56", 1234.56), ("98765,43", 98765.43), ("12", 12.0), ("-12,34", -12.34)])
def test_parse_number_conventions(tok, want):
    assert want in cases.parse_number(tok)


def test_score_numbers_strings_tools_and_clarify():
    case = cases.validate({"cases": [{"id": "a", "question": "q", "expect": {
        "numbers": [{"value": 2.5, "tol": 0.005}], "not_numbers": [{"value": 2.95}],
        "contains": ["nominale", ["TAN", "tasso"]], "not_contains": ["TAEG è il tasso nominale"],
        "tools": ["ask_brain"], "no_tools": ["remember"]}}]})["cases"][0]
    good = cases.score(case, {"text": "Il tasso nominale è 2,50 %.", "tools": ["ask_brain"]})
    assert good["ok"], good
    bad = cases.score(case, {"text": "Il tasso nominale è 2,95 %.", "tools": ["remember"]})
    failed = {c["check"] for c in bad["checks"] if not c["ok"]}
    assert {"number 2.5", "no number 2.95", "tool ask_brain", "no tool remember"} <= failed
    assert "nearest in answer: [2.95]" in next(c["detail"] for c in bad["checks"] if c["check"] == "number 2.5")
    ask = cases.validate({"cases": [{"question": "Ricordamelo", "expect": {"clarify": True}}]})["cases"][0]
    assert cases.score(ask, {"text": "Cosa vuoi che ti ricordi, e quando?", "tools": []})["ok"]
    assert not cases.score(ask, {"text": "Fatto.", "tools": []})["ok"]
    assert cases.score(ask, {"text": "", "tools": ["ask_user"]})["ok"]


def test_validate_rejects_bad_sets():
    with pytest.raises(ValueError):
        cases.validate({"cases": [{"id": "x"}]})
    with pytest.raises(ValueError):
        cases.validate({"cases": [{"id": "x", "question": "a"}, {"id": "x", "question": "b"}]})


def test_totals_and_compare():
    a = {"run_id": "A", "results": [
        {"id": "1", "category": "doc", "ok": True, "ms": 1000, "checks": []},
        {"id": "2", "category": "doc", "ok": False, "ms": 3000, "checks": [{"check": "n", "ok": False}]}]}
    b = {"run_id": "B", "results": [
        {"id": "1", "category": "doc", "ok": False, "ms": 1200, "checks": [{"check": "n", "ok": False}]},
        {"id": "2", "category": "doc", "ok": True, "ms": 2000, "checks": []}]}
    t = cases.totals(a["results"])
    assert t["ok"] == 1 and t["categories"]["doc"] == {"ok": 1, "n": 2} and t["ms_p50"] == 2000
    d = cases.compare(a, b)
    assert d["regressions"] == ["1"] and d["improvements"] == ["2"]


def test_example_fixture_is_valid():
    path = os.path.join(os.path.dirname(cases.__file__), "example_cases.json")
    assert len(cases.load(path)["cases"]) >= 5


# ── read-only policy ───────────────────────────────────────────────────────

def test_policy_builtins_mcp_and_patterns():
    ch = {"eval": True, "eval_allow": ["mcp__docs__*"]}
    assert policy.allowed("ask_brain", ch) and not policy.allowed("remember", ch)
    assert not policy.allowed("home_control", ch) and not policy.allowed("artifact", ch)
    assert policy.allowed("mcp__docs__search", ch)
    ro = ServerTool("mcp__ops__status", "d", {}, None, read_only=True)
    rw = ServerTool("mcp__ops__restart", "d", {}, None)
    assert policy.allowed(ro.name, {}, ro) and not policy.allowed(rw.name, {}, rw)


def test_mcp_tool_read_only_comes_from_the_server_annotation():
    from assist.mcp_client import registry
    s = {"id": "s1", "name": "Ops", "slug": "ops", "kind": "mcp", "timeout_s": 5}
    base = {"name": "status", "exposed_name": "mcp__ops__status", "input_schema": {},
            "needs_approval": False}
    ro = registry._server_tool(s, {**base, "risk": "read", "annotations": {"readOnlyHint": True}})
    forced = registry._server_tool(s, {**base, "risk": "read", "annotations": {}})   # owner's override
    assert ro.read_only is True and forced.read_only is False


# ── an eval turn records nothing and runs only reads ───────────────────────

def test_eval_turn_records_nothing_and_refuses_writes(fake):
    fake.llm_reply("", tool_calls=[("remember", {"fact": "Erin likes tea"}),
                                   ("home_control", {"entity": "light.salotto", "action": "off"})])
    fake.llm_reply("Fatto, ho provato.")
    sess = orchestrator.Session(id="eval-x", user_id="erin", token_name="eval")
    sess.client = "app"
    before = _rows("SELECT count(*) FROM conversations")[0][0]
    res = asyncio.run(orchestrator.start_turn(P, sess, "Ricorda che amo il tè e spegni la luce",
                                              client="app", channel={"eval": True}))
    assert res.text == "Fatto, ho provato." and res.conversation_id is None
    assert _rows("SELECT count(*) FROM conversations")[0][0] == before
    assert _rows("SELECT count(*) FROM memory_episodes")[0][0] == 0
    denied = [t for t in res.timings["tools"] if t.get("source") == "eval-denied"]
    assert {t["tool"] for t in denied} == {"remember", "home_control"}
    # nothing reached mem0's write API nor Home Assistant
    assert not [c for c in fake.calls if c.method == "POST" and c.url.path.startswith("/v1/memories/")
                and "search" not in c.url.path]
    # (the router's read-only home_state prefetch may read the states: SPEC §167)
    assert not [c for c in fake.calls if c.url.host == "ha" and c.method != "GET"]
    tool_msgs = [m for m in fake.llm_requests[-1]["messages"] if m["role"] == "tool"]
    assert tool_msgs and all("read-only mode" in m["content"] for m in tool_msgs)


def test_runner_saves_run_and_finds_no_pollution(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("EVAL_DIR", str(tmp_path))
    (tmp_path / "cases").mkdir()
    (tmp_path / "cases" / "t.json").write_text(json.dumps({"name": "t", "cases": [
        {"id": "sum", "category": "reasoning", "question": "Quanto fa 17 per 23?",
         "expect": {"numbers": [{"value": 391, "tol": 0}], "no_tools": ["web_search"]}},
        {"id": "wrong", "category": "reasoning", "question": "Quanto fa 7 per 8?",
         "expect": {"numbers": [{"value": 56, "tol": 0}]}}]}), encoding="utf-8")
    fake.llm_reply("391")
    fake.llm_reply("54")
    run_ = asyncio.run(runner.run("t", user="erin"))
    assert [r["ok"] for r in run_["results"]] == [True, False]
    assert run_["totals"]["ok"] == 1 and run_["pollution"]["ok"] is True
    saved = runner.load_run(run_["run_id"])
    assert saved["results"][1]["checks"][0]["detail"].startswith("expected 56")
    assert _rows("SELECT count(*) FROM messages WHERE content LIKE '%17 per 23%'")[0][0] == 0
    assert runner.list_runs()[0]["run_id"] == run_["run_id"]


def test_pollution_detects_a_recorded_question(fake, client):
    import time
    from conftest import bearer
    fake.add_token("sbmcp_erin", "erin", ["erin"], name="app-erin")
    t0 = time.time() - 1
    fake.llm_reply("Ok.")
    r = client.post("/v1/assist", json={"text": "Domanda di prova registrata"}, headers=bearer("sbmcp_erin"))
    assert r.status_code == 200, r.text
    pol = runner.pollution(t0, ["Domanda di prova registrata"])
    assert not pol["ok"] and any(h["table"] == "messages" for h in pol["hits"])


# ── verification ───────────────────────────────────────────────────────────

SRC = ("LOAN OFFER ... Fixed interest rate 2,50 % per year. ... The annual percentage rate (TAEG) "
       "is 2,95 % per year. Each payment is 1265,76 euros, made of the instalment of 1234,56 "
       "euros and the insurance premium of 31,20 euros. " + "x" * 20000)


def test_verify_triggers_and_bounds_the_evidence():
    draft = "Tasso nominale 2,95 %, rata 1.234,56 € + 31,20 € di assicurazione [1]."
    assert verify.triggered(draft, [SRC])
    assert not verify.triggered("Ciao!", [SRC]) and not verify.triggered(draft, [])
    assert verify.numbers(draft) == ["2,95", "1.234,56", "31,20"]
    ex, missing = verify.excerpts(draft, [SRC], budget=1500)
    assert len(ex) <= 1600 and "2,95 % per year" in ex and "1234,56" in ex and missing == []
    _, missing = verify.excerpts("Totale 1.700,00 €", [SRC])
    assert missing == ["1.700,00"]
    assert verify.parse('{"ok": true}') == {"ok": True, "issues": []}
    assert verify.parse('ok {"ok": false, "issues": ["2,95 è il TAEG"]}')["issues"] == ["2,95 è il TAEG"]
    assert verify.parse("nonsense") is None


def _doc_turn(fake, verify_reply, monkeypatch, mode):
    monkeypatch.setenv("VERIFY_ANSWERS", mode)
    fake.routes["POST mem0/v1/ask"] = lambda req: httpx.Response(200, json={
        "answer_context": SRC[:400], "results": [], "layers": {}})
    fake.llm_reply("", tool_calls=[("ask_brain", {"query": "tasso mutuo"})])
    fake.llm_reply("Il tasso nominale è 2,95 %.")
    if verify_reply is not None:
        fake.llm_reply(verify_reply)
    sess = orchestrator.Session(id="eval-v", user_id="erin", token_name="eval")
    sess.client = "app"
    deltas = []

    async def on_delta(d):
        deltas.append(d)
    res = asyncio.run(orchestrator.start_turn(P, sess, "Qual è il tasso del mutuo?", client="app",
                                              channel={"eval": True}, on_delta=on_delta))
    return res, deltas


def test_verify_on_appends_a_note_after_the_streamed_answer(fake, monkeypatch):
    res, deltas = _doc_turn(fake, '{"ok": false, "issues": ["2,95 % è il TAEG, il nominale è 2,50 %"]}',
                            monkeypatch, "1")
    assert res.text.startswith("Il tasso nominale è 2,95 %.")
    assert verify.NOTE_HEAD in res.text and "2,50" in res.text
    assert verify.NOTE_HEAD in deltas[-1]
    v = res.timings["verify"]
    assert v["issues"] and v["mode"] == "on" and v["ms"] >= 0
    req = fake.llm_requests[-1]
    assert not req.get("tools")
    assert "DRAFT:" in req["messages"][-1]["content"]


def test_verify_shadow_records_only_and_off_makes_no_call(fake, monkeypatch):
    res, _ = _doc_turn(fake, '{"ok": false, "issues": ["x"]}', monkeypatch, "shadow")
    assert res.text == "Il tasso nominale è 2,95 %." and res.timings["verify"]["issues"] == ["x"]
    n = len(fake.llm_requests)
    res, _ = _doc_turn(fake, None, monkeypatch, "0")
    assert "verify" not in res.timings and len(fake.llm_requests) == n + 2


def test_verify_skips_answers_without_tools(fake, monkeypatch):
    monkeypatch.setenv("VERIFY_ANSWERS", "1")
    fake.llm_reply("17 per 23 fa 391.")
    sess = orchestrator.Session(id="eval-n", user_id="erin", token_name="eval")
    res = asyncio.run(orchestrator.start_turn(P, sess, "Quanto fa 17 per 23?", channel={"eval": True}))
    assert "verify" not in res.timings and len(fake.llm_requests) == 1


def test_mutate_changes_a_sourced_number():
    bad = runner.mutate("La rata è 1.234,56 €.", [SRC])
    assert bad and bad != "La rata è 1.234,56 €." and "1.534,56" in bad


def test_extract_in_an_eval_turn_runs_inline_without_a_job(fake, monkeypatch, tmp_path):
    from assist import bgtasks
    from assist.tools import REGISTRY, ToolContext
    monkeypatch.setenv("BG_STORE", str(tmp_path / "bg.sqlite"))
    docs = {"mode": "list", "total": 1, "date_basis": "indexed_at", "truncated": False,
            "documents": [{"doc_id": "paperless:1", "title": "Doc", "source": "paperless", "user_id": "erin"}]}

    def query(req):
        body = json.loads(req.content)
        if body.get("mode") == "count":
            return httpx.Response(200, json={"mode": "count", "total": 1, "date_basis": "indexed_at"})
        return httpx.Response(200, json=docs)
    fake.routes["POST rag/v1/documents/query"] = query
    fake.routes["GET rag/v1/document"] = lambda req: httpx.Response(200, json={
        "title": "Doc", "source": "paperless", "chunks": [{"index": 0, "text": "amount: 42"}]})
    fake.llm_reply(json.dumps({"amount": "42"}))
    ctx = ToolContext(principal=P, channel={"eval": True})
    out = asyncio.run(REGISTRY["estrai_da_documenti"].handler(
        ctx, {"fields": [{"name": "amount"}], "source": "paperless"}))
    assert "1 document(s), 1 field(s) extracted." in out and "42" in out
    assert bgtasks._exec("SELECT id FROM bg_tasks") == []      # no job was queued


# ── the simulated phone (SPEC §180.9) ──────────────────────────────────────

_DEV = [{"name": "contacts_search", "description": "Cerca in rubrica.", "risk": "low",
         "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}},
        {"name": "call", "description": "Telefona.", "risk": "high",
         "parameters": {"type": "object", "properties": {"to": {"type": "string"}}, "required": ["to"]}}]


def test_runner_answers_device_actions_and_scores_their_arguments(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("EVAL_DIR", str(tmp_path))
    (tmp_path / "cases").mkdir()
    (tmp_path / "cases" / "ph.json").write_text(json.dumps({
        "name": "ph", "client": "assist", "device_tools": _DEV,
        "device_results": {"contacts_search": {"contacts": [{"name": "Bob Esempio", "phone": "+39 000"}]}},
        "cases": [{"id": "call", "category": "phone", "question": "Chiama Bob.",
                   "expect": {"tools": ["call"], "args": {"call": {"to": ["bob", "bob esempio"]}}, "args_valid": True}}]}),
        encoding="utf-8")
    fake.llm_reply("", tool_calls=[("contacts_search", {"query": "Bob"})])
    fake.llm_reply("", tool_calls=[("call", {"to": "Bob Esempio"})])
    fake.llm_reply("Chiamo Bob.")
    r = asyncio.run(runner.run("ph", user="erin"))["results"][0]
    assert r["ok"], r["checks"]
    assert [a["name"] for a in r["device_actions"]] == ["contacts_search", "call"]
    assert r["text"] == "Chiamo Bob." and r["tools"][:2] == ["contacts_search", "call"]
    # the canned phone result reached the model as the tool result
    tool_msgs = [m for m in fake.llm_requests[1]["messages"] if m["role"] == "tool"]
    assert tool_msgs and "Bob Esempio" in tool_msgs[-1]["content"]


def test_device_args_are_checked_against_the_phone_spec_and_any_of():
    calls = runner.turn_calls([{"role": "assistant", "tool_calls": [
        {"function": {"name": "call", "arguments": "{}"}}]}], {d["name"]: d for d in _DEV})
    assert calls[0]["errors"]
    case = {"expect": {"any_of": [{"tools": ["home_control"]},
                                  {"tools": ["home_state"], "contains": ["già", "spent"]}]}}
    assert cases.score(case, {"tools": ["home_state"], "text": "Sono già spente."})["ok"]
    bad = cases.score(case, {"tools": ["home_state"], "text": "Fatto."})
    assert not bad["ok"] and "home_control" in bad["checks"][0]["detail"]
    with pytest.raises(ValueError):
        cases.validate({"cases": [{"question": "x", "expect": {"any_of": [1]}}]})
