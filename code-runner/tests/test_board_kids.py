# SPDX-License-Identifier: AGPL-3.0-only
"""The board's children (SPEC §779, phase F3): parallel sub-agents and the clean packet of a private session.
A fake engine per child (no Docker, no LLM): each child's end is held on an event, so «in flight together» is proven."""
import asyncio
import dataclasses
import json
import os

import pytest

from code_runner import board as B
from code_runner import config, sandbox
from code_runner import engine as engines
from code_runner.engine import PiEngine
from code_runner.session_kids import kid_engine_args
from code_runner.sessions import Manager

from conftest import requires_git
from test_board import DMODELS, card_ok, cols, wait_state
from test_sessions import SETTLED, ScriptPipe, llm_end, policy, text, tool_end, tool_start

pytestmark = requires_git


@pytest.fixture
def kidenv(env, monkeypatch):
    monkeypatch.setenv("CODE_BOARD", "1")
    monkeypatch.setenv("CODE_SUBAGENTS", "1")
    config.reset()
    yield env
    config.reset()


class Gated(ScriptPipe):
    """A child's engine whose answer is held until the test opens the gate; counts how many are in flight."""
    live = 0
    peak = 0

    def __init__(self, answer, die=False, segments=None):
        super().__init__(segments or [[text(answer), llm_end(), SETTLED]])
        self.gate = asyncio.Event()
        self.started = asyncio.Event()
        self.die = die
        self.cancelled = False
        self.counted = False

    async def send(self, obj):
        if obj.get("type") == "prompt":
            self.sent.append(obj)
            self.started.set()
            self.counted = True
            Gated.live += 1
            Gated.peak = max(Gated.peak, Gated.live)
            asyncio.get_running_loop().create_task(self._release())
            return
        if obj.get("type") == "abort":
            self.sent.append(obj)
            self.cancelled = True
            self._uncount()
            self.q.put_nowait(json.dumps(SETTLED).encode() + b"\n")
            return
        await super().send(obj)

    def _uncount(self):
        if self.counted:
            self.counted = False
            Gated.live -= 1

    async def _release(self):
        await self.gate.wait()
        if self.cancelled:
            return
        self._uncount()
        if self.die:
            self.q.put_nowait(None)
        else:
            self.push_next()


def kid_manager(main_pipe, kids):
    """The main session gets `main_pipe`; a child gets the pipe of its card's title."""
    Gated.live = Gated.peak = 0
    m = Manager()
    m.kids_made = []

    async def factory(sess, run_no, model):
        if sess.meta.get("child_of"):
            m.kids_made.append(sess)
            return PiEngine(kids[sess.title])
        return PiEngine(main_pipe)

    m.engine_factory = factory
    return m


async def board_with(m, titles, parallel=(), cap=2, on=True, models=DMODELS, **extra):
    sess = await m.create("alice", "new", "board job", "eri-nothink", models, slug="demo", start=False)
    await m.board_ops(sess.id, 0, [{"op": "add", "title": t, "prompt": f"do {t}"} for t in titles])
    ids = {c["title"]: c["id"] for c in sess.board["cards"]}
    ops = [{"op": "edit", "card": ids[t], "parallel_ok": True} for t in parallel]
    ops.append({"op": "subagents", "on": on, "cap": cap})
    await m.board_ops(sess.id, sess.board["rev"], ops)
    return sess, ids


async def all_started(*pipes, timeout=3.0):
    await asyncio.wait_for(asyncio.gather(*[p.started.wait() for p in pipes]), timeout)


def card(sess, title):
    return next(c for c in sess.board["cards"] if c["title"] == title)


# ── the flag ────────────────────────────────────────────────────────────────

