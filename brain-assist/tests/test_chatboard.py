# SPDX-License-Identifier: MPL-2.0
"""Chat board (SPEC §915): validated plan, card scheduling under the gates, failure isolation, stop,
synthesis and the event. No network: a fake LLM, or a fake card executor where timing matters."""
import asyncio

import pytest

from conftest import bearer
from test_mcp import FakeNotify

from assist import bgtasks, chat_prefs, chatboard, notify
from assist.agents import consult

H = bearer("sbmcp_e")
CARDS = [{"title": "Tax in country A", "prompt": "What is the filing deadline in country A?"},
         {"title": "Tax in country B", "prompt": "What is the filing deadline in country B?"},
         {"title": "Compare", "prompt": "Which deadline is earlier?", "depends_on": [1, 2]}]


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch, fake):
    monkeypatch.setenv("BG_STORE", str(tmp_path / "bg.sqlite"))
    monkeypatch.setenv("CHAT_BOARD_ENABLED", "1")
    monkeypatch.setenv("CHAT_BOARD_COUNTDOWN_S", "0")
    monkeypatch.setenv("CHAT_BOARD_PARALLEL", "1")
    fake.add_token("sbmcp_e", "erin", ["erin"], name="app-erin")
    asyncio.run(chat_prefs.put("erin", board=True))
    chatboard.reset()
    yield
    asyncio.run(chat_prefs.put("erin", board=False))
    chatboard.reset()


@pytest.fixture
def phone(monkeypatch):
    fn = FakeNotify()
    monkeypatch.setattr(notify, "notify", fn)
    return fn


def _start(client, fake, cards=CARDS, text="two questions about deadlines"):
    fake.llm_reply("", tool_calls=[("board_plan", {"cards": cards})])
    fake.llm_reply("Working on the cards.")
    r = client.post("/v1/assist", headers=H, json={"text": text, "client": "chat"})
    assert r.status_code == 200, r.text
    tid = client.get("/v1/app/tasks-bg", headers=H).json()["tasks"][0]["id"]
    return r.json()["conversation_id"], tid


def _board(client, tid):
    return client.get(f"/v1/app/tasks-bg/{tid}", headers=H).json()


def _fake_cards(monkeypatch, answers=None, delay=0.0, fail=(), log=None):
    """Replace the card executor: `answers[title]`, a delay, and titles that raise."""
    state = {"now": 0, "max": 0, "prompts": {}}

    async def exec_card(tid, p, cid, board, card, lim):
        state["now"] += 1
        state["max"] = max(state["max"], state["now"])
        state["prompts"][card["title"]] = chatboard.card_prompt(board, card)
        try:
            await asyncio.sleep(delay)
            if card["title"] in fail:
                raise RuntimeError("boom")
            return (answers or {}).get(card["title"], f"answer {card['n']}"), [
                {"n": 1, "title": f"src of {card['n']}", "url": f"https://example.org/{card['n']}"}]
        finally:
            state["now"] -= 1

    async def synth(tid, p, cid, board, timeout):
        state["synth"] = chatboard.synthesis_prompt(board)
        return "The single answer."

    monkeypatch.setattr(chatboard, "_exec_card", exec_card)
    monkeypatch.setattr(chatboard, "_synthesize", synth)
    return state


# ── the plan, the limits, the offer ─────────────────────────────────────────

def test_clean_plan_validates():
    plan = chatboard.clean_plan(CARDS, 6)
    assert [c["deps"] for c in plan] == [[], [], [1, 2]]
    assert plan[0]["parallel_ok"] and not plan[2]["parallel_ok"]
    with pytest.raises(ValueError):
        chatboard.clean_plan(CARDS[:1], 6)                      # a board needs 2+
    with pytest.raises(ValueError):
        chatboard.clean_plan(CARDS * 3, 6)                      # too many
    with pytest.raises(ValueError):
        chatboard.clean_plan([CARDS[0], {"title": "x", "depends_on": [2]}], 6)   # only EARLIER cards
    with pytest.raises(ValueError):
        chatboard.clean_plan([CARDS[0], {"title": "x", "agent": "nobody"}], 6, resolve=lambda r: None)
    ok = chatboard.clean_plan([CARDS[0], {"title": "x", "agent": "Tax"}], 6,
                              resolve=lambda r: {"id": "a1", "name": "Tax"})
    assert ok[1]["executor"] == {"kind": "agent", "agent": "a1", "name": "Tax"}
    long = chatboard.clean_plan([{"title": "t" * 500, "prompt": "p" * 5000}, "b"], 6)
    assert len(long[0]["title"]) <= chatboard.TITLE_CHARS and len(long[0]["prompt"]) <= chatboard.PROMPT_CHARS


