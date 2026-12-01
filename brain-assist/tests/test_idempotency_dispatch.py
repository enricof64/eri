# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §218: idempotency keys in the real dispatcher (`_exec_tool`), through a
re-sent turn on the WebSocket and the REST turn, and for phone actions. The
effectful tool is a fake with a side-effect counter. Fictional data only."""
import asyncio
import json

import pytest

from assist import config, idempotency as idem, orchestrator
from assist.auth import Principal
from assist.errors import ApiError
from assist.tools import REGISTRY, ServerTool, ToolContext, report
from conftest import bearer

H = bearer("sbmcp_alice")
SMS = {"name": "send_sms", "description": "sms", "risk": "high",
       "parameters": {"type": "object", "properties": {"to": {"type": "string"}, "text": {"type": "string"}}}}
LIGHT = {"name": "flashlight", "description": "torch", "risk": "low",
         "parameters": {"type": "object", "properties": {"on": {"type": "boolean"}}}}


class Effect:
    """What the fake tool did outside ERI."""
    def __init__(self):
        self.runs = []
        self.fail = None          # an exception to raise instead of acting
        self.soft = None          # a soft error code to report
        self.draft = False
        self.hang = False


@pytest.fixture
def fx(monkeypatch):
    e = Effect()

    async def handler(ctx, args):
        if e.hang:
            await asyncio.sleep(5)
        if e.draft:
            ctx.confirm = {"id": "d1", "tool": "fx_send", "text": "draft"}
            return "DRAFT, not sent"
        if e.fail:
            raise e.fail
        if e.soft:
            report(err=e.soft)
            return "It may have been sent: " + e.soft
        e.runs.append(dict(args))
        return f"Sent {len(e.runs)}"
    params = {"type": "object", "properties": {"to": {"type": "string"}, "subject": {"type": "string"},
                                               "body": {"type": "string"}, "confirm_id": {"type": "string"}}}
    tools = {
        "fx_send": ServerTool("fx_send", "send", params, handler, timeout_s=0.5, idempotency="key",
                              idem_fields=("to", "subject"), idem_when=idem.unconfirmed),
        "fx_read": ServerTool("fx_read", "read", params, handler, idempotency="natural"),
        "fx_raw": ServerTool("fx_raw", "undeclared", params, handler),
    }
    for n, t in tools.items():
        monkeypatch.setitem(REGISTRY, n, t)
    real_route = orchestrator.route

    def route_with_fakes(text, device_tools=(), today=None):
        r = real_route(text, device_tools, today=today)
        r.server_tools = list(r.server_tools) + [n for n in tools if n not in r.server_tools]
        return r
    monkeypatch.setattr(orchestrator, "route", route_with_fakes)
    return e


def _ctx(scope="t:1", **kw):
    p = Principal(user_id="alice", scopes=("alice",), token_name="app", declared_scope="alice")
    return ToolContext(principal=p, idem_scope=scope, turn_id=scope, user_text="send it", **kw)


def _call(ctx, name, args, cid="c1"):
    return asyncio.run(orchestrator._exec_tool(
        ctx, {"id": cid, "function": {"name": name, "arguments": json.dumps(args)}}))


A = {"to": "bob@example.org", "subject": "Hi", "body": "one wording"}


# ── the dispatcher ──────────────────────────────────────────────────────────

def test_a_turn_resent_twice_executes_once(fx):
    first = _call(_ctx(), "fx_send", A)
    again = _call(_ctx(), "fx_send", {**A, "body": "the model reworded it", "subject": " HI "}, cid="c9")
    assert len(fx.runs) == 1
    assert first[3] is True and first[2] == "Sent 1"
    assert again[3] is True and "already ran" in again[2] and "NOT repeated" in again[2]
    assert again[5]["idempotency"] == "replay"
    assert again[0] == "c9"                        # the new call id still gets its answer


def test_another_turn_is_another_effect(fx):
    _call(_ctx("t:1"), "fx_send", A)
    _call(_ctx("t:2"), "fx_send", A)                # the person asked again: a new message
    assert len(fx.runs) == 2


def test_a_failed_call_is_retried_and_then_stops(fx):
    fx.fail = ApiError(422, "mail.bad", "no recipient")
    out = _call(_ctx(), "fx_send", A)
    assert out[3] is False and not fx.runs
    fx.fail = None
    assert _call(_ctx(), "fx_send", A)[3] is True and len(fx.runs) == 1
    assert "already ran" in _call(_ctx(), "fx_send", A)[2] and len(fx.runs) == 1


def test_a_soft_error_is_unknown_and_a_plain_text_refusal_is_released(fx):
    fx.soft = "mail.copy"                      # the source says something went wrong, not what
    out = _call(_ctx(), "fx_send", A)
    assert out[3] is False
    fx.soft = None
    assert "unknown" in _call(_ctx(), "fx_send", A)[2] and not fx.runs      # never twice

    REGISTRY["fx_send"].idem_ok = lambda out: out.startswith("Sent")
    fx.draft = False
    refused = _call(_ctx("t:2"), "fx_send", {"to": "dan@example.org"})
    assert refused[2] == "Sent 1"
    REGISTRY["fx_send"].idem_ok = lambda out: False        # the tool's own check: not an effect
    _call(_ctx("t:3"), "fx_send", A)
    REGISTRY["fx_send"].idem_ok = lambda out: True
    assert _call(_ctx("t:3"), "fx_send", A)[2] == "Sent 3"  # released, so it ran again


def test_timeout_and_server_errors_are_unknown_and_never_retried(fx):
    fx.hang = True
    out = _call(_ctx(), "fx_send", A)
    assert out[3] is False and "tempo scaduto" in out[2]
    fx.hang = False
    again = _call(_ctx(), "fx_send", A)
    assert again[3] is False and "outcome is unknown" in again[2] and not fx.runs
    assert again[5]["idempotency"] == "unknown"
    fx.fail = ApiError(502, "up.bad", "upstream")
    _call(_ctx(), "fx_send", {"to": "carol@example.org", "subject": "x"})
    fx.fail = None
    assert "unknown" in _call(_ctx(), "fx_send", {"to": "carol@example.org", "subject": "x"})[2]
    assert not fx.runs


def test_process_death_after_claim_never_runs_the_effect_again(fx, monkeypatch):
    c = _ctx()
    key = idem.plan_for(c, REGISTRY["fx_send"], "fx_send", A).key
    assert idem.claim(key, "fx_send").action == "run"      # claimed, then the process died
    monkeypatch.setattr(idem, "BOOT_ID", "next-boot")
    out = _call(_ctx(), "fx_send", A)
    assert not fx.runs and "may or may not have gone through" in out[2]


def test_a_draft_is_not_an_effect(fx):
    fx.draft = True
    c1, c2 = _ctx(), _ctx()
    _call(c1, "fx_send", A)
    _call(c2, "fx_send", A)                         # the draft is prepared again: harmless, card again
    assert c1.confirm and c2.confirm
    fx.draft = False
    assert _call(_ctx(), "fx_send", A)[2] == "Sent 1"     # the real send is still free to run once


def test_the_confirm_follow_up_is_not_keyed(fx):
    _call(_ctx(), "fx_send", {**A, "confirm_id": "d1"})
    _call(_ctx(), "fx_send", {**A, "confirm_id": "d2"})     # the draft is single-use elsewhere
    assert len(fx.runs) == 2


def test_natural_tools_are_never_guarded_and_undeclared_ones_are(fx):
    _call(_ctx(), "fx_read", A)
    _call(_ctx(), "fx_read", A)
    assert len(fx.runs) == 2
    _call(_ctx(), "fx_raw", A)
    assert "already ran" in _call(_ctx(), "fx_raw", A)[2] and len(fx.runs) == 3


def test_parallel_identical_calls_run_once(fx):
    async def both():
        c = _ctx()
        return await asyncio.gather(*(orchestrator._exec_tool(c, {"id": f"c{i}", "function": {
            "name": "fx_send", "arguments": json.dumps(A)}}) for i in range(3)))
    outs = asyncio.run(both())
    assert len(fx.runs) == 1
    assert sorted(o[3] for o in outs) == [True, True, True]


def test_the_switch_turns_it_off(fx, monkeypatch):
    monkeypatch.setenv("IDEMPOTENCY", "0")
    _call(_ctx(), "fx_send", A)
    _call(_ctx(), "fx_send", A)
    assert len(fx.runs) == 2


# ── the same, end to end ────────────────────────────────────────────────────

@pytest.fixture
def alice(fake, monkeypatch):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human"}]
    config.reset()
    yield fake
    config.reset()


def _ws(client):
    return client.websocket_connect("/v1/assist/ws", headers={"Authorization": "Bearer sbmcp_alice"})


def _hello(ws, tools=()):
    ws.send_text(json.dumps({"type": "hello", "device_id": "t", "device_tools": list(tools),
                             "tts": False, "audio_format": "pcm16_16k"}))
    assert json.loads(ws.receive_text())["type"] == "ready"


def _run_turn(ws, turn_id, text, results=None):
    ws.send_text(json.dumps({"type": "text", "turn_id": turn_id, "text": text}))
    msgs = []
    while True:
        d = json.loads(ws.receive_text())
        msgs.append(d)
        if d["type"] == "device_action":
            ws.send_text(json.dumps({"type": "action_result", "id": d["id"], "ok": True,
                                     "result": {"sent": True}}))
        if d["type"] in ("done", "error"):
            return msgs


def test_ws_turn_resent_after_a_restart_does_not_repeat_the_effect(client, alice, fx):
    with _ws(client) as ws:
        _hello(ws)
        alice.llm_reply("", [("fx_send", A)])
        alice.llm_reply("Sent it.")
        _run_turn(ws, "turn-77", "send the mail")
    assert len(fx.runs) == 1
    orchestrator.SESSIONS.clear()                    # the restart: sessions and executed are gone
    with _ws(client) as ws:                          # the client re-sends the same turn id
        _hello(ws)
        alice.llm_reply("", [("fx_send", {**A, "body": "reworded after restart"})])
        alice.llm_reply("It was already sent.")
        _run_turn(ws, "turn-77", "send the mail")
    assert len(fx.runs) == 1                         # never twice
    tool_msg = [m for m in alice.llm_requests[-1]["messages"] if m["role"] == "tool"][-1]
    assert "already ran" in tool_msg["content"]


def test_the_ws_resend_does_run_twice_with_the_guard_off(client, alice, fx, monkeypatch):
    """The failing case on `main`: proves the test above checks the guard."""
    monkeypatch.setenv("IDEMPOTENCY", "0")
    for _ in range(2):
        with _ws(client) as ws:
            _hello(ws)
            alice.llm_reply("", [("fx_send", A)])
            alice.llm_reply("Sent.")
            _run_turn(ws, "turn-77", "send the mail")
        orchestrator.SESSIONS.clear()
    assert len(fx.runs) == 2


def test_rest_turn_without_turn_id_uses_text_and_time_bucket(client, alice, fx):
    for _ in range(2):
        alice.llm_reply("", [("fx_send", A)])
        alice.llm_reply("Done.")
        assert client.post("/v1/assist", json={"text": "mail bob"}, headers=H).status_code == 200
    assert len(fx.runs) == 1
    alice.llm_reply("", [("fx_send", A)])
    alice.llm_reply("Done.")
    client.post("/v1/assist", json={"text": "mail bob again, really"}, headers=H)
    assert len(fx.runs) == 2                          # another message of the person


# ── the phone's actions ─────────────────────────────────────────────────────

def test_phone_action_is_keyed_sent_once_and_not_resent_after_a_restart(client, alice):
    with _ws(client) as ws:
        _hello(ws, [SMS])
        alice.llm_reply("", [("send_sms", {"to": "Bob", "text": "on my way"})])
        alice.llm_reply("Sent.")
        msgs = _run_turn(ws, "turn-5", "text bob")
    act = [m for m in msgs if m["type"] == "device_action"]
    assert len(act) == 1 and len(act[0]["idempotency_key"]) == 64     # additive field for the phone
    assert idem.row(act[0]["idempotency_key"])["status"] == idem.DONE
    orchestrator.SESSIONS.clear()
    with _ws(client) as ws:
        _hello(ws, [SMS])
        alice.llm_reply("", [("send_sms", {"to": "bob", "text": "I am on my way!"})])
        alice.llm_reply("It had already gone.")
        msgs = _run_turn(ws, "turn-5", "text bob")
    assert not [m for m in msgs if m["type"] == "device_action"]       # not sent to the phone again
    tool_msg = [m for m in alice.llm_requests[-1]["messages"] if m["role"] == "tool"][-1]
    assert "already ran on the phone" in tool_msg["content"]


def test_phone_action_cut_by_a_restart_is_unknown_never_resent(client, alice, monkeypatch):
    with _ws(client) as ws:
        _hello(ws, [SMS])
        alice.llm_reply("", [("send_sms", {"to": "Bob", "text": "hi"})])
        ws.send_text(json.dumps({"type": "text", "turn_id": "turn-6", "text": "text bob"}))
        act = {}
        while act.get("type") != "device_action":
            act = json.loads(ws.receive_text())      # the action is out; the server dies here
    key = act["idempotency_key"]
    assert idem.row(key)["status"] == idem.RUNNING
    monkeypatch.setattr(idem, "BOOT_ID", "next-boot")
    orchestrator.SESSIONS.clear()
    with _ws(client) as ws:
        _hello(ws, [SMS])
        alice.llm_reply("", [("send_sms", {"to": "Bob", "text": "hi"})])
        alice.llm_reply("I cannot tell if it went.")
        msgs = _run_turn(ws, "turn-6", "text bob")
    assert not [m for m in msgs if m["type"] == "device_action"]
    tool_msg = [m for m in alice.llm_requests[-1]["messages"] if m["role"] == "tool"][-1]
    assert "outcome is unknown" in tool_msg["content"]
    assert idem.row(key)["status"] == idem.UNKNOWN


def test_a_phone_that_reports_failure_may_be_asked_again(client, alice):
    with _ws(client) as ws:
        _hello(ws, [SMS])
        alice.llm_reply("", [("send_sms", {"to": "Bob", "text": "hi"})])
        ws.send_text(json.dumps({"type": "text", "turn_id": "turn-8", "text": "text bob"}))
        act = None
        while act is None:
            d = json.loads(ws.receive_text())
            act = d if d["type"] == "device_action" else None
        alice.llm_reply("It failed.")
        ws.send_text(json.dumps({"type": "action_result", "id": act["id"], "ok": False, "error": "no_permission"}))
        while json.loads(ws.receive_text())["type"] != "done":
            pass
    assert idem.row(act["idempotency_key"])["status"] == idem.FAILED
    assert idem.claim(act["idempotency_key"], "send_sms").action == "run"


def test_read_only_and_state_setting_phone_actions_are_never_guarded(client, alice):
    with _ws(client) as ws:
        _hello(ws, [LIGHT])
        for _ in range(2):
            alice.llm_reply("", [("flashlight", {"on": True})])
            alice.llm_reply("On.")
            msgs = _run_turn(ws, "turn-9", "torch")
            act = [m for m in msgs if m["type"] == "device_action"]
            assert len(act) == 1 and "idempotency_key" not in act[0]


def test_phone_classification_table():
    c = _ctx()
    guarded = {"call", "send_sms", "reply_notification", "calendar_create", "set_alarm", "set_timer", "tasker_run"}
    for n in guarded:
        assert idem.device_plan(c, n, {"to": "x"}, "high").key, n
    for n in ("read_notifications", "calendar_events", "contacts_search", "clipboard_read", "current_location",
              "take_photo", "share_screen", "open_app", "navigate", "set_volume", "flashlight", "dnd"):
        assert not idem.device_plan(c, n, {}, "high").key, n
    assert idem.device_plan(c, "media_control", {"action": "toggle"}).key
    assert not idem.device_plan(c, "media_control", {"action": "pause"}).key
    assert idem.device_plan(c, "brand_new_phone_tool", {}, "medium").key        # unknown + not low = guarded
    assert not idem.device_plan(c, "brand_new_phone_tool", {}, "low").key


# ── scopes, buckets, refusals ───────────────────────────────────────────────

def test_an_edited_message_is_a_new_message_even_with_the_same_turn_id(fx):
    from assist.orchestrator import _idem_scope
    a = _idem_scope("t1", "send it", None, False)
    assert a == _idem_scope("t1", "  SEND   it", None, False)      # a re-send
    assert a != _idem_scope("t1", "send it to carol", None, False)  # an id reused for another text
    assert _idem_scope("", "x", None, False) == "" and _idem_scope("t1", "x", None, True) == ""
    assert _idem_scope("t1", "x", {"idem_scope": "job:7:2"}, False) == "job:7:2"


def test_a_draft_in_a_parallel_call_does_not_release_another_calls_claim(fx):
    """`ctx.confirm` is shared by the calls of a step: only the card that names THIS tool is a draft."""
    async def other(ctx, args):
        await asyncio.sleep(0.05)                     # finishes AFTER the draft below set the card
        fx.runs.append({"other": True})
        return "Task added."
    REGISTRY["fx_task"] = ServerTool("fx_task", "t", {"type": "object", "properties": {}}, other,
                                     idempotency="key")
    try:
        fx.draft = True
        c = _ctx()

        async def both():
            return await asyncio.gather(
                orchestrator._exec_tool(c, {"id": "a", "function": {"name": "fx_send", "arguments": json.dumps(A)}}),
                orchestrator._exec_tool(c, {"id": "b", "function": {"name": "fx_task", "arguments": "{}"}}))
        asyncio.run(both())
        assert c.confirm is not None
        fx.draft = False
        again = _call(_ctx(), "fx_task", {})              # the re-sent turn
        assert "already ran" in again[2] and fx.runs == [{"other": True}]
    finally:
        REGISTRY.pop("fx_task", None)


def test_a_resend_a_minute_later_in_the_next_time_bucket_is_the_same_call(fx, monkeypatch):
    import time as _t
    base = (int(_t.time() // idem.bucket_s()) + 5) * idem.bucket_s()       # an edge: the next second is another bucket
    monkeypatch.setattr(idem.time, "time", lambda: base - 1)
    c1 = ToolContext(principal=_ctx().principal, user_text="mail bob", turn_id="r1")
    _call(c1, "fx_send", A)
    monkeypatch.setattr(idem.time, "time", lambda: base + 5)
    again = _call(ToolContext(principal=_ctx().principal, user_text="mail bob", turn_id="r2"), "fx_send", A)
    assert len(fx.runs) == 1 and "already ran" in again[2]
    monkeypatch.setattr(idem.time, "time", lambda: base + 3 * idem.bucket_s())   # long after: a new request
    _call(ToolContext(principal=_ctx().principal, user_text="mail bob", turn_id="r3"), "fx_send", A)
    assert len(fx.runs) == 2


def test_two_chats_saying_the_same_words_are_two_messages(fx):
    def ctx_for(chat):
        return ToolContext(principal=_ctx().principal, user_text="ciao", turn_id="r1",
                           channel={"channel": "whatsapp", "chat": chat, "sender": chat})
    _call(ctx_for("chat-a"), "fx_send", A)
    _call(ctx_for("chat-b"), "fx_send", A)
    assert len(fx.runs) == 2
    _call(ctx_for("chat-a"), "fx_send", A)
    assert len(fx.runs) == 2


@pytest.mark.parametrize("text,refused", [
    ("NOT created: say in `check` what to look at.", True), ("Timer NOT started: seconds ...", True),
    ("Missing text (body).", True), ("Not sent: the confirmation must come from the user.", True),
    ("azione_server: a request for «x» is already pending. Nothing was done.", True),
    ("ERI Code cannot work on «x»: no repo. Nothing was started; say so.", True),
    ("summary and start are required.", True), ("Too many jobs are already running", True),
    ("Follow-up f1 scheduled: first check in 10 min.", False), ("Done: light on", False),
    ("Memory being saved for alice.", False), ("Sent from a@b to c@d", False),
    ("ERI Code task on «Atlas» is waiting for the user's approval", False),
])
def test_plain_text_refusals_are_recognised(text, refused):
    assert idem.refused(text) is refused


def test_a_refusal_returned_as_text_is_released_by_default(fx):
    async def refuse(ctx, args):
        fx.runs.append({})
        return "NOT created: say what to check."
    REGISTRY["fx_ref"] = ServerTool("fx_ref", "r", {"type": "object", "properties": {}}, refuse, idempotency="key")
    try:
        _call(_ctx(), "fx_ref", {})
        _call(_ctx(), "fx_ref", {})                       # released: the model may fix the call and try again
        assert len(fx.runs) == 2
    finally:
        REGISTRY.pop("fx_ref", None)


# The real success texts of the keyed tools whose handler was read (code_task, azione_server, piano_lavoro,
# timer, follow_up, leave_message, home_control, remember, journal_note, mail_send, calendar_add), copied with sample values: none may
# look like a refusal, or a successful call would be released and could run again.
SUCCESS_TEXTS = [
    "ERI Code task on «Atlas» (mode plan) is waiting for the user's approval on their phone; nothing runs "
    "before it. Tell the user in one or two sentences: once they approve, the ERI Code session starts and "
    "its result comes back in this chat. Do NOT do the task yourself and do not call code_task again for it.",
    "azione_server: the request for «restart» was sent to Erin's phone. NOTHING has been done yet. The request "
    "expires in 10 minutes; the outcome will arrive as a notification. Tell them in one sentence; do not repeat "
    "the request and do not say it is done. A «yes» in chat does not approve: it needs the Approva button on the phone.",
    "Long job queued (id j1, 3 steps):\n1. a\n2. b\nShow the user this plan as a numbered list and say in one "
    "sentence that it starts by itself as soon as you finish answering, that each step will appear in this chat, "
    "that «Ferma» stops it and that a notification comes at the end. Do NOT do the steps in this turn.",
    "Timer «Pasta» (tm1) started: 12:30. The user sees a countdown card and gets a notification when it ends.",
    "Timer «Pasta» (tm1) started: 12:30, card shown in the chat; setting it in the phone's Clock app too.",
    "Follow-up f1 scheduled: first check in 10 min. You will run again in this chat with read-only tools and the "
    "user gets a notification. Tell the user briefly; do NOT set a timer for it.",
    "Message recorded: it will be passed on.", "Done: light on", "Memory being saved for alice.",
    "Recorded in journal.", "Created in «Home»: «Dentist» Mon 10:00.", "Sent from a@example.org to b@example.org",
]


@pytest.mark.parametrize("text", SUCCESS_TEXTS)
def test_real_success_texts_do_not_look_like_refusals(text):
    assert not idem.refused(text), text


def test_the_phrase_check_only_counts_in_a_short_text():
    long_success = "Created. " + "Tell the user it is not started yet in the calendar app until they sync. " * 4
    assert len(long_success) > idem._SHORT and not idem.refused(long_success)
    assert idem.refused("Event not created (500): upstream")
