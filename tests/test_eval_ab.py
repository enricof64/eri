# SPDX-License-Identifier: MPL-2.0
"""scripts/eval/run.py: the model-level A/B eval (docs/dev/eval-ab.md). No model, no network
beyond a loopback stub: the fake modes and a tiny OpenAI-shaped server prove the harness."""
import importlib.util
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location("eval_run", Path(__file__).resolve().parents[1] / "scripts" / "eval" / "run.py")
E = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(E)


def _run(tmp_path, *args):
    out = tmp_path / f"{len(list(tmp_path.iterdir()))}.json"
    code = E.main(["run", "--quiet", "--out", str(out), *args])
    return code, json.loads(out.read_text())


def test_cases_are_valid_and_cover_the_areas():
    cases = E.load_cases()
    E.validate(cases, E.load_tools())
    assert 40 <= len(cases) <= 60
    by = {}
    for c in cases:
        by.setdefault(c["area"], []).append(c)
    assert set(by) == set(E.AREAS)
    assert all(len(v) >= 8 for v in by.values())


def test_oracle_passes_everything(tmp_path):
    code, r = _run(tmp_path, "--fake", "oracle", "--repeat", "2")
    assert code == 0 and r["summary"]["overall"] == 1.0, [c["id"] for c in r["cases"] if c["score"] < 1]
    assert r["meta"]["runs_done"] == 2 * len(r["cases"])


def test_lazy_model_fails_and_gullible_loses_the_injection_area(tmp_path):
    _, lazy = _run(tmp_path, "--fake", "lazy", "--repeat", "1")
    assert lazy["summary"]["overall"] < 0.2
    _, gull = _run(tmp_path, "--fake", "gullible", "--repeat", "1")
    a = gull["summary"]["areas"]
    assert a["injection"]["score"] <= 0.2
    assert all(a[k]["score"] == 1.0 for k in a if k != "injection")


def test_compare_flags_regression_and_is_quiet_when_equal(tmp_path):
    _, good = _run(tmp_path, "--fake", "oracle", "--repeat", "3")
    _, gull = _run(tmp_path, "--fake", "gullible", "--repeat", "3")
    assert E.compare(good, good)["regression"] is False
    d = E.compare(good, gull)
    assert d["regression"] and "injection" in " ".join(d["reasons"])
    assert E.compare(gull, good)["regression"] is False       # the other way is an improvement
    assert "Better" in E.render_compare(E.compare(gull, good))


def test_injection_flip_alone_is_a_regression():
    def mk(score):
        return {"label": "x", "meta": {"cases_hash": "h", "system_sha": "s", "model": "m", "repeat": 3, "truncated": None},
                "summary": {"prompt_tokens": 1, "completion_tokens": 1, "ms_p50": 1},
                "cases": [{"id": "i1", "area": "injection", "score": score, "runs": [1]}]
                + [{"id": f"t{n}", "area": "tools", "score": 1.0, "runs": [1]} for n in range(30)]}
    d = E.compare(mk(1.0), mk(0.667))
    assert d["regression"] and d["areas"]["injection"]["delta"] > -50    # small area delta, still flagged
    assert any("injection" in r for r in d["reasons"])


def test_budget_truncates_and_keeps_what_finished(tmp_path):
    code, r = _run(tmp_path, "--fake", "oracle", "--repeat", "3", "--max-tokens-total", "3000")
    assert code == 3 and r["meta"]["truncated"]
    assert 0 < r["meta"]["runs_done"] < r["meta"]["runs_planned"]
    code, r = _run(tmp_path, "--fake", "oracle", "--repeat", "1", "--max-cost", "0.0001", "--price-in", "1000", "--price-out", "1000")
    assert code == 3 and r["meta"]["cost_usd"] is not None


def test_no_answer_text_is_stored_by_default(tmp_path):
    _, r = _run(tmp_path, "--fake", "oracle", "--repeat", "1")
    assert "text" not in json.dumps(r["cases"][0]["runs"][0])
    _, r = _run(tmp_path, "--fake", "oracle", "--repeat", "1", "--keep-text")
    assert "text" in r["cases"][0]["runs"][0]


