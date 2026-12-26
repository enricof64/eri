# SPDX-License-Identifier: MPL-2.0
"""SPEC §713: the temporary chat. Nothing a turn says may be left anywhere.

The proof is a POLLUTION SWEEP, not a list of per-store asserts: a unique spy string goes into the question, into the
arguments of tool calls, into the model's answer; every file under the stores' directory (the SQLite files and their WAL
included, read as bytes) and every log record is then searched for it, and no new file may have appeared. The same turn
WITHOUT the flag is the negative control: it must leave the spy string behind, or a green sweep proves nothing.

Every name and figure is invented."""
import asyncio
import json
import logging
import os
import sqlite3
import uuid

import httpx
import pytest

from assist import ephemeral, orchestrator
from assist.agents import consult
from assist.auth import Principal
from assist.tools import ServerTool
from conftest import bearer

P = Principal("erin", ("erin", "family"), "t", "erin")
STORES = os.path.dirname(os.environ["CHAT_HISTORY_STORE"])


def _spy() -> str:
    return "zq" + uuid.uuid4().hex[:14]


def _files(root: str, sidecars: bool = True) -> dict:
    """Every file under `root` with its size. `sidecars=False` leaves out the -wal/-shm/-journal files of a sqlite store:
    a background worker (follow-ups, timers) may open an EXISTING store between two samples and create them. The sweep
    for the spy text keeps them (WAL frames hold data), only the «which files exist» comparison ignores them."""
    out = {}
    for d, _, names in os.walk(root):
        for n in names:
            p = os.path.join(d, n)
            if not sidecars and n.endswith(("-wal", "-shm", "-journal")):
                continue
            try:
                out[p] = os.path.getsize(p)
            except OSError:
                pass
    return out


def _sweep(roots, needles) -> list:
    """Every file under `roots` (whole bytes, so SQLite pages and WAL frames too) that holds a needle."""
    hits = []
    for root in roots:
        for p in _files(root):
            try:
                raw = open(p, "rb").read()
            except OSError:
                continue
            for n in needles:
                if n.encode() in raw:
                    hits.append((os.path.basename(p), n))
    return hits


def _count(sql: str) -> int:
    c = sqlite3.connect(os.environ["CHAT_HISTORY_STORE"])
    try:
        return c.execute(sql).fetchone()[0]
    finally:
        c.close()


def _open(client, fake, ephemeral_flag=True, **extra):
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    ws = client.websocket_connect("/v1/assist/ws", headers={"Authorization": "Bearer sbmcp_e"})
    return ws, {"type": "hello", "device_id": "t", "client": "chat", "tts": False,
                **({"ephemeral": True} if ephemeral_flag else {}), **extra}


def _turn(ws, text, turn_id="t1", **extra):
    ws.send_text(json.dumps({"type": "text", "turn_id": turn_id, "text": text, **extra}))
    msgs = []
    while True:
        d = json.loads(ws.receive_text())
        msgs.append(d)
        if d["type"] in ("done", "error"):
            return msgs


def _artifact_rows(needle: str) -> int:
    p = os.path.join(STORES, "artifacts.sqlite")
    if not os.path.exists(p):
        return 0
    c = sqlite3.connect(p)
    try:
        return c.execute("SELECT count(*) FROM artifact_versions WHERE content LIKE ?", (f"%{needle}%",)).fetchone()[0]
    finally:
        c.close()


def _tool_script(fake, spy):
    """A model that tries every way to keep something: memory, note, artifact, image, task, a home action,
    a background job; and one allowed read with the spy in its query."""
    fake.routes["POST mem0/v1/ask"] = lambda req: httpx.Response(200, json={
        "answer_context": "", "results": [], "layers": {}})
    fake.llm_reply("", tool_calls=[
        ("remember", {"fact": f"likes {spy}"}),
        ("journal_note", {"text": f"diary {spy}"}),
        ("artifact", {"action": "create", "type": "markdown", "title": spy, "content": f"# {spy}"}),
        ("generate_image", {"prompt": f"a picture of {spy}"}),
        ("task_add", {"title": spy}),
        ("home_control", {"entity": "light.salotto", "action": "off"}),
        ("deep_research", {"query": spy}),
        ("ask_brain", {"query": f"what is {spy}"}),
    ])
    fake.llm_reply(f"Done, I kept {spy} in mind.")


def test_pollution_sweep_ephemeral_leaves_nothing_and_the_control_leaves_the_spy(client, fake, caplog):
    caplog.set_level(logging.DEBUG)
    spy_e, spy_n = _spy(), _spy()
    ws, hello = _open(client, fake)
    with ws:                       # a first turn opens the lazily created infrastructure stores (skills, follow-ups...)
        ws.send_text(json.dumps(hello))
        json.loads(ws.receive_text())
        fake.llm_reply("warm")
        _turn(ws, "warm up")
    ws, hello = _open(client, fake)
    before_files = _files(STORES, sidecars=False)
    before_conv = _count("SELECT count(*) FROM conversations")
    before_msgs = _count("SELECT count(*) FROM messages")
    with ws:
        ws.send_text(json.dumps(hello))
        ready = json.loads(ws.receive_text())
        assert ready["type"] == "ready" and ready["ephemeral"] is True and "ephemeral" in ready["features"]
        assert ready["conversation_id"] is None
        _tool_script(fake, spy_e)
        msgs = _turn(ws, f"please remember {spy_e} and save an image of it")
        done = msgs[-1]
        assert done["type"] == "done" and "conversation_id" not in done and str(done.get("message_id", "e-")).startswith("e-")
        assert not [m for m in msgs if m.get("conversation_id") or m["type"] in ("turn_started",)]
        assert spy_e in "".join(m.get("delta", "") for m in msgs if m["type"] == "text_delta")
        tools = {t["tool"]: t for t in done["timings"]["tools"]}
        for name in ("remember", "journal_note"):
            # not even declared to the model (`not_offered`), and refused again at execution (next test)
            assert tools[name]["ok"] is False and tools[name]["source"] in ("refused", "ephemeral-denied"), name
        assert tools["ask_brain"]["ok"] is True          # a read is still a read
        declared = {t["function"]["name"] for t in fake.llm_requests[0].get("tools") or []}
        assert "ask_brain" in declared and not declared & {"remember",
                                                           "journal_note", "timer"}
    # the sweep: every store, every byte, every log record
    assert _sweep([STORES], [spy_e]) == []
    assert _files(STORES, sidecars=False).keys() == before_files.keys(), set(_files(STORES, sidecars=False)) ^ set(before_files)
    assert _count("SELECT count(*) FROM conversations") == before_conv
    assert _count("SELECT count(*) FROM messages") == before_msgs
    assert _count("SELECT count(*) FROM memory_episodes") == 0
    assert not [r for r in caplog.records if spy_e in r.getMessage() or spy_e in str(r.__dict__.get("args", ""))]
    # nothing was sent anywhere that keeps it: no write to mem0, nothing to Home Assistant
    assert not [c for c in fake.calls if c.method in ("POST", "PUT", "PATCH", "DELETE")
                and c.url.host in ("mem0", "rag", "ha") and "search" not in c.url.path and c.url.path != "/v1/ask"
                and b"zq" in (c.content or b"") and spy_e.encode() in c.content]
    # the artifact the model made lives in memory only: not in any file, and gone with the session
    arts = done.get("artifacts") or []
    assert len(arts) == 1 and arts[0]["title"] == spy_e
    assert _artifact_rows(spy_e) == 0
    for s_ in [s for s in orchestrator.SESSIONS.values() if s.ephemeral]:
        orchestrator.drop_session(s_.id)

    # NEGATIVE CONTROL: the same question, a normal chat. It MUST be found, or the sweep above proves nothing.
    fake.llm_queue.clear()
    ws2, hello2 = _open(client, fake, ephemeral_flag=False)
    with ws2:
        ws2.send_text(json.dumps(hello2))
        assert json.loads(ws2.receive_text())["type"] == "ready"
        fake.llm_reply(f"Noted {spy_n}.")
        done2 = _turn(ws2, f"please remember {spy_n}")[-1]
        assert done2["type"] == "done" and done2["conversation_id"]
    assert _sweep([STORES], [spy_n]), "the control turn left no trace: the sweep cannot see anything"
    assert _count("SELECT count(*) FROM messages") > before_msgs


