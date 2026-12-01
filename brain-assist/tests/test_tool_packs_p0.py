# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §180 P0: per-step telemetry, the tool-pack flag (no behaviour yet),
argument checks, the eval's `use_tool` unwrap and the bundled pilot sets.

Fictional people only (alice, bob); every number is invented."""
import asyncio
import json
import re
from collections import Counter

import pytest

from conftest import bearer

from assist import config, here, orchestrator
from assist.auth import Principal
from assist.eval import cases, runner
from assist.feedback import telemetry, trace
from assist.history import service as hsvc
from assist.tools import argcheck

A, B = bearer("sbmcp_alice"), bearer("sbmcp_bob")


@pytest.fixture
def people(fake):
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True},
                  {"user_id": "bob", "display_name": "Bob", "kind": "human"}]
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    return fake


# ── the flag ─────────────────────────────────────────────────────────────────

def test_flag_defaults_off_and_reads_users_and_mode(monkeypatch):
    for k in ("TOOL_PACKS", "TOOL_PACKS_USERS", "TOOL_PACKS_MODE"):
        monkeypatch.delenv(k, raising=False)
    config.reset()
    assert config.tool_packs_mode("alice") == "off"
    monkeypatch.setenv("TOOL_PACKS", "on")
    config.reset()
    assert config.tool_packs_mode("alice") == "dispatch"
    monkeypatch.setenv("TOOL_PACKS_USERS", "Alice")
    monkeypatch.setenv("TOOL_PACKS_MODE", "native")
    config.reset()
    assert config.tool_packs_mode("alice") == "native" and config.tool_packs_mode("bob") == "off"
    monkeypatch.setenv("TOOL_PACKS", "maybe")
    config.reset()
    assert config.tool_packs_mode("alice") == "off"
    config.reset()


def test_flag_on_for_other_users_changes_nothing_the_model_sees(people, client, monkeypatch):
    """The flag on for someone else: alice's tools and prompt are the same
    (P1 changes them only for the listed users, test_tool_packs_p1)."""
    seen = []
    for on in (False, True):
        monkeypatch.setenv("TOOL_PACKS", "on" if on else "off")
        monkeypatch.setenv("TOOL_PACKS_USERS", "bob")
        config.reset()
        people.llm_reply("Ciao!")
        r = client.post("/v1/assist", json={"text": "Ciao"}, headers=A)
        assert r.status_code == 200, r.text
        body = people.llm_requests[-1]
        seen.append((json.dumps(body.get("tools"), sort_keys=True), body["messages"][0]["content"]))
    config.reset()
    assert seen[0] == seen[1]


# ── telemetry on the recorded turn ───────────────────────────────────────────

def _turn(client, fake, headers=A, text="Cerca chi ha vinto il torneo di scacchi di Lione"):
    fake.llm_reply("", tool_calls=[("web_search", {"query": "torneo scacchi Lione"})])
    fake.llm_reply("Ha vinto Bob.")
    r = client.post("/v1/assist", json={"text": text}, headers=headers)
    assert r.status_code == 200, r.text
    cid = r.json()["conversation_id"]
    return next(m for m in hsvc.store().all_messages(cid) if m["role"] == "assistant")


def test_recorded_turn_keeps_per_step_numbers_not_content(people, client):
    ans = _turn(client, people)
    tr = ans["meta"]["trace"]
    steps = tr["llm_steps"]
    assert len(steps) == 2 and steps[0]["tools"] == ["web_search"] and "tools" not in steps[1]
    assert steps[0]["prompt_tokens"] == 100 and steps[0]["completion_tokens"] == 10
    assert isinstance(steps[0]["ms"], int)
    assert tr["surface"] == "api" and tr["tools_offered"] > 5 and tr["tools_tokens"] > 500
    assert tr["model"] and "tool_packs" not in tr
    blob = json.dumps(steps)
    assert "Lione" not in blob and "scacchi" not in blob    # names and numbers only
    page = client.get(f"/v1/history/conversations/{ans['conversation_id']}", headers=A).json()
    assert all("trace" not in m for m in page["messages"])


def test_capture_caps_steps_and_keeps_cache_and_finish():
    llm = [{"step": i, "ms": 100.4 + i, "first_token_ms": 50, "prompt_tokens": 1000 + i,
            "cached_tokens": 900, "completion_tokens": 5, "finish_reason": "tool_calls",
            "tools": ["a", "b"], "prefix_fp": "x"} for i in range(20)]
    tr = trace.capture({"llm": llm, "surface": "chat/voice", "tools_tokens": 1234, "total": 9000}, [])
    assert len(tr["llm_steps"]) == trace.MAX_LLM_STEPS
    assert tr["llm_steps"][0] == {"ms": 100, "first_token_ms": 50, "prompt_tokens": 1000, "cached_tokens": 900,
                                  "completion_tokens": 5, "finish_reason": "tool_calls", "tools": ["a", "b"],
                                  "prefix_fp": "x"}                # SPEC §690: optional
    assert tr["surface"] == "chat/voice" and tr["tools_tokens"] == 1234
    assert tr["llm"]["steps"] == 20            # the totals still count every step


def test_summarize_per_surface():
    def t(surface, ttft, n, prompt, cached, total):
        return {"surface": surface, "total_ms": total, "tools_tokens": 11000,
                "llm_steps": [{"first_token_ms": ttft, "prompt_tokens": prompt, "cached_tokens": cached}]
                + [{"first_token_ms": 10, "prompt_tokens": prompt, "cached_tokens": prompt}] * (n - 1)}
    rows = [t("app", 400, 1, 10000, 9000, 2000), t("app", 600, 3, 10000, 5000, 6000),
            t("assist/voice", 300, 1, 9000, 9000, 1500), {"surface": "app"}]   # the last: no steps
    s = telemetry.summarize(rows)
    assert set(s) == {"all", "app", "assist/voice"}
    app = s["app"]
    assert app["turns"] == 2 and app["ttft_ms_p50"] == 500 and app["steps_mean"] == 2
    assert app["step1_cache_ratio"] == 0.7
    assert app["cache_ratio"] == round((9000 + 5000 + 20000) / 40000, 3)
    assert s["all"]["turns"] == 3 and s["assist/voice"]["turn_ms_p50"] == 1500


def test_telemetry_endpoint_is_for_admins(people, client):
    _turn(client, people)
    _turn(client, people, headers=B)
    assert client.get("/v1/history/telemetry", headers=B).status_code == 403
    r = client.get("/v1/history/telemetry?days=1", headers=A)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["turns"] == 2 and d["surfaces"]["api"]["turns"] == 2
    assert client.get("/v1/history/telemetry?owner=bob", headers=A).json()["turns"] == 1
    assert "Lione" not in r.text


# ── argument checks ──────────────────────────────────────────────────────────

SCHEMA = {"type": "object", "properties": {
    "category": {"type": "string"}, "limit": {"type": "integer"}, "open_now": {"type": "boolean"},
    "mode": {"type": "string", "enum": ["walk", "drive"]},
    "tappe": {"type": "array", "items": {"type": "string"}}}, "required": ["category"]}


def test_argcheck_types_enums_required_unknown_and_coercions():
    assert argcheck.errors(SCHEMA, {"category": "pharmacy", "limit": "5", "open_now": "true"}) == []
    assert argcheck.errors(SCHEMA, '{"category": "atm", "tappe": ["a", "b"]}') == []
    errs = argcheck.errors(SCHEMA, {"limit": 2.5, "mode": "fly", "tappe": [1], "colour": "red"})
    joined = " | ".join(errs)
    for want in ("category: missing required", "limit: expected integer", "mode: 'fly' is not one of",
                 "tappe[0]: expected string", "colour: unknown parameter"):
        assert want in joined, joined
    assert argcheck.errors(SCHEMA, "{not json") == ["arguments: not valid JSON"]
    assert argcheck.errors(None, {"anything": 1}) == []
    assert argcheck.errors(SCHEMA, {"category": "x", "limit": True}) == ["limit: expected integer, got bool"]


# ── the eval: use_tool unwrap, new checks, figures ───────────────────────────

def test_turn_calls_unwrap_use_tool_and_check_args():
    msgs = [{"role": "user", "content": "q"},
            {"role": "assistant", "tool_calls": [
                {"function": {"name": "use_tool", "arguments": json.dumps(
                    {"name": "nearby_places", "args": {"category": "pharmacy", "open_now": True}})}},
                {"function": {"name": "nearby_places", "arguments": "{}"}}]},
            {"role": "tool", "content": "…"}]
    calls = runner.turn_calls(msgs)
    assert calls[0] == {"name": "nearby_places", "args": {"category": "pharmacy", "open_now": True},
                        "errors": [], "via": "use_tool"}
    assert calls[1]["name"] == "nearby_places" and "category: missing required" in calls[1]["errors"][0]


def test_score_args_validity_and_pack_checks_only_when_on():
    case = cases.validate({"cases": [{"id": "p", "question": "farmacia aperta?", "expect": {
        "tools": ["nearby_places"], "args": {"nearby_places": {"category": ["pharmacy", "farmacia"],
                                                               "open_now": True}},
        "args_valid": True, "packs": ["places"], "router_preload": True}}]})["cases"][0]
    call = {"name": "nearby_places", "args": {"category": "Farmacia", "open_now": True}, "errors": []}
    off = cases.score(case, {"text": "", "tools": ["nearby_places"], "calls": [call], "tool_packs": "off"})
    assert off["ok"], off
    assert not any(c["check"].startswith(("pack", "router")) for c in off["checks"])
    on = cases.score(case, {"text": "", "tools": ["nearby_places"], "calls": [call], "tool_packs": "dispatch",
                            "packs": {"places": "model"}})
    assert [c["check"] for c in on["checks"] if not c["ok"]] == ["router preload"]
    bad = cases.score(case, {"text": "", "tools": ["nearby_places"], "tool_packs": "off",
                             "calls": [{**call, "args": {"category": "atm"}, "errors": ["x: unknown parameter"]}]})
    failed = {c["check"] for c in bad["checks"] if not c["ok"]}
    assert failed == {"args nearby_places", "arguments valid"}


def test_totals_report_the_ab_figures():
    rs = [{"id": "a", "ok": True, "ms": 1000, "steps": 1, "step1_first_token_ms": 400, "prompt_tokens": 1000,
           "cached_tokens": 900, "args_valid": True, "tool_packs": "dispatch", "packs": {"places": "router"}},
          {"id": "b", "ok": False, "ms": 3000, "steps": 3, "step1_first_token_ms": 800, "prompt_tokens": 1000,
           "cached_tokens": 100, "args_valid": False, "tool_packs": "dispatch", "packs": {"places": "model"}}]
    t = cases.totals(rs)
    assert t["step1_ttft_ms_p50"] == 600 and t["steps_mean"] == 2 and t["cache_ratio"] == 0.5
    assert t["args_valid"] == "1/2" and t["router_recall"] == 0.5


def test_bundled_sets_match_the_spec_and_carry_no_personal_data():
    places = cases.load(runner.set_path("places"))
    core = cases.load(runner.set_path("core"))
    cats = Counter(c["category"] for c in places["cases"])
    assert cats == {"nearby": 12, "route": 10, "isochrone": 5, "position": 5, "multi_turn": 4,
                    "router_miss": 4, "negative": 6}
    assert len(core["cases"]) == 27 and places["here"] and core["here"]     # P2: +2
    assert all(c.get("turns") for c in places["cases"] if c["category"] == "multi_turn")
    raw = runner.set_path("places").read_text() + runner.set_path("core").read_text()
    assert not re.search(r"\b(?:\d{1,3}\.){3}\d{1,3}\b|@|https?://(?!example\.com)", raw)
    # every tool a case expects is a registered server tool or the phone's timer
    from assist.tools import CANONICAL, REGISTRY
    known = set(REGISTRY) | set(CANONICAL) | {"timer", "set_timer", "artifact", "ask_user", "consult_agent",
                             "load_tools", "percorso", "isocrona", "cerca_wiki", "leggi_wiki"}
    for c in places["cases"] + core["cases"]:
        e = c["expect"]
        for t in list(e.get("tools") or []) + list(e.get("tools_any") or []) + list(e.get("args") or {}):
            assert t in known, (c["id"], t)


def test_a_person_set_wins_over_a_bundled_one(tmp_path, monkeypatch):
    monkeypatch.setenv("EVAL_DIR", str(tmp_path))
    assert runner.set_path("places").parent == runner.BUNDLED
    (tmp_path / "cases").mkdir()
    (tmp_path / "cases" / "places.json").write_text('{"cases": []}', encoding="utf-8")
    assert runner.set_path("places") == tmp_path / "cases" / "places.json"


def test_eval_position_only_in_eval_turns():
    from assist.tools import ToolContext
    p = Principal("alice", ("alice",), "eval", "alice")
    ctx = ToolContext(principal=p, channel={"eval": True, "eval_here": {"lat": 45.0, "lon": 9.0}})
    h = asyncio.run(here.here(ctx))
    assert (h.lat, h.lon, h.source) == (45.0, 9.0, "phone")
    plain = ToolContext(principal=p, channel={"eval_here": {"lat": 45.0, "lon": 9.0}})
    h2 = asyncio.run(here.here(plain, allow_phone=False))
    assert h2 is None or (h2.lat, h2.lon) != (45.0, 9.0)


def test_runner_multi_turn_case_and_figures(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("EVAL_DIR", str(tmp_path))
    (tmp_path / "cases").mkdir()
    (tmp_path / "cases" / "m.json").write_text(json.dumps({"name": "m", "here": {"lat": 45.0, "lon": 9.0},
        "cases": [{"id": "two", "category": "multi_turn", "turns": ["Quanto fa 2 per 3?"],
                   "question": "E 17 per 23?",
                   "expect": {"numbers": [{"value": 391, "tol": 0}], "no_tools": ["load_tools"]}}]}),
        encoding="utf-8")
    fake.llm_reply("6")
    fake.llm_reply("391")
    run_ = asyncio.run(runner.run("m", user="erin"))
    r = run_["results"][0]
    assert r["ok"], r["checks"]
    assert r["prior_turns"][0]["question"] == "Quanto fa 2 per 3?"
    # the second turn saw the first one: same in-process session
    assert any(m.get("content") == "6" for m in fake.llm_requests[-1]["messages"])
    assert r["tool_packs"] == "off" and isinstance(r["step1_prompt_tokens"], int) and r["args_valid"] is None
    assert run_["config"]["tool_packs"] == "off" and run_["pollution"]["ok"] is True


def test_orchestrator_imports_flag_helper():
    assert orchestrator.tool_packs_mode is config.tool_packs_mode


def test_trace_keeps_prefix_fp_and_reasoning_and_old_rows_still_read():
    """SPEC §690: `prefix_fp` and `reasoning` are optional per-step fields."""
    fp = "tools:a1b2c3 sys:d4e5f6 hist:0a1b2c"
    tr = trace.capture({"llm": [{"ms": 5, "prefix_fp": fp, "reasoning": "xhigh"},
                                {"ms": 6, "prefix_fp": fp * 5, "reasoning": "off"},
                                {"ms": 7}]}, [])
    a, b, c = tr["llm_steps"]
    assert a["prefix_fp"] == fp and a["reasoning"] == "xhigh"
    assert len(b["prefix_fp"]) == 60 and b["reasoning"] == "off"
    assert "prefix_fp" not in c and "reasoning" not in c          # an old row reads as before


def test_recorded_turn_has_fingerprint_hashes_and_a_level_word(people, client):
    steps = _turn(client, people)["meta"]["trace"]["llm_steps"]
    assert re.fullmatch(r"tools:\w{6} sys:\w{6} hist:\w{6}", steps[0]["prefix_fp"])
    assert steps[0]["reasoning"] == "off"


def test_reasoning_label_from_the_request_kwargs():
    from types import SimpleNamespace
    from assist.orchestration import loop
    mk = lambda kw: SimpleNamespace(model="m", template_kwargs=kw)
    assert loop._reasoning_label(mk({"reasoning_effort": "high"})) == "high"
    assert loop._reasoning_label(mk({"enable_thinking": False})) == "off"
    assert loop._reasoning_label(mk({"enable_thinking": True})) == "on"
    assert loop._reasoning_label(mk(None)) == "off"