def test_limits_defaults_and_clamps(monkeypatch):
    for k in ("CHAT_BOARD_PARALLEL", "CHAT_BOARD_MAX_CARDS", "LLM_MAX_PARALLEL"):
        monkeypatch.delenv(k, raising=False)
    lim = chatboard.limits()
    assert (lim["max_cards"], lim["parallel"], lim["confirm"]) == (6, 3, "countdown")
    monkeypatch.setenv("CHAT_BOARD_MAX_CARDS", "99")
    monkeypatch.setenv("CHAT_BOARD_PARALLEL", "8")
    monkeypatch.setenv("LLM_MAX_PARALLEL", "2")
    lim = chatboard.limits()
    assert lim["max_cards"] == 10 and lim["parallel"] == 2          # clipped, never an error; under the backend
    assert consult.cfg()["parallel"] == 2                           # the consults are clamped under it too
    monkeypatch.setenv("CHAT_BOARD_PARALLEL", "0")
    assert not chatboard.enabled()                                  # 0 = the board is off


def test_off_by_default_and_offer_gates(monkeypatch):
    from types import SimpleNamespace
    p = SimpleNamespace(user_id="erin", space=None)
    monkeypatch.delenv("CHAT_BOARD_ENABLED", raising=False)
    assert chatboard.offer(["a"], p, "app") == ["a"]                # master flag off: not offered
    monkeypatch.setenv("CHAT_BOARD_ENABLED", "1")
    assert chatboard.offer(["a"], p, "app") == ["a", "board_plan"]
    assert chatboard.offer(["a"], p, "voice") == ["a"]              # a voice turn never gets it
    assert chatboard.offer(["a"], p, "app", agent=object()) == ["a"]
    assert chatboard.offer(["a"], p, "app", channel={"board_card": "t"}) == ["a"]
    assert chatboard.offer(["a"], SimpleNamespace(user_id="erin", space=object()), "app") == ["a"]
    asyncio.run(chat_prefs.put("erin", board=False))
    assert chatboard.offer(["a"], p, "app") == ["a"]                # the person's own switch off


def test_tool_not_offered_when_flag_off(client, fake, monkeypatch):
    monkeypatch.delenv("CHAT_BOARD_ENABLED", raising=False)
    fake.llm_reply("ok")
    client.post("/v1/assist", headers=H, json={"text": "hi", "client": "chat"})
    names = [t["function"]["name"] for t in fake.llm_requests[0].get("tools") or []]
    assert "board_plan" not in names


def test_tool_offered_and_queues_a_board(client, fake):
    fake.llm_reply("ok")
    client.post("/v1/assist", headers=H, json={"text": "hi", "client": "chat"})
    assert "board_plan" in [t["function"]["name"] for t in fake.llm_requests[0].get("tools") or []]
    cid, tid = _start(client, fake)
    d = _board(client, tid)
    assert d["status"] == "queued" and d["origin"] == chatboard.ORIGIN
    assert d["board"]["total"] == 3 and d["board"]["state"] == "planning" and d["board"]["id"] == tid
    assert [c["state"] for c in d["board"]["cards"]] == ["todo"] * 3
    assert "prompt" not in d["board"]["cards"][0]


def test_invalid_plan_goes_back_to_the_model(client, fake):
    fake.llm_reply("", tool_calls=[("board_plan", {"cards": CARDS[:1]})])
    fake.llm_reply("fixed")
    client.post("/v1/assist", headers=H, json={"text": "one question", "client": "chat"})
    tool = [m for m in fake.llm_requests[-1]["messages"] if m["role"] == "tool"][-1]["content"]
    assert "Invalid plan" in tool and "at least 2" in tool
    assert client.get("/v1/app/tasks-bg", headers=H).json()["tasks"] == []