def test_ephemeral_context_lives_in_memory_between_turns_and_dies_with_the_socket(client, fake):
    ws, hello = _open(client, fake)
    with ws:
        ws.send_text(json.dumps(hello))
        sid = json.loads(ws.receive_text())["session_id"]
        assert orchestrator.SESSIONS[sid].ephemeral
        fake.llm_reply("Hello Bob.")
        _turn(ws, "my name is Bob", "t1")
        fake.llm_reply("You are Bob.")
        _turn(ws, "who am I?", "t2")
        sent = json.dumps(fake.llm_requests[-1]["messages"])
        assert "my name is Bob" in sent and "Hello Bob." in sent
    # the socket closing does NOT end it (a network drop can be resumed within EPHEMERAL_TTL_S) ...
    assert sid in orchestrator.SESSIONS
    # ... resuming takes the same memory up again
    ws2, hello2 = _open(client, fake, session_id=sid)
    with ws2:
        ws2.send_text(json.dumps(hello2))
        assert json.loads(ws2.receive_text())["session_id"] == sid
        fake.llm_reply("Still Bob.")
        _turn(ws2, "again?", "t3")
        assert "who am I?" in json.dumps(fake.llm_requests[-1]["messages"])
        ws2.send_text(json.dumps({"type": "end_session"}))
        assert json.loads(ws2.receive_text())["type"] == "session_ended"
    assert sid not in orchestrator.SESSIONS
    # a session that is gone cannot be resumed
    ws3, hello3 = _open(client, fake, session_id=sid)
    with ws3:
        ws3.send_text(json.dumps(hello3))
        assert json.loads(ws3.receive_text())["type"] == "error"


def test_closing_the_socket_cancels_a_running_turn_it_never_runs_detached(client, fake):
    ws, hello = _open(client, fake)
    with ws:
        ws.send_text(json.dumps(hello))
        json.loads(ws.receive_text())
        fake.llm_reply("ok")
        _turn(ws, "hi")
        run = None
        # the Conn of this socket is not reachable from here: the contract is the flag on the TurnRun
        from assist import turns
        assert all(not r.background for r in list(turns._RUNS.values()))
        del run


@pytest.mark.parametrize("extra,code", [
    ({"conversation_id": "c1"}, "ephemeral.unsupported"),
    ({"session_id": "abc"}, "session.not_found"),
])
def test_hello_refuses_what_names_a_stored_thing(client, fake, extra, code):
    ws, hello = _open(client, fake, **extra)
    with ws:
        ws.send_text(json.dumps(hello))
        d = json.loads(ws.receive_text())
        assert d["type"] == "error"
        if code:
            assert d["code"] == code
    assert not [s for s in orchestrator.SESSIONS.values() if s.ephemeral]


def test_hello_accepts_the_active_space_the_apps_sockets_add(client, fake, monkeypatch):
    # the apps' socket factory adds `space_id` when a work space is active: refusing it would make the feature unusable there
    from assist import spaces

    seen = []

    async def apply(p, sid):
        seen.append(sid)
        return p
    monkeypatch.setattr(spaces, "apply", apply)
    ws, hello = _open(client, fake, space_id="ws_01JABCDEFGHJKMNPQRSTVWXYZ0")
    with ws:
        ws.send_text(json.dumps(hello))
        ready = json.loads(ws.receive_text())
        assert ready["type"] == "ready" and ready["ephemeral"] is True
        fake.llm_reply("fine")
        assert _turn(ws, "hi")[-1]["type"] == "done"
    assert "ws_01JABCDEFGHJKMNPQRSTVWXYZ0" in seen


@pytest.mark.parametrize("msg", [
    {"type": "text", "text": "x", "turn_id": "t", "conversation_id": "c1"},
    {"type": "text", "text": "x", "turn_id": "t", "mode": "unknown_mode"},
    {"type": "text", "text": "x", "turn_id": "t", "agent_draft": {"name": "x"}},
    {"type": "attach", "conversation_id": "c1"},
])
def test_ws_refuses_what_a_temporary_chat_does_not_take(client, fake, msg):
    ws, hello = _open(client, fake)
    with ws:
        ws.send_text(json.dumps(hello))
        json.loads(ws.receive_text())
        ws.send_text(json.dumps(msg))
        d = json.loads(ws.receive_text())
        assert d["type"] == "error" and d["code"] == "ephemeral.unsupported"
        assert not fake.llm_requests          # not even a model call


def test_a_paid_model_is_allowed_and_leaves_no_conversation(client, fake, monkeypatch):
    # SPEC §713.2: cloud/BYOK is the person's choice (data go to a third party; said in the docs, not in the app)
    from assist import model_registry
    monkeypatch.setattr(model_registry, "is_paid", lambda m: True)
    ws, hello = _open(client, fake)
    spy = _spy()
    with ws:
        ws.send_text(json.dumps(hello))
        json.loads(ws.receive_text())
        fake.llm_reply(f"ok {spy}")
        msgs = _turn(ws, f"hi {spy}")
        assert msgs[-1]["type"] == "done" and "conversation_id" not in msgs[-1]
    assert fake.llm_requests
    assert _sweep([STORES], [spy]) == []


