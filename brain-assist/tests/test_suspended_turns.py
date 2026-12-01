# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §219: a chat turn suspended on a phone action survives a restart, behind
ASSIST_SUSPENDED_TURNS=1. The restart is simulated by dropping the in-memory
state (sessions, turn registry) while the store file stays; a kill -9 is the same
thing (nothing of the shutdown runs). Fictional users only."""
import json
import os
import sqlite3
import time

import pytest

from assist import lifecycle, orchestrator, suspended, turns
from conftest import bearer

H = bearer("sbmcp_e")
TIMER = {"name": "set_timer", "description": "timer",
         "parameters": {"type": "object", "properties": {"seconds": {"type": "integer"}}},
         "risk": "low"}


async def _no_prewarm(*_a, **_k):
    return None


@pytest.fixture(autouse=True)
def _quiet_llm(monkeypatch):
    """`hello` starts a cache-warming LLM call that would take the fake's queued replies."""
    monkeypatch.setattr(orchestrator, "prewarm", _no_prewarm)


@pytest.fixture
def on(fake, monkeypatch):
    monkeypatch.setenv(suspended.FLAG, "1")
    fake.add_token("sbmcp_e", "erin", ["erin"])
    return fake


def _open(client, token="sbmcp_e"):
    return client.websocket_connect("/v1/assist/ws", headers=bearer(token))


def _hello(ws, client_name="chat", **extra):
    ws.send_text(json.dumps({"type": "hello", "device_id": "t", "device_tools": [TIMER], "tts": False,
                             "audio_format": "pcm16_16k", "client": client_name, **extra}))
    ready = json.loads(ws.receive_text())
    assert ready["type"] == "ready"
    return ready


def _until(ws, types):
    out = []
    while True:
        d = json.loads(ws.receive_text())
        out.append(d)
        if d["type"] in types:
            return out


def _baseline(client, fake):
    """A conversation that already exists in the store (an earlier answered turn)."""
    with _open(client) as ws:
        _hello(ws)
        fake.llm_reply("Ciao.")
        ws.send_text(json.dumps({"type": "text", "turn_id": "t0", "text": "ciao"}))
        return next(m["conversation_id"] for m in _until(ws, ("done",)) if m.get("conversation_id"))


def _suspend(client, fake, turn_id="t1", client_name="chat", cid=None):
    """A turn that asks the phone for a timer and is left waiting. Returns
    (conversation id, the device action)."""
    with _open(client) as ws:
        _hello(ws, client_name, **({"conversation_id": cid} if cid else {}))
        fake.llm_reply("", [("set_timer", {"seconds": 90})])
        ws.send_text(json.dumps({"type": "text", "turn_id": turn_id, "text": "un timer di un minuto e mezzo",
                                 **({"conversation_id": cid} if cid else {})}))
        msgs = _until(ws, ("device_action",))
        act = msgs[-1]
        cid = next(m["conversation_id"] for m in msgs if m.get("conversation_id"))
    return cid, act


def _restart():
    """What a restart (or kill -9) loses: sessions and the live turn registry."""
    orchestrator.SESSIONS.clear()
    turns.reset()


def _rows():
    c = sqlite3.connect(os.environ["SUSPENDED_TURNS_STORE"])
    try:
        return c.execute("SELECT turn_id, conversation_id, record FROM suspended_turns").fetchall()
    except sqlite3.OperationalError:
        return []
    finally:
        c.close()


def _messages(cid):
    c = sqlite3.connect(os.environ["CHAT_HISTORY_STORE"])
    try:
        return c.execute("SELECT role, content FROM messages WHERE conversation_id=? ORDER BY seq",
                         (cid,)).fetchall()
    finally:
        c.close()


def _answer(ws, act, ok=True):
    ws.send_text(json.dumps({"type": "action_result", "id": act["id"], "ok": ok, "result": {"started": True}}))


# ── the flag ────────────────────────────────────────────────────────────────

def test_flag_off_stores_nothing_and_a_late_answer_is_unexpected(client, fake):
    fake.add_token("sbmcp_e", "erin", ["erin"])
    cid, act = _suspend(client, fake)
    assert _rows() == []
    _restart()
    with _open(client) as ws:
        _hello(ws)
        _answer(ws, act)
        assert json.loads(ws.receive_text())["code"] == "action.unexpected"
    assert lifecycle.counters()["action_result_without_pending"] == 1