def test_one_board_per_person(client, fake):
    _start(client, fake)
    fake.llm_reply("", tool_calls=[("board_plan", {"cards": CARDS})])
    fake.llm_reply("wait")
    client.post("/v1/assist", headers=H, json={"text": "again", "client": "chat"})
    tool = [m for m in fake.llm_requests[-1]["messages"] if m["role"] == "tool"][-1]["content"]
    assert "already running" in tool
    assert len(client.get("/v1/app/tasks-bg", headers=H).json()["tasks"]) == 1


# ── running ─────────────────────────────────────────────────────────────────

def test_end_to_end_with_the_fake_model(client, fake, phone):
    cid, tid = _start(client, fake)
    n = len(fake.llm_requests)
    fake.llm_reply("Country A: 30 April.")
    fake.llm_reply("Country B: 15 May.")
    fake.llm_reply("A is earlier.")
    fake.llm_reply("A files by 30 April, B by 15 May; A is earlier.")
    assert asyncio.run(bgtasks.process_next()) == tid
    reqs = fake.llm_requests[n:]
    assert len(reqs) == 4
    third = [m for m in reqs[2]["messages"] if m["role"] == "user"][-1]["content"]
    assert "Country A: 30 April." in third and "Country B: 15 May." in third     # the dependencies' results
    first = [m for m in reqs[0]["messages"] if m["role"] == "user"][-1]["content"]
    assert "two questions about deadlines" in first and "Country B" not in first.split("YOUR CARD")[1]
    d = _board(client, tid)
    assert d["status"] == "done" and d["result"].startswith("A files by 30 April")
    assert [c["state"] for c in d["board"]["cards"]] == ["done"] * 3 and d["board"]["state"] == "done"
    msgs = client.get(f"/v1/history/conversations/{cid}/messages", headers=H).json()["messages"]
    kinds = [m.get("kind") for m in msgs]
    assert kinds.count("board") == 1 and kinds[-1] == "board_answer"
    assert msgs[-1]["content"].startswith("A files by 30 April")
    # the cards themselves left nothing in the history: user, assistant, board entry, answer
    assert len(msgs) == 4


def test_parallel_never_exceeds_the_setting(client, fake, monkeypatch):
    cards = [{"title": f"Q{i}", "prompt": f"question {i}"} for i in range(1, 6)]
    for par, want in ((1, 1), (3, 3)):
        monkeypatch.setenv("CHAT_BOARD_PARALLEL", str(par))
        chatboard.reset()
        _, tid = _start(client, fake, cards=cards, text=f"five questions, round {par}")
        st = _fake_cards(monkeypatch, delay=0.05)
        assert asyncio.run(bgtasks.process_next()) == tid
        assert st["max"] == want
        assert _board(client, tid)["board"]["done"] == 5


def test_global_gate_caps_the_board(client, fake, monkeypatch):
    monkeypatch.setenv("CHAT_BOARD_PARALLEL", "3")
    monkeypatch.setenv("LLM_MAX_PARALLEL", "2")
    cards = [{"title": f"Q{i}", "prompt": f"question {i}"} for i in range(1, 6)]
    _, tid = _start(client, fake, cards=cards)
    st = _fake_cards(monkeypatch, delay=0.05)
    assert asyncio.run(bgtasks.process_next()) == tid
    assert st["max"] == 2                       # min(CHAT_BOARD_PARALLEL, LLM_MAX_PARALLEL)


def test_places_are_released_on_every_path(client, fake, monkeypatch):
    monkeypatch.setenv("CHAT_BOARD_PARALLEL", "2")
    cards = [{"title": f"Q{i}", "prompt": f"question {i}"} for i in range(1, 5)]
    _, tid = _start(client, fake, cards=cards)
    _fake_cards(monkeypatch, fail=("Q1", "Q2"))
    assert asyncio.run(bgtasks.process_next()) == tid
    async def free():
        return consult.global_place()._value
    assert asyncio.run(free()) == consult.cfg()["parallel"]     # nothing left held
    assert _board(client, tid)["board"]["done"] == 2