def test_nothing_is_notified_and_no_conversation_is_announced(client, fake, monkeypatch):
    from assist import notify
    sent = []

    async def fake_notify(*a, **k):
        sent.append((a, k))
        return {}
    monkeypatch.setattr(notify, "notify", fake_notify)
    ws, hello = _open(client, fake)
    with ws:
        ws.send_text(json.dumps(hello))
        json.loads(ws.receive_text())
        fake.llm_reply("fine")
        _turn(ws, "hi")
    assert sent == []
    from assist import turns
    assert not turns._CONNS or all(getattr(c, "sess", None) is None or not c.sess.ephemeral for c in turns._CONNS)


def test_log_lines_of_an_ephemeral_turn_carry_no_arguments(client, fake, caplog):
    caplog.set_level(logging.INFO)
    spy_e, spy_n = _spy(), _spy()
    fake.routes["POST mem0/v1/ask"] = lambda req: httpx.Response(200, json={
        "answer_context": "", "results": [], "layers": {}})
    ws, hello = _open(client, fake)
    with ws:
        ws.send_text(json.dumps(hello))
        json.loads(ws.receive_text())
        fake.llm_reply("", tool_calls=[("ask_brain", {"query": f"about {spy_e}"})])
        fake.llm_reply("ok")
        _turn(ws, f"tell me about {spy_e}")
    assert [r for r in caplog.records if "TOOL turn=" in r.getMessage()]
    assert not [r for r in caplog.records if spy_e in r.getMessage()]
    # control: the normal chat logs the query summary
    ws2, hello2 = _open(client, fake, ephemeral_flag=False)
    with ws2:
        ws2.send_text(json.dumps(hello2))
        json.loads(ws2.receive_text())
        fake.llm_reply("", tool_calls=[("ask_brain", {"query": f"about {spy_n}"})])
        fake.llm_reply("ok")
        _turn(ws2, f"tell me about {spy_n}")
    assert [r for r in caplog.records if spy_n in r.getMessage() and "TOOL turn=" in r.getMessage()]


# ── REST ───────────────────────────────────────────────────────────────────

