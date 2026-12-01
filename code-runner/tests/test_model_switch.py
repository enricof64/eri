# SPDX-License-Identifier: AGPL-3.0-only
"""Changing the model of a session between prompts, and the egress routes of a
model + reasoning choice (SPEC §125)."""
import asyncio
import json

import pytest

from code_runner import egress, tokens
from code_runner.engine import PiEngine
from code_runner.sessions import ModeError, model_routes

from conftest import make_repo, requires_git
from test_sessions import MODELS, SETTLED, ScriptPipe, finished_run, manager_with, text, until

KEY = "k" * 40
HIGH = {"id": "eri-nothink@high", "upstream": "base-27b", "chat_template_kwargs": {"reasoning_effort": "xhigh"},
        "max_tokens": 32768}


def test_routes_only_for_entries_with_an_upstream():
    models = [{"id": "eri-nothink"}, HIGH, {"id": "same", "upstream": "same"}]
    assert model_routes(models) == {"eri-nothink@high": {"model": "base-27b", "kw": {"reasoning_effort": "xhigh"}}}


def test_token_carries_signed_routes_of_its_models_only():
    tok = tokens.mint(KEY, "s1", ["eri-nothink@high"], 60,
                      routes={"eri-nothink@high": {"model": "base-27b"}, "other": {"model": "x"}})
    claims = tokens.verify(KEY, tok)
    assert claims["routes"] == {"eri-nothink@high": {"model": "base-27b"}}
    assert "routes" not in tokens.verify(KEY, tokens.mint(KEY, "s1", ["a"], 60))


def test_egress_sends_the_upstream_with_the_session_parameters(monkeypatch):
    from fastapi.testclient import TestClient
    import httpx
    seen = []

    def upstream(req: httpx.Request):
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"choices": []})

    monkeypatch.setenv("CODE_EGRESS_KEY", KEY)
    monkeypatch.setenv("CODE_LLM_KEY", "real")
    monkeypatch.setenv("CODE_LLM_UPSTREAM", "http://litellm/v1")
    monkeypatch.delenv("CODE_PRIORITY_URL", raising=False)
    monkeypatch.delenv("CODE_LLAMA_SWAP_URL", raising=False)
    monkeypatch.setattr(egress, "TRANSPORT", httpx.MockTransport(upstream))
    tok = tokens.mint(KEY, "s1", ["eri-nothink@high", "eri-nothink"], 60, routes=model_routes([HIGH]))
    c = TestClient(egress.app)
    h = {"authorization": f"Bearer {tok}"}
    msg = [{"role": "user", "content": "hi"}]
    r = c.post("/v1/chat/completions", headers=h,
               json={"model": "eri-nothink@high", "messages": msg, "chat_template_kwargs": {"enable_thinking": True}})
    assert r.status_code == 200
    assert seen[-1]["model"] == "base-27b"
    assert seen[-1]["chat_template_kwargs"] == {"reasoning_effort": "xhigh"}   # the sandbox's own are dropped
    c.post("/v1/chat/completions", headers=h, json={"model": "eri-nothink", "messages": msg})
    assert seen[-1]["model"] == "eri-nothink" and "chat_template_kwargs" not in seen[-1]


@requires_git
def test_model_changes_between_prompts_and_the_next_run_uses_it(env):
    make_repo(env["root"] / "repo")
    p1, p2 = ScriptPipe([[text("one"), SETTLED]]), ScriptPipe([[text("two"), SETTLED]])
    m = manager_with([p1, p2])

    async def go():
        sess = await m.create("owner", "worktree", "x", "eri-nothink", MODELS, path="repo")
        await finished_run(sess)
        out = await m.set_model(sess.id, "eri-nothink@high", [HIGH],
                                note={"text": "Base 27B", "mode": "high"})
        await m.submit(sess.id, "again")
        await until(sess, "done", status="ok")
        await sess.task_handle
        return sess, out

    sess, out = asyncio.run(go())
    assert out == {"model": "eri-nothink@high", "planner_model": None, "from": "eri-nothink", "changed": True}
    assert [mod for _, mod, _ in m.made] == ["eri-nothink", "eri-nothink@high"]
    assert sess.model == "eri-nothink@high" and [x["id"] for x in sess.models] == ["eri-nothink@high"]
    ev = next(e for e in sess.events if e["type"] == "model")
    assert ev["from"] == "eri-nothink" and ev["model"] == "eri-nothink@high"
    step = next(e["step"] for e in sess.events if e["type"] == "step" and e["step"]["kind"] == "model")
    assert step["text"] == "Base 27B" and step["mode"] == "high" and step["status"] == "ok"
    assert model_routes(sess.models)["eri-nothink@high"]["model"] == "base-27b"