def test_a_failed_card_does_not_stop_the_others(client, fake, phone, monkeypatch):
    cid, tid = _start(client, fake, cards=CARDS[:2])
    st = _fake_cards(monkeypatch, fail=("Tax in country B",))
    assert asyncio.run(bgtasks.process_next()) == tid
    d = _board(client, tid)
    states = {c["title"]: c for c in d["board"]["cards"]}
    assert states["Tax in country A"]["state"] == "done"
    assert states["Tax in country B"]["state"] == "blocked" and states["Tax in country B"]["error"]["code"] == "failed"
    assert "NOT ANSWERED" in st["synth"] and "answer 1" in st["synth"]
    assert d["status"] == "done" and d["result"] == "The single answer."


def test_dependency_failure_blocks_the_dependent(client, fake, monkeypatch):
    _, tid = _start(client, fake)
    st = _fake_cards(monkeypatch, fail=("Tax in country A",))
    assert asyncio.run(bgtasks.process_next()) == tid
    cards = {c["title"]: c for c in _board(client, tid)["board"]["cards"]}
    assert cards["Compare"]["state"] == "blocked" and cards["Compare"]["error"]["code"] == "dependency"
    assert cards["Tax in country B"]["state"] == "done" and "Compare" not in st["prompts"]


def test_every_card_failed_gives_a_report_not_a_synthesis(client, fake, monkeypatch):
    cid, tid = _start(client, fake, cards=CARDS[:2])
    st = _fake_cards(monkeypatch, fail=("Tax in country A", "Tax in country B"))
    assert asyncio.run(bgtasks.process_next()) == tid
    assert "synth" not in st
    msgs = client.get(f"/v1/history/conversations/{cid}/messages", headers=H).json()["messages"]
    assert msgs[-1].get("kind") == "board_report" and "None of the 2 cards" in msgs[-1]["content"]


def test_synthesis_failure_keeps_the_results(client, fake, monkeypatch):
    cid, tid = _start(client, fake, cards=CARDS[:2])
    _fake_cards(monkeypatch)

    async def boom(*a, **k):
        raise RuntimeError("model down")
    monkeypatch.setattr(chatboard, "_synthesize", boom)
    assert asyncio.run(bgtasks.process_next()) == tid
    msgs = client.get(f"/v1/history/conversations/{cid}/messages", headers=H).json()["messages"]
    assert msgs[-1].get("kind") == "board_report" and "answer 1" in msgs[-1]["content"]


def test_card_timeout(client, fake, monkeypatch):
    monkeypatch.setenv("CHAT_BOARD_CARD_TIMEOUT_S", "30")
    _, tid = _start(client, fake, cards=CARDS[:2])
    _fake_cards(monkeypatch)

    async def slow(tid_, p, cid, board, card, lim):
        if card["n"] == 1:
            raise asyncio.TimeoutError
        return "fine", []
    monkeypatch.setattr(chatboard, "_exec_card", slow)
    assert asyncio.run(bgtasks.process_next()) == tid
    cards = _board(client, tid)["board"]["cards"]
    assert cards[0]["error"]["code"] == "timeout" and cards[1]["state"] == "done"


def test_cancel_stops_everything_without_synthesis(client, fake, phone, monkeypatch):
    cid, tid = _start(client, fake, cards=CARDS[:2])
    st = _fake_cards(monkeypatch, delay=5)

    async def go():
        job = asyncio.create_task(bgtasks.process_next())
        await asyncio.sleep(0.3)
        assert chatboard.cancel(tid)
        return await job
    assert asyncio.run(go()) == tid
    d = _board(client, tid)
    assert d["status"] == "failed" and d["error"] == "cancelled" and d["board"]["state"] == "stopped"
    assert all(c["state"] == "blocked" and c["error"]["code"] == "cancelled" for c in d["board"]["cards"])
    assert "synth" not in st
    assert [s for s in phone.sent if s["category"] == "message"] == []
    msgs = client.get(f"/v1/history/conversations/{cid}/messages", headers=H).json()["messages"]
    assert msgs[-1].get("kind") == "board_report"