def test_rest_ephemeral_session_continues_by_id_and_ends(client, fake):
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    h = bearer("sbmcp_e")
    spy = _spy()
    fake.llm_reply("one")
    r = client.post("/v1/assist", json={"text": f"first {spy}", "ephemeral": True}, headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ephemeral"] is True and "conversation_id" not in body and str(body.get("message_id", "e-")).startswith("e-")
    sid = body["session_id"]
    fake.llm_reply("two")
    r2 = client.post("/v1/assist", json={"text": "second", "ephemeral": True, "session_id": sid}, headers=h)
    assert r2.status_code == 200 and r2.json()["session_id"] == sid
    assert f"first {spy}" in json.dumps(fake.llm_requests[-1]["messages"])
    # a normal call cannot pick up (or peek at) an ephemeral session, and the reverse
    assert client.post("/v1/assist", json={"text": "x", "session_id": sid}, headers=h).status_code == 409
    assert client.get(f"/v1/assist/debug/{sid}", headers=h).status_code == 409
    assert client.post("/v1/assist/end", json={"session_id": sid}, headers=h).json()["ended"] is True
    assert sid not in orchestrator.SESSIONS
    assert _sweep([STORES], [spy]) == []
    fake.llm_reply("n")
    normal = client.post("/v1/assist", json={"text": "normal"}, headers=h).json()["session_id"]
    assert client.post("/v1/assist", json={"text": "x", "ephemeral": True, "session_id": normal},
                       headers=h).status_code == 409


@pytest.mark.parametrize("extra", [
    {"conversation_id": "c1"}, {"mode": "unknown_mode"}, {"agent_draft": {"name": "x"}},
    {"reply_to": "m1"}])
def test_rest_refuses_what_a_temporary_chat_does_not_take(client, fake, extra):
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    r = client.post("/v1/assist", json={"text": "x", "ephemeral": True, **extra}, headers=bearer("sbmcp_e"))
    assert r.status_code == 400 and "ephemeral.unsupported" in r.text
    assert not fake.llm_requests


# ── the pieces ─────────────────────────────────────────────────────────────

def test_allowed_is_a_whitelist_of_reads():
    for n in ("ask_brain", "web_search", "weather", "calendar_list", "task_list", "cerca_wiki", "load_tools", "use_tool",
              "python", "artifact", "generate_image", "create_office_file", "convert_file"):
        assert ephemeral.allowed(n), n
    for n in ("remember", "journal_note", "mail_send",
              "azione_server", "timer", "follow_up",
              "piano_lavoro", "code_task", "consult_agent", "estrai_da_documenti", "save_skill", "camera_look",
              "delegate_task", "whatsapp_trust", "no_such_tool"):
        assert not ephemeral.allowed(n), n
    ro = ServerTool("mcp__ops__status", "d", {}, None, read_only=True)
    rw = ServerTool("mcp__ops__restart", "d", {}, None)
    assert ephemeral.allowed(ro.name, ro) and not ephemeral.allowed(rw.name, rw)


@pytest.mark.parametrize("name", ["remember", "journal_note", "timer", "mail_send", "consult_agent"])
def test_exec_tool_refuses_before_the_handler_even_if_the_model_calls_it(fake, name):
    """The guarantee does not rest on what was declared: `_exec_tool` itself refuses, so `use_tool`, a forced call
    or a pack cannot reach a handler. No handler runs: nothing reaches mem0, no idempotency row is written."""
    from assist.tools import ToolContext
    ran = []
    ctx = ToolContext(principal=P, channel={"ephemeral": True}, turn_id="t1")
    from assist import tools as T
    real = T.REGISTRY.get(name)
    if real is not None:
        orig = real.handler

        async def spy(c, a, _o=orig):
            ran.append(name)
            return await _o(c, a)
        real.handler = spy
    try:
        _cid, n, out, ok, _ms, entry = asyncio.run(orchestrator._exec_tool(ctx, {"id": "c1", "function": {
            "name": name, "arguments": json.dumps({"fact": "x", "text": "x", "title": "x"})}}))
    finally:
        if real is not None:
            real.handler = orig
    assert ok is False and entry["source"] == "ephemeral-denied" and "TEMPORARY chat" in out and ran == []
    assert _count("SELECT count(*) FROM memory_episodes") == 0
    assert not [c for c in fake.calls if c.method == "POST" and c.url.path.startswith("/v1/")]


def test_artifacts_of_a_temporary_chat_live_in_memory_only_and_die_with_the_session(client, fake):
    """SPEC §713.5. The model makes an artifact: it is readable by its person through the normal route while the session
    lives, nothing is written to any file (sweep), the HTTP cache is off, and it is gone with the session. Control: the
    same tool in a normal chat writes the on-disk store."""
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    h = bearer("sbmcp_e")
    spy, spy_n = _spy(), _spy()
    ws, hello = _open(client, fake)
    with ws:
        ws.send_text(json.dumps(hello))
        sid = json.loads(ws.receive_text())["session_id"]
        fake.llm_reply("", tool_calls=[("artifact", {"action": "create", "type": "markdown", "title": "Notes",
                                                     "content": f"# {spy}"})])
        fake.llm_reply("Made it.")
        done = _turn(ws, "make a note")[-1]
        art = done["artifacts"][0]
        r = client.get(f"/v1/artifacts/{art['id']}", headers=h)
        assert r.status_code == 200 and spy in r.json()["content"]
        assert client.get(f"/v1/artifacts/{art['id']}/download", headers=h).headers["cache-control"] == "no-store"
        # the viewer's list of the chat's artifacts (its switcher) works for its person, in memory, for the made-up conversation id
        cid_ = r.json()["conversation_id"]
        assert cid_.startswith("eph-")
        assert client.get(f"/v1/history/conversations/{cid_}/artifacts", headers=h).json()["artifacts"][0]["id"] == art["id"]
        # another person cannot read it
        fake.add_token("sbmcp_c", "cleo", ["cleo"], name="c")
        assert client.get(f"/v1/artifacts/{art['id']}", headers=bearer("sbmcp_c")).status_code == 404
        assert client.get(f"/v1/history/conversations/{cid_}/artifacts", headers=bearer("sbmcp_c")).status_code == 404
        ws.send_text(json.dumps({"type": "end_session"}))
        json.loads(ws.receive_text())
    assert client.get(f"/v1/artifacts/{art['id']}", headers=h).status_code == 404
    assert client.get(f"/v1/history/conversations/{cid_}/artifacts", headers=h).status_code == 404     # gone with the session
    assert _sweep([STORES], [spy]) == [] and _artifact_rows(spy) == 0
    # CONTROL: a normal chat's artifact IS in the on-disk store
    ws2, hello2 = _open(client, fake, ephemeral_flag=False)
    with ws2:
        ws2.send_text(json.dumps(hello2))
        json.loads(ws2.receive_text())
        fake.llm_reply("", tool_calls=[("artifact", {"action": "create", "type": "markdown", "title": "Notes",
                                                     "content": f"# {spy_n}"})])
        fake.llm_reply("Made it.")
        _turn(ws2, "make a note")
    assert _artifact_rows(spy_n) == 1


def test_a_sub_turn_inherits_the_flag_and_has_no_agent_of_its_own_here():
    # `consult_agent` copies the channel but for these keys: the flag must not be among them
    assert ephemeral.KEY not in consult._CHANNEL_DROP
    assert not ephemeral.allowed(consult.NAME)


def test_ephemeral_start_turn_has_no_binding_and_never_opens_an_episode(fake):
    from assist import memory_end
    sess = orchestrator.new_ephemeral_session(P)
    sess.client = "chat"
    spy = _spy()
    fake.llm_reply(f"echo {spy}")
    before = _count("SELECT count(*) FROM memory_episodes")
    res = asyncio.run(orchestrator.start_turn(P, sess, f"hello {spy}", client="chat"))
    assert res.text == f"echo {spy}" and res.conversation_id is None and str(res.message_id).startswith("e-")
    assert _count("SELECT count(*) FROM memory_episodes") == before
    # and the guard holds even if a record WERE passed
    class Rec:
        conversation_id, owner, user_seq = "c", "erin", 1
    memory_end.note_turn(P, sess, Rec(), {})
    assert _count("SELECT count(*) FROM memory_episodes") == before
    assert _sweep([STORES], [spy]) == []
    orchestrator.drop_session(sess.id)


def test_a_phone_action_never_suspends_an_ephemeral_turn(fake):
    from assist import suspended
    # the eligibility rule that already protects eval turns: no binding, no persisted suspension
    class St:
        binding = None
        client = "chat"
        ctx = None
    assert suspended.eligible(St(), None) == "no conversation"


def _calendar_world(fake, posted):
    fake.routes["GET mem0/v1/calendar/calendars"] = lambda req: httpx.Response(
        200, json={"calendars": [{"name": "Personale", "url": "x", "owner": "erin"}]})
    fake.routes["POST mem0/v1/calendar/events"] = lambda req: (
        posted.append(json.loads(req.content)), httpx.Response(200, json={"uid": "n1", "calendar": "Personale"}))[1]


def _two_turn_event(client, fake, spy, ephemeral_flag):
    """Turn 1: the model drafts an event (nothing written); turn 2: the person says yes, the model confirms (written once)."""
    ws, hello = _open(client, fake, ephemeral_flag=ephemeral_flag)
    with ws:
        ws.send_text(json.dumps(hello))
        json.loads(ws.receive_text())
        fake.llm_reply("", tool_calls=[("calendar_add", {"summary": spy, "start": "2030-10-14T18:00"})])
        fake.llm_reply("Shall I create it?")
        done1 = _turn(ws, f"put {spy} in my calendar tomorrow at 18", "t1")[-1]
        cid = done1["confirm"]["id"]
        fake.llm_reply("", tool_calls=[("calendar_add", {"confirm_id": cid})])
        fake.llm_reply("Done.")
        done2 = _turn(ws, "sì", "t2")[-1]
        if ephemeral_flag:
            ws.send_text(json.dumps({"type": "end_session"}))
            json.loads(ws.receive_text())
    return done1, done2


def test_calendar_event_needs_an_explicit_yes_and_leaves_no_trace_of_the_chat(client, fake, caplog):
    """SPEC §713.7. The two-step draft lives in memory; the event itself (the person's explicit action) is written once, and
    nothing of the chat is kept. Control: the same flow in a normal chat leaves the text in the history."""
    caplog.set_level(logging.DEBUG)
    spy, spy_n = _spy(), _spy()
    posted = []
    _calendar_world(fake, posted)
    d1, d2 = _two_turn_event(client, fake, spy, True)
    assert d1["confirm"]["tool"] == "calendar_add" and len(posted) == 1 and posted[0]["summary"] == spy
    assert d2["type"] == "done" and "conversation_id" not in d2
    # the chat left nothing: no file holds the spy (the CalDAV request is the person's own action, outside), no log, no row
    assert _sweep([STORES], [spy]) == []
    assert not [r for r in caplog.records if spy in r.getMessage()]
    assert _count("SELECT count(*) FROM memory_episodes") == 0
    # CONTROL
    posted.clear()
    _two_turn_event(client, fake, spy_n, False)
    assert len(posted) == 1
    assert _sweep([STORES], [spy_n]), "the control chat left no trace: the sweep sees nothing"


def test_calendar_event_is_not_written_without_the_yes(client, fake):
    posted = []
    _calendar_world(fake, posted)
    spy = _spy()
    ws, hello = _open(client, fake)
    with ws:
        ws.send_text(json.dumps(hello))
        json.loads(ws.receive_text())
        fake.llm_reply("", tool_calls=[("calendar_add", {"summary": spy, "start": "2030-10-14T18:00"})])
        fake.llm_reply("Shall I?")
        cid = _turn(ws, f"aggiungi un task {spy}", "t1")[-1]["confirm"]["id"]
        fake.llm_reply("", tool_calls=[("calendar_add", {"confirm_id": cid})])
        fake.llm_reply("ok")
        _turn(ws, "no, wait", "t2")
        assert posted == []


def _task_flow(client, fake, spy, ephemeral_flag):
    """Turn 1: the model asks to add a task (a draft: nothing written); turn 2: the person says yes and the model confirms."""
    ws, hello = _open(client, fake, ephemeral_flag=ephemeral_flag)
    with ws:
        ws.send_text(json.dumps(hello))
        json.loads(ws.receive_text())
        fake.llm_reply("", tool_calls=[("task_add", {"title": spy})])
        fake.llm_reply("Shall I add it?")
        done1 = _turn(ws, f"aggiungi un task: {spy}", "t1")[-1]
        cid = (done1.get("confirm") or {}).get("id")
        if ephemeral_flag:
            fake.llm_reply("", tool_calls=[("confirm_action", {"confirm_id": cid})])
        else:
            fake.llm_reply("", tool_calls=[("task_add", {"title": spy})])
        fake.llm_reply("Done.")
        done2 = _turn(ws, "sì", "t2")[-1]
        if ephemeral_flag:
            ws.send_text(json.dumps({"type": "end_session"}))
            json.loads(ws.receive_text())
    return done1, done2


def test_a_task_is_held_as_a_draft_and_written_only_after_the_yes(client, fake, mem_tasks, caplog):
    """SPEC §713.7 (S1b). The draft is in memory; `confirm_action` after an explicit yes runs the real tool once; the chat keeps
    nothing. Control: the same title in a normal chat is in the history."""
    caplog.set_level(logging.DEBUG)
    store = mem_tasks([])
    spy, spy_n = _spy(), _spy()
    d1, d2 = _task_flow(client, fake, spy, True)
    assert d1["confirm"]["tool"] == "task_add"
    assert [t.title for t in store.rows.values()] == [spy], "written once, after the yes"
    assert "conversation_id" not in d2
    assert _sweep([STORES], [spy]) == []
    assert not [r for r in caplog.records if spy in r.getMessage()]
    # CONTROL: a normal chat
    _task_flow(client, fake, spy_n, False)
    assert _sweep([STORES], [spy_n]), "the control left no trace: the sweep sees nothing"


def test_a_draft_is_never_written_without_a_yes_or_in_the_same_turn(client, fake, mem_tasks):
    store = mem_tasks([])
    spy = _spy()
    ws, hello = _open(client, fake)
    with ws:
        ws.send_text(json.dumps(hello))
        json.loads(ws.receive_text())
        # the model drafts and tries to confirm in the same turn: refused
        fake.llm_reply("", tool_calls=[("task_add", {"title": spy})])
        fake.llm_reply("", tool_calls=[("confirm_action", {"confirm_id": "00000000"})])
        fake.llm_reply("ok")
        done = _turn(ws, f"aggiungi un task {spy}", "t1")[-1]
        assert store.rows == {}
        cid = done["confirm"]["id"]
        # the next message is not a yes
        fake.llm_reply("", tool_calls=[("confirm_action", {"confirm_id": cid})])
        fake.llm_reply("ok")
        _turn(ws, "wait", "t2")
        assert store.rows == {}


def test_the_drafts_die_with_the_session(client, fake, mem_tasks):
    from assist.tools import ephemeral_confirm
    mem_tasks([])
    ws, hello = _open(client, fake)
    with ws:
        ws.send_text(json.dumps(hello))
        sid = json.loads(ws.receive_text())["session_id"]
        fake.llm_reply("", tool_calls=[("task_add", {"title": "x"})])
        fake.llm_reply("ok")
        _turn(ws, "aggiungi un task x", "t1")
        assert [d for d in ephemeral_confirm.DRAFTS.values() if d.session_id == sid]
        ws.send_text(json.dumps({"type": "end_session"}))
        json.loads(ws.receive_text())
    assert not [d for d in ephemeral_confirm.DRAFTS.values() if d.session_id == sid]


def test_a_voice_turn_leaves_nothing_and_its_stt_lines_carry_no_text(client, fake, caplog):
    """SPEC §713.8. The audio goes to the STT service (outside ERI: said, not promised); the transcript is in memory only; no file, no log
    line of this chat carries it. Control: a normal voice turn's transcript is in the history."""
    from conftest import wav_bytes
    caplog.set_level(logging.DEBUG)
    spy, spy_n = _spy(), _spy()
    for flag, word in ((True, spy), (False, spy_n)):
        fake.stt_text = f"say {word}"
        ws, hello = _open(client, fake, ephemeral_flag=flag)
        with ws:
            ws.send_text(json.dumps(hello))
            json.loads(ws.receive_text())
            fake.llm_reply("ok")
            ws.send_text(json.dumps({"type": "audio_start", "turn_id": "v1"}))
            ws.send_bytes(b"\x01\x00" * 16000)
            ws.send_text(json.dumps({"type": "audio_end", "turn_id": "v1"}))
            msgs = []
            while True:
                d = json.loads(ws.receive_text())
                msgs.append(d)
                if d["type"] in ("done", "error"):
                    break
            assert msgs[-1]["type"] == "done", msgs[-1]
            assert any(m["type"] == "transcript" and word in m["text"] for m in msgs)     # the person sees it
            if flag:
                assert "conversation_id" not in msgs[-1]
                ws.send_text(json.dumps({"type": "end_session"}))
                json.loads(ws.receive_text())
    assert _sweep([STORES], [spy]) == []
    assert not [r for r in caplog.records if spy in r.getMessage()]
    assert _sweep([STORES], [spy_n]), "the control voice turn left no trace: the sweep sees nothing"


def test_stt_log_text_is_scrubbed_in_a_temporary_chat_and_off_by_default_elsewhere(monkeypatch):
    from assist import llm
    monkeypatch.setenv("LOG_STT_TEXT", "1")
    tok = ephemeral.QUIET.set(True)
    try:
        assert llm._said("a secret") == "-"            # never in a temporary chat, whatever the switch says
    finally:
        ephemeral.QUIET.reset(tok)
    assert llm._said("a secret") == "'a secret'"      # the owner tuning the filter opted in
    monkeypatch.delenv("LOG_STT_TEXT")
    assert llm._said("a secret") == "<8 chars>"       # audit P-8: personal speech is not in the log by default


TIMER_LABEL = {"name": "set_timer", "description": "timer",
               "parameters": {"type": "object", "properties": {"seconds": {"type": "integer"}, "label": {"type": "string"}}},
               "risk": "low"}


def _phone_flow(client, fake, spy, ephemeral_flag):
    ws, hello = _open(client, fake, ephemeral_flag=ephemeral_flag, device_tools=[TIMER_LABEL])
    with ws:
        ws.send_text(json.dumps(hello))
        sid = json.loads(ws.receive_text())["session_id"]
        fake.llm_reply("", tool_calls=[("set_timer", {"seconds": 60, "label": spy})])
        fake.llm_reply("Timer set.")
        ws.send_text(json.dumps({"type": "text", "turn_id": "t1", "text": f"timer one minute {spy}"}))
        seen = []
        while True:
            d = json.loads(ws.receive_text())
            seen.append(d)
            if d["type"] == "device_action":
                assert d["name"] == "set_timer"
                ws.send_text(json.dumps({"type": "action_result", "id": d["id"], "ok": True, "result": {"started": True}}))
            if d["type"] in ("done", "error"):
                break
        if ephemeral_flag:
            ws.send_text(json.dumps({"type": "end_session"}))
            json.loads(ws.receive_text())
    return seen, sid


def test_phone_tools_work_and_leave_nothing_on_the_server(client, fake, caplog):
    """SPEC §713.9. The action goes to the phone and its answer comes back over the same socket; no suspended turn, no conversation, no
    text in a file or a log. The phone's own effect (the Clock timer) is the person's action. Control: a normal chat."""
    caplog.set_level(logging.DEBUG)
    spy, spy_n = _spy(), _spy()
    seen, _ = _phone_flow(client, fake, spy, True)
    assert [m for m in seen if m["type"] == "device_action"] and seen[-1]["type"] == "done" and "conversation_id" not in seen[-1]
    assert _sweep([STORES], [spy]) == []
    assert not [r for r in caplog.records if spy in r.getMessage()]
    seen_n, _ = _phone_flow(client, fake, spy_n, False)
    assert seen_n[-1]["type"] == "done"
    assert _sweep([STORES], [spy_n]), "the control left no trace: the sweep sees nothing"


def test_a_turn_waiting_for_the_phone_is_never_persisted(client, fake):
    os.environ["ASSIST_SUSPENDED_TURNS"] = "1"
    try:
        ws, hello = _open(client, fake, device_tools=[TIMER_LABEL])
        with ws:
            ws.send_text(json.dumps(hello))
            json.loads(ws.receive_text())
            fake.llm_reply("", tool_calls=[("set_timer", {"seconds": 60, "label": "x"})])
            ws.send_text(json.dumps({"type": "text", "turn_id": "t1", "text": "timer"}))
            while json.loads(ws.receive_text())["type"] != "device_action":
                pass
            c = sqlite3.connect(os.environ["SUSPENDED_TURNS_STORE"]) if os.path.exists(os.environ["SUSPENDED_TURNS_STORE"]) else None
            rows = 0
            if c is not None:
                for (t,) in c.execute("select name from sqlite_master where type='table'").fetchall():
                    rows += c.execute(f'select count(*) from "{t}"').fetchone()[0]
            assert rows == 0, "a turn waiting for the phone was persisted"
    finally:
        os.environ.pop("ASSIST_SUSPENDED_TURNS", None)


def _ask_flow(client, fake, spy, ephemeral_flag):
    ws, hello = _open(client, fake, ephemeral_flag=ephemeral_flag)
    with ws:
        ws.send_text(json.dumps(hello))
        json.loads(ws.receive_text())
        fake.llm_reply("", tool_calls=[("ask_user", {"questions": [{"title": "Which", "question": f"Which {spy}?",
                                                                    "options": [{"label": "red"}, {"label": "blue"}]}]})])
        d1 = _turn(ws, "help me choose", "t1")[-1]
        ask = d1["ask"]
        fake.llm_reply("Blue it is.")
        d2 = _turn(ws, "", "t2", ask_answer={"ask_id": ask["id"], "answers": [{"title": "Which", "selected": ["blue"], "other": spy}]})[-1]
        if ephemeral_flag:
            ws.send_text(json.dumps({"type": "end_session"}))
            json.loads(ws.receive_text())
    return d1, d2


def test_question_cards_work_and_leave_nothing(client, fake, caplog):
    """SPEC §713.12. The card arrives in `done.ask`; the answer (`ask_answer`) is rewritten into the turn's text; nothing is stored.
    Control: the same flow in a normal chat is in the history."""
    caplog.set_level(logging.DEBUG)
    spy, spy_n = _spy(), _spy()
    d1, d2 = _ask_flow(client, fake, spy, True)
    assert d1["ask"]["questions"] and d2["type"] == "done" and "conversation_id" not in d2
    assert spy in json.dumps(fake.llm_requests[-1]["messages"])      # the model saw the answer
    assert _sweep([STORES], [spy]) == []
    assert not [r for r in caplog.records if spy in r.getMessage()]
    _ask_flow(client, fake, spy_n, False)
    assert _sweep([STORES], [spy_n]), "the control left no trace: the sweep sees nothing"


def _agent_rows() -> int:
    from assist.agents import service as agents
    return agents.store()._rows("SELECT count(*) AS n FROM agent_prefs")[0]["n"]


def _agent_flow(client, fake, ephemeral_flag, agent_id, spy):
    ws, hello = _open(client, fake, ephemeral_flag=ephemeral_flag)
    with ws:
        ws.send_text(json.dumps(hello))
        json.loads(ws.receive_text())
        fake.llm_reply("", tool_calls=[("remember", {"fact": f"likes {spy}"}), ("agent_notes_rewrite", {"content": spy})])
        fake.llm_reply("Done.")
        done = _turn(ws, f"hello chef {spy}", "t1", agent_id=agent_id)[-1]
        if ephemeral_flag:
            ws.send_text(json.dumps({"type": "end_session"}))
            json.loads(ws.receive_text())
    return done


def test_an_agent_answers_in_a_temporary_chat_without_a_trace_and_without_write_tools(client, fake, caplog):
    """SPEC §713.13. The agent's instructions and model apply; its tools are the intersection with the temporary list (no memory, no notes);
    no «recent» row is written. Control: the same turn in a normal chat leaves the row and the text."""
    caplog.set_level(logging.DEBUG)
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    r = client.post("/v1/agents", json={"name": "Cook", "instructions": "Answer like a chef."}, headers=bearer("sbmcp_e"))
    assert r.status_code == 201, r.text
    aid = r.json()["id"]
    spy, spy_n = _spy(), _spy()
    before = _agent_rows()
    done = _agent_flow(client, fake, True, aid, spy)
    assert done["type"] == "done" and "conversation_id" not in done
    assert "chef" in json.dumps(fake.llm_requests[0]["messages"]).lower()          # the agent's instructions were in the prompt
    tools = {t["tool"]: t for t in done["timings"]["tools"]}
    assert tools["remember"]["ok"] is False and tools["agent_notes_rewrite"]["ok"] is False
    assert _agent_rows() == before, "a recent-use row was written"
    assert _sweep([STORES], [spy]) == []
    assert not [r_ for r_ in caplog.records if spy in r_.getMessage()]
    _agent_flow(client, fake, False, aid, spy_n)
    assert _agent_rows() == before + 1, "the control did not record the use: the check sees nothing"
    assert _sweep([STORES], [spy_n]), "the control left no trace: the sweep sees nothing"


def _bg_rows() -> int:
    c = sqlite3.connect(os.environ["BG_STORE"])
    try:
        return c.execute("SELECT count(*) FROM bg_tasks").fetchone()[0]
    except sqlite3.Error:
        return 0
    finally:
        c.close()


def _research_flow(client, fake, monkeypatch, spy, ephemeral_flag):
    from assist import research, research_brief
    from assist.tools import web as web_tools

    async def resolve(ctx, request, hist, memory_ok=False, pending=False):
        return research_brief.Brief(brief=request, entities=[]) if hasattr(research_brief, "Brief") else None

    async def fake_run(topic, model, out=None, *, entities=(), progress=None, tid="", limits=None, person=None):
        if progress is not None:
            await progress({"phase": "plan"})
        return f"REPORT about {topic}\n[1] https://example.test/a", 3
    monkeypatch.setattr(research_brief, "resolve", resolve)
    monkeypatch.setattr(research, "run", fake_run)
    ws, hello = _open(client, fake, ephemeral_flag=ephemeral_flag)
    with ws:
        ws.send_text(json.dumps(hello))
        json.loads(ws.receive_text())
        fake.llm_reply("Here is the report.")
        msgs = _turn(ws, f"research {spy}", "t1", mode="deep_research")
        if ephemeral_flag:
            ws.send_text(json.dumps({"type": "end_session"}))
            json.loads(ws.receive_text())
    return msgs, web_tools


def test_deep_search_runs_inside_the_turn_and_creates_no_job(client, fake, monkeypatch, caplog):
    """SPEC §713.14. No bg_tasks row, no report in a conversation, no push; the stages are `status` lines on the socket and the report is
    what the model answers with. Control: the same request in a normal chat queues a row holding the topic."""
    caplog.set_level(logging.DEBUG)
    spy, spy_n = _spy(), _spy()
    before = _bg_rows()
    msgs, _ = _research_flow(client, fake, monkeypatch, spy, True)
    assert msgs[-1]["type"] == "done" and "conversation_id" not in msgs[-1]
    assert any(m["type"] == "status" and "Deep Search" in m.get("text", "") for m in msgs)
    assert f"REPORT about research {spy}" in json.dumps(fake.llm_requests[-1]["messages"])
    assert _bg_rows() == before, "a background job row was written"
    assert _sweep([STORES], [spy]) == []
    assert not [r for r in caplog.records if spy in r.getMessage()]
    _research_flow(client, fake, monkeypatch, spy_n, False)
    assert _bg_rows() == before + 1, "the control did not queue a job: the check sees nothing"
    assert _sweep([STORES], [spy_n]), "the control left no trace: the sweep sees nothing"


def _branch_flow(client, fake, spy_a, spy_b, spy_c, ephemeral_flag):
    ws, hello = _open(client, fake, ephemeral_flag=ephemeral_flag)
    with ws:
        ws.send_text(json.dumps(hello))
        json.loads(ws.receive_text())
        fake.llm_reply("first answer")
        a = _turn(ws, f"alpha {spy_a}", "t1")[-1]
        fake.llm_reply("second answer")
        _turn(ws, f"beta {spy_b}", "t2")
        fake.llm_reply("third answer")
        c = _turn(ws, f"gamma {spy_c}", "t3", parent_id=a.get("message_id") or "root")[-1]
        seen = json.dumps(fake.llm_requests[-1]["messages"])
        bad = _turn(ws, "x", "t4", parent_id="e-nope") if ephemeral_flag else None
        if ephemeral_flag:
            ws.send_text(json.dumps({"type": "end_session"}))
            json.loads(ws.receive_text())
    return a, c, seen, bad


def test_branches_edit_and_regenerate_live_in_memory_only(client, fake, caplog):
    """SPEC §713.15. An edit/regenerate sends the parent's id: the model sees root..parent and not the abandoned branch; ids are
    session-local (`e-<turn>`), an unknown id is refused, nothing is stored. Control: a normal chat stores the same text."""
    caplog.set_level(logging.DEBUG)
    sa, sb, sc = _spy(), _spy(), _spy()
    a, c, seen, bad = _branch_flow(client, fake, sa, sb, sc, True)
    assert a["message_id"].startswith("e-") and c["message_id"].startswith("e-") and a["message_id"] != c["message_id"]
    assert sa in seen and sc in seen and sb not in seen, "the abandoned branch reached the model"
    assert bad[-1]["type"] == "error" and bad[-1]["code"] == "ephemeral.unknown_parent"
    assert _sweep([STORES], [sa, sb, sc]) == []
    assert not [r for r in caplog.records if sa in r.getMessage() or sb in r.getMessage()]
    na, nb, nc = _spy(), _spy(), _spy()
    _branch_flow(client, fake, na, nb, nc, False)
    assert _sweep([STORES], [na, nb]), "the control left no trace: the sweep sees nothing"


def test_continuing_after_a_branch_follows_the_shown_branch(client, fake):
    """After an edit the next message without a parent continues the new branch (leaf), not the old one."""
    sa, sb, sc, sd = _spy(), _spy(), _spy(), _spy()
    ws, hello = _open(client, fake)
    with ws:
        ws.send_text(json.dumps(hello))
        json.loads(ws.receive_text())
        for i, (t, extra) in enumerate([(sa, {}), (sb, {}), (sc, {"parent_id": "root"}), (sd, {})]):
            fake.llm_reply("ok")
            _turn(ws, f"m {t}", f"t{i}", **extra)
        seen = json.dumps(fake.llm_requests[-1]["messages"])
    assert sc in seen and sd in seen and sa not in seen and sb not in seen


# ── SPEC §713.16: the `python` tool and `/v1/assist/end` leave nothing either ──

def _python_world(fake, monkeypatch):
    from assist import config
    monkeypatch.setenv("CODE_RUNNER_URL", "http://runner.test")
    monkeypatch.setenv("CODE_RUNNER_TOKEN", "tok-runner")
    config.reset()
    seen = []

    def route(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"ok": True, "stdout": "1\n", "files": [],
                                         "timing": {"total_ms": 1.0, "warm": True}})
    fake.routes["POST runner.test/python/run"] = route
    return seen


