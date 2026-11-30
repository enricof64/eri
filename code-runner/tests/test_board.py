"""The session board (SPEC §779): the pure rules against the shared golden, and the runner's driver with a
fake engine: ten synthetic tasks (the PR-B1 acceptance harness, stub model, no LLM on the server)."""
import asyncio
import dataclasses
import json
from pathlib import Path

import pytest

from code_runner import board as B
from code_runner import config, engine
from code_runner.sessions import Manager

from conftest import requires_git
from test_sessions import MODELS, SETTLED, ScriptPipe, llm_end, manager_with, text, until

GOLDEN = Path(__file__).resolve().parents[2] / "eri-pi" / "core" / "policy" / "board_golden.jsonl"


def _scenarios():
    return [json.loads(x) for x in GOLDEN.read_text().splitlines() if x.strip()]


@pytest.mark.parametrize("sc", _scenarios(), ids=lambda s: s["name"])
def test_golden(sc):
    """The same file as eri-pi/core/test/board.test.ts: a rule changed on one side only fails on both."""
    b = B.new_board("golden")
    for i, st in enumerate(sc["steps"]):
        try:
            out = _call(b, st)
        except B.BoardError as e:
            out = {"error": e.code}
        assert out == st["out"], (sc["name"], i, st["fn"])
        assert json.loads(json.dumps(b)) == st["board"], (sc["name"], i, st["fn"])


def _call(b, st):
    fn = st["fn"]
    return {
        "ops": lambda: B.apply_ops(b, st["rev"], st["ops"], st["now"], st.get("ids"), st.get("actor", "user")),
        "next": lambda: B.next_card(b), "start": lambda: B.start(b, st["card"], st["now"]),
        "step": lambda: B.add_step(b, st["card"], st["text"]),
        "file": lambda: B.add_file(b, st["card"], st["path"], st.get("op", "edit")),
        "report_done": lambda: B.report_done(b, st["card"], st["summary"]),
        "verify": lambda: B.verify_result(b, st["card"], st["ok"], st.get("text", "")),
        "block": lambda: B.block(b, st["card"], st["reason"], st.get("text", ""), st.get("pause", True)),
        "back": lambda: B.back_to_todo(b, st["card"]), "recover": lambda: B.recover(b),
        "settle": lambda: B.settle(b), "ledger": lambda: B.ledger(b),
        "tasks": lambda: B.from_tasks(b, st["tasks"], st["now"]),
        "delta": lambda: B.delta(b, st.get("changed"), st.get("snapshot", False)),
    }[fn]()


def test_all_or_nothing_and_limits():
    b = B.new_board()
    B.apply_ops(b, 0, [{"op": "add", "title": "A"}], 1.0, ["c1"])
    before = json.dumps(b, sort_keys=True)
    with pytest.raises(B.BoardError):
        B.apply_ops(b, 1, [{"op": "add", "title": "B"}, {"op": "nope"}], 2.0, ["c2"])
    assert json.dumps(b, sort_keys=True) == before
    with pytest.raises(B.BoardError) as e:
        B.apply_ops(b, 1, [{"op": "add", "title": "x", "prompt": "y" * (B.MAX_PROMPT + 1)}], 2.0)
    assert e.value.code == "board.too_big"
    with pytest.raises(B.BoardError) as e:
        B.apply_ops(b, 1, [{"op": "add", "title": "x"}] * 21, 2.0)
    assert e.value.code == "board.too_big"


# ── the driver, with a fake engine ──────────────────────────────────────────

def forge(i, **req):
    return {"type": "extension_ui_request", "id": i, "method": "input", "title": "eri.forge",
            "placeholder": json.dumps(req)}


def done_seg(i, summary="did it"):
    """A card's turn: the model calls board_done, then ends its turn."""
    return [forge(f"d{i}", op="board_done", summary=summary)]


END = [llm_end(), text("ok"), SETTLED]


def card_ok(i, summary="did it"):
    return [done_seg(i, summary), END]


@pytest.fixture
def boardenv(env, monkeypatch):
    monkeypatch.setenv("CODE_BOARD", "1")
    config.reset()
    yield env
    config.reset()


async def new_session(m, titles, **opts):
    sess = await m.create("alice", "new", "board job", "eri-nothink", MODELS, slug="demo", start=False)
    if titles:
        await m.board_ops(sess.id, 0, [{"op": "add", "title": t, "prompt": f"do {t}"} for t in titles])
    edits = [{"op": "edit", "card": c["id"], **opts[c["title"]]} for c in sess.board["cards"] if c["title"] in opts]
    if edits:
        await m.board_ops(sess.id, sess.board["rev"], edits)
    return sess


async def wait_state(sess, state, timeout=5.0):
    for _ in range(int(timeout / 0.02)):
        if sess.board["state"] == state and not sess.meta.get("board_driver"):
            if sess.task_handle is not None:
                await sess.task_handle
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f"board never reached {state}: {sess.board['state']} {[c['column'] for c in sess.board['cards']]}")


def cols(sess):
    return [c["column"] for c in sess.board["cards"]]