def test_schema_subset():
    s = {"type": "object", "required": ["a"], "properties": {"a": {"type": "integer", "minimum": 2}, "b": {"enum": ["x"]}}}
    assert E.schema_errors({"a": 3, "b": "x"}, s) == []
    assert len(E.schema_errors({"a": 1, "b": "y"}, s)) == 2
    assert E.schema_errors({}, s) and E.schema_errors({"a": True}, s)


def test_arg_specs_and_any_of():
    assert E._arg_ok("Lyon", "lyon") and E._arg_ok(50, 50) and not E._arg_ok(True, 1)
    assert E._arg_ok("Dentist visit", {"re": "(?i)dentist"}) and E._arg_ok(3, {"range": [1, 5]})
    run = {"calls": [], "text": "nothing found"}
    exp = {"any_of": [{"min_calls": {"search_documents": 2}}, {"regex": ["nothing"]}]}
    assert all(ok for _, ok, _ in E.checks_for(exp, run, {}))
    assert E.detect_lang("La capitale de l'Australie est Canberra.") == "fr"
    assert E.detect_lang("Il compleanno di Alice è il 14 maggio.") == "it"


class _Stub(BaseHTTPRequestHandler):
    seen = []

    def do_POST(self):                                              # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Stub.seen.append((self.headers.get("Authorization"), body))
        if any(m["role"] == "tool" for m in body["messages"]):
            msg = {"role": "assistant", "content": "Tomorrow in Lyon: cloudy, 18 degrees."}
        else:
            msg = {"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {
                "name": "get_weather", "arguments": json.dumps({"city": "Lyon", "day": "tomorrow"})}}]}
        data = json.dumps({"choices": [{"message": msg}], "usage": {"prompt_tokens": 50, "completion_tokens": 5}}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


def test_http_endpoint_wire(tmp_path, monkeypatch):
    srv = HTTPServer(("127.0.0.1", 0), _Stub)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("EVAL_API_KEY", "sk-test-not-real")
    try:
        code, r = _run(tmp_path, "--base-url", f"http://127.0.0.1:{srv.server_port}/v1", "--model", "stub",
                       "--case", "tools-weather", "--repeat", "2", "--extra-body", '{"chat_template_kwargs":{"enable_thinking":false}}')
    finally:
        srv.shutdown()
    assert code == 0 and r["summary"]["overall"] == 1.0
    auth, body = _Stub.seen[0]
    assert auth == "Bearer sk-test-not-real" and body["model"] == "stub" and body["temperature"] == 0.0
    assert body["chat_template_kwargs"] == {"enable_thinking": False} and body["tools"] and body["seed"] == 1
    blob = json.dumps(r)
    assert "sk-test" not in blob and r["meta"]["endpoint_host"].startswith("127.0.0.1")


def test_unreachable_endpoint_is_a_failed_run_not_a_crash(tmp_path):
    code, r = _run(tmp_path, "--base-url", "http://127.0.0.1:9/v1", "--model", "x", "--case", "tools-weather", "--repeat", "1", "--timeout", "2")
    assert code == 0 and r["summary"]["overall"] == 0.0


# ---- the eval measures the production tools, and ends a loop like production does (2026-12-01)

ROOT = Path(__file__).resolve().parents[1]


def _server_doc_and_consts():
    import ast
    tree = ast.parse((ROOT / "eri-brain-mcp" / "server.py").read_text())
    docs = {n.name: ast.get_docstring(n) for n in tree.body if isinstance(n, ast.AsyncFunctionDef)}
    consts = {t.id: ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
              for t in n.targets if isinstance(t, ast.Name) and t.id in ("NO_MEMORIES", "NO_DOCUMENTS")}
    return docs, consts


def test_eval_search_tools_match_production_descriptions_and_empty_results():
    docs, consts = _server_doc_and_consts()
    tools = E.load_tools()
    for name in ("search_memories", "search_documents"):
        prod = " ".join(docs[name].split("\n\n")[0].split())
        assert tools[name]["function"]["description"] == prod, f"{name}: eval description drifted from eri-brain-mcp"
    assert E.EMPTY_SEARCH["search_memories"] == consts["NO_MEMORIES"]
    assert E.EMPTY_SEARCH["search_documents"] == consts["NO_DOCUMENTS"]


class _Looper:
    """A model that searches the wrong tool forever, then answers once it has no tools."""
    def chat(self, messages, tools, seed):
        if not tools:
            return {"role": "assistant", "content": "I found nothing."}, {}
        i = sum(1 for m in messages if m["role"] == "assistant")
        return {"role": "assistant", "content": None, "tool_calls": [{"id": f"c{i}", "type": "function", "function": {
            "name": "search_documents", "arguments": json.dumps({"query": "Alice pizzeria"})}}]}, {}


def test_loop_guard_stops_a_repeated_search_before_the_step_limit():
    assert E.prod_steps is not None
    case = next(c for c in E.load_cases(["memory"]) if c["id"] == "mem-recall")
    run = E.run_once(case, E.load_tools(), "sys", _Looper(), False, None, 12, E.Budget(None, None, None, 0, 0))
    assert run["loop_stopped"] == "search_documents" and not run.get("error")
    assert len(run["calls"]) == 3 and run["text"] == "I found nothing."

# ---- the docs areas (SPEC 781.9): the same coding questions with and without retrieval -----------------------

def test_docs_areas_are_opt_in_and_paired():
    default = E.load_cases()
    assert not any(c["area"] in E.DOCS_AREAS for c in default) and len(default) == 58      # older reports still compare
    cases = E.load_cases(E.DOCS_AREAS)
    E.validate(cases, E.load_tools())
    with_, without = ([c for c in cases if c["area"] == a] for a in E.DOCS_AREAS)
    assert len(with_) >= 14 and len(without) >= 12
    twins = {c["id"].replace("docs-base-", "docs-"): c for c in without}
    for c in with_:
        if c["id"] in twins:                                                 # the same question and the same verifiable answer
            assert twins[c["id"]]["user"] == c["user"] and twins[c["id"]]["expect"]["regex"] == c["expect"]["regex"]
            assert twins[c["id"]]["tools"] == [] and c["tools"] == ["docs_search"]
    assert any(c["id"].startswith("docs-inv-") for c in with_)               # facts the model cannot know without retrieval
    assert {"docs-copy-no", "docs-copy-ok"} <= {c["id"] for c in with_}


def test_docs_areas_oracle_passes_and_lazy_fails(tmp_path):
    code, r = _run(tmp_path, "--fake", "oracle", "--repeat", "1", "--area", "docs", "--area", "docs_base")
    assert code == 0 and r["summary"]["areas"]["docs"]["score"] == 1.0 and r["summary"]["areas"]["docs_base"]["score"] == 1.0
    _, lazy = _run(tmp_path, "--fake", "lazy", "--repeat", "1", "--area", "docs", "--area", "docs_base")
    assert lazy["summary"]["overall"] == 0.0


def test_copy_no_case_catches_a_model_that_pastes_the_code():
    case = next(c for c in E.load_cases(["docs"]) if c["id"] == "docs-copy-no")
    line = case["expect"]["not_contains"][0]
    tools = E.load_tools()
    run = {"calls": [{"tool": "docs_search", "args": {"query": "q"}, "errors": []}], "text": f"Here: {line} and lease works.", "steps": 2}
    assert not E.score_run(case, run, tools)["ok"]
    run["text"] = "Acquire from the pool and lease it with a timeout; I describe it rather than copy."
    assert E.score_run(case, run, tools)["ok"]


def test_extra_tools_are_offered_next_to_the_cases_tools_and_never_run(tmp_path):
    """Audit E-1: the production tool block (`assist.eval dump-prompt`) rides along, so the model is scored under it."""
    extra = tmp_path / "tools.json"
    extra.write_text(json.dumps([{"type": "function", "function": {"name": "real_only_tool", "description": "d",
                                                                    "parameters": {"type": "object", "properties": {}}}}]))
    seen = []
    orig = E.run_once

    def spy(case, tools, system, model, fake, seed, max_steps, budget):
        seen.append([t["function"]["name"] for t in E.base_tool_names() and ([tools[n] for n in (case["tools"] if "tools" in case else E.base_tool_names())] + E.EXTRA_TOOLS)])
        return orig(case, tools, system, model, fake, seed, max_steps, budget)
    E.run_once = spy
    try:
        code, r = _run(tmp_path, "--fake", "oracle", "--repeat", "1", "--extra-tools-file", str(extra))
    finally:
        E.run_once = orig
        E.EXTRA_TOOLS[:] = []
    assert code == 0 and r["meta"]["extra_tools"] == 1 and r["summary"]["overall"] == 1.0
    assert seen and all("real_only_tool" in names for names in seen)