@requires_git
def test_model_change_keeps_the_planner_and_refuses_while_working(env):
    make_repo(env["root"] / "repo")

    async def go():
        pipe = ScriptPipe([[text("plan"), SETTLED], [text("done"), SETTLED]])
        m = manager_with([pipe])
        sess = await m.create("owner", "worktree", "x", "eri-nothink", MODELS, path="repo",
                              planner_model="eri-high", start=False)
        out = await m.set_model(sess.id, "eri-nothink@high", [HIGH])
        assert out["planner_model"] == "eri-high"
        assert [x["id"] for x in sess.models] == ["eri-nothink@high", "eri-high"]
        with pytest.raises(ValueError):
            await m.set_model(sess.id, "nope", [HIGH])
        sess.status = "running"
        with pytest.raises(ModeError) as e:
            await m.set_model(sess.id, "eri-nothink", [{"id": "eri-nothink"}])
        assert e.value.code == "session.busy"
        sess.status = "idle"
        out = await m.set_model(sess.id, "eri-nothink", [{"id": "eri-nothink"}], keep_planner=False)
        assert out["planner_model"] is None and [x["id"] for x in sess.models] == ["eri-nothink"]

    asyncio.run(go())


def test_pi_config_lists_the_session_ids():
    files = PiEngine.config_files([HIGH], "http://egress/v1", "tok", "eri-nothink@high")
    cfg = json.loads(files["models.json"])
    assert [m["id"] for m in cfg["providers"]["eri"]["models"]] == ["eri-nothink@high"]
    assert json.loads(files["settings.json"])["defaultModel"] == "eri-nothink@high"


def test_sampling_profile_rides_the_route_even_without_an_upstream():
    """SPEC §199: a model entry with a `sampling` gets a route (only the known keys), upstream or not."""
    s = {"temperature": 0.6, "top_p": 0.95, "top_k": 20, "presence_penalty": 0.0, "evil": 1}
    r = model_routes([{"id": "eri-high", "sampling": s}, {**HIGH, "sampling": {"temperature": 1.0}}])
    assert r["eri-high"] == {"sampling": {"temperature": 0.6, "top_p": 0.95, "top_k": 20, "presence_penalty": 0.0}}
    assert r["eri-nothink@high"]["model"] == "base-27b" and r["eri-nothink@high"]["sampling"] == {"temperature": 1.0}


def test_egress_applies_the_sampling_profile_over_the_agents_own(monkeypatch):
    from fastapi.testclient import TestClient
    import httpx
    seen = []
    monkeypatch.setenv("CODE_EGRESS_KEY", KEY)
    monkeypatch.setenv("CODE_LLM_KEY", "real")
    monkeypatch.setenv("CODE_LLM_UPSTREAM", "http://litellm/v1")
    monkeypatch.delenv("CODE_PRIORITY_URL", raising=False)
    monkeypatch.delenv("CODE_LLAMA_SWAP_URL", raising=False)
    monkeypatch.setattr(egress, "TRANSPORT", httpx.MockTransport(
        lambda req: (seen.append(json.loads(req.content)), httpx.Response(200, json={"choices": []}))[1]))
    routes = model_routes([{"id": "eri-high", "sampling": {"temperature": 0.6, "top_k": 20}}])
    tok = tokens.mint(KEY, "s1", ["eri-high"], 60, routes=routes)
    r = TestClient(egress.app).post("/v1/chat/completions", headers={"authorization": f"Bearer {tok}"},
                                    json={"model": "eri-high", "temperature": 0.9,
                                          "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 200
    assert seen[-1]["model"] == "eri-high"
    assert seen[-1]["temperature"] == 0.6 and seen[-1]["top_k"] == 20