def prompts(pipe):
    return [o["message"] for o in pipe.sent if o["type"] == "prompt"]


def run_board(pipes, titles, after=None, **opts):
    m = manager_with(pipes)

    async def go():
        sess = await new_session(m, titles, **opts)
        if after:
            await after(m, sess, "pre")
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "run"}])
        if after:
            await after(m, sess, "run")
        return sess

    return m, asyncio.run(go())


def test_01_three_cards_in_order_one_at_a_time(boardenv):
    pipe = ScriptPipe([*card_ok(1, "A done"), *card_ok(2, "B done"), *card_ok(3, "C done")])

    async def scenario():
        m = manager_with([pipe])
        sess = await new_session(m, ["A", "B", "C"])
        assert sess.board["state"] == "idle" and pipe.sent == []      # nothing runs until the person's start
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "run"}])
        await wait_state(sess, "done")
        return sess

    sess = asyncio.run(scenario())
    ps = prompts(pipe)
    assert len(ps) == 3 and "#1 A" in ps[0] and "#2 B" in ps[1] and "#3 C" in ps[2]
    assert "[done] - A done" in ps[1]                                    # the ledger travels with the next card
    assert cols(sess) == ["done"] * 3 and sess.board["state"] == "done"
    assert [c["attempts"] for c in sess.board["cards"]] == [1, 1, 1]
    assert len(pipe.sent) == 3 + len(pipe.answers)                       # one prompt per card, same engine
    bev = [e for e in sess.events if e["type"] == "board"]
    assert bev[-1]["state"] == "done" and bev[-1]["progress"] == {"done": 3, "total": 3}
    assert any(e.get("card") for e in sess.events if e["type"] == "step")


def test_02_dependencies_decide_the_order(boardenv):
    pipe = ScriptPipe([*card_ok(1), *card_ok(2), *card_ok(3)])

    async def scenario():
        m = manager_with([pipe])
        sess = await new_session(m, ["A", "B", "C"])
        a, b_, c = [x["id"] for x in sess.board["cards"]]
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "deps", "card": a, "deps": [c]}, {"op": "run"}])
        await wait_state(sess, "done")
        return sess

    sess = asyncio.run(scenario())
    order = [p.split("#")[-1].split("\n")[0].split()[1] for p in prompts(pipe) if "board card" in p]
    assert order == ["B", "C", "A"] or order == ["C", "B", "A"] or order[-1] == "A"
    assert order.index("C") < order.index("A")


def test_03_failed_verification_blocks_and_pauses(boardenv):
    pipe = ScriptPipe([*card_ok(1), *card_ok(2)])

    async def scenario():
        m = manager_with([pipe])
        sess = await new_session(m, ["A", "B"], A={"verify": {"kind": "project_check"}})
        sess.check = "pytest"

        async def bad_check(s):
            return {"ok": False, "rc": 1, "output": "2 tests failed"}

        m.run_check = bad_check
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "run"}])
        await wait_state(sess, "paused")
        return sess

    sess = asyncio.run(scenario())
    assert cols(sess) == ["blocked", "todo"]
    c = sess.board["cards"][0]
    assert c["blocked"]["reason"] == "failed" and "2 tests failed" in c["blocked"]["text"]
    assert c["test"]["state"] == "failed" and len(prompts(pipe)) == 1       # B never started


def test_04_model_blocks_the_card(boardenv):
    pipe = ScriptPipe([[forge("b1", op="board_block", reason="the API key is missing")], END, *card_ok(2)])

    async def scenario():
        m = manager_with([pipe])
        sess = await new_session(m, ["A", "B"])
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "run"}])
        await wait_state(sess, "paused")
        return sess

    sess = asyncio.run(scenario())
    assert cols(sess) == ["blocked", "todo"] and "API key" in sess.board["cards"][0]["blocked"]["text"]


def test_05_no_report_is_nudged_once_then_fails(boardenv):
    pipe = ScriptPipe([END, END])

    async def scenario():
        m = manager_with([pipe])
        sess = await new_session(m, ["A"])
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "run"}])
        await wait_state(sess, "paused")
        return sess

    sess = asyncio.run(scenario())
    ps = prompts(pipe)
    assert len(ps) == 2 and "without a report" in ps[1]
    assert sess.board["cards"][0]["blocked"] == {"reason": "failed", "text": "no report"}


def test_06_review_each_waits_for_the_person(boardenv):
    pipe = ScriptPipe([*card_ok(1)])
    pipe2 = ScriptPipe([*card_ok(2)])                 # «Riprendi» starts a new run: a new engine

    async def scenario():
        m = manager_with([pipe, pipe2])
        sess = await new_session(m, ["A", "B"])
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "review_each", "on": True}, {"op": "run"}])
        await wait_state(sess, "paused")
        assert cols(sess) == ["verify", "todo"]
        a = sess.board["cards"][0]["id"]
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "approve", "card": a}, {"op": "resume"}])
        await wait_state(sess, "paused")
        return sess

    sess = asyncio.run(scenario())
    assert cols(sess) == ["done", "verify"] and len(prompts(pipe)) == 1 and len(prompts(pipe2)) == 1


