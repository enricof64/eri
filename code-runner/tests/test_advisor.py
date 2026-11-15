"""The advisor of ERI Code (SPEC §193): Pi's advisor tool (vendored pi-advisor) loaded in the runs of a session
whose person turned it on, calling an API model through the same egress as the executor; what a consultation
costs is counted as the advisor model's usage. Fictional ids only."""
import asyncio
import json
import os

import pytest

from code_runner import sandbox, tokens
from code_runner import config
from code_runner.engine import ADVISOR_EXT, PiEngine
from code_runner.sessions import ModeError, advisor_of

from conftest import make_repo, requires_git
from test_sessions import MODELS, SETTLED, ScriptPipe, finished_run, manager_with, text, tool_start

ADV = {"id": "p1/claude-opus-test", "context_window": 1000000, "max_tokens": 16384}


def test_config_files_write_the_advisors_own_config():
    files = PiEngine.config_files(MODELS + [ADV], "http://egress/v1", "tok", "eri-nothink",
                                  advisor={"model": ADV["id"], "max_uses": 2})
    cfg = json.loads(files["advisor.json"])
    # the provider is OURS (`eri`): the consultation passes the egress, never a key of the sandbox
    assert cfg["enabled"] is True and cfg["provider"] == "eri" and cfg["model"] == ADV["id"]
    assert cfg["maxUsesPerRun"] == 2
    listed = {m["id"] for m in json.loads(files["models.json"])["providers"]["eri"]["models"]}
    assert ADV["id"] in listed
    assert "advisor.json" not in PiEngine.config_files(MODELS, "http://egress/v1", "tok", "eri-nothink")
    assert json.loads(PiEngine.config_files(MODELS, "u", "t", "m", advisor={"model": "x", "max_uses": 99}
                                            )["advisor.json"])["maxUsesPerRun"] == 10      # bounded


def test_the_extension_is_loaded_only_when_the_advisor_is_on():
    on = PiEngine.command("eri-nothink", "sid", advisor=True)
    off = PiEngine.command("eri-nothink", "sid")
    assert ["-e", ADVISOR_EXT] == on[on.index(ADVISOR_EXT) - 1:on.index(ADVISOR_EXT) + 1]
    assert ADVISOR_EXT not in off


def test_a_consultation_reports_its_usage():
    eng = PiEngine(None)
    ev = {"type": "tool_execution_end", "toolCallId": "c1", "toolName": "advisor", "isError": False,
          "result": {"content": [{"type": "text", "text": "On track"}],
                     "details": {"usage": {"inputTokens": 1200, "outputTokens": 300, "model": ADV["id"]},
                                 "callNumber": 1, "stage": "initial"}}}
    out = eng.normalize(ev)
    assert out[0]["advisor_usage"] == {"input": 1200, "output": 300, "model": ADV["id"]}
    other = eng.normalize({**ev, "toolName": "bash"})
    assert "advisor_usage" not in other[0]
    refused = eng.normalize({"type": "tool_execution_end", "toolCallId": "c2", "toolName": "advisor",
                             "isError": False, "result": {"content": [], "details": {"error": "max_uses_exceeded"}}})
    assert "advisor_usage" not in refused[0]          # a refusal costs nothing


@requires_git
def test_set_advisor_on_and_off(env):
    make_repo(env["root"] / "repo")
    m = manager_with([ScriptPipe([[text("one"), SETTLED]])])

    async def go():
        sess = await m.create("owner", "worktree", "x", "eri-nothink", MODELS, path="repo")
        await finished_run(sess)
        assert advisor_of(sess) is None
        on = await m.set_advisor(sess.id, {"spec": ADV, "max_uses": 2})
        assert on == {"enabled": True, "model": ADV["id"]}
        assert advisor_of(sess)["max_uses"] == 2
        assert [x["id"] for x in sess.models] == [x["id"] for x in MODELS]        # the session's own list is untouched
        off = await m.set_advisor(sess.id, None)
        return sess, off

    sess, off = asyncio.run(go())
    assert off == {"enabled": False, "model": None} and advisor_of(sess) is None


def test_a_broken_config_is_no_advisor():
    class S:
        meta = {"advisor": {"enabled": True, "model": "a", "spec": {"id": "b"}}}

    assert advisor_of(S()) is None
    S.meta = {"advisor": {"enabled": True, "model": "a"}}
    assert advisor_of(S()) is None
    S.meta = {"advisor": {"enabled": False, "model": "a", "spec": {"id": "a"}}}
    assert advisor_of(S()) is None


@requires_git
def test_the_run_gets_the_advisor_model_in_its_token_and_files(env, monkeypatch):
    make_repo(env["root"] / "repo")
    started = []

    class FakePipe:
        def __init__(self, argv, name):
            started.append(argv)

        async def start(self):
            return None

    monkeypatch.setattr(sandbox, "Pipe", FakePipe)
    m = manager_with([ScriptPipe([[SETTLED]])])

    async def go():
        sess = await m.create("owner", "worktree", "x", "eri-nothink", MODELS, path="repo")
        await finished_run(sess)
        await m.set_advisor(sess.id, {"spec": ADV, "max_uses": 3})
        await m._docker_engine(sess, 2, "eri-nothink")
        return sess

    sess = asyncio.run(go())
    agent = os.path.join(m._dir(sess.id), "agent")
    models = json.load(open(os.path.join(agent, "models.json")))["providers"]["eri"]
    tok = models["apiKey"]
    claims = tokens.verify(config.settings().egress_key, tok)
    assert ADV["id"] in claims["models"] and "eri-nothink" in claims["models"]
    assert json.load(open(os.path.join(agent, "advisor.json")))["model"] == ADV["id"]
    argv = " ".join(started[0])
    assert ADVISOR_EXT in argv

    async def off():
        await m.set_advisor(sess.id, None)
        await m._docker_engine(sess, 3, "eri-nothink")

    asyncio.run(off())
    assert not os.path.exists(os.path.join(agent, "advisor.json"))       # a stale one never survives an «off»
    assert ADVISOR_EXT not in " ".join(started[1])
    claims = tokens.verify(config.settings().egress_key, json.load(open(os.path.join(agent, "models.json")))
                           ["providers"]["eri"]["apiKey"])
    assert ADV["id"] not in claims["models"]


@requires_git
def test_a_consultation_is_counted_as_the_advisor_models_usage(env):
    make_repo(env["root"] / "repo")
    end = {"type": "tool_execution_end", "toolCallId": "c1", "toolName": "advisor", "isError": False,
           "result": {"content": [{"type": "text", "text": "Course-correct"}],
                      "details": {"usage": {"inputTokens": 900, "outputTokens": 100, "model": ADV["id"]}}}}
    m = manager_with([ScriptPipe([[tool_start("c1", "advisor", {}), end, text("done"), SETTLED]])])

    async def go():
        sess = await m.create("owner", "worktree", "x", "eri-nothink", MODELS, path="repo")
        await finished_run(sess)
        return sess

    sess = asyncio.run(go())
    per = sess.usage_by_model[ADV["id"]]
    assert (per["llm_calls"], per["input"], per["output"]) == (1, 900, 100)
    # the executor's own totals (budgets, context) are not the advisor's
    assert sess.usage["input"] == 0 and sess.usage["llm_calls"] == 0