def test_flag_off_nothing_runs_as_a_child(env, monkeypatch):
    monkeypatch.setenv("CODE_BOARD", "1")
    config.reset()
    main = ScriptPipe([*card_ok(1), *card_ok(2)])

    async def go():
        m = kid_manager(main, {})
        sess, _ids = await board_with(m, ["A", "B"], parallel=["A", "B"])      # the switch is on, the flag is not
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "run"}])
        await wait_state(sess, "done")
        return m, sess

    m, sess = asyncio.run(go())
    assert m.kids_made == [] and cols(sess) == ["done", "done"]


def test_flag_off_private_still_refused_and_clean_is_unavailable(env, monkeypatch):
    monkeypatch.setenv("CODE_BOARD", "1")
    config.reset()

    async def go():
        m = kid_manager(ScriptPipe([[]]), {})
        sess, ids = await board_with(m, ["A"])
        sess.meta["private_read"] = True
        a = ids["A"]
        with pytest.raises(B.BoardError) as e:
            await m.board_ops(sess.id, sess.board["rev"], [{"op": "delegate", "card": a, "to": "cloud-m", "confirm": True}])
        assert e.value.code == "board.private"
        with pytest.raises(B.BoardError) as e:
            await m.board_ops(sess.id, sess.board["rev"],
                              [{"op": "delegate", "card": a, "to": "cloud-m", "confirm": True, "clean": True}])
        assert e.value.code == "board.unavailable"
    asyncio.run(go())


def test_subagent_switch_off_keeps_parallel_ok_in_the_main_session(kidenv):
    main = ScriptPipe([*card_ok(1)])

    async def go():
        m = kid_manager(main, {})
        sess, _ = await board_with(m, ["A"], parallel=["A"], on=False)
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "run"}])
        await wait_state(sess, "done")
        return m
    assert asyncio.run(go()).kids_made == []


# ── parallel sub-agents ─────────────────────────────────────────────────────

def test_two_children_run_together_and_leave_their_results(kidenv):
    ka = Gated("result of A", segments=[[tool_start("t1", "read", {"path": "a.py"}), tool_end("t1", "read"),
                                         text("result of A"), llm_end(), SETTLED]])
    kb = Gated("result of B")

    async def go():
        m = kid_manager(ScriptPipe([]), {"A": ka, "B": kb})
        sess, ids = await board_with(m, ["A", "B"], parallel=["A", "B"])
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "run"}])
        await all_started(ka, kb)
        assert Gated.live == 2 and cols(sess) == ["doing", "doing"]          # in flight together
        assert sess.board["running_card"] is None                             # the writer's slot is untouched
        ka.gate.set()
        kb.gate.set()
        await wait_state(sess, "done")
        return m, sess

    m, sess = asyncio.run(go())
    assert Gated.peak == 2 and cols(sess) == ["done", "done"]
    assert card(sess, "A")["result"] == "result of A" and card(sess, "B")["result"] == "result of B"
    assert any("read" in s["text"] for s in card(sess, "A")["steps"])         # the child's steps reach ITS card
    assert card(sess, "A")["test"]["state"] == "none"
    assert ka.stopped and kb.stopped                                          # both engines are stopped
    ids = [c.id for c in m.kids_made]
    assert len(set(ids)) == 2 and all(i.startswith(sess.id + "-k") for i in ids)
    assert not os.path.exists(os.path.join(config.settings().state_dir, "children", ids[0]))
    assert set(m.sessions) == {sess.id}                                       # never registered as a session


def test_cap_is_respected_and_the_next_card_takes_the_room(kidenv):
    pipes = {t: Gated(f"result of {t}") for t in "ABC"}

    async def go():
        m = kid_manager(ScriptPipe([]), pipes)
        sess, _ = await board_with(m, ["A", "B", "C"], parallel=["A", "B", "C"], cap=2)
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "run"}])
        await all_started(pipes["A"], pipes["B"])
        await asyncio.sleep(0.1)
        assert not pipes["C"].started.is_set() and cols(sess) == ["doing", "doing", "todo"]
        pipes["A"].gate.set()                                                  # a place frees up: C takes it
        await all_started(pipes["C"])
        pipes["B"].gate.set()
        pipes["C"].gate.set()
        await wait_state(sess, "done")
        return sess

    sess = asyncio.run(go())
    assert Gated.peak == 2 and cols(sess) == ["done"] * 3