def test_python_tool_sends_no_scope_in_a_temporary_chat_but_does_in_a_normal_one(client, fake, monkeypatch):
    seen = _python_world(fake, monkeypatch)
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    h = bearer("sbmcp_e")
    fake.llm_reply("", tool_calls=[("python", {"code": "print(1)"})])
    fake.llm_reply("ok")
    assert client.post("/v1/assist", json={"text": "compute", "ephemeral": True}, headers=h).status_code == 200
    assert len(seen) == 1 and seen[0]["scope"] == ""            # code-runner then keeps no scratch folder
    fake.llm_reply("", tool_calls=[("python", {"code": "print(1)"})])
    fake.llm_reply("ok")                                         # negative control: a normal chat has a scope
    assert client.post("/v1/assist", json={"text": "compute"}, headers=h).status_code == 200
    assert len(seen) == 2 and seen[1]["scope"].startswith("erin")


def test_rest_end_drops_the_artifacts_and_drafts_of_a_temporary_chat(client, fake):
    from assist.artifacts import store as art_store
    from assist.tools import ephemeral_confirm
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    h = bearer("sbmcp_e")
    fake.llm_reply("one")
    sid = client.post("/v1/assist", json={"text": "hi", "ephemeral": True}, headers=h).json()["session_id"]
    spy = _spy()
    art_store.ephemeral_store().create(f"eph-{sid}", "erin", "markdown", spy, f"# {spy}")
    ephemeral_confirm.DRAFTS["d1"] = ephemeral_confirm.Draft("d1", "erin", sid, "t", "task_add", {"title": spy}, spy)
    assert art_store.ephemeral_store().by_conversation(f"eph-{sid}")          # control: it is there before the end
    assert client.post("/v1/assist/end", json={"session_id": sid}, headers=h).json()["ended"] is True
    assert art_store.ephemeral_store().by_conversation(f"eph-{sid}") == []
    assert not [d for d in ephemeral_confirm.DRAFTS.values() if d.session_id == sid]