def test_stop_one_card_the_others_go_on(client, fake, monkeypatch):
    monkeypatch.setenv("CHAT_BOARD_PARALLEL", "2")
    _, tid = _start(client, fake, cards=CARDS[:2])
    st = _fake_cards(monkeypatch, delay=0.6)
    card_id = None

    async def go():
        nonlocal card_id
        job = asyncio.create_task(bgtasks.process_next())
        await asyncio.sleep(0.25)
        card_id = bgtasks._meta(bgtasks.get(tid))["board"]["cards"][0]["id"]
        chatboard.stop_card(tid, card_id)
        return await job
    assert asyncio.run(go()) == tid
    cards = _board(client, tid)["board"]["cards"]
    assert cards[0]["error"]["code"] == "cancelled" and cards[1]["state"] == "done"
    assert "NOT ANSWERED (cancelled)" in st["synth"]


def test_restart_resumes_from_the_unfinished_cards(client, fake, monkeypatch):
    _, tid = _start(client, fake)
    meta = bgtasks._meta(bgtasks.get(tid))
    b = meta["board"]
    b["cards"][0].update(state="done", result="kept result", result_short="kept result")
    b["cards"][1].update(state="doing")                    # the process died with this one running
    bgtasks.save_meta(tid, meta, 1)
    st = _fake_cards(monkeypatch)
    assert asyncio.run(bgtasks.process_next()) == tid
    assert "Tax in country A" not in st["prompts"]          # not run again
    assert "Tax in country B" in st["prompts"] and "kept result" in st["prompts"]["Compare"]
    assert _board(client, tid)["board"]["done"] == 3


def test_countdown_waits_and_start_now_skips_it(client, fake, monkeypatch):
    monkeypatch.setenv("CHAT_BOARD_COUNTDOWN_S", "30")
    _, tid = _start(client, fake, cards=CARDS[:2])
    _fake_cards(monkeypatch)

    async def go():
        job = asyncio.create_task(bgtasks.process_next())
        await asyncio.sleep(1.2)
        assert bgtasks._meta(bgtasks.get(tid))["board"]["state"] == "planning"     # nothing runs yet
        r = client.post(f"/v1/app/tasks-bg/{tid}/board/start", headers=H)
        assert r.status_code == 200
        return await job
    assert asyncio.run(go()) == tid
    assert _board(client, tid)["board"]["done"] == 2


def test_person_asked_board_starts_at_once(client, fake):
    monkeypatch_cards = [{"title": "A", "prompt": "a"}, {"title": "B", "prompt": "b"}]
    _, tid = _start(client, fake, cards=monkeypatch_cards, text="/schede first, second")
    b = bgtasks._meta(bgtasks.get(tid))["board"]
    assert b["source"] == "person" and b["confirm"] == "never" and b["message"] == "first, second"


def test_stop_card_route_checks_ownership(client, fake):
    _, tid = _start(client, fake)
    cid = bgtasks._meta(bgtasks.get(tid))["board"]["cards"][0]["id"]
    assert client.post(f"/v1/app/tasks-bg/{tid}/board/cards/{cid}/stop", headers=H).status_code == 200
    assert client.post(f"/v1/app/tasks-bg/{tid}/board/cards/nope/stop", headers=H).status_code == 404
    fake.add_token("sbmcp_o", "otto", ["otto"], name="app-otto")
    assert client.post(f"/v1/app/tasks-bg/{tid}/board/start",
                       headers={"Authorization": "Bearer sbmcp_o"}).status_code == 404


def test_the_event_carries_the_snapshot(client, fake, monkeypatch):
    from assist import turns
    seen = []
    monkeypatch.setattr(turns, "announce", lambda user, cid, reason, **kw: seen.append((reason, kw)) or 0)
    _, tid = _start(client, fake, cards=CARDS[:2])
    _fake_cards(monkeypatch)
    assert asyncio.run(bgtasks.process_next()) == tid
    boards = [kw for reason, kw in seen if reason == "board_update"]
    assert boards and boards[0]["board_id"] == tid
    assert [b["rev"] for b in boards] == sorted(b["rev"] for b in boards)           # rev only grows
    last = boards[-1]["board"]
    assert last["state"] == "done" and last["done"] == 2 and last["cards"][0]["state"] == "done"
    assert "prompt" not in last["cards"][0] and "result" not in last["cards"][0]