# ── resume, once ────────────────────────────────────────────────────────────

def test_a_restart_in_the_phone_round_trip_is_resumed_once(client, on):
    cid, act = _suspend(client, on, cid=_baseline(client, on))
    rows = _rows()
    assert len(rows) == 1 and rows[0][0] == "t1" and rows[0][1] == cid
    assert lifecycle.counters()["suspended_saved"] == 1
    _restart()                                           # nothing of the old process is left
    with _open(client) as ws:
        _hello(ws, conversation_id=cid)
        on.llm_reply("Timer partito.")          
        _answer(ws, act)
        msgs = _until(ws, ("done", "error"))
        assert msgs[-1]["type"] == "done" and msgs[-1]["turn_id"] == "t1"
        assert [m for m in msgs if m["type"] == "text_done"][0]["text"] == "Timer partito."
        _answer(ws, act)                                 # a retry on this socket: ignored (B9)
        ws.send_text(json.dumps({"type": "ping"}))
        assert json.loads(ws.receive_text())["type"] == "pong"
    # exactly once: the same answer from another socket finds nothing to resume
    with _open(client) as ws2:
        _hello(ws2, conversation_id=cid)
        _answer(ws2, act)
        assert json.loads(ws2.receive_text())["code"] == "action.unexpected"
    assert _rows() == []
    c = lifecycle.counters()
    assert c["suspended_resumed"] == 1 and c["action_result_without_pending"] == 1
    roles = [r for r, _t in _messages(cid)]
    assert roles == ["user", "assistant", "user", "assistant"]       # the baseline + this turn, once
    assert _messages(cid)[-1][1] == "Timer partito."
    # the continuation saw the phone's answer and the tool call that came before it
    msgs_sent = on.llm_requests[-1]["messages"]
    assert any(m.get("role") == "tool" and "started" in (m.get("content") or "") for m in msgs_sent)
    assert any(m.get("tool_calls") for m in msgs_sent)


def test_two_sockets_claim_the_same_turn_once(client, on):
    cid, act = _suspend(client, on)
    _restart()
    on.llm_reply("Fatto.")
    first = suspended.claim(_principal(client, on), act["id"], cid)
    second = suspended.claim(_principal(client, on), act["id"], cid)
    assert first is not None and first.turn_id == "t1"
    assert second is None


def _principal(client, fake):
    import asyncio
    from assist import auth
    return asyncio.run(auth.verify_token("sbmcp_e"))


def test_a_kill_9_leaves_the_row_and_the_shutdown_leaves_it_too(client, on):
    """No shutdown code runs on kill -9. On a clean SIGTERM `turns.shutdown` must
    NOT write the restart note for a turn whose row survives (it may still resume)."""
    cid, act = _suspend(client, on, cid=_baseline(client, on))
    n = len(_messages(cid))

    async def go():
        lifecycle.mark_draining()
        return await turns.shutdown(1.0)
    client.portal.call(go)
    assert len(_rows()) == 1 and len(_messages(cid)) == n          # row kept, no note
    _restart()
    with _open(client) as ws:
        _hello(ws, conversation_id=cid)
        on.llm_reply("Ok, partito.")
        _answer(ws, act)
        assert _until(ws, ("done", "error"))[-1]["type"] == "done"


# ── expiry ──────────────────────────────────────────────────────────────────

def test_an_expired_row_is_not_resumed_and_leaves_the_restart_note(client, on):
    cid, act = _suspend(client, on, cid=_baseline(client, on))
    c = sqlite3.connect(os.environ["SUSPENDED_TURNS_STORE"])
    c.execute("UPDATE suspended_turns SET expires_at=?", (time.time() - 5,))
    c.commit()
    c.close()
    _restart()
    with _open(client) as ws:
        _hello(ws, conversation_id=cid)
        _answer(ws, act)
        assert json.loads(ws.receive_text())["code"] == "action.unexpected"
    assert _rows() == []
    msgs = _messages(cid)
    assert msgs[-1][0] == "assistant" and msgs[-1][1].startswith(orchestrator.RESTART_NOTE)
    assert msgs[-2] == ("user", "un timer di un minuto e mezzo")
    assert lifecycle.counters()["suspended_expired"] == 1
    assert lifecycle.counters()["suspended_resumed"] == 0