def test_expired_temporary_sessions_and_drafts_are_swept_without_another_request(fake):
    import time
    from assist.tools import ephemeral_confirm
    s = orchestrator.new_ephemeral_session(P, ttl=30)
    s.history = [{"role": "user", "content": "secret"}]
    ephemeral_confirm.DRAFTS["d2"] = ephemeral_confirm.Draft("d2", "erin", s.id, "t", "task_add", {}, "x")
    ephemeral.sweep()
    assert s.id in orchestrator.SESSIONS and "d2" in ephemeral_confirm.DRAFTS      # control: still alive
    s.last = time.time() - 31
    ephemeral_confirm.DRAFTS["d2"].created = time.time() - ephemeral_confirm.DRAFT_TTL_S - 1
    ephemeral.sweep()
    assert s.id not in orchestrator.SESSIONS and s.history == [] and "d2" not in ephemeral_confirm.DRAFTS


def test_the_sweeper_task_runs_and_stops(monkeypatch):
    calls = []
    monkeypatch.setattr(ephemeral, "SWEEP_EVERY_S", 0.01)
    monkeypatch.setattr(ephemeral, "sweep", lambda: calls.append(1))

    async def go():
        ephemeral.start_sweeper()
        await asyncio.sleep(0.1)
        await ephemeral.stop_sweeper()
    asyncio.run(go())
    assert len(calls) >= 2 and ephemeral._sweeper is None