def test_sources_are_renumbered_into_one_list():
    board = {"cards": [
        {"id": "k1", "n": 1, "title": "A", "state": "done", "result": "x [1] y [2]",
         "sources": [{"n": 1, "title": "One", "url": "https://e.org/1"}, {"n": 2, "title": "Two"}]},
        {"id": "k2", "n": 2, "title": "B", "state": "done", "result": "z [1] w [9]",
         "sources": [{"n": 1, "title": "Uno", "url": "https://e.org/1"}]},
        {"id": "k3", "n": 3, "title": "C", "state": "blocked", "result": "", "sources": []}]}
    texts, merged = chatboard.renumber(board)
    assert [s["n"] for s in merged] == [1, 2] and texts["k1"] == "x [1] y [2]"
    assert texts["k2"] == "z [1] w "          # shared url -> the same [1]; an unknown mark is dropped


def test_no_card_nests_a_board_or_a_long_job(client, fake):
    from assist.tools import REGISTRY, ToolContext
    ctx = ToolContext.__new__(ToolContext)
    ctx.channel = {"board_card": "t1"}
    out = asyncio.run(REGISTRY["board_plan"].handler(ctx, {"cards": CARDS}))
    assert "already inside" in out
    assert "board_plan" not in chatboard.offer([], type("P", (), {"user_id": "erin", "space": None})(), "app",
                                              channel={"board_card": "t1"})


def test_global_place_is_shared_with_consults(monkeypatch):
    monkeypatch.setenv("CONSULT_MAX_PARALLEL", "3")
    monkeypatch.setenv("LLM_MAX_PARALLEL", "3")
    assert consult.PLACE_HELD.get() is False

    async def go():
        gate = consult.global_place()
        await gate.acquire()
        try:
            return consult.global_place() is gate           # the same semaphore for the consult and the board
        finally:
            gate.release()
    assert asyncio.run(go())


def test_a_consult_inside_a_card_rides_on_the_cards_place(monkeypatch):
    """The card holds ONE place; its nested consult must not wait for a second one (no deadlock)."""
    monkeypatch.setenv("CONSULT_MAX_PARALLEL", "1")
    from types import SimpleNamespace

    async def run_stub(*a, **k):
        return "answered"
    monkeypatch.setattr(consult, "_consult_run", run_stub)

    async def go():
        gate = consult.global_place()
        await gate.acquire()                       # the card's own place: the gate is now full
        try:
            ctx = SimpleNamespace()
            call = lambda: consult._consult(ctx, {}, {}, "n", None, "chat", "t", {}, None, 0, False, None,
                                            None, "q", "", False)
            blocked = asyncio.ensure_future(call())
            await asyncio.sleep(0.2)
            assert not blocked.done()              # outside a card it waits for a free place
            blocked.cancel()
            token = consult.PLACE_HELD.set(True)
            try:
                return await asyncio.wait_for(call(), 2)
            finally:
                consult.PLACE_HELD.reset(token)
        finally:
            gate.release()
    assert asyncio.run(go()) == "answered"


# ── approvals asked inside a card (slice 2) ─────────────────────────────────

def test_a_model_card_session_carries_the_conversation(client, fake, monkeypatch):
    """`approvals.origin(ctx)` reads the session's conversation: without it a card's approval had no chat to go to."""
    from assist import approvals, orchestrator
    seen = {}

    async def start_turn(p, sess, text, **kw):
        seen["cid"] = sess.conversation_id
        seen["origin"] = approvals.origin(type("C", (), {"session": sess, "conversation": None, "channel": kw.get("channel")})())
        return type("R", (), {"text": "ok", "sources": []})()
    cid, tid = _start(client, fake, cards=CARDS[:2])
    monkeypatch.setattr(orchestrator, "start_turn", start_turn)
    monkeypatch.setattr(chatboard, "_synthesize", lambda *a, **k: asyncio.sleep(0, "Done."))
    assert asyncio.run(bgtasks.process_next()) == tid
    assert seen["cid"] == cid and seen["origin"]["conversation_id"] == cid