def test_startup_purge_writes_the_note_of_what_expired(client, on):
    cid, _act = _suspend(client, on)
    assert suspended.purge(now=time.time() + 10_000) == 1
    assert _messages(cid)[-1][1].startswith(orchestrator.RESTART_NOTE)


# ── who may resume, and what is never stored ────────────────────────────────

def test_another_person_cannot_claim_the_turn(client, on):
    cid, act = _suspend(client, on)
    on.add_token("sbmcp_b", "frank", ["frank"])
    _restart()
    with _open(client, "sbmcp_b") as ws:
        _hello(ws)
        _answer(ws, act)
        assert json.loads(ws.receive_text())["code"] == "action.unexpected"
    assert len(_rows()) == 1                           # still there for its owner


def test_a_resume_on_another_conversation_is_refused(client, on):
    cid, act = _suspend(client, on)
    _restart()
    assert suspended.claim(_principal(client, on), act["id"], "some-other-conversation") is None
    assert suspended.claim(_principal(client, on), act["id"], cid) is not None


def test_a_voice_turn_is_never_persisted(client, on):
    _cid, _act = _suspend(client, on, client_name="assist")
    assert _rows() == []


def test_a_re_sent_message_supersedes_its_stored_suspension(client, on):
    cid, act = _suspend(client, on, cid=_baseline(client, on))
    _restart()
    with _open(client) as ws:
        _hello(ws, conversation_id=cid)
        on.llm_reply("Ok.")
        ws.send_text(json.dumps({"type": "text", "turn_id": "t1", "text": "un timer di un minuto e mezzo",
                                 "conversation_id": cid}))
        _until(ws, ("done", "error", "device_action"))
    assert _rows() == []


def test_the_record_holds_whitelisted_fields_and_no_secret(client, on):
    cid, act = _suspend(client, on)
    raw = _rows()[0][2]
    rec = json.loads(raw)
    assert set(rec) <= {"v", "turn_id", "model", "step", "client", "messages", "tools", "user_compact", "reply_quote", "reply_ext",
                        "user_index", "input_kind", "awaiting", "results", "executed", "device_keys",
                        "route", "binding", "template_kwargs", "sampling", "ctx_window", "ctx_est",
                        "attachments_meta", "steps", "timings", "idem_scope", "sources_on", "channel_markers"}
    assert "sbmcp_e" not in raw and "Authorization" not in raw
    assert "context_block" not in rec["binding"]
    assert set(rec["awaiting"][act["id"]]) <= set(suspended.CALL_FIELDS)


def test_a_turn_with_state_that_cannot_be_rebuilt_is_not_stored():
    import types
    ctx = types.SimpleNamespace(packs=None, images=[], user_image=None, research={}, here={}, sources=None,
                                timers=[], artifacts=[], confirm=None, ask=None)
    b = types.SimpleNamespace(read_only=False)
    base = dict(client="chat", binding=b, agent=None, user_image=None, mode=None, ask_answer=None, ctx=ctx,
                awaiting={"c1": {"name": "set_timer", "args": {}}})
    ok = types.SimpleNamespace(**base)
    assert suspended.eligible(ok, None) is None
    for patch, why in ((dict(client="assist"), "client"), (dict(agent=object()), "agent"),
                       (dict(user_image=object()), "image"), (dict(mode="deep_research"), "mode"),
                       (dict(awaiting={"c1": {"name": "x", "timer_id": "t"}}), "location/timer call"),
                       (dict(awaiting={}), "nothing awaited"), (dict(binding=None), "no conversation")):
        assert suspended.eligible(types.SimpleNamespace(**{**base, **patch}), None) == why
    ctx.packs = object()
    assert suspended.eligible(ok, None) == "tool packs"


def test_the_idempotency_key_of_a_pending_call_survives_the_record(client, on):
    """SPEC §218.5: the key is kept with the call, so the answer that resumes the
    turn settles the SAME claim (a model that asks again is told it already ran)."""
    import types
    st = types.SimpleNamespace(
        route=None, binding=types.SimpleNamespace(**{k: None for k in suspended.BINDING_FIELDS}),
        awaiting={"c1": {"name": "x", "args": {"a": 1}, "idem_key": "k-1", "secret_field": "no"}},
        results={}, executed={}, device_keys={"c1": "k-1"}, steps=types.SimpleNamespace(steps=[]),
        ctx=types.SimpleNamespace(idem_scope="t1:abc", sources=None), timings={}, messages=[], tools=[],
        turn_id="t1", model="m", step=1, client="chat", user_compact="u", user_index=0, input_kind="text",
        template_kwargs=None, sampling="", ctx_window=0, ctx_est=0, attachments_meta=[])
    rec = suspended.to_record(st)
    assert rec["awaiting"]["c1"] == {"name": "x", "args": {"a": 1}, "idem_key": "k-1"}
    assert rec["device_keys"] == {"c1": "k-1"} and rec["idem_scope"] == "t1:abc"


