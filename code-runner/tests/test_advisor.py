# SPDX-License-Identifier: AGPL-3.0-only
"""The advisor of ERI Code (SPEC §193): Pi's advisor tool (vendored pi-advisor) loaded in the runs of a session
whose person turned it on, calling an API model through the same egress as the executor; what a consultation
costs is counted as the advisor model's usage. Fictional ids only."""
import asyncio
import json
import os

import pytest

from code_runner import sandbox, tokens
from code_runner import config
from code_runner.engine import ADVISOR_EXT, ADVISOR_OFFER_TITLE, PiEngine
from code_runner.sessions import ModeError, advisor_of

from conftest import make_repo, requires_git
from test_sessions import MODELS, SETTLED, ScriptPipe, finished_run, manager_with, text, tool_start, until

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
    # advisor off: the file still exists (SPEC §203), only to switch the crash offer to the runner
    off = json.loads(PiEngine.config_files(MODELS, "http://egress/v1", "tok", "eri-nothink",
                                           offer_timeout_s=170)["advisor.json"])
    assert off == {"enabled": False, "crashOffer": ADVISOR_OFFER_TITLE, "crashOfferTimeoutS": 170}
    assert json.loads(PiEngine.config_files(MODELS, "u", "t", "m", advisor={"model": "x", "max_uses": 99}
                                            )["advisor.json"])["maxUsesPerRun"] == 10      # bounded


def test_the_extension_is_always_loaded_but_its_tool_only_when_the_advisor_is_on():
    """SPEC §203: loaded for the crash offer; with the advisor off the tool is not allowlisted, so the model sees
    no extra tool schema and no extra prompt text (verified against a real Pi: byte-identical system prompt)."""
    for full in (False, True):
        on = PiEngine.command("eri-nothink", "sid", advisor=True, full_access=full)
        off = PiEngine.command("eri-nothink", "sid", full_access=full)
        for argv in (on, off):
            assert ["-e", ADVISOR_EXT] == argv[argv.index(ADVISOR_EXT) - 1:argv.index(ADVISOR_EXT) + 1]
        tools_on, tools_off = on[on.index("--tools") + 1], off[off.index("--tools") + 1]
        assert "advisor" in tools_on.replace("+", "").split(",")
        assert "advisor" not in tools_off.replace("+", "").split(",")


def test_the_crash_offer_dialog_is_its_own_event_not_an_unknown_dialog():
    eng = PiEngine(None)
    ev = {"type": "extension_ui_request", "id": "d1", "method": "input", "title": ADVISOR_OFFER_TITLE,
          "placeholder": json.dumps({"reason": "3 failed edits"})}
    assert eng.normalize(ev) == [{"kind": "advisor_offer", "id": "d1", "reason": "3 failed edits"}]
    assert eng.normalize({**ev, "placeholder": "not json"})[0]["reason"] == ""
    assert eng.normalize({**ev, "title": "other"})[0]["kind"] == "unknown_dialog"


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
    off_cfg = json.load(open(os.path.join(agent, "advisor.json")))       # a stale «on» never survives an «off»
    assert off_cfg["enabled"] is False and "model" not in off_cfg
    assert ADVISOR_EXT in " ".join(started[1])                            # loaded for the crash offer ...
    assert "advisor" not in started[1][started[1].index("--tools") + 1].split(",")     # ... its tool is not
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


# ── SPEC §203: the crash offer, end to end through the runner ───────────────────────────────────────────────

def offer(i="o1", reason="3 failed edits or test runs in a row"):
    return {"type": "extension_ui_request", "id": i, "method": "input", "title": ADVISOR_OFFER_TITLE,
            "placeholder": json.dumps({"reason": reason})}


def _run_offer(env, decide):
    """The agent crashes, the person's phone answers `decide(manager, sess, pending_event)`."""
    make_repo(env["root"] / "repo")
    first = ScriptPipe([[offer()], [text("blocked on X"), SETTLED]])
    second = ScriptPipe([[text("advised"), SETTLED]])
    m = manager_with([first, second])

    async def go():
        sess = await m.create("owner", "worktree", "x", "eri-nothink", MODELS, path="repo")
        pend = await until(sess, "approval_pending")
        await decide(m, sess, pend)
        await finished_run(sess)
        return sess, pend

    sess, pend = asyncio.run(go())
    return m, sess, pend, first, second


@requires_git
def test_yes_answers_the_extension_and_the_next_run_starts_by_itself_with_the_advisor(env):
    async def yes(m, sess, pend):
        await m.set_advisor(sess.id, {"spec": ADV, "max_uses": 3})       # what brain-assist does on the approval
        await m.resolve_approval(sess.id, pend["request_id"], True, "approved on the phone")

    m, sess, pend, first, second = _run_offer(env, yes)
    assert pend["tool"] == "advisor_crash" and "3 failed edits" in pend["reason"]
    assert "OUT of the server" in pend["args"] and "billed" in pend["args"]      # the consent, in the card
    assert first.answers == [{"answer": "yes"}]
    # the first run ended ok, so the queued [harness] message runs next (now with the advisor on)
    assert any(x.get("type") == "prompt" and "advisor" in x["message"] and "recovery" in x["message"]
               for x in second.sent)
    assert advisor_of(sess)["model"] == ADV["id"]


@requires_git
def test_no_and_silence_answer_no_and_start_nothing(env):
    async def deny(m, sess, pend):
        await m.resolve_approval(sess.id, pend["request_id"], False, "denied on the phone")

    m, sess, pend, first, second = _run_offer(env, deny)
    assert first.answers == [{"answer": "no"}] and not [x for x in second.sent if x.get("type") == "prompt"]
    assert advisor_of(sess) is None and not sess.meta.get("advisor_resume")


@requires_git
def test_no_api_model_answers_none(env):
    async def none(m, sess, pend):
        await m.resolve_approval(sess.id, pend["request_id"], False, "no_advisor_model: the person has no API model")

    m, sess, pend, first, second = _run_offer(env, none)
    assert first.answers == [{"answer": "none"}] and advisor_of(sess) is None


@requires_git
def test_an_advisor_already_on_is_never_offered_again(env):
    make_repo(env["root"] / "repo")
    pipe = ScriptPipe([[offer()], [text("ok"), SETTLED]])
    m = manager_with([pipe])

    async def go():
        sess = await m.create("owner", "worktree", "x", "eri-nothink", MODELS, path="repo")
        await m.set_advisor(sess.id, {"spec": ADV, "max_uses": 3})
        await finished_run(sess)
        return sess

    sess = asyncio.run(go())
    assert pipe.answers == [{"answer": "no"}] and "approval_pending" not in [e["type"] for e in sess.events]


@requires_git
def test_picking_a_model_in_the_menu_while_the_offer_waits_is_the_yes(env):
    async def menu(m, sess, pend):
        await m.set_advisor(sess.id, {"spec": ADV, "max_uses": 3})       # the Advisor menu, not the card

    m, sess, pend, first, second = _run_offer(env, menu)
    assert first.answers == [{"answer": "yes"}]
    assert any(x.get("type") == "prompt" and "recovery" in x["message"] for x in second.sent)
    resolved = [e for e in sess.events if e["type"] == "approval_resolved"]
    assert resolved and resolved[0]["approved"] is True