def test_07_soft_pause_lets_the_card_finish(boardenv):
    # The model is held (no events) until the test has applied the pause: the order «pause requested, then the
    # card ends» is explicit, not a race against the scripted engine.
    pipe = ScriptPipe([[], END, *card_ok(2)])

    async def scenario():
        m = manager_with([pipe])
        sess = await new_session(m, ["A", "B"])
        first = sess.board["cards"][0]["id"]
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "run"}])
        await until(sess, "board", running_card=first)           # card A is running, the engine is held
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "pause"}])
        assert sess.board["state"] == "paused" and sess.board["running_card"] == first
        for ev in done_seg(1):                                   # now the model reports and ends its turn
            pipe.q.put_nowait(json.dumps(ev).encode() + b"\n")
        await wait_state(sess, "paused")
        return sess

    sess = asyncio.run(scenario())
    assert cols(sess) == ["done", "todo"] and len(prompts(pipe)) == 1


def test_08_pause_now_puts_the_card_back(boardenv):
    holder = {}

    def pause_now(pipe):
        asyncio.ensure_future(holder["m"].board_ops(holder["sid"], holder["rev"](), [{"op": "pause", "now": True}]))
        return []                                               # the model is still working

    pipe = ScriptPipe([pause_now])

    async def scenario():
        m = manager_with([pipe])
        holder["m"] = m
        sess = await new_session(m, ["A", "B"])
        holder["sid"], holder["rev"] = sess.id, lambda: sess.board["rev"]
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "run"}])
        await wait_state(sess, "paused")
        return sess

    sess = asyncio.run(scenario())
    assert cols(sess) == ["todo", "todo"] and sess.board["cards"][0]["attempts"] == 0
    assert sess.board["running_card"] is None and sess.last_outcome == "ok" and not sess.abort_requested


def test_09_crash_comes_back_paused_and_interrupted(boardenv):
    pipe = ScriptPipe([[]])

    async def scenario():
        m = manager_with([pipe])
        sess = await new_session(m, ["A", "B"])
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "run"}])
        await until(sess, "board", running_card=sess.board["cards"][0]["id"])
        sess.task_handle.cancel()                                 # the runner dies under the card
        return m, sess

    m, sess = asyncio.run(scenario())
    m2 = Manager()
    m2.load_all()
    loaded = m2.sessions[sess.id]
    assert loaded.board["state"] == "paused" and cols(loaded) == ["blocked", "todo"]
    assert loaded.board["cards"][0]["blocked"]["reason"] == "interrupted"
    # nothing resumes by itself; «Riprova» re-queues it with the §427.2 note
    asyncio.run(m2.board_ops(loaded.id, loaded.board["rev"], [{"op": "retry", "card": loaded.board["cards"][0]["id"]}]))
    assert "Check what you already did" in loaded.board["cards"][0]["prompt"] and cols(loaded)[0] == "todo"


def test_10_a_card_cap_blocks_it(boardenv):
    pipe = ScriptPipe([[llm_end(), llm_end(), llm_end(), SETTLED]])

    async def scenario():
        m = manager_with([pipe])
        sess = await new_session(m, ["A"], A={"limits": {"max_steps": 1}})
        await m.board_ops(sess.id, sess.board["rev"], [{"op": "run"}])
        await wait_state(sess, "paused")
        return sess

    sess = asyncio.run(scenario())
    c = sess.board["cards"][0]
    assert c["column"] == "blocked" and c["blocked"]["reason"] == "failed"


def test_flag_off_means_no_board(env):
    m = Manager()
    with pytest.raises(B.BoardError) as e:
        m.board_get("x")
    assert e.value.code == "board.disabled"
    assert "board_done" not in engine.tool_list(board=engine.board_tools(False, True))
    assert "board_done" in engine.tool_list(board=engine.board_tools(True, False))
    assert "board_plan" not in engine.tool_list(board=engine.board_tools(True, False))
    assert "board_plan" in engine.tool_list(board=engine.board_tools(True, True))


def test_model_plan_is_a_second_switch(boardenv):
    m = manager_with([ScriptPipe([[]])])

    async def go():
        sess = await m.create("alice", "new", "x", "eri-nothink", MODELS, slug="demo", start=False)
        sess.board = B.new_board("alice")
        r = await m._board_tool(sess, {"op": "board_plan", "cards": [{"title": "a"}] * 3})
        assert r["ok"] is False and "off" in r["error"]
        m.s = dataclasses.replace(m.s, board_model_plan=True)
        r = await m._board_tool(sess, {"op": "board_plan", "cards": [{"title": f"t{i}"} for i in range(4)]})
        assert r["ok"] is True and sess.board["state"] == "idle" and len(sess.board["cards"]) == 4
        assert all(c["source"] == "agent" for c in sess.board["cards"])
        r = await m._board_tool(sess, {"op": "board_done", "summary": "x"})
        assert r["ok"] is False                                    # no card is running
    asyncio.run(go())