def test_a_writing_card_runs_beside_the_children_and_they_depend_on_cards(kidenv):
    ka = Gated("result of A")
    main = ScriptPipe([*card_ok(1, "wrote it")])

    async def go():
        m = kid_manager(main, {"A": ka})
        sess, ids = await board_with(m, ["W", "A"], parallel=["A"])
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "run"}])
        await all_started(ka)
        for _ in range(100):                                                   # W finishes while A is still working
            if card(sess, "W")["column"] == "done":
                break
            await asyncio.sleep(0.02)
        assert card(sess, "W")["column"] == "done" and card(sess, "A")["column"] == "doing"
        ka.gate.set()
        await wait_state(sess, "done")
        return sess
    assert cols(asyncio.run(go())) == ["done", "done"]


def test_a_child_card_waits_for_its_dependency(kidenv):
    main = ScriptPipe([*card_ok(1, "W result")])
    ka = Gated("result of A")

    async def go():
        m = kid_manager(main, {"A": ka})
        sess, ids = await board_with(m, ["W", "A"], parallel=["A"])
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "deps", "card": ids["A"], "deps": [ids["W"]]},
                                                       {"op": "run"}])
        await all_started(ka)
        assert card(sess, "W")["column"] == "done"                              # W first, then A
        ka.gate.set()
        await wait_state(sess, "done")
        return sess
    sess = asyncio.run(go())
    assert "W result" in ka.sent[0]["message"] and "do A" in ka.sent[0]["message"]


# ── cancel and failure ──────────────────────────────────────────────────────

def test_stop_aborts_only_that_child(kidenv):
    ka, kb = Gated("result of A"), Gated("result of B")

    async def go():
        m = kid_manager(ScriptPipe([]), {"A": ka, "B": kb})
        sess, ids = await board_with(m, ["A", "B"], parallel=["A", "B"])
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "run"}])
        await all_started(ka, kb)
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "stop", "card": ids["A"], "continue": True}])
        for _ in range(100):
            if card(sess, "A")["column"] == "blocked":
                break
            await asyncio.sleep(0.02)
        assert ka.cancelled and ka.stopped and not kb.cancelled and not kb.stopped
        assert card(sess, "B")["column"] == "doing"
        kb.gate.set()
        await wait_state(sess, "paused")
        return sess

    sess = asyncio.run(go())
    assert card(sess, "A")["blocked"]["reason"] == "stopped" and card(sess, "B")["column"] == "done"
    assert sess.board["running_card"] is None


def test_pause_now_puts_every_child_back_to_todo(kidenv):
    ka, kb = Gated("result of A"), Gated("result of B")

    async def go():
        m = kid_manager(ScriptPipe([]), {"A": ka, "B": kb})
        sess, _ = await board_with(m, ["A", "B"], parallel=["A", "B"])
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "run"}])
        await all_started(ka, kb)
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "pause", "now": True}])
        await wait_state(sess, "paused")
        return sess

    sess = asyncio.run(go())
    assert ka.cancelled and kb.cancelled and ka.stopped and kb.stopped
    assert cols(sess) == ["todo", "todo"] and [c["attempts"] for c in sess.board["cards"]] == [0, 0]
    assert sess.board["pause_now"] is False


