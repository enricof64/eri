# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §146: `done.text` is the answer of THIS run. A run that produced no
new assistant text (a failed compaction, a full context, an error) says what
happened instead of replaying the previous run's answer."""
import asyncio

from code_runner.sessions import no_answer_reason, no_answer_text

from conftest import make_repo, requires_git
from test_sessions import MODELS, SETTLED, ScriptPipe, finished_run, manager_with, text, tool_end, tool_start, until

FAILED_COMPACTION = [
    {"type": "compaction_start", "reason": "threshold"},
    {"type": "compaction_end", "reason": "threshold", "aborted": False, "willRetry": False,
     "errorMessage": "Summarization failed: generation hit the token cap before finishing"},
]


def dones(sess):
    return [e for e in sess.events if e["type"] == "done"]


async def two_runs(m, env, second):
    make_repo(env["root"] / "repo")
    sess = await m.create("owner", "worktree", "Integra il modulo", "eri-nothink", MODELS, path="repo")
    await finished_run(sess)
    await m.submit(sess.id, second)
    t0 = asyncio.get_running_loop().time()
    while len(dones(sess)) < 2 and asyncio.get_running_loop().time() - t0 < 5:
        await asyncio.sleep(0.01)
    await sess.task_handle
    return sess


@requires_git
def test_failed_compaction_does_not_replay_the_previous_answer(env):
    first = ScriptPipe([[text("Il modulo è integrato."), SETTLED]])
    # the second run: Pi tries to compact, fails, and ends the turn without a word
    second = ScriptPipe([FAILED_COMPACTION + [SETTLED]])
    m = manager_with([first, second])
    sess = asyncio.run(two_runs(m, env, "e adesso i test?"))
    d1, d2 = dones(sess)
    assert d1["text"] == "Il modulo è integrato." and "no_answer" not in d1
    assert "Il modulo è integrato" not in d2["text"]
    assert d2["text"].startswith("Il modello non ha risposto: compattazione del contesto fallita")
    assert "token cap" in d2["text"]
    assert d2["no_answer"]["reason"] == "compaction" and "token cap" in d2["no_answer"]["error"]
    # the session's last answer stays the last REAL one (memory, PR body)
    assert sess.last_text == "Il modulo è integrato."


@requires_git
def test_tools_then_silence_is_not_the_old_answer(env):
    first = ScriptPipe([[text("Prima risposta."), SETTLED]])
    second = ScriptPipe([[tool_start("c1", "read", {"path": "/work/app.py"}), tool_end("c1", "read"), SETTLED]])
    m = manager_with([first, second])
    sess = asyncio.run(two_runs(m, env, "leggi app.py"))
    d2 = dones(sess)[1]
    assert d2["text"] == "Il modello non ha risposto: nessun testo nella risposta."
    assert d2["no_answer"] == {"reason": "empty"}


@requires_git
def test_a_new_answer_is_the_done_text(env):
    first = ScriptPipe([[text("uno"), SETTLED]])
    second = ScriptPipe([FAILED_COMPACTION + [text("due"), SETTLED]])
    m = manager_with([first, second])
    sess = asyncio.run(two_runs(m, env, "ancora"))
    d2 = dones(sess)[1]
    # a failed compaction that the model got past: its answer, no explanation
    assert d2["text"] == "due" and "no_answer" not in d2
    assert sess.last_text == "due"


def test_no_answer_reasons():
    assert no_answer_reason("ok", None, None, "Summarization failed") == {"reason": "compaction",
                                                                         "error": "Summarization failed"}
    ctx = "400 request (198706 tokens) exceeds the available context size (131072 tokens)"
    assert no_answer_reason("error", ctx, "context.exceeded", None)["reason"] == "context"
    assert no_answer_reason("timeout", None, "budget.wall", None) == {"reason": "timeout"}
    assert no_answer_reason("error", "engine exited: boom", "engine.exit", None) == {"reason": "error",
                                                                                     "error": "engine exited: boom"}
    assert no_answer_reason("aborted", None, None, None, by_user=True) == {"reason": "stopped"}
    assert no_answer_reason("ok", None, None, None) == {"reason": "empty"}
    assert no_answer_text({"reason": "context", "error": "x"}) == "Il modello non ha risposto: contesto pieno (x)."
    assert no_answer_text({"reason": "nuovo"}) == "Il modello non ha risposto: nuovo."