def test_only_the_channel_markers_survive_the_record(client, on):
    """SPEC §420 (F4): `auto_resume`/`eval`/`long_job` are kept so a rebuilt turn is as cautious as the
    original; nothing else of the channel (senders, chats, tokens) is stored. Old records: no field."""
    import types
    ctx = types.SimpleNamespace(idem_scope="", sources=None,
                                channel={"auto_resume": True, "eval": True, "channel": "whatsapp",
                                         "sender": "+39000", "long_job": False})
    st = types.SimpleNamespace(
        route=None, binding=types.SimpleNamespace(**{k: None for k in suspended.BINDING_FIELDS}),
        awaiting={}, results={}, executed={}, device_keys={}, steps=types.SimpleNamespace(steps=[]), ctx=ctx,
        timings={}, messages=[], tools=[], turn_id="t1", model="m", step=1, client="chat", user_compact="u",
        user_index=0, input_kind="text", template_kwargs=None, sampling="", ctx_window=0, ctx_est=0,
        attachments_meta=[])
    assert suspended.to_record(st)["channel_markers"] == {"auto_resume": True, "eval": True}
    ctx.channel = None
    assert suspended.to_record(st)["channel_markers"] == {}


def test_the_store_is_skipped_by_the_sqlite_snapshot():
    import importlib.util
    import pathlib
    p = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "sqlite-snapshot.py"
    spec = importlib.util.spec_from_file_location("sqlite_snapshot", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.skipped("suspended_turns.sqlite") and not mod.skipped("history.sqlite")


def test_a_sigkilled_process_leaves_a_row_another_process_claims(tmp_path, monkeypatch):
    """kill -9 mid-turn for real: a process writes the suspension and is SIGKILLed
    (no shutdown code, no atexit); the row is on disk and a new process claims it."""
    import subprocess
    import sys
    store = tmp_path / "s.sqlite"
    code = (
        "import os, signal, types\n"
        "from assist import suspended\n"
        "b = types.SimpleNamespace(**{k: None for k in suspended.BINDING_FIELDS})\n"
        "b.conversation_id, b.owner, b.channel, b.read_only = 'c1', 'erin', 'app', False\n"
        "ctx = types.SimpleNamespace(packs=None, images=[], user_image=None, research={}, here={}, "
        "sources=None, timers=[], artifacts=[], confirm=None, ask=None, idem_scope='t9:x', "
        "principal=types.SimpleNamespace(user_id='erin', space=None))\n"
        "st = types.SimpleNamespace(route=None, binding=b, agent=None, user_image=None, mode=None, "
        "ask_answer=None, ctx=ctx, client='chat', turn_id='t9', model='m', step=1, messages=[], tools=[], "
        "user_compact='u', user_index=0, input_kind='text', awaiting={'call_1': {'name': 'set_timer', "
        "'args': {}}}, results={}, executed={}, device_keys={}, steps=types.SimpleNamespace(steps=[]), "
        "timings={}, template_kwargs=None, sampling='', ctx_window=0, ctx_est=0, attachments_meta=[])\n"
        "assert suspended.save(st, None)\n"
        "os.kill(os.getpid(), signal.SIGKILL)\n")
    env = {**os.environ, "ASSIST_SUSPENDED_TURNS": "1", "SUSPENDED_TURNS_STORE": str(store),
           "LIFECYCLE_STORE": str(tmp_path / "lc.json"), "DATA_DIR": str(tmp_path),
           "PYTHONPATH": os.pathsep.join(sys.path)}
    r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60,
                       cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    assert r.returncode == -9, r.stderr
    import types

    import assist.spaces as spaces
    monkeypatch.setenv("SUSPENDED_TURNS_STORE", str(store))
    monkeypatch.setenv(suspended.FLAG, "1")
    monkeypatch.setattr(spaces, "person", lambda pr: pr.user_id)
    p = types.SimpleNamespace(user_id="erin", space=None)
    got = suspended.claim(p, "call_1", None)
    again = suspended.claim(p, "call_1", None)
    assert got is not None and got.turn_id == "t9" and got.record["awaiting"]["call_1"]["name"] == "set_timer"
    assert again is None


# ── a late answer never disturbs live work; rows are scoped ─────────────────

def test_a_late_answer_does_not_cancel_a_live_turn(client, on, monkeypatch):
    """After a restart the person already sent another message (another chat) and its
    answer is being written; the old phone answer must not adopt the stored turn on
    this socket (that would cancel the live one)."""
    from test_turns_background import Gate
    cid_a, act = _suspend(client, on, cid=_baseline(client, on))
    _restart()
    gate = Gate()
    monkeypatch.setattr(orchestrator, "_llm_step", gate.step)
    try:
        with _open(client) as ws:
            _hello(ws)                                       # a new chat: no conversation yet
            ws.send_text(json.dumps({"type": "text", "turn_id": "live1", "text": "scrivi tanto"}))
            assert gate.started.wait(10)
            _answer(ws, act)                                 # the old phone answer, mid-turn
            gate.release.set()
            msgs = _until(ws, ("done",))
            err = [m for m in msgs if m["type"] == "error"]
            assert [m["code"] for m in err] == ["action.unexpected"]
            done = msgs[-1]
            assert done["type"] == "done" and done["turn_id"] == "live1"
            assert [m for m in msgs if m["type"] == "text_done"][0]["text"] == "First part. Second part."
    finally:
        gate.release.set()
    assert len(_rows()) == 1                                 # untouched: another conversation
    assert lifecycle.counters()["suspended_resumed"] == 0


def test_a_new_turn_in_the_conversation_abandons_the_stored_one(client, on):
    cid, act = _suspend(client, on, cid=_baseline(client, on))
    _restart()
    with _open(client) as ws:
        _hello(ws, conversation_id=cid)
        on.llm_reply("Va bene.")
        ws.send_text(json.dumps({"type": "text", "turn_id": "t2", "text": "lascia stare", "conversation_id": cid}))
        _until(ws, ("done", "error"))
        assert _rows() == []
        _answer(ws, act)
        assert json.loads(ws.receive_text())["code"] == "action.unexpected"


def test_rows_are_keyed_by_person_and_conversation_not_by_turn_id(client, on):
    """Turn ids are not globally unique (a voice counter, two people): a row of one
    person is never replaced, found or deleted by another's with the same id."""
    import types
    import assist.spaces as spaces

    def stub(user, cid, call):
        b = types.SimpleNamespace(**{k: None for k in suspended.BINDING_FIELDS})
        b.conversation_id, b.owner, b.channel, b.read_only = cid, user, "app", False
        ctx = types.SimpleNamespace(packs=None, images=[], user_image=None, research={}, here={},
                                    sources=None, timers=[], artifacts=[], confirm=None, ask=None,
                                    idem_scope="", principal=types.SimpleNamespace(user_id=user, space=None))
        return types.SimpleNamespace(
            route=None, binding=b, agent=None, user_image=None, mode=None, ask_answer=None, ctx=ctx,
            client="chat", turn_id="1", model="m", step=1, messages=[], tools=[], user_compact="u",
            user_index=0, input_kind="text", awaiting={call: {"name": "set_timer", "args": {}}}, results={},
            executed={}, device_keys={}, steps=types.SimpleNamespace(steps=[]), timings={},
            template_kwargs=None, sampling="", ctx_window=0, ctx_est=0, attachments_meta=[])

    real = spaces.person
    spaces.person = lambda pr: pr.user_id
    try:
        a, b_ = stub("erin", "ca", "call_1"), stub("frank", "cb", "call_1")
        assert suspended.save(a, None) and suspended.save(b_, None)
        assert len(_rows()) == 2                                       # same turn id "1", both kept
        suspended.discard(suspended.scope_of(a.ctx.principal), "1")
        assert [r[1] for r in _rows()] == ["cb"]
        assert suspended.has(suspended.scope_of(b_.ctx.principal), "cb", "1")
        assert not suspended.has(suspended.scope_of(a.ctx.principal), "cb", "1")
        assert suspended.claim(a.ctx.principal, "call_1", None) is None
        assert suspended.claim(b_.ctx.principal, "call_1", None).conversation_id == "cb"
    finally:
        spaces.person = real