def test_one_child_failing_does_not_kill_the_others(kidenv):
    ka = Gated("x", die=True)                          # its engine process dies
    kb, kc = Gated("result of B"), Gated("result of C")

    async def go():
        m = kid_manager(ScriptPipe([]), {"A": ka, "B": kb, "C": kc})
        sess, _ = await board_with(m, ["A", "B", "C"], parallel=["A", "B", "C"], cap=3)
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "run"}])
        await all_started(ka, kb, kc)
        ka.gate.set()
        for _ in range(100):
            if card(sess, "A")["column"] == "blocked":
                break
            await asyncio.sleep(0.02)
        assert kb.started.is_set() and not kb.cancelled and sess.board["state"] == "running"
        kb.gate.set()
        kc.gate.set()
        await wait_state(sess, "paused")
        return sess

    sess = asyncio.run(go())
    assert card(sess, "A")["blocked"]["reason"] == "failed"
    assert card(sess, "B")["column"] == "done" and card(sess, "C")["column"] == "done"
    assert card(sess, "B")["result"] == "result of B"


def test_a_child_asking_for_approval_is_refused_and_the_card_says_so(kidenv):
    # the child asks to publish: refused (read-only permission), nothing is asked of the person
    ka = Gated("", segments=[[policy("q1", "bash", {"command": "npm publish"})], [llm_end(), SETTLED]])

    async def go():
        m = kid_manager(ScriptPipe([]), {"A": ka})
        sess, _ = await board_with(m, ["A"], parallel=["A"])
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "run"}])
        await all_started(ka)
        ka.gate.set()
        await wait_state(sess, "paused")
        return sess

    sess = asyncio.run(go())
    assert ka.answers and not ka.answers[0].get("allow")
    assert not any(e["type"] == "approval_pending" for e in sess.events)
    assert card(sess, "A")["column"] == "blocked"


def test_ask_owner_of_a_child_never_asks(kidenv):
    async def go():
        m = kid_manager(ScriptPipe([]), {})
        sess, ids = await board_with(m, ["A"], parallel=["A"])
        child = m._kid_session(sess, card(sess, "A"), "eri-nothink", "readonly", 1)
        out = await m._ask_owner(child, "bash", "git remote operation", "git push")
        return child, out, sess
    child, out, sess = asyncio.run(go())
    assert out[0] is False and "headless" in out[2]
    assert child.meta["kid_needed"]["tool"] == "bash" and not child.pending and not child.events


def test_usage_of_the_children_is_the_parents(kidenv):
    ka, kb = Gated("A done"), Gated("B done")

    async def go():
        m = kid_manager(ScriptPipe([]), {"A": ka, "B": kb})
        sess, _ = await board_with(m, ["A", "B"], parallel=["A", "B"])
        before = sess.usage["llm_calls"]
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "run"}])
        await all_started(ka, kb)
        ka.gate.set()
        kb.gate.set()
        await wait_state(sess, "done")
        return sess, before
    sess, before = asyncio.run(go())
    assert sess.usage["llm_calls"] == before + 2 and sess.usage["input"] >= 20


# ── isolation of the child's engine ─────────────────────────────────────────

def test_child_command_has_no_tool_set_of_the_session():
    none = PiEngine.command("m", "sid", **kid_engine_args("none"))
    ro = PiEngine.command("m", "sid", **kid_engine_args("readonly"))
    assert "--no-tools" in none and "--tools" not in none and "--no-context-files" in none
    assert ro[ro.index("--tools") + 1] == "read,grep,find,ls" and "--no-context-files" not in ro
    for argv in (none, ro):
        flat = " ".join(argv)
        assert "--no-mcp" in argv and "--skill" not in argv
        for tool in ("host_", "board_", "pr_status", "open_pr", "merge_pr", "advisor", "task", "bash", "write", "edit"):
            assert tool not in (argv[argv.index("--tools") + 1] if "--tools" in argv else ""), tool
        assert "board_done" not in flat and "enable_host_tools" not in flat