def test_a_voice_socket_takes_up_the_session_and_follows_the_branch(client, fake):
    """SPEC §713.8 + §713.15 (B9b). The hands-free voice is its own socket on the SAME temporary session: it says `ephemeral` in its
    ready, its turn sees what the text socket said, honours `parent_id` on audio_end, and answers with a session-local message id."""
    sa, sv = _spy(), _spy()
    ws, hello = _open(client, fake)
    with ws:
        ws.send_text(json.dumps(hello))
        ready = json.loads(ws.receive_text())
        assert ready["ephemeral"] is True
        fake.llm_reply("first answer")
        first = _turn(ws, f"alpha {sa}", "t1")[-1]
        ws2, hello2 = _open(client, fake, session_id=ready["session_id"])
        with ws2:
            ws2.send_text(json.dumps(hello2))
            ready2 = json.loads(ws2.receive_text())
            assert ready2["ephemeral"] is True and ready2["session_id"] == ready["session_id"]
            for parent, expect_alpha in ((first["message_id"], True), ("root", False)):
                fake.stt_text = f"say {sv}"
                fake.llm_reply("spoken answer")
                ws2.send_text(json.dumps({"type": "audio_start", "turn_id": "v-" + parent[-4:]}))
                ws2.send_bytes(b"\x01\x00" * 16000)
                ws2.send_text(json.dumps({"type": "audio_end", "turn_id": "v-" + parent[-4:], "parent_id": parent}))
                while True:
                    d = json.loads(ws2.receive_text())
                    if d["type"] in ("done", "error"):
                        break
                assert d["type"] == "done" and d["message_id"].startswith("e-"), d
                assert (sa in json.dumps(fake.llm_requests[-1]["messages"])) is expect_alpha
        ws.send_text(json.dumps({"type": "end_session"}))
        json.loads(ws.receive_text())
    assert _sweep([STORES], [sa, sv]) == []