def test_a_card_that_asked_for_approval_says_so_and_still_ends(client, fake, monkeypatch, tmp_path):
    """The approval row of a card's tool lands in the person's chat, tied to the card's session; the turn of the
    card ENDS as soon as the card is shown (`done`, no 600 s wait, no timeout) and the snapshot lists the approval."""
    import os
    from assist import approvals, orchestrator
    from assist.tools import ToolContext
    kf = tmp_path / "approval.key"
    kf.write_text(bytes(range(32)).hex())
    os.chmod(kf, 0o600)
    monkeypatch.setenv("OPS_APPROVAL_KEY_FILE", str(kf))
    monkeypatch.setenv("OPS_APPROVALS_STORE", str(tmp_path / "approvals.sqlite"))
    monkeypatch.setenv("OPS_APPROVER_TOKENS", "app-erin")
    monkeypatch.setattr(notify, "notify", FakeNotify())
    cid, tid = _start(client, fake, cards=CARDS[:2])
    asked = {}

    async def start_turn(p, sess, text, **kw):
        if "Question A" not in text and "country A" not in text:
            return type("R", (), {"text": "plain answer", "sources": []})()
        ctx = ToolContext(principal=p, session=sess, channel=dict(kw.get("channel") or {}))
        origin = approvals.origin(ctx)
        res = await approvals.create_custom(p, {**ctx.channel, **origin}, sess.id, "mcp", "mcp", "srv.write", "Write something",
                                            {"server_id": "s1", "tool": "write", "args": {}}, "title", "body", "mcp")
        asked["row"] = res["row"]
        return type("R", (), {"text": "I asked for approval; nothing has been done yet.", "sources": []})()
    monkeypatch.setattr(orchestrator, "start_turn", start_turn)
    monkeypatch.setattr(chatboard, "_synthesize", lambda *a, **k: asyncio.sleep(0, "Done."))
    assert asyncio.run(bgtasks.process_next()) == tid
    cards = _board(client, tid)["board"]["cards"]
    assert [c["state"] for c in cards] == ["done", "done"]
    row = asked["row"]
    assert row["conversation_id"] == cid and row["session_id"] == f"board-{tid}-{cards[0]['id']}"
    assert cards[0]["approvals"] == [row["id"]] and cards[1]["approvals"] == []


def test_the_real_announce_sends_the_snapshot_to_a_chat_on_screen(client, fake, monkeypatch):
    """`turns.announce` must carry `board_id`, `rev` and `board` into the frame the clients receive."""
    import json
    from assist import turns
    from assist.voice import ws
    sent = []

    class FakeWS:
        async def send_text(self, text):
            sent.append(json.loads(text))
    cid, tid = _start(client, fake, cards=CARDS[:2])
    _fake_cards(monkeypatch)
    conn = ws.Conn(FakeWS())
    conn.p = type("P", (), {"user_id": "erin"})()
    conn.conversation_id, conn.client = cid, "chat"
    turns.add_conn(conn)
    try:
        assert asyncio.run(bgtasks.process_next()) == tid
    finally:
        turns.reset()
    frames = [m for m in sent if m.get("reason") == "board_update"]
    assert frames and all(m["type"] == "conversation_updated" and m["conversation_id"] == cid for m in frames)
    assert all(m["board_id"] == tid and m["board"]["id"] == tid and m["rev"] == m["board"]["rev"] for m in frames)
    assert [m["rev"] for m in frames] == sorted(m["rev"] for m in frames)


def test_snapshot_elapsed_ticks_for_a_running_card_only():
    import time
    b = {"id": "t", "rev": 1, "state": "running", "limits": {}, "cards": [
        {"id": "a", "n": 1, "title": "A", "state": "doing", "waiting": False, "elapsed_s": 2.0, "started_at": time.time() - 10},
        {"id": "b", "n": 2, "title": "B", "state": "doing", "waiting": True, "elapsed_s": 0.0, "started_at": None},
        {"id": "c", "n": 3, "title": "C", "state": "done", "waiting": False, "elapsed_s": 5.0, "started_at": time.time() - 99}]}
    got = [c["elapsed_s"] for c in chatboard.public_board({"board": b})["cards"]]
    assert 11.5 <= got[0] <= 13 and got[1] == 0.0 and got[2] == 5.0