def test_child_engine_gets_a_bare_config_even_in_full_access(kidenv, monkeypatch):
    extra = kidenv["state"].parent / "extra"
    extra.mkdir()
    (extra / "AGENTS-extra.md").write_text("PRIVATE-EXTRA")
    captured = {}

    class FakePipe:
        def __init__(self, argv, name):
            captured["argv"], captured["name"] = argv, name

        async def start(self):
            pass

    monkeypatch.setattr(sandbox, "Pipe", FakePipe)

    async def go():
        m = Manager()
        m.s = dataclasses.replace(m.s, full_access=True, full_access_owner="alice", mcp_brain_url="http://brain/mcp",
                                  github_user_name="eri", github_user_email="e@x", pi_extra_dir=str(extra))
        sess, _ = await board_with(m, ["A"], parallel=["A"])
        sess.meta["context"] = "BRAIN-DERIVED"
        child = m._kid_session(sess, card(sess, "A"), "eri-nothink", "readonly", 1)
        m._kid_state()[2].add(child.id)
        await m._docker_engine(child, 1, "eri-nothink")
        agent = os.path.join(m._dir(child.id), "agent")
        return m, child, sorted(os.listdir(agent)), agent

    m, child, files, agent = asyncio.run(go())
    assert "mcp-adapter.json" not in files and "gitconfig" not in files and "AGENTS-extra.md" not in files
    assert agent.startswith(os.path.join(config.settings().state_dir, "children"))
    models = json.loads(open(os.path.join(agent, "models.json")).read())["providers"]["eri"]["models"]
    assert [x["id"] for x in models] == ["eri-nothink"]                        # the egress token names ONE model
    argv = captured["argv"]
    assert "--no-mcp" in argv and not any("GIT_CONFIG_GLOBAL" in a for a in argv)
    assert argv[argv.index("--session-id") + 1] == child.id                    # its own engine session, not the parent's
    assert "context.md" not in " ".join(argv)


# ── the clean packet of a private session ───────────────────────────────────

SECRET = "SECRET-FROM-THE-BRAIN"


async def private_board(m):
    sess, ids = await board_with(m, ["A", "B"], on=False)
    sess.meta["private_read"] = True
    sess.meta["context"] = SECRET
    sess.last_text = SECRET
    return sess, ids


def test_private_session_cloud_card_needs_a_confirmed_clean_packet(kidenv):
    async def go():
        m = kid_manager(ScriptPipe([[]]), {})
        sess, ids = await private_board(m)
        a, b = ids["A"], ids["B"]
        rev = lambda: sess.board["rev"]  # noqa: E731

        async def delegate(**kw):
            return await m.board_ops(sess.id, rev(), [{"op": "delegate", "card": a, "to": "cloud-m", **kw}])

        for kw in ({"confirm": True}, {}):                                      # not clean: refused, as without the flag
            with pytest.raises(B.BoardError) as e:
                await delegate(**kw)
            assert e.value.code == "board.private"
        with pytest.raises(B.BoardError) as e:                                   # clean but not confirmed
            await delegate(clean=True)
        assert e.value.code == "board.preview_required"
        sess.board["delegations"]["cloud-m"] = True                              # the per-provider memory exempts nothing
        with pytest.raises(B.BoardError) as e:
            await delegate(clean=True)
        assert e.value.code == "board.preview_required"
        await m.board_ops(sess.id, rev(), [{"op": "deps", "card": a, "deps": [b]}])
        with pytest.raises(B.BoardError) as e:                                   # the dependency result is not there yet
            await delegate(clean=True, confirm=True)
        assert e.value.code == "board.bad_op"
        return m, sess, ids
    asyncio.run(go())


def test_private_clean_child_receives_only_the_packet(kidenv):
    kid = Gated("cloud answer")
    main = ScriptPipe([*card_ok(1, "B result for the card")])

    async def go():
        m = kid_manager(main, {"A": kid})
        sess, ids = await private_board(m)
        a, b = ids["A"], ids["B"]
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "deps", "card": a, "deps": [b]}])
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "run", "card": b}])      # B in the session, then A is clean
        await wait_state(sess, "paused")
        pv = m.board_preview(sess.id, a, "cloud-m")
        assert pv["private_needs_clean"] and pv["clean_available"] and pv["private"]
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "delegate", "card": a, "to": "cloud-m",
                                                        "clean": True, "confirm": True}])
        ex = card(sess, "A")["executor"]
        assert ex["where"] == "api" and ex["packet"] == B.packet_hash(pv["packet"]) and card(sess, "A")["context"] == "clean"
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "run"}])
        await all_started(kid)
        child = m.kids_made[0]
        kid.gate.set()
        await wait_state(sess, "done")
        return m, sess, pv, child

    m, sess, pv, child = asyncio.run(go())
    sent = kid.sent[0]["message"]
    assert sent == pv["packet"]                                                  # byte for byte what was previewed
    assert "do A" in sent and "B result for the card" in sent and SECRET not in sent
    assert [x["id"] for x in child.models] == ["cloud-m"] and child.model == "cloud-m"
    assert child.meta["kid_kind"] == "none" and child.meta["private_read"] is True and child.meta["host_off"] is True
    assert child.code_mode == "plan" and child.id != sess.id
    assert [o for o in main.sent if o["type"] == "set_model"] == []              # the session's own engine never saw the cloud
    assert card(sess, "A")["result"] == "cloud answer" and card(sess, "A")["column"] == "done"
    assert kid.stopped


def test_private_clean_packet_is_pinned_by_its_hash(kidenv):
    kid = Gated("never")

    async def go():
        m = kid_manager(ScriptPipe([[]]), {"A": kid})
        sess, ids = await private_board(m)
        a = ids["A"]
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "delegate", "card": a, "to": "cloud-m",
                                                        "clean": True, "confirm": True}])
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "edit", "card": a, "prompt": "do A and also this"}])
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "run", "card": a}])
        await wait_state(sess, "paused")
        return m, sess
    m, sess = asyncio.run(go())
    assert not kid.started.is_set() and m.kids_made == []
    c = card(sess, "A")
    assert c["blocked"]["reason"] == "failed" and "changed" in c["blocked"]["text"]


def test_a_cloud_card_delegated_before_the_session_turned_private_is_not_sent(kidenv):
    main = ScriptPipe([[]])

    async def go():
        m = kid_manager(main, {})
        sess, ids = await board_with(m, ["A"], on=False)
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "delegate", "card": ids["A"], "to": "cloud-m", "confirm": True}])
        sess.meta["private_read"] = True                                         # read private data AFTER the delegation
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "run"}])
        await wait_state(sess, "paused")
        return sess
    sess = asyncio.run(go())
    assert card(sess, "A")["blocked"]["reason"] == "failed" and "private" in card(sess, "A")["blocked"]["text"]
    assert [o for o in main.sent if o["type"] in ("prompt", "set_model")] == []


def test_preview_and_child_use_one_function(kidenv):
    async def go():
        m = kid_manager(ScriptPipe([[]]), {})
        sess, ids = await board_with(m, ["A", "B"], on=False)
        a = card(sess, "A")
        a["title"] = "A"
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "deps", "card": ids["A"], "deps": [ids["B"]]}])
        card(sess, "B")["result"] = "sk-" + "x" * 24 + " was found"
        pv = m.board_preview(sess.id, ids["A"], "cloud-m")
        return pv, B.clean_packet(sess.board, card(sess, "A"))
    pv, packet = asyncio.run(go())
    assert pv["packet"] == packet and "x" * 24 not in packet and "***" in packet


def test_stopping_the_session_stops_every_child(kidenv):
    ka, kb = Gated("result of A"), Gated("result of B")

    async def go():
        m = kid_manager(ScriptPipe([]), {"A": ka, "B": kb})
        sess, _ = await board_with(m, ["A", "B"], parallel=["A", "B"])
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "run"}])
        await all_started(ka, kb)
        await m.abort(sess.id)
        await asyncio.wait_for(sess.task_handle, 5)
        return sess
    sess = asyncio.run(go())
    assert ka.cancelled and kb.cancelled and ka.stopped and kb.stopped
    assert all(c["column"] == "blocked" for c in sess.board["cards"])
